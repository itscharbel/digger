"""Manage the lifecycle of a local slskd process so the user never has to.

digger locates (or downloads) the slskd binary, launches it with all configuration
passed via flags + environment variables — **no config file**, which removes the entire
class of YAML-corruption startup failures — monitors its health, and stops it.

slskd is a separate AGPL-3.0 program; digger never bundles it, it is downloaded on
demand from the official GitHub releases.
"""

from __future__ import annotations

import os
import platform
import shutil
import signal
import stat
import subprocess
import time
import urllib.request
import zipfile
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

import requests

from digger.config import Settings

# Pinned fallback if the GitHub "latest" lookup fails (no network / rate limited).
_PINNED_VERSION = "0.23.0"
_RELEASES_API = "https://api.github.com/repos/slskd/slskd/releases/latest"
_DOWNLOAD_URL = "https://github.com/slskd/slskd/releases/download/{ver}/{asset}"

ProgressFn = Callable[[dict], None] | None


class SlskdError(RuntimeError):
    """Raised on slskd lifecycle failures (kept compatible with client.SlskdError)."""


def asset_name(version: str, system: str | None = None, machine: str | None = None) -> str:
    """Return the slskd release asset filename for the current (or given) platform."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()

    if system == "darwin":
        os_tag = "osx"
    elif system == "linux":
        os_tag = "linux"
    elif system == "windows":
        os_tag = "win"
    else:
        raise SlskdError(f"Unsupported OS for managed slskd: {system}")

    if machine in ("arm64", "aarch64"):
        arch = "arm64"
    elif machine in ("x86_64", "amd64", "x64"):
        arch = "x64"
    else:
        raise SlskdError(f"Unsupported CPU architecture for managed slskd: {machine}")

    # Windows builds are only published for x64.
    if os_tag == "win":
        arch = "x64"
    ext = "zip"
    return f"slskd-{version}-{os_tag}-{arch}.{ext}"


def _latest_version() -> str:
    try:
        with urllib.request.urlopen(_RELEASES_API, timeout=10) as resp:
            import json

            tag = json.load(resp).get("tag_name", "")
            return tag.lstrip("v") or _PINNED_VERSION
    except Exception:
        return _PINNED_VERSION


class SlskdManager:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._proc: subprocess.Popen | None = None
        self.app_dir = settings.slskd_app_dir
        self.bin_dir = self.app_dir / "bin"
        self.pid_file = self.app_dir / "slskd.pid"
        self.log_file = self.app_dir / "slskd.log"

    # ----------------------------------------------------------------- binary

    @property
    def port(self) -> int:
        return urlparse(self.settings.slskd_url).port or 5030

    def _exe(self, version: str) -> Path:
        name = "slskd.exe" if platform.system().lower() == "windows" else "slskd"
        return self.bin_dir / version / name

    def resolve_binary(self) -> Path | None:
        """Return a usable slskd binary path, or None if one must be downloaded."""
        if self.settings.slskd_binary:
            p = Path(self.settings.slskd_binary).expanduser()
            return p if p.exists() else None
        if self.bin_dir.is_dir():
            for child in sorted(self.bin_dir.iterdir(), reverse=True):
                exe = self._exe(child.name)
                if exe.exists():
                    return exe
        return None

    def ensure_binary(self, on_progress: ProgressFn = None) -> Path:
        existing = self.resolve_binary()
        if existing:
            return existing

        version = _latest_version()
        asset = asset_name(version)
        url = _DOWNLOAD_URL.format(ver=f"{version}", asset=asset)

        def emit(**ev):
            if on_progress:
                on_progress({"stage": "slskd_download", **ev})

        emit(status="downloading", version=version, asset=asset)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "digger"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                buf = BytesIO()
                read = 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    buf.write(chunk)
                    read += len(chunk)
                    emit(status="downloading", done=read, total=total)
        except Exception as exc:
            raise SlskdError(f"Failed to download slskd {version} from {url}: {exc}") from exc

        dest_dir = self.bin_dir / version
        dest_dir.mkdir(parents=True, exist_ok=True)
        emit(status="extracting")
        try:
            with zipfile.ZipFile(buf) as zf:
                zf.extractall(dest_dir)
        except Exception as exc:
            raise SlskdError(f"Failed to extract slskd archive: {exc}") from exc

        exe = self._exe(version)
        if not exe.exists():
            # Some archives nest the binary; find it.
            found = next((p for p in dest_dir.rglob(exe.name) if p.is_file()), None)
            if found is None:
                raise SlskdError("slskd binary not found in downloaded archive.")
            exe = found

        exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        self._clear_quarantine(dest_dir)
        emit(status="ready", path=str(exe))
        return exe

    @staticmethod
    def _clear_quarantine(path: Path) -> None:
        """Remove the macOS Gatekeeper quarantine flag so the binary can launch."""
        if platform.system().lower() != "darwin":
            return
        xattr = shutil.which("xattr")
        if xattr:
            subprocess.run(
                [xattr, "-dr", "com.apple.quarantine", str(path)],
                capture_output=True,
                check=False,
            )

    # ----------------------------------------------------------------- env

    def _child_env(self) -> dict[str, str]:
        """Build slskd's environment. Secrets go here (never on argv)."""
        env = dict(os.environ)
        env.update({
            "SLSKD_HTTP_PORT": str(self.port),
            "SLSKD_HTTP_IP_ADDRESS": "127.0.0.1",  # localhost only
            "SLSKD_USERNAME": self.settings.slskd_username or "slskd",
            "SLSKD_PASSWORD": self.settings.slskd_password or "slskd",
            "SLSKD_SLSK_USERNAME": self.settings.slsk_username,
            "SLSKD_SLSK_PASSWORD": self.settings.slsk_password,
            "SLSKD_DOWNLOADS_DIR": str(self.settings.slskd_downloads_dir),
            "SLSKD_NO_LOGO": "true",
        })
        if self.settings.slskd_share_dirs:
            # slskd accepts multiple shared dirs as a comma-separated list.
            env["SLSKD_SHARED_DIR"] = ",".join(str(p) for p in self.settings.slskd_share_dirs)
        return env

    def _argv(self, exe: Path) -> list[str]:
        # Non-secret config only; secrets are in the environment.
        return [str(exe), "--app-dir", str(self.app_dir), "--no-logo"]

    # ----------------------------------------------------------------- health

    def reachable(self) -> bool:
        try:
            r = requests.get(
                f"http://127.0.0.1:{self.port}/api/v0/application", timeout=3
            )
            return r.status_code in (200, 401)  # 401 = up but auth required
        except requests.RequestException:
            return False

    def wait_until_healthy(self, timeout: float = 30.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.reachable():
                return True
            if self._proc is not None and self._proc.poll() is not None:
                return False  # process already exited
            time.sleep(0.5)
        return False

    # ----------------------------------------------------------------- lifecycle

    def _managed_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self, on_progress: ProgressFn = None) -> dict:
        """Ensure the engine is running. Returns status(). Idempotent."""
        if self._managed_running():
            return self.status()

        # Something already serving on the port (e.g. the user's own slskd) — adopt it.
        if self.reachable():
            return self.status()

        self.settings.validate_soulseek()
        self.settings.slskd_downloads_dir.mkdir(parents=True, exist_ok=True)
        self.app_dir.mkdir(parents=True, exist_ok=True)

        exe = self.ensure_binary(on_progress=on_progress)

        log = open(self.log_file, "ab")  # noqa: SIM115 - handle owned by the child
        try:
            self._proc = subprocess.Popen(
                self._argv(exe),
                env=self._child_env(),
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as exc:
            log.close()
            raise SlskdError(f"Failed to launch slskd: {exc}") from exc

        self.pid_file.write_text(str(self._proc.pid))
        if not self.wait_until_healthy():
            tail = self._log_tail()
            raise SlskdError(
                "slskd started but did not become healthy in time. "
                f"Last log lines:\n{tail}"
            )
        return self.status()

    def stop(self) -> None:
        """Stop a slskd process digger started (no-op for adopted/external ones)."""
        proc = self._proc
        if proc is None:
            self._stop_via_pidfile()
            return
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            except Exception:
                pass
        self._proc = None
        self.pid_file.unlink(missing_ok=True)

    def _stop_via_pidfile(self) -> None:
        if not self.pid_file.exists():
            return
        try:
            pid = int(self.pid_file.read_text().strip())
            os.kill(pid, signal.SIGTERM)
        except (ValueError, ProcessLookupError, PermissionError):
            pass
        finally:
            self.pid_file.unlink(missing_ok=True)

    def _log_tail(self, lines: int = 15) -> str:
        try:
            return "\n".join(self.log_file.read_text(errors="replace").splitlines()[-lines:])
        except Exception:
            return "(no log)"

    def status(self) -> dict:
        binary = self.resolve_binary()
        reachable = self.reachable()
        return {
            "managed": self._managed_running(),
            "running": self._managed_running() or reachable,
            "reachable": reachable,
            "port": self.port,
            "binary_present": binary is not None,
            "binary_path": str(binary) if binary else None,
            "needs_account": not (self.settings.slsk_username and self.settings.slsk_password),
        }


def build_manager(settings: Settings) -> SlskdManager:
    return SlskdManager(settings)
