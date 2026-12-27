"""Request bodies."""

from __future__ import annotations

from pydantic import BaseModel


class MatchRequest(BaseModel):
    playlists: list[str] | None = None
    liked_songs: bool = False
    threshold: int | None = None


class QueueRequest(BaseModel):
    username: str
    filename: str
    size: int


class TrackIn(BaseModel):
    title: str = ""
    artist: str = ""
    uri: str = ""


class AutoDownloadRequest(BaseModel):
    tracks: list[TrackIn] | None = None
    playlist_name: str | None = None
    allowed_formats: list[str] | None = None


class SoundCloudRequest(BaseModel):
    url: str | None = None
    dest_dir: str | None = None
    playlist_name: str | None = None


class FolderRequest(BaseModel):
    path: str = ""
    name: str | None = None


class SettingsUpdate(BaseModel):
    """Every field is optional: null or missing keeps the current value."""

    client_id: str | None = None
    client_secret: str | None = None
    slskd_url: str | None = None
    slskd_username: str | None = None
    slskd_password: str | None = None
    library_dirs: str | None = None
    slsk_username: str | None = None
    slsk_password: str | None = None
    slskd_downloads_dir: str | None = None
    slskd_share_dirs: str | None = None
    slskd_managed: bool | None = None
    sc_oauth_token: str | None = None
    sc_cookies_file: str | None = None
    download_source: str | None = None
    download_format_pref: str | None = None
    download_min_bitrate: int | None = None
    download_organize: bool | None = None
    download_playlist_folder: bool | None = None
