from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path

from digger.domain.local import LocalTrack
from digger.storage.db import connect, recompute_duplicates


def sync(db_path: Path, tracks: Iterator[LocalTrack], show_progress: bool = True) -> dict[str, int]:
    """Incrementally update the index. Returns counts of added/updated/removed rows."""
    tracks = list(tracks)  # read all tags before taking the write lock
    conn = connect(db_path)
    stats = {"added": 0, "updated": 0, "removed": 0}

    existing: dict[str, float] = {
        row["path"]: row["mtime"]
        for row in conn.execute("SELECT path, mtime FROM tracks")
    }
    seen: set[str] = set()

    for track in tracks:
        key = str(track.path)
        seen.add(key)
        if key not in existing:
            conn.execute(
                "INSERT INTO tracks (path, title, artist, album, mtime, duration, isrc) "
                "VALUES (?,?,?,?,?,?,?)",
                (key, track.title, track.artist, track.album, track.mtime, track.duration,
                 track.isrc),
            )
            stats["added"] += 1
        elif existing[key] != track.mtime:
            conn.execute(
                "UPDATE tracks SET title=?, artist=?, album=?, mtime=?, duration=?, isrc=? "
                "WHERE path=?",
                (track.title, track.artist, track.album, track.mtime, track.duration,
                 track.isrc, key),
            )
            stats["updated"] += 1

    removed_paths = set(existing) - seen
    for path in removed_paths:
        conn.execute("DELETE FROM tracks WHERE path = ?", (path,))
        stats["removed"] += 1

    recompute_duplicates(conn)
    conn.execute(
        "INSERT OR REPLACE INTO metadata (key, value) VALUES ('last_scanned', ?)",
        (str(time.time()),),
    )
    conn.commit()
    conn.close()
    return stats


def get_last_scanned(db_path: Path) -> float | None:
    """Return the Unix timestamp of the last sync, or None if never synced."""
    if not db_path.exists():
        return None
    try:
        conn = connect(db_path)
        row = conn.execute(
            "SELECT value FROM metadata WHERE key = 'last_scanned'"
        ).fetchone()
        conn.close()
        return float(row["value"]) if row else None
    except Exception:
        return None


def _row_to_track(r: sqlite3.Row) -> LocalTrack:
    return LocalTrack(
        path=Path(r["path"]),
        title=r["title"],
        artist=r["artist"],
        album=r["album"],
        mtime=r["mtime"],
        duration=r["duration"],
        duplicate=bool(r["duplicate"]),
        isrc=r["isrc"],
    )


def all_tracks(db_path: Path, primary_only: bool = True) -> list[LocalTrack]:
    conn = connect(db_path)
    query = "SELECT * FROM tracks"
    if primary_only:
        query += " WHERE duplicate = 0"
    rows = conn.execute(query).fetchall()
    conn.close()
    return [_row_to_track(r) for r in rows]


def duplicate_tracks(db_path: Path) -> list[LocalTrack]:
    conn = connect(db_path)
    rows = conn.execute("SELECT * FROM tracks WHERE duplicate = 1").fetchall()
    conn.close()
    return [_row_to_track(r) for r in rows]
