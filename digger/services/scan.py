from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from digger.analysis.tags import read_tags
from digger.config import Settings
from digger.domain.local import LocalTrack
from digger.storage.tracks import get_last_scanned, sync

log = logging.getLogger(__name__)

ProgressFn = Callable[[dict], None] | None
ConfirmFn = Callable[[str, bool], bool] | None

DEFAULT_MAX_AGE = 60  # minutes

AUDIO_EXTENSIONS = {".mp3", ".flac", ".ogg", ".m4a", ".wav", ".aiff", ".aif"}


def _parse_stem(stem: str) -> tuple[str, str]:
    """Return (title, artist). Uses the full stem as title; artist left blank.

    Splitting on ' - ' is too fragile for real-world filenames like
    '01 - Radiohead - Creep' — a wrong artist hurts matching more than none.
    """
    return stem.strip(), ""


def scan_dirs(
    dirs: list[Path],
    on_progress: Callable[[int, int], None] | None = None,
) -> Iterator[LocalTrack]:
    paths = []
    for d in dirs:
        if not d.exists():
            continue
        for root, _, files in os.walk(d):
            for fname in files:
                p = Path(root) / fname
                if p.suffix.lower() in AUDIO_EXTENSIONS:
                    paths.append(p)

    total = len(paths)
    for done, path in enumerate(paths, 1):
        try:
            mtime = path.stat().st_mtime
        except (FileNotFoundError, OSError) as exc:
            log.warning("Skipping %s: %s", path, exc)
            if on_progress:
                on_progress(done, total)
            continue
        title, artist, album, duration, isrc = read_tags(path)
        if not title:
            title, artist = _parse_stem(path.stem)
        if on_progress:
            on_progress(done, total)
        yield LocalTrack(
            path=path, title=title, artist=artist, album=album, mtime=mtime, duration=duration,
            isrc=isrc,
        )


def _emit(on_progress: ProgressFn, **event) -> None:
    if on_progress:
        on_progress(event)


def scan_library(
    settings: Settings,
    dirs: list[Path] | None = None,
    *,
    on_progress: ProgressFn = None,
) -> dict[str, int]:
    """Scan directories and sync the index. Returns added/updated/removed counts."""
    targets = list(dirs) if dirs else settings.library_dirs
    if not targets:
        raise ValueError("No directories to scan. Pass dirs or set LIBRARY_DIRS.")

    def _file_progress(done: int, total: int) -> None:
        _emit(on_progress, stage="scan", done=done, total=total)

    tracks = scan_dirs(targets, on_progress=_file_progress)
    stats = sync(settings.db_path, tracks)
    _emit(on_progress, stage="scan_done", **stats)
    return stats


def smart_scan(
    settings: Settings,
    *,
    skip: bool = False,
    force: bool = False,
    max_age_minutes: int = DEFAULT_MAX_AGE,
    confirm: ConfirmFn = None,
    on_progress: ProgressFn = None,
) -> bool:
    """Run an incremental scan with age-aware prompting. Returns True if it scanned."""
    if skip and force:
        raise ValueError("skip and force are mutually exclusive.")
    if skip or not settings.library_dirs:
        return False

    def _run() -> bool:
        scan_library(settings, on_progress=on_progress)
        return True

    last = get_last_scanned(settings.db_path)
    if last is None:
        _emit(on_progress, stage="scan_initial")
        return _run()
    if force:
        return _run()

    age_minutes = (time.time() - last) / 60
    age_str = f"{age_minutes:.0f} minute{'s' if age_minutes != 1 else ''}"
    default = age_minutes >= max_age_minutes
    prompt = f"Index last updated {age_str} ago. Rescan?"

    decided = confirm(prompt, default) if confirm else default
    if not decided:
        return False
    return _run()
