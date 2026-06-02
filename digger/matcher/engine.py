from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from rapidfuzz import fuzz, process

from digger.library.models import LocalTrack
from digger.matcher.normalizer import normalize
from digger.spotify.models import SpotifyTrack

Status = Literal["matched", "uncertain", "unmatched"]

# How far below the threshold we still call it "uncertain" rather than flat unmatched
_UNCERTAIN_BAND = 15

# Title vs artist weighting when the local track has a usable artist tag
_TITLE_WEIGHT = 0.7
_ARTIST_WEIGHT = 0.3

# Duration gap (seconds) beyond which a text match is demoted to "uncertain"
_DURATION_TOLERANCE_S = 20.0


@dataclass
class MatchResult:
    spotify_track: SpotifyTrack
    local_track: LocalTrack | None
    score: float
    status: Status


def _combined(title: str, artist: str) -> str:
    return normalize(f"{title} {artist}".strip())


def _refined_score(sp: SpotifyTrack, local: LocalTrack) -> float:
    """Score a Spotify/local pair.

    When the local file carries an artist tag we score title and artist
    separately and weight them; untagged files (artist parsed from the
    filename is left blank) fall back to the combined-string comparison so
    they are not penalised for missing metadata.
    """
    if local.artist:
        title_score = fuzz.token_sort_ratio(normalize(sp.title), normalize(local.title))
        artist_score = fuzz.token_sort_ratio(
            normalize(sp.primary_artist), normalize(local.artist)
        )
        return _TITLE_WEIGHT * title_score + _ARTIST_WEIGHT * artist_score
    return fuzz.token_sort_ratio(
        _combined(sp.title, sp.primary_artist), _combined(local.title, local.artist)
    )


def _duration_mismatch(sp: SpotifyTrack, local: LocalTrack) -> bool:
    """True only when both durations are known and differ beyond tolerance."""
    if not sp.duration_ms or not local.duration:
        return False
    return abs(sp.duration_ms / 1000.0 - local.duration) > _DURATION_TOLERANCE_S


def match_tracks(
    spotify_tracks: list[SpotifyTrack],
    local_tracks: list[LocalTrack],
    threshold: int = 85,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[MatchResult]:
    # Pre-normalize the local index once and keep it aligned with local_tracks by index.
    choices = [_combined(t.title, t.artist) for t in local_tracks]

    results: list[MatchResult] = []
    total = len(spotify_tracks)
    for i, sp_track in enumerate(spotify_tracks, 1):
        sp_query = _combined(sp_track.title, sp_track.primary_artist)

        best_local: LocalTrack | None = None
        best_score = 0.0
        if choices:
            # rapidfuzz scans all choices in C; returns (choice, score, index).
            match = process.extractOne(sp_query, choices, scorer=fuzz.token_sort_ratio)
            if match is not None:
                candidate = local_tracks[match[2]]
                # Refine the single top candidate with weighted title/artist scoring.
                best_score = _refined_score(sp_track, candidate)
                best_local = candidate

        if best_score >= threshold:
            status: Status = "matched"
            if best_local is not None and _duration_mismatch(sp_track, best_local):
                status = "uncertain"  # same title, wrong version/length
        elif best_score >= threshold - _UNCERTAIN_BAND:
            status = "uncertain"
        else:
            status = "unmatched"
            best_local = None

        results.append(MatchResult(
            spotify_track=sp_track,
            local_track=best_local,
            score=best_score,
            status=status,
        ))
        if on_progress:
            on_progress(i, total)

    return results
