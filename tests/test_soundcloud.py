from __future__ import annotations

from pathlib import Path

import pytest

from digger.acquire.soundcloud import SoundCloudDownloader, _safe_name
from digger.config import Settings

# ---- helpers ------------------------------------------------------------------

def _settings(tmp_path: Path) -> Settings:
    s = Settings()
    s.slskd_downloads_dir = tmp_path / "downloads"
    s.download_format_pref = "any"
    s.download_organize = False
    s.download_playlist_folder = False
    return s


def _ydl_info(entries):
    return {"entries": entries}


# ---- _safe_name ---------------------------------------------------------------

def test_safe_name_strips_unsafe():
    assert "/" not in _safe_name("AC/DC")
    assert ":" not in _safe_name("03:45")


def test_safe_name_fallback():
    assert _safe_name("") == "_"
    assert _safe_name("...") == "_"


# ---- search -------------------------------------------------------------------

def test_search_parses_ydl_results(tmp_path, monkeypatch):
    entries = [
        {"title": "Song A", "uploader": "Artist X", "url": "https://sc.com/a", "duration": 180},
        {"title": "Song B", "artist": "Artist Y", "url": "https://sc.com/b", "duration": None},
    ]

    class FakeYDL:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, url, download=False):
            return _ydl_info(entries)

    import digger.acquire.soundcloud as mod
    monkeypatch.setattr(mod, "yt_dlp", type("M", (), {"YoutubeDL": FakeYDL})())

    sc = SoundCloudDownloader(_settings(tmp_path))
    results = sc.search("Artist X Song A")

    assert len(results) == 2
    assert results[0]["title"] == "Song A"
    assert results[0]["artist"] == "Artist X"
    assert results[0]["duration_s"] == 180
    assert results[1]["artist"] == "Artist Y"  # used "artist" field
    assert results[1]["duration_s"] == 0        # None → 0


def test_search_returns_empty_on_error(tmp_path, monkeypatch):
    class FakeYDL:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, url, download=False):
            raise RuntimeError("network error")

    import digger.acquire.soundcloud as mod
    monkeypatch.setattr(mod, "yt_dlp", type("M", (), {"YoutubeDL": FakeYDL})())

    sc = SoundCloudDownloader(_settings(tmp_path))
    assert sc.search("anything") == []


def test_search_without_yt_dlp(tmp_path, monkeypatch):
    import digger.acquire.soundcloud as mod
    monkeypatch.setattr(mod, "yt_dlp", None)

    sc = SoundCloudDownloader(_settings(tmp_path))
    # Should not raise; returns empty list.
    result = sc.search("test")
    assert result == []


# ---- download -----------------------------------------------------------------

def test_download_emits_progress_events(tmp_path, monkeypatch):
    import digger.acquire.soundcloud as mod

    hook_ref: list = []

    class FakeYDL:
        def __init__(self, opts):
            hook_ref.extend(opts.get("progress_hooks", []))
            self._outtmpl = opts.get("outtmpl", "")

        def __enter__(self): return self
        def __exit__(self, *a): pass

        def extract_info(self, url, download=False):
            for hook in hook_ref:
                hook({"status": "downloading", "downloaded_bytes": 500_000,
                       "total_bytes": 1_000_000, "speed": 500_000, "eta": 1})
            for hook in hook_ref:
                hook({"status": "finished", "filename": self._outtmpl.replace("%(title)s.%(ext)s", "song.mp3")})
            return {"title": "song", "ext": "mp3", "uploader": "artist"}

    fake_mod = type("FakeYtDlp", (), {"YoutubeDL": FakeYDL})()
    monkeypatch.setattr(mod, "yt_dlp", fake_mod)

    events: list[dict] = []
    sc = SoundCloudDownloader(_settings(tmp_path))
    sc.download("https://sc.com/x", tmp_path / "downloads", on_progress=events.append)

    statuses = [e["status"] for e in events if e.get("stage") == "sc_download"]
    assert "downloading" in statuses
    assert "done" in statuses
    done_ev = next(e for e in events if e.get("status") == "done")
    assert done_ev["pct"] == 100


def test_download_emits_error_event_on_failure(tmp_path, monkeypatch):
    import digger.acquire.soundcloud as mod

    class BrokenYDL:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, url, download=False):
            raise RuntimeError("download error")

    fake_mod = type("FakeYtDlp", (), {"YoutubeDL": BrokenYDL})()
    monkeypatch.setattr(mod, "yt_dlp", fake_mod)

    events: list[dict] = []
    sc = SoundCloudDownloader(_settings(tmp_path))
    with pytest.raises(RuntimeError):
        sc.download("https://sc.com/bad", tmp_path / "downloads", on_progress=events.append)

    assert any(e.get("status") == "error" for e in events if e.get("stage") == "sc_download")


# ---- web endpoint -------------------------------------------------------------

def test_soundcloud_search_endpoint(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from digger.acquire import soundcloud as sc_mod
    from digger.web.app import create_app

    s = Settings()
    s.db_path = tmp_path / "index.db"
    s.library_dirs = [tmp_path]

    def fake_search(self, query, limit=5):
        return [{"title": "T", "artist": "A", "url": "https://x", "duration_s": 120, "display": "A — T"}]

    monkeypatch.setattr(sc_mod.SoundCloudDownloader, "search", fake_search)

    c = TestClient(create_app(s), base_url="http://127.0.0.1")
    r = c.get("/api/soundcloud/search?query=test")
    assert r.status_code == 200
    assert r.json()["results"][0]["title"] == "T"


def test_soundcloud_search_requires_query(tmp_path):
    from fastapi.testclient import TestClient

    from digger.web.app import create_app
    s = Settings()
    s.db_path = tmp_path / "index.db"
    s.library_dirs = [tmp_path]
    c = TestClient(create_app(s), base_url="http://127.0.0.1")
    assert c.get("/api/soundcloud/search?query=").status_code == 400


# ---- fetch_playlist -----------------------------------------------------------

def test_fetch_playlist_returns_spotify_tracks(monkeypatch):
    import digger.sources.soundcloud as mod
    from digger.domain.track import Track
    from digger.sources.soundcloud import fetch_playlist

    entries = [
        {"title": "Track 1", "uploader": "DJ X", "url": "https://sc.com/1", "duration": 240, "_type": "url"},
        {"title": "Track 2", "artist": "DJ Y",  "url": "https://sc.com/2", "duration": 180, "_type": "url"},
    ]

    class FakeYDL:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, url, download=False):
            return {"_type": "playlist", "entries": entries}

    monkeypatch.setattr(mod, "yt_dlp", type("M", (), {"YoutubeDL": FakeYDL})())

    tracks = fetch_playlist("https://soundcloud.com/djx/sets/myset")
    assert len(tracks) == 2
    assert all(isinstance(t, Track) for t in tracks)
    assert tracks[0].title == "Track 1"
    assert tracks[0].primary_artist == "DJ X"
    assert tracks[0].duration_ms == 240_000
    assert tracks[1].primary_artist == "DJ Y"


def test_fetch_playlist_single_track(monkeypatch):
    import digger.sources.soundcloud as mod
    from digger.sources.soundcloud import fetch_playlist

    class FakeYDL:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, url, download=False):
            # Single track — no "entries" key
            return {"title": "Solo", "uploader": "Artist Z", "url": "https://sc.com/s", "duration": 300}

    monkeypatch.setattr(mod, "yt_dlp", type("M", (), {"YoutubeDL": FakeYDL})())
    tracks = fetch_playlist("https://soundcloud.com/artist/solo")
    assert len(tracks) == 1
    assert tracks[0].title == "Solo"


def test_fetch_playlist_emits_progress(monkeypatch):
    import digger.sources.soundcloud as mod
    from digger.sources.soundcloud import fetch_playlist

    entries = [{"title": f"T{i}", "uploader": "A", "url": f"u{i}", "duration": 120} for i in range(3)]

    class FakeYDL:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, url, download=False):
            return {"_type": "playlist", "entries": entries}

    monkeypatch.setattr(mod, "yt_dlp", type("M", (), {"YoutubeDL": FakeYDL})())

    events: list[dict] = []
    fetch_playlist("https://soundcloud.com/a/sets/b", on_progress=events.append)
    loaded = next(e for e in events if e.get("event") == "loaded")
    assert loaded["count"] == 3


def test_is_soundcloud_url():
    from digger.sources.soundcloud import is_soundcloud_url
    assert is_soundcloud_url("https://soundcloud.com/artist/sets/playlist")
    assert not is_soundcloud_url("https://open.spotify.com/playlist/xyz")


def test_match_endpoint_accepts_soundcloud_without_spotify_creds(tmp_path, monkeypatch):
    """A SoundCloud-only match request should not require Spotify credentials."""
    import json

    from fastapi.testclient import TestClient

    import digger.services.match as core_mod
    from digger.web.app import create_app

    s = Settings()
    s.db_path = tmp_path / "index.db"
    s.library_dirs = [tmp_path]
    s.client_id = ""
    s.client_secret = ""

    def fake_collect(settings, playlists=(), liked_songs=False, *, on_progress=None):
        from digger.domain.track import Track
        if on_progress:
            on_progress({"stage": "soundcloud", "event": "loaded", "count": 1})
        return [Track(title="T", artists=("A",), album="", duration_ms=0, uri="u")]

    monkeypatch.setattr(core_mod, "collect_spotify_tracks", fake_collect)

    def fake_match(settings, tracks, local_tracks=None, *, on_progress=None):
        return []

    monkeypatch.setattr(core_mod, "run_match", fake_match)

    c = TestClient(create_app(s), base_url="http://127.0.0.1")
    job_r = c.post("/api/match", json={"playlists": ["https://soundcloud.com/a/sets/b"]})
    assert job_r.status_code == 200
    job_id = job_r.json()["job_id"]
    events = []
    with c.stream("GET", f"/api/events/{job_id}") as r:
        for line in r.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    done = next(e for e in events if e["stage"] == "done")
    assert done["error"] is None
