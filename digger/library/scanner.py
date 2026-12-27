from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterator
from pathlib import Path

from tqdm import tqdm

from digger.analysis.tags import read_tags
from digger.domain.local import LocalTrack

log = logging.getLogger(__name__)

AUDIO_EXTENSIONS = {".mp3", ".flac", ".ogg", ".m4a", ".wav", ".aiff", ".aif"}


def _parse_stem(stem: str) -> tuple[str, str]:
    """Return (title, artist). Uses the full stem as title; artist left blank.

    Splitting on ' - ' is too fragile for real-world filenames like
    '01 - Radiohead - Creep' — a wrong artist hurts matching more than none.
    """
    return stem.strip(), ""


def scan_dirs(
    dirs: list[Path],
    show_progress: bool = True,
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
    iterator = tqdm(paths, desc="Scanning", unit="file", disable=not show_progress)
    for done, path in enumerate(iterator, 1):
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
