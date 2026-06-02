from pathlib import Path

import digger.core as core
from digger.config import Settings
from digger.library.models import LocalTrack
from digger.spotify.models import SpotifyTrack


def _settings(tmp_path):
    s = Settings()
    s.db_path = tmp_path / "index.db"
    s.library_dirs = [tmp_path]
    s.match_threshold = 85
    return s


def test_run_match_with_supplied_local(tmp_path):
    s = _settings(tmp_path)
    sp = [SpotifyTrack("Creep", ("Radiohead",), "", 0, "uri:1")]
    local = [LocalTrack(Path("/m/creep.mp3"), "Creep", "Radiohead", "", 1.0)]
    results = core.run_match(s, sp, local)
    assert len(results) == 1 and results[0].status == "matched"


def test_collect_spotify_dedups(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    track = SpotifyTrack("A", ("B",), "", 0, "uri:dup")

    import digger.spotify.client as spc
    monkeypatch.setattr(spc, "fetch_playlist", lambda url, settings: iter([track, track]))
    monkeypatch.setattr(spc, "fetch_liked_songs", lambda settings: iter([track]))

    events = []
    out = core.collect_spotify_tracks(
        s, ("http://list",), liked_songs=True, on_progress=events.append
    )
    assert len(out) == 1  # de-duplicated by uri
    assert {"stage": "spotify", "event": "loaded", "count": 1} in events


def test_smart_scan_skip_returns_false(tmp_path):
    s = _settings(tmp_path)
    assert core.smart_scan(s, skip=True) is False


def test_smart_scan_confirm_branches(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    ran = {"count": 0}

    def fake_scan(settings, **kw):
        ran["count"] += 1
        return {"added": 0, "updated": 0, "removed": 0}

    monkeypatch.setattr(core, "scan_library", fake_scan)
    # Pretend the index was scanned 10 minutes ago.
    import digger.library.index as idx
    monkeypatch.setattr(idx, "get_last_scanned", lambda db: __import__("time").time() - 600)

    # confirm says no → no scan
    assert core.smart_scan(s, confirm=lambda p, d: False) is False
    assert ran["count"] == 0
    # confirm says yes → scans
    assert core.smart_scan(s, confirm=lambda p, d: True) is True
    assert ran["count"] == 1
    # force ignores confirm
    assert core.smart_scan(s, force=True, confirm=lambda p, d: False) is True
    assert ran["count"] == 2
