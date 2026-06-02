from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path

from digger.library.models import FORMAT_RANK, LocalTrack
from digger.matcher.normalizer import normalize

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    path      TEXT PRIMARY KEY,
    title     TEXT NOT NULL,
    artist    TEXT NOT NULL,
    album     TEXT NOT NULL,
    mtime     REAL NOT NULL,
    duration  REAL NOT NULL DEFAULT 0,
    duplicate INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS metadata (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after the original schema to pre-existing DBs."""
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(tracks)")}
    if "duration" not in cols:
        conn.execute("ALTER TABLE tracks ADD COLUMN duration REAL NOT NULL DEFAULT 0")


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)
    _migrate(conn)
    return conn


def _rank_for_path(path: str) -> int:
    return FORMAT_RANK.get(Path(path).suffix.lower(), 0)


def _recompute_duplicates(conn: sqlite3.Connection) -> None:
    """Mark lower-quality duplicates within groups sharing (norm_title, norm_artist)."""
    rows = conn.execute("SELECT path, title, artist FROM tracks").fetchall()

    # group by normalized key → list of (rank, path)
    groups: dict[tuple[str, str], list[tuple[int, str]]] = {}
    for row in rows:
        key = (normalize(row["title"]), normalize(row["artist"]))
        groups.setdefault(key, []).append((_rank_for_path(row["path"]), row["path"]))

    conn.execute("UPDATE tracks SET duplicate = 0")
    for members in groups.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda x: x[0], reverse=True)  # best rank first
        for _, path in members[1:]:
            conn.execute("UPDATE tracks SET duplicate = 1 WHERE path = ?", (path,))


def sync(db_path: Path, tracks: Iterator[LocalTrack], show_progress: bool = True) -> dict[str, int]:
    """Incrementally update the index. Returns counts of added/updated/removed rows."""
    conn = _connect(db_path)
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
                "INSERT INTO tracks (path, title, artist, album, mtime, duration) "
                "VALUES (?,?,?,?,?,?)",
                (key, track.title, track.artist, track.album, track.mtime, track.duration),
            )
            stats["added"] += 1
        elif existing[key] != track.mtime:
            conn.execute(
                "UPDATE tracks SET title=?, artist=?, album=?, mtime=?, duration=? WHERE path=?",
                (track.title, track.artist, track.album, track.mtime, track.duration, key),
            )
            stats["updated"] += 1

    removed_paths = set(existing) - seen
    for path in removed_paths:
        conn.execute("DELETE FROM tracks WHERE path = ?", (path,))
        stats["removed"] += 1

    _recompute_duplicates(conn)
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
        conn = _connect(db_path)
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
    )


def all_tracks(db_path: Path, primary_only: bool = True) -> list[LocalTrack]:
    conn = _connect(db_path)
    query = "SELECT * FROM tracks"
    if primary_only:
        query += " WHERE duplicate = 0"
    rows = conn.execute(query).fetchall()
    conn.close()
    return [_row_to_track(r) for r in rows]


def duplicate_tracks(db_path: Path) -> list[LocalTrack]:
    conn = _connect(db_path)
    rows = conn.execute("SELECT * FROM tracks WHERE duplicate = 1").fetchall()
    conn.close()
    return [_row_to_track(r) for r in rows]
