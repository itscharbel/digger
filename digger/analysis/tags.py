"""Read title, artist, album, length and ISRC from a file's tags. Never writes to it."""

from __future__ import annotations

from pathlib import Path

from mutagen import File as MutagenFile


def read_tags(path: Path) -> tuple[str, str, str, float, str]:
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
