from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from digger.sources.soundcloud import public_url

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

        logger.info("SoundCloud download start: %s", public_url(url))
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
            logger.error("SoundCloud download failed: %s", public_url(url))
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
