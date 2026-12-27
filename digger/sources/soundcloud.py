"""Read tracks from a SoundCloud playlist, user page or single track."""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

try:
    import yt_dlp  # noqa: F401 — used via module-level reference for testability
except ImportError:
    yt_dlp = None  # type: ignore[assignment]


def _slug_to_title(url: str) -> str:
    """Derive a track title from a SoundCloud URL slug (last path component)."""
    slug = url.rstrip("/").rsplit("/", 1)[-1].split("?")[0]
    return slug.replace("-", " ").title() if slug else ""


def _artist_from_url(url: str) -> str:
    """Derive an artist name from a SoundCloud URL (second path component)."""
    try:
        parts = url.split("/")
        # https://soundcloud.com/<artist>/... → index 3
        artist = parts[3] if len(parts) > 3 else ""
        return artist.replace("-", " ").title()
    except Exception:
        return ""


def public_url(url: str) -> str:
    """A private share link carries its secret in the path or query: keep it out of logs."""
    return re.sub(r"/s-[^/?#]+", "/s-…", url.split("?")[0])


def fetch_playlist(url: str, settings=None, on_progress=None) -> list:
    """Fetch all tracks from a SoundCloud playlist/user URL and return them as Track objects.

    If settings.sc_username / sc_password are configured, uses authenticated mode which calls
    extract_flat=False for complete metadata on every track (mirrors how Spotify works).

    Without credentials, falls back to a two-pass approach: fast flat extraction first, then
    individual resolution attempts for any entries that only resolved to a numeric track ID.
    """
    from digger.domain.track import Track
    from digger.text.normalizer import parse_title

    if yt_dlp is None:
        raise RuntimeError(
            "yt-dlp is required for SoundCloud playlists. Install with: pip install yt-dlp"
        )

    sc_token = (getattr(settings, "sc_oauth_token", None) or "").strip()
    sc_cookies = (getattr(settings, "sc_cookies_file", None) or "").strip()
    has_auth = bool(sc_token or sc_cookies)

    logger.info("Fetching SoundCloud playlist: %s (authenticated=%s)", public_url(url), has_auth)

    def _entry_to_track(entry: dict) -> Track:
        track_url = entry.get("webpage_url") or entry.get("url") or ""
        title = (
            entry.get("title")
            or entry.get("track")
            or _slug_to_title(track_url)
        )
        artist = (
            entry.get("artist")
            or entry.get("uploader")
            or entry.get("channel")
            or _artist_from_url(track_url)
        )
        duration_ms = int((entry.get("duration") or 0) * 1000)
        return Track(
            title=title,
            artists=(artist,) if artist else ("",),
            album="",
            duration_ms=duration_ms,
            uri=track_url or url,
            source="soundcloud",
            version=parse_title(title).version,
        )

    # Always use flat extraction for the initial playlist pass — using extract_flat=False
    # at the playlist level triggers yt-dlp's SoundCloud extractor to check for
    # username/password auth before cookies, raising an unhelpful error even when a
    # cookiefile is provided. Auth is applied only in the individual resolve pass below.
    flat_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "ignoreerrors": True,
        "playlistend": 500,
    }

    tracks: list[Track] = []
    try:
        with yt_dlp.YoutubeDL(flat_opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if info is None:
            raise RuntimeError(f"Could not load SoundCloud URL: {url}")
        if info.get("_type") not in ("playlist", "multi_video") and "entries" not in info:
            raw_entries = [info]
        else:
            raw_entries = [e for e in (info.get("entries") or []) if e]

        total = len(raw_entries)
        loaded = 0
        unresolved: list[dict] = []

        for entry in raw_entries:
            track_url = entry.get("webpage_url") or entry.get("url") or ""
            title = (
                entry.get("title")
                or entry.get("track")
                or _slug_to_title(track_url)
            )
            if (title or "").strip().isdigit():
                unresolved.append(entry)
                continue
            tracks.append(_entry_to_track(entry))
            loaded += 1
            if on_progress:
                on_progress({"stage": "soundcloud", "event": "track", "done": loaded, "total": total})

        # Individual resolve pass for numeric-ID entries.
        # Auth (OAuth token or cookie file) is applied here where it's safe to do so.
        # Tracks that still can't be resolved are kept with a placeholder title so they
        # appear in the "missing" list rather than being silently dropped.
        if unresolved:
            logger.info("Resolving %d unresolved track IDs individually (auth=%s)", len(unresolved), has_auth)
            if on_progress:
                on_progress({"stage": "soundcloud", "event": "resolving", "count": len(unresolved)})
            resolve_opts: dict = {
                "quiet": True, "no_warnings": True,
                "ignoreerrors": True, "extract_flat": False,
            }
            if sc_token:
                resolve_opts["username"] = "oauth"
                resolve_opts["password"] = sc_token
            elif sc_cookies:
                resolve_opts["cookiefile"] = sc_cookies
            with yt_dlp.YoutubeDL(resolve_opts) as ydl2:
                for entry in unresolved:
                    track_url = entry.get("webpage_url") or entry.get("url") or ""
                    resolved = False
                    if track_url:
                        try:
                            full = ydl2.extract_info(track_url, download=False)
                            if full and not (full.get("title") or "").strip().isdigit():
                                tracks.append(_entry_to_track(full))
                                resolved = True
                        except Exception:
                            pass
                    if not resolved:
                        # Keep the entry with a human-readable placeholder so it surfaces
                        # in the results instead of vanishing silently.
                        track_id = (entry.get("id") or entry.get("url", "").rsplit("/", 1)[-1] or "?")
                        tracks.append(Track(
                            title=f"Unknown track ({track_id})",
                            artists=("SoundCloud",),
                            album="",
                            duration_ms=int((entry.get("duration") or 0) * 1000),
                            uri=track_url or url,
                            source="soundcloud",
                        ))
                    loaded += 1
                    if on_progress:
                        on_progress({"stage": "soundcloud", "event": "track",
                                     "done": loaded, "total": total})
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"Failed to fetch SoundCloud playlist: {exc}") from exc

    if on_progress:
        on_progress({"stage": "soundcloud", "event": "loaded", "count": len(tracks)})
    logger.info("SoundCloud playlist loaded: %d tracks from %s", len(tracks), public_url(url))
    return tracks


def is_soundcloud_url(url: str) -> bool:
    return "soundcloud.com" in url.lower()
