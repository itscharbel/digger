from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


@dataclass
class Settings:
    client_id: str = field(default_factory=lambda: os.environ.get("SPOTIPY_CLIENT_ID", ""))
    client_secret: str = field(default_factory=lambda: os.environ.get("SPOTIPY_CLIENT_SECRET", ""))
    redirect_uri: str = field(
        default_factory=lambda: os.environ.get("SPOTIPY_REDIRECT_URI", "http://127.0.0.1:8888/callback")
    )
    library_dirs: list[Path] = field(default_factory=list)
    db_path: Path = field(
        default_factory=lambda: Path(os.environ.get("DB_PATH", "~/.digger/index.db")).expanduser()
    )
    match_threshold: int = field(
        default_factory=lambda: int(os.environ.get("MATCH_THRESHOLD", "85"))
    )
    slskd_url: str = field(
        default_factory=lambda: os.environ.get("SLSKD_URL", "http://localhost:5030")
    )
    # Local web-API login digger uses to talk to slskd (NOT your Soulseek account).
    slskd_username: str = field(default_factory=lambda: os.environ.get("SLSKD_USERNAME", "slskd"))
    slskd_password: str = field(default_factory=lambda: os.environ.get("SLSKD_PASSWORD", "slskd"))

    # Your actual Soulseek network account (used only when digger manages slskd).
    slsk_username: str = field(default_factory=lambda: os.environ.get("SLSK_USERNAME", ""))
    slsk_password: str = field(default_factory=lambda: os.environ.get("SLSK_PASSWORD", ""))

    # Managed-slskd controls.
    slskd_managed: bool = field(
        default_factory=lambda: os.environ.get("SLSKD_MANAGED", "true").lower()
        not in ("0", "false", "no")
    )
    slskd_binary: str = field(default_factory=lambda: os.environ.get("SLSKD_BINARY", ""))
    slskd_app_dir: Path = field(
        default_factory=lambda: Path(
            os.environ.get("SLSKD_APP_DIR", "~/.digger/slskd")
        ).expanduser()
    )
    slskd_downloads_dir: Path = field(
        default_factory=lambda: Path(
            os.environ.get("SLSKD_DOWNLOADS_DIR", "~/.digger/slskd/downloads")
        ).expanduser()
    )
    slskd_share_dirs: list[Path] = field(default_factory=list)

    # Download source and preferences.
    download_source: str = field(
        default_factory=lambda: os.environ.get("DOWNLOAD_SOURCE", "both")
    )
    download_organize: bool = field(
        default_factory=lambda: os.environ.get("DOWNLOAD_ORGANIZE", "false").lower()
        not in ("0", "false", "no")
    )
    download_format_pref: str = field(
        default_factory=lambda: os.environ.get("DOWNLOAD_FORMAT_PREF", "any")
    )
    download_min_bitrate: int = field(
        default_factory=lambda: int(os.environ.get("DOWNLOAD_MIN_BITRATE", "0"))
    )
    download_playlist_folder: bool = field(
        default_factory=lambda: os.environ.get("DOWNLOAD_PLAYLIST_FOLDER", "false").lower()
        not in ("0", "false", "no")
    )

    # SoundCloud auth (optional — enables full playlist metadata resolution).
    # Provide one of: an OAuth token OR a path to a Netscape-format cookies file.
    sc_oauth_token: str = field(default_factory=lambda: os.environ.get("SC_OAUTH_TOKEN", ""))
    sc_cookies_file: str = field(default_factory=lambda: os.environ.get("SC_COOKIES_FILE", ""))

    def __post_init__(self) -> None:
        if not self.library_dirs:
            self.library_dirs = self._parse_dirs(os.environ.get("LIBRARY_DIRS", ""))
        if not self.slskd_share_dirs:
            self.slskd_share_dirs = self._parse_dirs(os.environ.get("SLSKD_SHARE_DIRS", ""))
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
            raise ConfigError(f"Missing required env vars: {', '.join(missing)}")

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
