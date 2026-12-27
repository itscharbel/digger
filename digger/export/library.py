"""Render the library index as text, CSV or JSON."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from digger.domain.local import LocalTrack

_FIELDS = ["title", "artist", "album", "format", "path"]


def to_text(tracks: list[LocalTrack]) -> str:
    lines = [f"# digger library — {len(tracks)} tracks", ""]
    for t in tracks:
        label = f"{t.artist} — {t.title}" if t.artist else t.title
        if t.album:
            label += f" [{t.album}]"
        if t.duplicate:
            label += " (duplicate)"
        lines += [label, f"  {t.path}", ""]
    return "\n".join(lines)


def write_file(tracks: list[LocalTrack], out: Path, fmt: str) -> None:
    """Write tracks to ``out`` as "csv" or "json"."""
    rows = [
        {
            "title": t.title,
            "artist": t.artist,
            "album": t.album,
            "format": t.path.suffix.lstrip(".").lower(),
            "path": str(t.path),
        }
        for t in tracks
    ]
    with out.open("w", newline="" if fmt == "csv" else None, encoding="utf-8") as f:
        if fmt == "csv":
            writer = csv.DictWriter(f, fieldnames=_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        else:
            json.dump(rows, f, indent=2, ensure_ascii=False)
