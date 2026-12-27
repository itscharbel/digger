"""What the download flow needs from any source of files."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from digger.domain.track import Track


class Acquirer(Protocol):
    def find(self, track: Track) -> tuple[dict | None, str | None]:
        """Return (candidate, error). Both None means nothing was found."""

    def fetch(self, candidate: dict, on_progress: Callable[[dict], None] | None = None) -> None:
        """Queue or download a candidate. Raises on failure."""
