"""The one download flow, shared by the CLI and the web app."""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from digger.acquire.base import Acquirer
from digger.acquire.soulseek import downloader
from digger.acquire.soulseek.client import SlskdClient, SlskdError
from digger.acquire.soulseek.manager import SlskdManager
from digger.acquire.soulseek.transfers import flatten_transfers
from digger.acquire.soundcloud import SoundCloudDownloader
from digger.config import Settings
from digger.domain.track import Track

__all__ = [
    "SlskdClient", "SlskdError", "SlskdManager", "SoulseekSource", "SoundCloudSource",
    "acquire", "connect", "flatten_transfers", "format_choice", "resolve_dest",
    "search_soulseek", "search_soundcloud", "download_soundcloud",
]

logger = logging.getLogger(__name__)

_FORMAT_ORDER = ["flac", "wav", "mp3", "m4a", "ogg"]
_SEARCH_WORKERS = 4

ProgressFn = Callable[[dict], None] | None


def connect(settings: Settings) -> SlskdClient:
    """Return a logged-in, reachable slskd client, or raise SlskdError."""
    client = SlskdClient(settings.slskd_url, settings.slskd_username, settings.slskd_password)
    if not client.health_check():
        raise SlskdError(f"Cannot reach slskd at {settings.slskd_url}.")
    return client


class SoulseekSource:
    def __init__(
        self, client: SlskdClient, format_pref: str = "any", min_bitrate: int = 0,
        allowed_formats: list[str] | None = None,
    ) -> None:
        self.client = client
        self._filters = (format_pref, min_bitrate, allowed_formats)

    def find(self, track: Track) -> tuple[dict | None, str | None]:
        return downloader._safe_best_match(track, self.client, *self._filters)

    def fetch(self, candidate: dict, on_progress: ProgressFn = None) -> None:
        self.client.queue_download(candidate["username"], candidate["filename"], candidate["size"])


class SoundCloudSource:
    def __init__(self, settings: Settings, dest_dir: Path, playlist_name: str | None = None) -> None:
        self._downloader = SoundCloudDownloader(settings)
        self._dest = dest_dir
        self._playlist = playlist_name

    def find(self, track: Track) -> tuple[dict | None, str | None]:
        results = self._downloader.search(f"{track.primary_artist} {track.title}")
        return (results[0] if results else None), None

    def fetch(self, candidate: dict, on_progress: ProgressFn = None) -> None:
        self._downloader.download(
            candidate["url"], self._dest, playlist_name=self._playlist, on_progress=on_progress
        )


def acquire(
    tracks: list[Track],
    *,
    soulseek: Acquirer | None = None,
    soundcloud: Acquirer | None = None,
    on_progress: ProgressFn = None,
) -> dict[str, int]:
    """Get each track from Soulseek and/or SoundCloud (SoundCloud as fallback when both).

    Returns {"queued", "skipped", "sc_downloaded"}.
    """
    total = len(tracks)
    counts = {"queued": 0, "skipped": 0, "sc_downloaded": 0}

    def emit(event: dict) -> None:
        if on_progress:
            on_progress(event)

    def report(done: int, track: Track, status: str, **extra) -> None:
        label = f"{track.primary_artist} {track.title}".strip()
        emit({"stage": "auto", "done": done, "total": total, "track": label,
              "status": status, **extra})

    # Soulseek searches are slow network round-trips, so they run in parallel up front.
    found: list[tuple[dict | None, str | None]] = [(None, None)] * total
    if soulseek:
        with ThreadPoolExecutor(max_workers=_SEARCH_WORKERS) as pool:
            futures = {pool.submit(soulseek.find, t): i for i, t in enumerate(tracks)}
            for done, future in enumerate(as_completed(futures), 1):
                index = futures[future]
                found[index] = future.result()
                report(done, tracks[index], "searching")

    for number, track in enumerate(tracks, 1):
        best, error = found[number - 1]
        source, counter, status = soulseek, "queued", "queued"
        try:
            if soundcloud and best is None:
                source, counter, status = soundcloud, "sc_downloaded", "downloaded"
                if soulseek:
                    logger.info("SoundCloud fallback: %s", track)
                report(number, track, "sc_fallback" if soulseek else "searching_sc")
                best, error = soundcloud.find(track)
            if best is None:
                counts["skipped"] += 1
                report(number, track, "error" if error else "skipped", error=error, playlist_track=str(track))
                continue
            source.fetch(best, on_progress)
        except Exception as exc:
            counts["skipped"] += 1
            report(number, track, "error", error=str(exc), playlist_track=str(track), queue_failed=True)
            continue
        counts[counter] += 1
        report(number, track, status, candidate=best)

    return counts


def format_choice(allowed_formats: list[str] | None, default: str) -> tuple[str, list[str] | None]:
    """Return (preferred format, allowed formats in quality order or None for any)."""
    if not allowed_formats:
        return default, None
    allowed = [f for f in _FORMAT_ORDER if f in allowed_formats]
    return (allowed[0] if allowed else default), allowed


def search_soulseek(client: SlskdClient, query: str) -> list[dict]:
    """Manual search: ranked files, each with a short display name."""
    files = downloader._flatten_results(client.search(query))
    for f in files:
        f["display"] = f["filename"].split("\\")[-1].split("/")[-1]
    return files


def search_soundcloud(settings: Settings, query: str) -> list[dict]:
    return SoundCloudDownloader(settings).search(query)


def download_soundcloud(
    settings: Settings, url: str, dest_dir: Path, playlist_name: str | None = None,
    on_progress: ProgressFn = None,
) -> Path:
    return SoundCloudDownloader(settings).download(
        url, dest_dir, playlist_name=playlist_name, on_progress=on_progress
    )


def resolve_dest(raw: str, settings: Settings) -> Path:
    """Destination for a manual download. Must be inside the home directory."""
    dest = Path(raw).expanduser() if raw else settings.slskd_downloads_dir
    try:
        dest.resolve().relative_to(Path.home())
    except ValueError:
        raise ValueError("dest_dir must be within your home directory.") from None
    return dest
