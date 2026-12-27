"""Tidy completed downloads into Artist/Album/ folders."""

from __future__ import annotations

import logging
import shutil
import threading
from pathlib import Path

from digger.acquire.soundcloud import _safe_name
from digger.config import Settings

logger = logging.getLogger(__name__)

_AUDIO_EXTS = {".flac", ".wav", ".mp3", ".m4a", ".ogg"}


class DownloadOrganizer:
    """Watches the downloads directory and moves completed files into Artist/Album/ folders."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._active_batches: set[str] = set()
        self._lock = threading.Lock()

    def maybe_start(self, batch_id: str) -> None:
        """Start a background organizer thread for this batch if not already running."""
        if not self._settings.download_organize:
            return
        with self._lock:
            if batch_id in self._active_batches:
                return
            self._active_batches.add(batch_id)
        threading.Thread(target=self._run, args=(batch_id,), daemon=True).start()

    def _run(self, batch_id: str) -> None:
        import time
        seen: set[Path] = set()
        deadline = time.monotonic() + 600  # watch for up to 10 minutes per batch
        while time.monotonic() < deadline:
            time.sleep(5)
            try:
                self._sweep(seen)
            except Exception as exc:
                logger.warning("Organizer sweep error (batch %s): %s", batch_id, exc)
        with self._lock:
            self._active_batches.discard(batch_id)

    def _sweep(self, seen: set[Path]) -> None:
        dl_dir = self._settings.slskd_downloads_dir
        if not dl_dir.exists():
            return
        for f in dl_dir.rglob("*"):
            if f.suffix.lower() not in _AUDIO_EXTS or not f.is_file():
                continue
            if f in seen:
                continue
            seen.add(f)
            self._organize(f)

    def _organize(self, path: Path) -> None:
        try:
            from mutagen import File as MutagenFile
            audio = MutagenFile(path, easy=True)
            if audio is None:
                return
            tags = audio.tags or {}
            artist = (tags.get("artist") or tags.get("albumartist") or ["Unknown Artist"])[0]
            album = (tags.get("album") or [""])[0]
            artist_dir = self._settings.slskd_downloads_dir / _safe_name(str(artist))
            dest_dir = artist_dir / _safe_name(str(album)) if album else artist_dir
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / path.name
            if dest == path or dest.exists():
                return
            shutil.move(str(path), str(dest))
            logger.info("Organized: %s → %s", path.name, dest.relative_to(self._settings.slskd_downloads_dir))
        except Exception as exc:
            logger.warning("Failed to organize %s: %s", path.name, exc)
