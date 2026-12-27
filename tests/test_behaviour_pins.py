"""Behaviour the Phase 2 moves must not change."""

import json

import pytest
from fastapi.testclient import TestClient

import digger.acquire.soulseek.downloader as dl
import digger.acquire.soundcloud as sc
from digger.config import Settings
from digger.domain.local import LocalTrack
from digger.storage.tracks import sync
from digger.web.app import create_app


class FakeSlskd:
    def __init__(self):
        self.queued = []

    def health_check(self):
        return True

    def queue_download(self, username, filename, size):
        self.queued.append(filename)


@pytest.fixture
def app(tmp_path):
    s = Settings()
    s.db_path = tmp_path / "index.db"
    s.library_dirs = [tmp_path]
    s.slskd_downloads_dir = tmp_path / "downloads"
    return TestClient(create_app(s), base_url="http://127.0.0.1"), s


def _run(client, job_id):
    with client.stream("GET", f"/api/events/{job_id}") as r:
        return [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]


@pytest.mark.parametrize("source, found, result, statuses", [
    ("soulseek", True, (1, 0, 0), ["searching", "queued"]),
    ("soulseek", False, (0, 1, 0), ["searching", "skipped"]),
    ("soundcloud", False, (0, 0, 1), ["searching_sc", "downloaded"]),
    ("both", True, (1, 0, 0), ["searching", "queued"]),
    ("both", False, (0, 0, 1), ["searching", "sc_fallback", "downloaded"]),
])
def test_download_modes(app, monkeypatch, source, found, result, statuses):
    client, s = app
    s.download_source = source
    slskd, seen = FakeSlskd(), []

    def fake_best(track, c, fp="any", mb=0, allowed=None):
        seen.append((fp, allowed))
        return ({"username": "u", "filename": "f.flac", "size": 1} if found else None), None

    monkeypatch.setattr("digger.services.acquire.SlskdClient", lambda *a: slskd)
    monkeypatch.setattr(dl, "_safe_best_match", fake_best)
    monkeypatch.setattr(sc.SoundCloudDownloader, "search", lambda self, q, limit=5: [{"url": "u"}])
    monkeypatch.setattr(sc.SoundCloudDownloader, "download", lambda self, url, dest, **k: dest)

    body = {"tracks": [{"title": "T", "artist": "A", "uri": "x"}], "allowed_formats": ["mp3", "flac"]}
    events = _run(client, client.post("/api/download/auto", json=body).json()["job_id"])

    assert events[-1]["result"] == dict(zip(("queued", "skipped", "sc_downloaded"), result, strict=True))
    assert [e["status"] for e in events if e["stage"] == "auto"] == statuses
    assert seen == ([] if source == "soundcloud" else [("flac", ["flac", "mp3"])])


def test_library_search_and_export(app, tmp_path):
    client, s = app
    sync(s.db_path, iter([
        LocalTrack(path=tmp_path / "b.mp3", title="Beta", artist="Zed", album="", mtime=1.0),
        LocalTrack(path=tmp_path / "a.mp3", title="Alpha", artist="Ann", album="LP", mtime=1.0),
    ]), show_progress=False)

    found = client.get("/api/library", params={"q": "alp"}).json()
    assert found["total"] == 1 and found["tracks"][0]["title"] == "Alpha"
    text = client.get("/api/library/export").text
    assert text.index("Ann — Alpha [LP]") < text.index("Zed — Beta")


def test_settings_blank_fields_keep_values(app):
    client, s = app
    s.slsk_password = "keep"
    assert client.post("/api/settings", json={"slsk_password": None, "slsk_username": "n"}).status_code == 200
    assert (s.slsk_password, s.slsk_username) == ("keep", "n")
