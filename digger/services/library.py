"""Browse, search and export the indexed library."""

from __future__ import annotations

from pathlib import Path

from digger.config import Settings
from digger.domain.local import LocalTrack
from digger.export.library import to_text, write_file
from digger.storage.tracks import all_tracks, duplicate_tracks, get_last_scanned


def tracks(settings: Settings, include_duplicates: bool = False) -> list[LocalTrack]:
    return all_tracks(settings.db_path, primary_only=not include_duplicates)


def duplicates(settings: Settings) -> list[LocalTrack]:
    return duplicate_tracks(settings.db_path)


def status(settings: Settings) -> tuple[int, float | None]:
    """Return (number of tracks, time of the last scan)."""
    try:
        count = len(all_tracks(settings.db_path))
    except Exception:
        count = 0
    return count, get_last_scanned(settings.db_path)


def _sorted(settings: Settings) -> list[LocalTrack]:
    found = all_tracks(settings.db_path, primary_only=False)
    found.sort(key=lambda t: (t.artist.lower(), t.title.lower()))
    return found


def search(settings: Settings, query: str, limit: int, offset: int) -> tuple[int, list[LocalTrack]]:
    """Return (total matches, one page of them)."""
    found = _sorted(settings)
    if query:
        q = query.lower()
        found = [t for t in found
                 if q in t.title.lower() or q in t.artist.lower()
                 or q in t.album.lower() or q in str(t.path).lower()]
    return len(found), found[offset: offset + limit]


def export_text(settings: Settings) -> str:
    return to_text(_sorted(settings))


def export_file(found: list[LocalTrack], out: Path, fmt: str) -> None:
    write_file(found, out, fmt)
