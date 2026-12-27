import io
import zipfile

import pytest

from digger.acquire.soulseek import manager as mgr_mod
from digger.acquire.soulseek.manager import SlskdError, SlskdManager, asset_name
from digger.config import ConfigError, Settings


def _settings(tmp_path, **over):
    s = Settings()
    s.db_path = tmp_path / "index.db"
    s.slskd_app_dir = tmp_path / "slskd"
    s.slskd_downloads_dir = tmp_path / "downloads"
    s.slskd_url = "http://localhost:5099"
    s.slsk_username = over.get("slsk_username", "alice")
    s.slsk_password = over.get("slsk_password", "secret")
    s.slskd_share_dirs = over.get("slskd_share_dirs", [])
    return s


# ---- asset mapping --------------------------------------------------------

@pytest.mark.parametrize("system,machine,expected", [
    ("Darwin", "arm64", "slskd-0.23.0-osx-arm64.zip"),
    ("Darwin", "x86_64", "slskd-0.23.0-osx-x64.zip"),
    ("Linux", "x86_64", "slskd-0.23.0-linux-x64.zip"),
    ("Linux", "aarch64", "slskd-0.23.0-linux-arm64.zip"),
    ("Windows", "AMD64", "slskd-0.23.0-win-x64.zip"),
])
def test_asset_name(system, machine, expected):
    assert asset_name("0.23.0", system, machine) == expected


def test_asset_name_unsupported():
    with pytest.raises(SlskdError):
        asset_name("0.23.0", "Plan9", "pdp11")


# ---- env / argv construction ----------------------------------------------

def test_child_env_has_secrets_and_localhost(tmp_path):
    m = SlskdManager(_settings(tmp_path))
    env = m._child_env()
    assert env["SLSKD_HTTP_PORT"] == "5099"          # parsed from slskd_url
    assert env["SLSKD_HTTP_IP_ADDRESS"] == "127.0.0.1"
    assert env["SLSKD_SLSK_USERNAME"] == "alice"
    assert env["SLSKD_SLSK_PASSWORD"] == "secret"
    assert "SLSKD_SHARED_DIR" not in env             # sharing off by default


def test_shared_dir_only_when_configured(tmp_path):
    m = SlskdManager(_settings(tmp_path, slskd_share_dirs=[tmp_path / "music"]))
    assert "SLSKD_SHARED_DIR" in m._child_env()


def test_argv_has_no_secrets(tmp_path):
    m = SlskdManager(_settings(tmp_path, slsk_username="zzuser42", slsk_password="zzpw42"))
    argv = m._argv(tmp_path / "slskd")
    joined = " ".join(argv)
    assert "--app-dir" in argv
    # Credential values must never appear on the command line (visible in `ps`).
    assert "zzpw42" not in joined and "zzuser42" not in joined


# ---- status ---------------------------------------------------------------

def test_status_external_instance_is_unmanaged(tmp_path, monkeypatch):
    m = SlskdManager(_settings(tmp_path))
    monkeypatch.setattr(m, "reachable", lambda: True)
    st = m.status()
    assert st["managed"] is False and st["running"] is True and st["reachable"] is True


def test_status_needs_account(tmp_path):
    s = _settings(tmp_path, slsk_username="", slsk_password="")
    assert SlskdManager(s).status()["needs_account"] is True


def test_start_without_account_raises(tmp_path, monkeypatch):
    m = SlskdManager(_settings(tmp_path, slsk_username="", slsk_password=""))
    monkeypatch.setattr(m, "reachable", lambda: False)
    with pytest.raises(ConfigError):
        m.start()


# ---- binary download ------------------------------------------------------

def _fake_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("slskd", "#!/bin/sh\necho fake slskd\n")
    return buf.getvalue()


def test_ensure_binary_downloads_and_marks_executable(tmp_path, monkeypatch):
    m = SlskdManager(_settings(tmp_path))
    data = _fake_zip()

    class FakeResp:
        def __init__(self, payload):
            self._b = io.BytesIO(payload)
            self.headers = {"Content-Length": str(len(payload))}

        def read(self, n=-1):
            return self._b.read(n)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(mgr_mod, "_latest_version", lambda: "0.23.0")
    monkeypatch.setattr(mgr_mod.urllib.request, "urlopen", lambda *a, **k: FakeResp(data))
    cleared = {"called": False}
    monkeypatch.setattr(SlskdManager, "_clear_quarantine", staticmethod(lambda p: cleared.__setitem__("called", True)))

    events = []
    exe = m.ensure_binary(on_progress=events.append)
    assert exe.exists()
    import os
    assert os.access(exe, os.X_OK)
    assert any(e["status"] == "ready" for e in events)
    # A second call reuses the downloaded binary (no re-download needed).
    assert m.resolve_binary() == exe


def test_resolve_binary_prefers_explicit_path(tmp_path):
    binpath = tmp_path / "mybin"
    binpath.write_text("x")
    s = _settings(tmp_path)
    s.slskd_binary = str(binpath)
    assert SlskdManager(s).resolve_binary() == binpath
