from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SpotifyTrack:
    title: str
    artists: tuple[str, ...]
    album: str
    duration_ms: int
    uri: str

    @property
    def primary_artist(self) -> str:
        return self.artists[0] if self.artists else ""

    def __str__(self) -> str:
        artists = ", ".join(self.artists)
        return f"{artists} — {self.title}"
