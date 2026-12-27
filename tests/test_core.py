from pathlib import Path

import digger.services.match as core
import digger.services.scan as scan_service
from digger.config import Settings
from digger.domain.local import LocalTrack
from digger.domain.track import Track


def _settings(tmp_path):
    s = Settings()
    s.db_path = tmp_path / "index.db"
    s.library_dirs = [tmp_path]
    s.match_threshold = 85
    return s


def test_run_match_with_supplied_local(tmp_path):
    s = _settings(tmp_path)
    sp = [Track("Creep", ("Radiohead",), "", 0, "uri:1")]
    local = [LocalTrack(Path("/m/creep.mp3"), "Creep", "Radiohead", "", 1.0)]
    results = core.run_match(s, sp, local)
    assert len(results) == 1 and results[0].status == "matched"


def test_run_match_honours_a_saved_decision_for_a_hidden_duplicate(tmp_path):
    from digger.storage.decisions import save_decision
    from digger.storage.tracks import all_tracks, sync

    s = _settings(tmp_path)
    sync(s.db_path, iter([
        LocalTrack(Path("/m/creep.flac"), "Creep", "Radiohead", "", 1.0),
        LocalTrack(Path("/m/creep.mp3"), "Creep", "Radiohead", "", 1.0),
    ]))
    save_decision(s.db_path, "uri:1", "/m/creep.mp3", accepted=True)
    sp = [Track("Creep", ("Radiohead",), "", 0, "uri:1")]

    # The CLI passes the visible tracks itself; the web lets run_match load them.
    for local in (None, all_tracks(s.db_path)):
        [result] = core.run_match(s, sp, local)
        assert result.local_track.path == Path("/m/creep.mp3")


def test_collect_spotify_dedups(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    track = Track("A", ("B",), "", 0, "uri:dup")

    import digger.sources.spotify as spc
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
    assert scan_service.smart_scan(s, skip=True) is False


def test_smart_scan_confirm_branches(tmp_path, monkeypatch):
    s = _settings(tmp_path)
    ran = {"count": 0}

    def fake_scan(settings, **kw):
        ran["count"] += 1
        return {"added": 0, "updated": 0, "removed": 0}

    monkeypatch.setattr(scan_service, "scan_library", fake_scan)
    # Pretend the index was scanned 10 minutes ago.
    import digger.services.scan as idx
    monkeypatch.setattr(idx, "get_last_scanned", lambda db: __import__("time").time() - 600)

    # confirm says no → no scan
    assert scan_service.smart_scan(s, confirm=lambda p, d: False) is False
    assert ran["count"] == 0
    # confirm says yes → scans
    assert scan_service.smart_scan(s, confirm=lambda p, d: True) is True
    assert ran["count"] == 1
    # force ignores confirm
    assert scan_service.smart_scan(s, force=True, confirm=lambda p, d: False) is True
    assert ran["count"] == 2
