import json

import pytest
from fastapi.testclient import TestClient

import digger.services.scan as scan_service
from digger.config import Settings
from digger.web.app import create_app


@pytest.fixture
def client(tmp_path):
    s = Settings()
    s.db_path = tmp_path / "index.db"
    s.library_dirs = [tmp_path]
    s.client_id = ""
    s.client_secret = ""
    return TestClient(create_app(s)), s


def test_status_ok(client):
    c, _ = client
    r = c.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert body["library_count"] == 0
    assert body["spotify_connected"] is False
    assert body["has_spotify_creds"] is False


def test_redirect_uri_endpoint(client):
    c, _ = client
    r = c.get("/api/spotify/redirect-uri")
    assert r.json()["redirect_uri"].endswith("/api/spotify/callback")


def test_match_requires_input(client):
    c, _ = client
    assert c.post("/api/match", json={}).status_code == 400


def test_match_requires_spotify_creds(client):
    c, _ = client
    # Has a playlist but no creds → 400 from validate_spotify.
    r = c.post("/api/match", json={"playlists": ["http://x"]})
    assert r.status_code == 400


def test_scan_job_streams_progress(client, monkeypatch):
    c, _ = client

    def fake_scan(settings, on_progress=None, **kw):
        on_progress({"stage": "scan", "done": 1, "total": 2})
        on_progress({"stage": "scan", "done": 2, "total": 2})
        return {"added": 2, "updated": 0, "removed": 0}

    monkeypatch.setattr(scan_service, "scan_library", fake_scan)

    job_id = c.post("/api/scan").json()["job_id"]
    events = []
    with c.stream("GET", f"/api/events/{job_id}") as r:
        for line in r.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))

    stages = [e["stage"] for e in events]
    assert "scan" in stages
    done = next(e for e in events if e["stage"] == "done")
    assert done["result"] == {"added": 2, "updated": 0, "removed": 0}
    assert done["error"] is None


def test_slskd_status_endpoint(client):
    c, _ = client
    r = c.get("/api/slskd/status")
    assert r.status_code == 200
    body = r.json()
    assert "running" in body and "needs_account" in body


def test_slskd_start_without_account_400(client):
    c, s = client
    s.slsk_username = ""
    s.slsk_password = ""
    assert c.post("/api/slskd/start").status_code == 400


def test_slskd_start_job(client, monkeypatch):
    c, s = client
    s.slsk_username = "alice"
    s.slsk_password = "pw"

    import digger.acquire.soulseek.manager as mgr_mod

    def fake_start(self, on_progress=None):
        if on_progress:
            on_progress({"stage": "slskd_download", "status": "ready"})
        return {"managed": True, "running": True, "reachable": True, "port": 5030,
                "binary_present": True, "binary_path": "/x/slskd", "needs_account": False}

    monkeypatch.setattr(mgr_mod.SlskdManager, "start", fake_start)

    job_id = c.post("/api/slskd/start").json()["job_id"]
    events = []
    with c.stream("GET", f"/api/events/{job_id}") as r:
        for line in r.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    done = next(e for e in events if e["stage"] == "done")
    assert done["result"]["running"] is True


def test_settings_write(client, tmp_path, monkeypatch):
    c, s = client
    # Redirect .env writes into tmp so we don't clobber the real one.
    import digger.web.routes.settings as web
    monkeypatch.setattr(web, "_env_path", lambda: tmp_path / ".env")

    r = c.post("/api/settings", json={"slskd_url": "http://example:5030", "library_dirs": "/tmp/a,/tmp/b"})
    assert r.status_code == 200
    assert s.slskd_url == "http://example:5030"
    assert [str(p) for p in s.library_dirs] == ["/tmp/a", "/tmp/b"]
    assert "SLSKD_URL=http://example:5030" in (tmp_path / ".env").read_text()


def test_serve_shares_one_slskd_manager(monkeypatch):
    """The auto-started engine and the web UI must use the same manager."""
    import threading

    import uvicorn
    from click.testing import CliRunner

    import digger.acquire.soulseek.manager as mgr_mod
    import digger.cli as cli

    s = Settings()
    s.slskd_managed, s.slsk_username, s.slsk_password = True, "u", "p"
    monkeypatch.setattr(cli, "Settings", lambda: s)

    created, started = [], []
    booted = threading.Event()

    def fake_init(self, settings):
        created.append(self)

    def fake_start(self, on_progress=None):
        started.append(self)
        booted.set()

    monkeypatch.setattr(mgr_mod.SlskdManager, "__init__", fake_init)
    monkeypatch.setattr(mgr_mod.SlskdManager, "start", fake_start)
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: booted.wait(2))

    result = CliRunner().invoke(cli.main, ["serve", "--no-open"])

    assert result.exit_code == 0, result.output
    assert started == created
    assert len(created) == 1
