"""The security rules in CLAUDE.md."""

import logging

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

import digger.cli as cli
from digger.config import Settings
from digger.web.app import create_app

SECRETS = ("client_secret", "slsk_password", "slskd_password", "sc_oauth_token")


@pytest.fixture
def web():
    s = Settings()
    for name in SECRETS:
        setattr(s, name, f"hunter2-{name}")
    return TestClient(create_app(s), base_url="http://127.0.0.1:8765"), s


def test_settings_never_return_secrets(web):
    client, s = web
    r = client.get("/api/settings")
    assert "hunter2" not in r.text
    assert all(r.json()[f"{n}_set"] is True and n not in r.json() for n in SECRETS)
    s.sc_oauth_token = ""
    assert client.get("/api/settings").json()["sc_oauth_token_set"] is False


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8765", "127.0.0.1.evil.example"])
def test_foreign_host_is_rejected(web, host):
    client, _ = web
    assert client.get("/api/settings", headers={"Host": host}).status_code == 403


def test_localhost_is_accepted(web):
    client, _ = web
    assert client.get("/api/status", headers={"Host": "localhost:8765"}).status_code == 200


@pytest.mark.parametrize("origin", ["http://evil.example", "null", "http://127.0.0.1:9999"])
def test_cross_origin_write_is_rejected(web, origin):
    client, s = web
    r = client.post("/api/settings", json={"slsk_username": "x"}, headers={"Origin": origin})
    assert r.status_code == 403
    assert s.slsk_username != "x"


def test_same_origin_write_is_accepted(web):
    client, _ = web
    r = client.post("/api/settings", json={}, headers={"Origin": "http://127.0.0.1:8765"})
    assert r.status_code == 200


def test_serve_cannot_bind_another_address(monkeypatch):
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: None)  # never start a real server
    result = CliRunner().invoke(cli.main, ["serve", "--no-open", "--host", "0.0.0.0"])
    assert result.exit_code != 0 and "No such option" in result.output


def test_private_soundcloud_links_are_not_logged(web, monkeypatch, caplog):
    import digger.sources.soundcloud as source

    monkeypatch.setattr(source, "yt_dlp", type("M", (), {"YoutubeDL": None})())
    caplog.set_level(logging.INFO)
    with pytest.raises(RuntimeError):
        source.fetch_playlist("https://soundcloud.com/a/sets/b/s-SeCrEt?secret_token=s-SeCrEt")
    assert "SeCrEt" not in caplog.text


def test_spotify_callback_needs_the_state_this_browser_started_with(web, monkeypatch):
    """Otherwise another site could connect digger to the attacker's Spotify account."""
    client, settings = web
    settings.client_id = "id"
    exchanged = []

    class FakeOAuth:
        def get_authorize_url(self, state=None):
            return f"https://accounts.spotify.com/authorize?state={state}"

        def get_access_token(self, code, as_dict=False):
            exchanged.append(code)

    monkeypatch.setattr("digger.services.spotify_auth.build_oauth", lambda *a, **k: FakeOAuth())

    def callback(**params):
        r = client.get("/api/spotify/callback", params=params, follow_redirects=False)
        return r.headers["location"]

    assert callback(code="forged") == "/?spotify=error"
    login = client.get("/api/spotify/login", follow_redirects=False)
    state = login.headers["location"].split("state=")[1]
    assert len(state) >= 32
    assert callback(code="forged", state="guess") == "/?spotify=error"
    assert exchanged == []

    login = client.get("/api/spotify/login", follow_redirects=False)
    state = login.headers["location"].split("state=")[1]
    assert callback(code="real", state=state) == "/?spotify=ok"
    assert callback(code="replay", state=state) == "/?spotify=error"  # single use
    assert exchanged == ["real"]
