from pathlib import Path

from digger.library.models import LocalTrack
from digger.matcher.engine import match_tracks
from digger.spotify.models import SpotifyTrack


def _sp(title, artist, duration_ms=0):
    return SpotifyTrack(title=title, artists=(artist,), album="", duration_ms=duration_ms,
                        uri=f"spotify:track:{title}")


def _local(title, artist, duration=0.0):
    return LocalTrack(path=Path(f"/m/{title}.mp3"), title=title, artist=artist,
                      album="", mtime=1.0, duration=duration)


def test_weighted_scoring_matches_exact():
    res = match_tracks([_sp("Creep", "Radiohead")], [_local("Creep", "Radiohead")])
    assert res[0].status == "matched"


def test_wrong_artist_demotes():
    # Same title, very different artist → weighted score drops below threshold.
    res = match_tracks([_sp("Creep", "Radiohead")], [_local("Creep", "Stone Sour")], threshold=85)
    assert res[0].status in ("uncertain", "unmatched")


def test_untagged_fallback_uses_combined_string():
    # Local artist blank (untagged) → combined comparison still matches.
    res = match_tracks([_sp("Creep", "Radiohead")], [_local("Creep Radiohead", "")])
    assert res[0].status == "matched"


def test_duration_mismatch_demotes_to_uncertain():
    sp = _sp("Intro", "Band", duration_ms=120_000)       # 120s
    local = _local("Intro", "Band", duration=300.0)       # 300s — a different version
    res = match_tracks([sp], [local], threshold=85)
    assert res[0].status == "uncertain"


def test_duration_close_stays_matched():
    sp = _sp("Intro", "Band", duration_ms=120_000)
    local = _local("Intro", "Band", duration=122.0)       # within tolerance
    res = match_tracks([sp], [local], threshold=85)
    assert res[0].status == "matched"


def test_progress_callback_invoked():
    seen = []
    match_tracks([_sp("A", "B"), _sp("C", "D")], [_local("A", "B")],
                 on_progress=lambda done, total: seen.append((done, total)))
    assert seen == [(1, 2), (2, 2)]
