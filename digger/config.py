from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values


class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


_KEYS = (
    "SPOTIPY_CLIENT_ID", "SPOTIPY_CLIENT_SECRET", "SPOTIPY_REDIRECT_URI", "LIBRARY_DIRS",
    "DB_PATH", "MATCH_THRESHOLD", "SLSKD_URL", "SLSKD_USERNAME", "SLSKD_PASSWORD",
    "SLSK_USERNAME", "SLSK_PASSWORD", "SLSKD_MANAGED", "SLSKD_BINARY", "SLSKD_APP_DIR",
    "SLSKD_DOWNLOADS_DIR", "SLSKD_SHARE_DIRS", "DOWNLOAD_SOURCE", "DOWNLOAD_ORGANIZE",
    "DOWNLOAD_FORMAT_PREF", "DOWNLOAD_MIN_BITRATE", "DOWNLOAD_PLAYLIST_FOLDER",
    "SC_OAUTH_TOKEN", "SC_COOKIES_FILE",
)


def config_path() -> Path:
    return Path.home() / ".digger" / "config.toml"


def _read_file() -> dict[str, str]:
    path = config_path()
    if not path.exists():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"Cannot read {path}: {exc}") from exc
    return {k: str(v) for k, v in data.items()}


def save_values(updates: dict[str, str]) -> None:
    """Merge key/value pairs into the config file, readable by the owner only."""
    values = {**_read_file(), **updates}
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # A JSON string is a valid TOML string, except that TOML also wants DEL escaped.
    lines = [f"{k} = {json.dumps(v, ensure_ascii=False)}".replace("\x7f", "\\u007f")
             for k, v in values.items()]
    temp = path.with_suffix(".tmp")
    temp.unlink(missing_ok=True)
    with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w",
                   encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    temp.replace(path)


def _import_env_file() -> None:
    """One time: copy digger's keys from ./.env into the config file. The .env stays."""
    old = Path.cwd() / ".env"
    if config_path().exists() or not old.is_file():
        return
    found = {k: v for k, v in dotenv_values(old).items() if k in _KEYS and v is not None}
    if found:
        save_values(found)


def _values() -> dict[str, str]:
    """Real environment variables win over the config file."""
    _import_env_file()
    return {**_read_file(), **{k: os.environ[k] for k in _KEYS if k in os.environ}}


def _text(key: str, default: str = ""):
    return field(default_factory=lambda: _values().get(key, default))


def _number(key: str, default: int):
    return field(default_factory=lambda: int(_values().get(key, default)))


def _flag(key: str, default: bool):
    return field(default_factory=lambda: _values().get(key, str(default)).lower()
                 not in ("0", "false", "no"))


def _folder(key: str, default: str):
    return field(default_factory=lambda: Path(_values().get(key, default)).expanduser())


@dataclass
class Settings:
    client_id: str = _text("SPOTIPY_CLIENT_ID")
    client_secret: str = _text("SPOTIPY_CLIENT_SECRET")
    redirect_uri: str = _text("SPOTIPY_REDIRECT_URI", "http://127.0.0.1:8888/callback")
    library_dirs: list[Path] = field(default_factory=list)
    db_path: Path = _folder("DB_PATH", "~/.digger/index.db")
    match_threshold: int = _number("MATCH_THRESHOLD", 85)
    slskd_url: str = _text("SLSKD_URL", "http://localhost:5030")
    # Local web-API login digger uses to talk to slskd (NOT your Soulseek account).
    slskd_username: str = _text("SLSKD_USERNAME", "slskd")
    slskd_password: str = _text("SLSKD_PASSWORD", "slskd")
    # Your actual Soulseek network account (used only when digger manages slskd).
    slsk_username: str = _text("SLSK_USERNAME")
    slsk_password: str = _text("SLSK_PASSWORD")
    # Managed-slskd controls.
    slskd_managed: bool = _flag("SLSKD_MANAGED", True)
    slskd_binary: str = _text("SLSKD_BINARY")
    slskd_app_dir: Path = _folder("SLSKD_APP_DIR", "~/.digger/slskd")
    slskd_downloads_dir: Path = _folder("SLSKD_DOWNLOADS_DIR", "~/.digger/slskd/downloads")
    slskd_share_dirs: list[Path] = field(default_factory=list)

    # Download source and preferences.
    download_source: str = _text("DOWNLOAD_SOURCE", "both")
    download_organize: bool = _flag("DOWNLOAD_ORGANIZE", False)
    download_format_pref: str = _text("DOWNLOAD_FORMAT_PREF", "any")
    download_min_bitrate: int = _number("DOWNLOAD_MIN_BITRATE", 0)
    download_playlist_folder: bool = _flag("DOWNLOAD_PLAYLIST_FOLDER", False)
    # SoundCloud auth (optional — enables full playlist metadata resolution).
    # Provide one of: an OAuth token OR a path to a Netscape-format cookies file.
    sc_oauth_token: str = _text("SC_OAUTH_TOKEN")
    sc_cookies_file: str = _text("SC_COOKIES_FILE")
    def __post_init__(self) -> None:
        if not self.library_dirs:
            self.library_dirs = self._parse_dirs(_values().get("LIBRARY_DIRS", ""))
        if not self.slskd_share_dirs:
            self.slskd_share_dirs = self._parse_dirs(_values().get("SLSKD_SHARE_DIRS", ""))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _parse_dirs(raw: str) -> list[Path]:
        return [Path(p.strip()).expanduser() for p in raw.split(",") if p.strip()]

    def validate_spotify(self) -> None:
        missing = [k for k, v in [
            ("SPOTIPY_CLIENT_ID", self.client_id),
            ("SPOTIPY_CLIENT_SECRET", self.client_secret),
        ] if not v]
        if missing:
            raise ConfigError(f"Missing settings: {', '.join(missing)}")

    def validate_soulseek(self) -> None:
        missing = [k for k, v in [
            ("SLSK_USERNAME", self.slsk_username),
            ("SLSK_PASSWORD", self.slsk_password),
        ] if not v]
        if missing:
            raise ConfigError(
                "Missing Soulseek account credentials: "
                f"{', '.join(missing)}. Set them in Settings."
            )
