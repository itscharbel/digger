from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# Quality rank: higher = better (used for dedup)
FORMAT_RANK: dict[str, int] = {
    ".flac": 5,
    ".wav": 4,
    ".aiff": 4,
    ".aif": 4,
    ".m4a": 3,
    ".mp3": 2,
    ".ogg": 1,
}

# Two files further apart than this (seconds) are not the same recording
DURATION_TOLERANCE_S = 20.0


@dataclass
class LocalTrack:
    path: Path
    title: str
    artist: str
    album: str
    mtime: float
    duration: float = 0.0  # seconds; 0 when unknown
    duplicate: bool = False
    isrc: str = ""

    @property
    def format_rank(self) -> int:
        return FORMAT_RANK.get(self.path.suffix.lower(), 0)

    def __str__(self) -> str:
        if self.artist:
            return f"{self.artist} — {self.title}"
        return self.title
