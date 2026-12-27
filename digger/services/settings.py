"""Read and change user settings."""

from __future__ import annotations

from pathlib import Path

from digger.config import Settings


def _write_env(path: Path, updates: dict[str, str]) -> None:
    """Merge key=value pairs into the project .env file."""
    lines = path.read_text().splitlines() if path.exists() else []
    keys = set(updates)
    out: list[str] = []
    seen: set[str] = set()
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key = line.split("=", 1)[0].strip()
            if key in keys:
                out.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        out.append(line)
    for key in keys - seen:
        out.append(f"{key}={updates[key]}")
    path.write_text("\n".join(out) + "\n")


def view(settings: Settings) -> dict:
    return {
        "client_id": settings.client_id,
        "client_secret": settings.client_secret,
        "library_dirs": ",".join(str(p) for p in settings.library_dirs),
        "slsk_username": settings.slsk_username,
        "slsk_password": settings.slsk_password,
        "slskd_downloads_dir": str(settings.slskd_downloads_dir),
        "slskd_managed": settings.slskd_managed,
        "slskd_share_dirs": ",".join(str(p) for p in settings.slskd_share_dirs),
        "slskd_url": settings.slskd_url,
        "slskd_username": settings.slskd_username,
        "slskd_password": settings.slskd_password,
        "sc_oauth_token": settings.sc_oauth_token,
        "sc_cookies_file": settings.sc_cookies_file,
        "download_source": settings.download_source,
        "download_format_pref": settings.download_format_pref,
        "download_min_bitrate": settings.download_min_bitrate,
        "download_organize": settings.download_organize,
        "download_playlist_folder": settings.download_playlist_folder,
    }


def update(settings: Settings, body: dict, env_path: Path) -> None:
    env_updates: dict[str, str] = {}
    # field_name -> (env_key, kind) where kind is "str" | "dirs" | "dir" | "bool"
    mapping = {
        "client_id": ("SPOTIPY_CLIENT_ID", "str"),
        "client_secret": ("SPOTIPY_CLIENT_SECRET", "str"),
        "slskd_url": ("SLSKD_URL", "str"),
        "slskd_username": ("SLSKD_USERNAME", "str"),
        "slskd_password": ("SLSKD_PASSWORD", "str"),
        "library_dirs": ("LIBRARY_DIRS", "dirs"),
        "slsk_username": ("SLSK_USERNAME", "str"),
        "slsk_password": ("SLSK_PASSWORD", "str"),
        "slskd_downloads_dir": ("SLSKD_DOWNLOADS_DIR", "dir"),
        "slskd_share_dirs": ("SLSKD_SHARE_DIRS", "dirs"),
        "slskd_managed": ("SLSKD_MANAGED", "bool"),
        # SoundCloud auth.
        "sc_oauth_token": ("SC_OAUTH_TOKEN", "str"),
        "sc_cookies_file": ("SC_COOKIES_FILE", "str"),
        # Download preferences.
        "download_source": ("DOWNLOAD_SOURCE", "str"),
        "download_format_pref": ("DOWNLOAD_FORMAT_PREF", "str"),
        "download_min_bitrate": ("DOWNLOAD_MIN_BITRATE", "int"),
        "download_organize": ("DOWNLOAD_ORGANIZE", "bool"),
        "download_playlist_folder": ("DOWNLOAD_PLAYLIST_FOLDER", "bool"),
    }
    for field_name, (env_key, kind) in mapping.items():
        if field_name not in body or body[field_name] is None:
            continue
        raw = body[field_name]
        if kind == "bool":
            value = bool(raw)
            env_updates[env_key] = "true" if value else "false"
            setattr(settings, field_name, value)
        elif kind == "int":
            value = int(raw)
            env_updates[env_key] = str(value)
            setattr(settings, field_name, value)
        elif kind == "dirs":
            value = str(raw)
            env_updates[env_key] = value
            setattr(settings, field_name, Settings._parse_dirs(value))
        elif kind == "dir":
            value = str(raw)
            env_updates[env_key] = value
            setattr(settings, field_name, Path(value).expanduser())
        else:
            value = str(raw)
            env_updates[env_key] = value
            setattr(settings, field_name, value)
    if env_updates:
        _write_env(env_path, env_updates)
