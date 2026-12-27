from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Track:
    title: str
    artists: tuple[str, ...]
    album: str
    duration_ms: int
    uri: str
    source: str = ""
    isrc: str = ""
    version: str = ""  # e.g. "Dimension Remix"; title keeps the full original text

    @property
    def primary_artist(self) -> str:
        return self.artists[0] if self.artists else ""

    def __str__(self) -> str:
        artists = ", ".join(self.artists)
        return f"{artists} — {self.title}"
