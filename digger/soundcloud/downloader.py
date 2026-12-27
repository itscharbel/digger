from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger(__name__)

try:
    import yt_dlp  # noqa: F401 — used via module-level reference for testability
except ImportError:
    yt_dlp = None  # type: ignore[assignment]

# Characters unsafe for filesystem path components.
_UNSAFE = set(r'\/:*?"<>|')

_FORMAT_POSTPROC: dict[str, dict] = {
    "flac": {"key": "FFmpegExtractAudio", "preferredcodec": "flac"},
    "mp3":  {"key": "FFmpegExtractAudio", "preferredcodec": "mp3"},
    "m4a":  {"key": "FFmpegExtractAudio", "preferredcodec": "m4a"},
    "wav":  {"key": "FFmpegExtractAudio", "preferredcodec": "wav"},
    "ogg":  {"key": "FFmpegExtractAudio", "preferredcodec": "vorbis"},
}


def _safe_name(name: str) -> str:
    """Sanitize a string for use as a filesystem path component."""
    cleaned = "".join(c for c in name if c not in _UNSAFE).strip(". ")
    return cleaned[:64] or "_"


def _emit(on_progress: Callable | None, **kwargs) -> None:
    if on_progress:
        on_progress({"stage": "sc_download", "pct": None, "speed": None, "eta": None, "message": None, **kwargs})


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


def fetch_playlist(url: str, settings=None, on_progress=None) -> list:
    """Fetch all tracks from a SoundCloud playlist/user URL and return them as Track objects.

    If settings.sc_username / sc_password are configured, uses authenticated mode which calls
    extract_flat=False for complete metadata on every track (mirrors how Spotify works).

    Without credentials, falls back to a two-pass approach: fast flat extraction first, then
    individual resolution attempts for any entries that only resolved to a numeric track ID.
    """
    from digger.domain.track import Track
    from digger.matcher.normalizer import parse_title

    if yt_dlp is None:
        raise RuntimeError(
            "yt-dlp is required for SoundCloud playlists. Install with: pip install yt-dlp"
        )

    sc_token = (getattr(settings, "sc_oauth_token", None) or "").strip()
    sc_cookies = (getattr(settings, "sc_cookies_file", None) or "").strip()
    has_auth = bool(sc_token or sc_cookies)

    logger.info("Fetching SoundCloud playlist: %s (authenticated=%s)", url, has_auth)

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
    logger.info("SoundCloud playlist loaded: %d tracks from %s", len(tracks), url)
    return tracks


def is_soundcloud_url(url: str) -> bool:
    return "soundcloud.com" in url.lower()


class SoundCloudDownloader:
    def __init__(self, settings) -> None:
        self._settings = settings

    # ---------------------------------------------------------------- search

    def search(self, query: str, limit: int = 5) -> list[dict]:
        """Search SoundCloud and return up to `limit` normalized candidates."""
        if yt_dlp is None:
            logger.warning("yt-dlp not installed; SoundCloud search unavailable")
            return []

        logger.info("SoundCloud search: %r (limit=%d)", query, limit)
        opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
        }
        results: list[dict] = []
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"scsearch{limit}:{query}", download=False)
                entries = (info.get("entries") or []) if info else []
                for entry in entries:
                    if not entry:
                        continue
                    artist = entry.get("artist") or entry.get("uploader") or ""
                    title = entry.get("title") or ""
                    url = entry.get("url") or entry.get("webpage_url", "")
                    display = f"{artist} — {title}".strip("— ") if artist else title
                    results.append({
                        "title": title,
                        "artist": artist,
                        "url": url,
                        "duration_s": int(entry.get("duration") or 0),
                        "display": display,
                    })
        except Exception as exc:
            logger.warning("SoundCloud search error: %s", exc)
        return results

    # --------------------------------------------------------------- download

    def download(
        self,
        url: str,
        dest_dir: Path,
        playlist_name: str | None = None,
        on_progress: Callable | None = None,
    ) -> Path:
        """Download a SoundCloud track, emitting progress events via `on_progress`."""
        if yt_dlp is None:
            raise RuntimeError(
                "yt-dlp is required for SoundCloud downloads. "
                "Install it with: pip install yt-dlp"
            )

        s = self._settings

        # Validate / sanitize the playlist name used in paths.
        safe_playlist = _safe_name(playlist_name) if playlist_name else None

        # Build output path template.
        # Only the playlist folder is used as a subfolder — never the uploader/artist,
        # so files land flat inside the playlist directory (or directly in dest_dir).
        parts: list[str] = []
        if s.download_playlist_folder and safe_playlist:
            parts.append(safe_playlist)
        parts.append("%(title)s.%(ext)s")
        outtmpl = str(dest_dir / "/".join(parts))

        # Postprocessors for explicit format conversion.
        fmt_pref = s.download_format_pref
        postprocessors: list[dict] = []
        if fmt_pref != "any" and fmt_pref in _FORMAT_POSTPROC:
            postprocessors.append(_FORMAT_POSTPROC[fmt_pref])

        result_path: list[Path] = []

        def _hook(d: dict) -> None:
            status = d.get("status", "")
            if status == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done = d.get("downloaded_bytes") or 0
                pct = round(done / total * 100, 1) if total else None
                raw_speed = d.get("speed") or 0
                if raw_speed >= 1_000_000:
                    speed = f"{raw_speed / 1_000_000:.1f} MB/s"
                elif raw_speed >= 1_000:
                    speed = f"{raw_speed / 1_000:.0f} KB/s"
                else:
                    speed = None
                _emit(on_progress, status="downloading", pct=pct, speed=speed, eta=d.get("eta"))
            elif status == "finished":
                result_path.append(Path(d.get("filename", "")))
                _emit(on_progress, status="done", pct=100)

        opts: dict = {
            "quiet": True,
            "no_warnings": True,
            "format": "bestaudio/best",
            "outtmpl": outtmpl,
            "progress_hooks": [_hook],
            "postprocessors": postprocessors,
        }

        logger.info("SoundCloud download start: %s", url)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except Exception as exc:
            msg = str(exc)
            # Check for FFmpeg-missing error (yt-dlp raises DownloadError wrapping it).
            if "ffmpeg" in msg.lower() and postprocessors:
                msg = (
                    f"FFmpeg is required for {fmt_pref.upper()} conversion but was not found. "
                    "Install FFmpeg or choose 'any' format in Settings."
                )
            logger.error("SoundCloud download failed: %s", url)
            _emit(on_progress, status="error", message=msg)
            raise RuntimeError(msg) from exc

        # Best-effort: figure out the actual final path.
        if result_path:
            final = result_path[-1]
        elif info:
            ext = info.get("ext", "mp3")
            if postprocessors:
                codec = postprocessors[0].get("preferredcodec", ext)
                ext = "ogg" if codec == "vorbis" else codec
            title = _safe_name(info.get("title") or "unknown")
            uploader = info.get("uploader") or ""
            fname = f"{title}.{ext}"
            if s.download_organize and uploader:
                final = dest_dir / _safe_name(uploader) / fname
            else:
                final = dest_dir / fname
        else:
            final = dest_dir

        logger.info("SoundCloud download done: %s", final)
        return final
