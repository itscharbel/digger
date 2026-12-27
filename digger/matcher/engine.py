from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from rapidfuzz import fuzz, process

from digger.domain.track import Track
from digger.library.models import DURATION_TOLERANCE_S, LocalTrack
from digger.matcher.normalizer import artist_names, script, skeleton, track_key

Status = Literal["matched", "uncertain", "unmatched"]
_STATUS_ORDER = {"matched": 0, "uncertain": 1, "unmatched": 2}

# How far below the threshold we still call it "uncertain" rather than flat unmatched
_UNCERTAIN_BAND = 15

# Title vs artist weighting when the local track has a usable artist tag
_TITLE_WEIGHT = 0.7
_ARTIST_WEIGHT = 0.3

# Files worth a closer look per track, and how many of them the user gets to see
_SHORTLIST = 25
_MAX_CANDIDATES = 3

# Words that suggest another version even when the title has no brackets to parse
_VERSION_WORDS = {
    "remix", "rmx", "bootleg", "edit", "dub", "extended", "instrumental", "vip", "live",
}


@dataclass
class Candidate:
    local_track: LocalTrack
    score: float
    status: Status
    reason: str


@dataclass
class MatchResult:
    spotify_track: Track
    local_track: LocalTrack | None
    score: float
    status: Status
    # Best first. Filled for unmatched tracks too, e.g. when only another remix is owned.
    candidates: list[Candidate] = field(default_factory=list)


class _Text:
    """The comparable form of one track, computed once."""

    def __init__(
        self, title: str, artists: tuple[str, ...], version: str = "", isrc: str = ""
    ) -> None:
        artist = artists[0] if artists else ""
        self.title, self.artist, self.version = track_key(title, artist, version)
        self.artists = artist_names(*artists)
        self.isrc = "".join(c for c in isrc.upper() if c.isalnum())
        self.combined = f"{self.title} {self.artist}".strip()
        self.script = script(self.title)
        self.title_skeleton = skeleton(self.title)
        self.artist_skeleton = skeleton(self.artist)
        self.skeleton = self.title_skeleton + self.artist_skeleton


def _artist_score(track: _Text, local: _Text) -> float:
    """One shared artist is enough: files and playlists credit collaborations differently."""
    whole = fuzz.token_sort_ratio(track.artist, local.artist)
    return max([whole, *(
        fuzz.token_sort_ratio(a, b) for a in track.artists for b in local.artists
    )])


def _text_score(track: _Text, local: _Text) -> float:
    """Score a playlist/local pair.

    When the local file carries an artist tag we score title and artist
    separately and weight them; untagged files (artist parsed from the
    filename is left blank) fall back to the combined-string comparison so
    they are not penalised for missing metadata.
    """
    if not local.artist:
        combined = fuzz.token_sort_ratio(track.combined, local.combined)
        # A bare title is worth as much as a title with the wrong artist: a suggestion.
        return max(combined, _TITLE_WEIGHT * 100 if track.title == local.title else 0)
    return (
        _TITLE_WEIGHT * fuzz.token_sort_ratio(track.title, local.title)
        + _ARTIST_WEIGHT * _artist_score(track, local)
    )


def _skeleton_score(track: _Text, local: _Text) -> float:
    """Score a pair written in different scripts by consonants alone."""
    if track.script == local.script or min(len(track.title_skeleton), len(local.skeleton)) < 2:
        return 0.0
    if not local.artist:  # file name: "title artist" or "artist title"
        return max(
            fuzz.ratio(track.skeleton, local.skeleton),
            fuzz.ratio(track.artist_skeleton + track.title_skeleton, local.skeleton),
        )
    artist_score = max(
        _artist_score(track, local),
        fuzz.ratio(track.artist_skeleton, local.artist_skeleton),
    )
    return (
        _TITLE_WEIGHT * fuzz.ratio(track.title_skeleton, local.title_skeleton)
        + _ARTIST_WEIGHT * artist_score
    )


def _duration_mismatch(track: Track, local: LocalTrack) -> bool:
    """True only when both durations are known and differ beyond tolerance."""
    if not track.duration_ms or not local.duration:
        return False
    return abs(track.duration_ms / 1000.0 - local.duration) > DURATION_TOLERANCE_S


def _judge(
    track: Track, text: _Text, local: LocalTrack, local_text: _Text, threshold: int
) -> Candidate | None:
    """Decide on one file, or return None when it is not worth showing."""
    if text.isrc and text.isrc == local_text.isrc:
        return Candidate(local, 100.0, "matched", "same ISRC")

    score = _text_score(text, local_text)
    by_sound = False
    if score < threshold:
        sound_score = _skeleton_score(text, local_text)
        # Consonants alone are weak evidence, so they must agree well to count at all.
        if sound_score >= threshold and sound_score > score:
            score, by_sound = sound_score, True
    if score < threshold - _UNCERTAIN_BAND:
        return None

    same_title = text.title == local_text.title or (score == 100 and not by_sound)
    likeness = "same title" if same_title else "similar title"

    if text.version != local_text.version:
        remix = "remix" in f"{text.version} {local_text.version}"
        kind = "remix" if remix else "version"
        return Candidate(local, score, "unmatched", f"{likeness}, different {kind}")
    if by_sound:
        return Candidate(local, score, "uncertain", "sounds similar in another script")
    if (set(text.combined.split()) ^ set(local_text.combined.split())) & _VERSION_WORDS:
        return Candidate(local, score, "uncertain", f"{likeness}, maybe a different version")
    if _duration_mismatch(track, local):
        return Candidate(local, score, "uncertain", f"{likeness}, different length")

    status: Status = "matched" if score >= threshold else "uncertain"
    if same_title and not local_text.artist and score < 100:
        return Candidate(local, score, status, "same title, no artist tag")
    if same_title and score < 100:
        artist = "similar" if status == "matched" else "different"
        return Candidate(local, score, status, f"same title, {artist} artist")
    return Candidate(local, score, status, f"{likeness} and artist")


class _Index:
    """Lookups over the local library that find which files to judge for a track."""

    def __init__(self, tracks: list[LocalTrack]) -> None:
        self.tracks = tracks
        self.texts = [_Text(t.title, (t.artist,), isrc=t.isrc) for t in tracks]
        self.combined = [t.combined for t in self.texts]
        self.by_path: dict[str, int] = {str(t.path): i for i, t in enumerate(tracks)}
        self.by_isrc: dict[str, list[int]] = {}
        self.by_title: dict[str, list[int]] = {}
        self.skeletons: dict[str, dict[int, str]] = {}
        for i, text in enumerate(self.texts):
            if text.isrc:
                self.by_isrc.setdefault(text.isrc, []).append(i)
            self.by_title.setdefault(text.title, []).append(i)
            self.skeletons.setdefault(text.script, {})[i] = text.skeleton

    def shortlist(self, text: _Text, limit: int) -> set[int]:
        found = {*self.by_isrc.get(text.isrc, ()), *self.by_title.get(text.title, ())}
        # rapidfuzz scans all choices in C; each hit is (choice, score, index).
        found.update(hit[2] for hit in process.extract(
            text.combined, self.combined, scorer=fuzz.token_sort_ratio, limit=limit))
        for other, skeletons in self.skeletons.items():
            if other != text.script:
                for query in (text.skeleton, text.artist_skeleton + text.title_skeleton):
                    found.update(hit[2] for hit in process.extract(
                        query, skeletons, scorer=fuzz.ratio, limit=limit))
        return found


def match_tracks(
    spotify_tracks: list[Track],
    local_tracks: list[LocalTrack],
    threshold: int = 85,
    on_progress: Callable[[int, int], None] | None = None,
    decisions: dict[str, dict[str, bool]] | None = None,
) -> list[MatchResult]:
    """Match playlist tracks to local files.

    ``decisions`` holds what the user already settled, as {track uri: {path: accepted}}.
    """
    index = _Index(local_tracks)
    decisions = decisions or {}

    results: list[MatchResult] = []
    total = len(spotify_tracks)
    for done, track in enumerate(spotify_tracks, 1):
        text = _Text(track.title, track.artists, track.version, track.isrc)
        decided = {
            index.by_path[path]: accepted
            for path, accepted in decisions.get(track.uri, {}).items()
            if path in index.by_path
        }

        candidates: list[Candidate] = []
        for i in index.shortlist(text, _SHORTLIST + len(decided)) - decided.keys():
            candidate = _judge(track, text, local_tracks[i], index.texts[i], threshold)
            if candidate:
                candidates.append(candidate)
        candidates.sort(key=lambda c: (
            _STATUS_ORDER[c.status], c.reason != "same ISRC", -c.score,
            -c.local_track.format_rank, str(c.local_track.path),
        ))
        candidates = [
            Candidate(local_tracks[i], 100.0, "matched", "confirmed by you")
            for i, accepted in decided.items() if accepted
        ] + candidates

        best = candidates[0] if candidates else None
        results.append(MatchResult(
            spotify_track=track,
            local_track=best.local_track if best and best.status != "unmatched" else None,
            score=best.score if best else 0.0,
            status=best.status if best else "unmatched",
            candidates=candidates[:_MAX_CANDIDATES],
        ))
        if on_progress:
            on_progress(done, total)

    return results
