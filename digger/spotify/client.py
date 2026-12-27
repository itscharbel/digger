from __future__ import annotations

from collections.abc import Iterator

import spotipy
from spotipy.oauth2 import CacheFileHandler, SpotifyOAuth

from digger.config import Settings
from digger.domain.track import Track
from digger.matcher.normalizer import parse_title

_SCOPES = "user-library-read playlist-read-private playlist-read-collaborative"


def _cache_path(settings: Settings) -> str:
    return str(settings.db_path.parent / ".spotify_token")


def build_oauth(
    settings: Settings,
    redirect_uri: str | None = None,
    open_browser: bool = True,
) -> SpotifyOAuth:
    """Build a SpotifyOAuth using a shared token cache.

    ``redirect_uri`` overrides the configured one (used by the web server, which
    handles the OAuth callback on its own URL).
    """
    return SpotifyOAuth(
        client_id=settings.client_id,
        client_secret=settings.client_secret,
        redirect_uri=redirect_uri or settings.redirect_uri,
        scope=_SCOPES,
        cache_handler=CacheFileHandler(cache_path=_cache_path(settings)),
        open_browser=open_browser,
    )


def is_authenticated(settings: Settings) -> bool:
    """True when a non-expired cached token exists (no network call)."""
    try:
        oauth = build_oauth(settings, open_browser=False)
        token = oauth.cache_handler.get_cached_token()
        return bool(token) and not oauth.is_token_expired(token)
    except Exception:
        return False


def _build_sp(settings: Settings) -> spotipy.Spotify:
    auth = build_oauth(settings)
    return spotipy.Spotify(auth_manager=auth, requests_timeout=15, retries=3)


def _track_from_item(item: dict | None) -> Track | None:
    """Parse a playlist/saved entry; the track is under ``item`` (new) or ``track`` (old)."""
    if not item or item.get("is_local"):
        return None
    track = item.get("item") or item.get("track")
    if not track or track.get("is_local") or track.get("type") == "episode":
        return None
    return Track(
        title=track["name"],
        artists=tuple(a["name"] for a in track["artists"]),
        album=track["album"]["name"],
        duration_ms=track["duration_ms"],
        uri=track["uri"],
        source="spotify",
        isrc=(track.get("external_ids") or {}).get("isrc") or "",
        version=parse_title(track["name"]).version,
    )


def fetch_playlist(url: str, settings: Settings) -> Iterator[Track]:
    sp = _build_sp(settings)
    results = sp.playlist_items(url)
    while results:
        for item in results["items"]:
            track = _track_from_item(item)
            if track:
                yield track
        results = sp.next(results) if results["next"] else None


def fetch_liked_songs(settings: Settings) -> Iterator[Track]:
    sp = _build_sp(settings)
    results = sp.current_user_saved_tracks(limit=50)
    while results:
        for item in results["items"]:
            track = _track_from_item(item)
            if track:
                yield track
        results = sp.next(results) if results["next"] else None
