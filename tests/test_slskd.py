import pytest

import digger.acquire.soulseek.client as client_mod
from digger.acquire.soulseek.client import SlskdClient, SlskdError
from digger.acquire.soulseek.downloader import _build_rank_table, _flatten_results


class FakeResponse:
    def __init__(self, payload=None, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"status {self.status_code}")


class FakeSession:
    def __init__(self, post_responses=None, get_responses=None):
        self.headers = {}
        self._post = list(post_responses or [])
        self._get = list(get_responses or [])
        self.posts = []
        self.gets = []

    def post(self, url, **kw):
        self.posts.append((url, kw))
        return self._post.pop(0)

    def get(self, url, **kw):
        self.gets.append((url, kw))
        return self._get.pop(0)


def test_authenticate_sets_bearer(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse({"token": "abc"})])
    monkeypatch.setattr(client_mod, "_make_session", lambda: session)

    SlskdClient("http://x:5030", "user", "pw")
    assert session.headers["Authorization"] == "Bearer abc"
    # auth POST goes to the session endpoint with a timeout
    url, kw = session.posts[0]
    assert url.endswith("/api/v0/session")
    assert kw["timeout"] > 0


def test_authenticate_no_token_raises(monkeypatch):
    session = FakeSession(post_responses=[FakeResponse({})])
    monkeypatch.setattr(client_mod, "_make_session", lambda: session)
    with pytest.raises(SlskdError):
        SlskdClient("http://x:5030", "user", "pw")


def test_queue_download_payload(monkeypatch):
    session = FakeSession(
        post_responses=[FakeResponse({"token": "t"}), FakeResponse({})]
    )
    monkeypatch.setattr(client_mod, "_make_session", lambda: session)
    client = SlskdClient("http://x:5030", "u", "p")

    client.queue_download("bob", "C:\\music\\song.flac", 1234)
    url, kw = session.posts[1]
    assert url.endswith("/api/v0/transfers/downloads/bob")
    assert kw["json"] == [{"filename": "C:\\music\\song.flac", "size": 1234}]


def test_flatten_results_filters_locked_and_ranks():
    responses = [
        {
            "username": "alice",
            "hasFreeUploadSlot": True,
            "queueLength": 0,
            "files": [
                {"filename": "a/song.mp3", "size": 5_000_000, "bitRate": 320},
                {"filename": "a/locked.flac", "size": 30_000_000, "isLocked": True},
            ],
        },
        {
            "username": "bob",
            "hasFreeUploadSlot": False,
            "queueLength": 3,
            "files": [
                {"filename": "b/song.flac", "size": 30_000_000, "bitRate": 1000},
            ],
        },
    ]
    files = _flatten_results(responses)
    # Locked file excluded.
    assert all("locked" not in f["filename"] for f in files)
    assert len(files) == 2
    # flac outranks mp3 → bob's flac first despite no free slot.
    assert files[0]["filename"] == "b/song.flac"


def test_flatten_results_format_pref_mp3():
    """When format_pref='mp3', mp3 ranks above flac."""
    responses = [
        {
            "username": "alice", "hasFreeUploadSlot": True, "queueLength": 0,
            "files": [
                {"filename": "song.flac", "size": 30_000_000, "bitRate": 1000},
                {"filename": "song.mp3", "size": 5_000_000, "bitRate": 320},
            ],
        }
    ]
    files = _flatten_results(responses, format_pref="mp3")
    assert files[0]["filename"] == "song.mp3"


def test_flatten_results_format_pref_m4a():
    """When format_pref='m4a', m4a ranks above flac and mp3."""
    responses = [
        {
            "username": "alice", "hasFreeUploadSlot": True, "queueLength": 0,
            "files": [
                {"filename": "song.flac", "size": 30_000_000, "bitRate": 1000},
                {"filename": "song.m4a", "size": 8_000_000, "bitRate": 256},
                {"filename": "song.mp3", "size": 5_000_000, "bitRate": 320},
            ],
        }
    ]
    files = _flatten_results(responses, format_pref="m4a")
    assert files[0]["filename"] == "song.m4a"


def test_flatten_results_min_bitrate_filters():
    """Files with known bitrate below min_bitrate are excluded; unknown (0) pass through."""
    responses = [
        {
            "username": "alice", "hasFreeUploadSlot": True, "queueLength": 0,
            "files": [
                {"filename": "lo.mp3", "size": 4_000_000, "bitRate": 128},   # below 320
                {"filename": "hi.mp3", "size": 8_000_000, "bitRate": 320},   # exactly 320 → kept
                {"filename": "unk.mp3", "size": 6_000_000, "bitRate": 0},    # unknown → kept
            ],
        }
    ]
    files = _flatten_results(responses, min_bitrate=320)
    filenames = [f["filename"] for f in files]
    assert "lo.mp3" not in filenames
    assert "hi.mp3" in filenames
    assert "unk.mp3" in filenames


def test_build_rank_table_boosts_pref():
    table = _build_rank_table("mp3")
    assert table[".mp3"] > table[".flac"]
    assert table[".mp3"] > table[".wav"]


def test_build_rank_table_any_unchanged():
    from digger.acquire.soulseek.downloader import _DEFAULT_FORMAT_RANK
    table = _build_rank_table("any")
    assert table == _DEFAULT_FORMAT_RANK


# ---- SoundCloud fallback in download_auto ------------------------------------

def test_download_auto_falls_back_to_soundcloud(tmp_path, monkeypatch):
    """When Soulseek finds nothing and source='both', SoundCloud is tried."""
    import json

    from fastapi.testclient import TestClient

    import digger.acquire.soulseek.downloader as dl_mod
    import digger.acquire.soundcloud as sc_mod
    from digger.config import Settings
    from digger.web.app import create_app

    # Soulseek search always returns no result.
    monkeypatch.setattr(dl_mod, "_safe_best_match", lambda t, c, fp="any", mb=0, allowed=None: (None, None))

    sc_downloaded = {"count": 0}

    def fake_sc_search(self, query, limit=5):
        return [{"title": "T", "artist": "A", "url": "https://sc.com/x", "duration_s": 200, "display": "A — T"}]

    def fake_sc_download(self, url, dest_dir, playlist_name=None, on_progress=None):
        sc_downloaded["count"] += 1
        if on_progress:
            on_progress({"stage": "sc_download", "status": "done", "pct": 100, "speed": None, "eta": None, "message": None})
        return dest_dir / "song.mp3"

    monkeypatch.setattr(sc_mod.SoundCloudDownloader, "search", fake_sc_search)
    monkeypatch.setattr(sc_mod.SoundCloudDownloader, "download", fake_sc_download)

    # Fake slskd auth + health check so _get_slskd doesn't 503.
    monkeypatch.setattr(client_mod, "_make_session", lambda: FakeSession(
        post_responses=[FakeResponse({"token": "t"})],
        get_responses=[FakeResponse({}, status_code=200)],  # health_check call
    ))

    s = Settings()
    s.db_path = tmp_path / "index.db"
    s.library_dirs = [tmp_path]
    s.download_source = "both"
    s.slskd_downloads_dir = tmp_path / "downloads"
    s.slskd_downloads_dir.mkdir(parents=True, exist_ok=True)

    c = TestClient(create_app(s), base_url="http://127.0.0.1")
    job_r = c.post("/api/download/auto", json={"tracks": [{"title": "T", "artist": "A", "uri": "x"}]})
    assert job_r.status_code == 200
    job_id = job_r.json()["job_id"]

    events = []
    with c.stream("GET", f"/api/events/{job_id}") as r:
        for line in r.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))

    done = next(e for e in events if e["stage"] == "done")
    assert done["result"]["sc_downloaded"] == 1
    assert sc_downloaded["count"] == 1
