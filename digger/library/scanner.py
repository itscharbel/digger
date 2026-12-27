from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterator
from pathlib import Path

from mutagen import File as MutagenFile
from tqdm import tqdm

from digger.library.models import LocalTrack

log = logging.getLogger(__name__)

AUDIO_EXTENSIONS = {".mp3", ".flac", ".ogg", ".m4a", ".wav", ".aiff", ".aif"}


def _read_tags(path: Path) -> tuple[str, str, str, float, str]:
    """Return (title, artist, album, duration_s, isrc) from mutagen, zeros on failure."""
    try:
        tags = MutagenFile(path, easy=True)
        if tags is None:
            return "", "", "", 0.0, ""

        def first(name: str, id3_frame: str) -> str:
            # mutagen has no "easy" names for WAV and AIFF: those expose raw ID3 frames.
            values = tags.get(name) or tags.get(id3_frame) or [""]
            return str(values[0]).strip()

        title = first("title", "TIT2")
        artist = first("artist", "TPE1")
        album = first("album", "TALB")
        info = getattr(tags, "info", None)
        duration = float(getattr(info, "length", 0.0) or 0.0)
        isrc = first("isrc", "TSRC")
        return title, artist, album, duration, isrc
    except Exception:
        return "", "", "", 0.0, ""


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
        title, artist, album, duration, isrc = _read_tags(path)
        if not title:
            title, artist = _parse_stem(path.stem)
        if on_progress:
            on_progress(done, total)
        yield LocalTrack(
            path=path, title=title, artist=artist, album=album, mtime=mtime, duration=duration,
            isrc=isrc,
        )
