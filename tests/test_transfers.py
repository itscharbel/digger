from __future__ import annotations

import digger.acquire.soulseek.client as client_mod
from digger.acquire.soulseek.client import SlskdClient
from digger.acquire.soulseek.transfers import flatten_transfers as _flatten_transfers
from digger.acquire.soulseek.transfers import normalize_transfer as _normalize_transfer

# ---- helpers reused from test_slskd.py ----------------------------------------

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
        self.gets = []

    def post(self, url, **kw):
        return self._post.pop(0)

    def get(self, url, **kw):
        self.gets.append((url, kw))
        return self._get.pop(0)


# ---- SlskdClient.transfers() --------------------------------------------------

def test_transfers_client_method(monkeypatch):
    raw = [{"username": "alice", "directories": []}]
    session = FakeSession(
        post_responses=[FakeResponse({"token": "t"})],
        get_responses=[FakeResponse(raw)],
    )
    monkeypatch.setattr(client_mod, "_make_session", lambda: session)
    client = SlskdClient("http://x:5030", "u", "p")

    result = client.transfers()
    assert result == raw
    url, _ = session.gets[0]
    assert "transfers/downloads" in url


def test_transfers_client_non_list_returns_empty(monkeypatch):
    session = FakeSession(
        post_responses=[FakeResponse({"token": "t"})],
        get_responses=[FakeResponse({"error": "unexpected"})],
    )
    monkeypatch.setattr(client_mod, "_make_session", lambda: session)
    client = SlskdClient("http://x:5030", "u", "p")
    assert client.transfers() == []


# ---- _normalize_transfer() ----------------------------------------------------

def _make_file(state="InProgress", size=10_000_000, transferred=5_000_000,
               speed=1_000_000, filename="path\\to\\song.flac", pct=None):
    rec = {
        "state": state,
        "size": size,
        "bytesTransferred": transferred,
        "averageSpeed": speed,
        "filename": filename,
    }
    if pct is not None:
        rec["percentComplete"] = pct
    return rec


def test_normalize_transfer_in_progress():
    n = _normalize_transfer(_make_file(), "bob")
    assert n["state"] == "InProgress"
    assert n["pct"] == 50
    assert n["speed"] == "1.0 MB/s"
    assert n["display"] == "song.flac"
    assert n["username"] == "bob"


def test_normalize_transfer_completed():
    n = _normalize_transfer(_make_file(state="Completed", transferred=10_000_000), "alice")
    assert n["state"] == "Completed"
    assert n["pct"] == 100


def test_normalize_transfer_queued_states():
    for raw in ("Requested", "Initializing", "None", "Queued"):
        assert _normalize_transfer(_make_file(state=raw), "u")["state"] == "Queued"


def test_normalize_transfer_errored():
    for raw in ("Errored", "TimedOut", "Rejected"):
        assert _normalize_transfer(_make_file(state=raw), "u")["state"] == "Errored"


def test_normalize_transfer_uses_percent_complete_field():
    n = _normalize_transfer(_make_file(pct=73.6), "u")
    assert n["pct"] == 74


def test_normalize_transfer_speed_kb():
    n = _normalize_transfer(_make_file(speed=512_000), "u")
    assert "KB/s" in n["speed"]


def test_normalize_transfer_compound_state():
    # slskd sometimes returns "InProgress, CancellationRequested"
    n = _normalize_transfer(_make_file(state="InProgress, CancellationRequested"), "u")
    assert n["state"] == "InProgress"


def test_normalize_transfer_zero_size():
    n = _normalize_transfer(_make_file(size=0, transferred=0), "u")
    assert n["pct"] == 0


# ---- _flatten_transfers() -----------------------------------------------------

def test_flatten_transfers_nested_structure():
    raw = [
        {
            "username": "alice",
            "directories": [
                {
                    "directory": "music",
                    "files": [
                        _make_file(state="InProgress"),
                        _make_file(state="Completed"),
                    ],
                }
            ],
        },
        {
            "username": "bob",
            "directories": [
                {"directory": "stuff", "files": [_make_file(state="Queued")]},
            ],
        },
    ]
    result = _flatten_transfers(raw)
    assert len(result) == 3
    assert result[0]["username"] == "alice"
    assert result[2]["username"] == "bob"


def test_flatten_transfers_empty():
    assert _flatten_transfers([]) == []


# ---- /api/download/transfers endpoint -----------------------------------------

def test_transfers_endpoint_graceful_on_unreachable(tmp_path):
    from fastapi.testclient import TestClient

    from digger.config import Settings
    from digger.web.app import create_app

    s = Settings()
    s.db_path = tmp_path / "index.db"
    s.library_dirs = [tmp_path]
    s.slskd_username = ""  # no creds → slskd client will fail to auth
    s.slskd_password = ""
    c = TestClient(create_app(s), base_url="http://127.0.0.1")
    r = c.get("/api/download/transfers")
    assert r.status_code == 200
    assert r.json() == {"transfers": []}


def test_transfers_endpoint_normalizes_response(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import digger.acquire.soulseek.client as cm
    from digger.config import Settings
    from digger.web.app import create_app

    raw_transfers = [
        {
            "username": "alice",
            "directories": [
                {"directory": "d", "files": [_make_file(state="Completed", transferred=10_000_000)]}
            ],
        }
    ]

    session = FakeSession(
        post_responses=[FakeResponse({"token": "tok"})],
        # health_check() GET + transfers() GET
        get_responses=[FakeResponse({}, status_code=200), FakeResponse(raw_transfers)],
    )
    monkeypatch.setattr(cm, "_make_session", lambda: session)

    s = Settings()
    s.db_path = tmp_path / "index.db"
    s.library_dirs = [tmp_path]
    c = TestClient(create_app(s), base_url="http://127.0.0.1")
    r = c.get("/api/download/transfers")
    assert r.status_code == 200
    transfers = r.json()["transfers"]
    assert len(transfers) == 1
    assert transfers[0]["state"] == "Completed"
    assert transfers[0]["pct"] == 100
