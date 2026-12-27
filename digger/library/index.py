from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path

from digger.library.models import DURATION_TOLERANCE_S, FORMAT_RANK, LocalTrack
from digger.matcher.normalizer import track_key


def _v1_base_schema(conn: sqlite3.Connection) -> None:
    """The original schema. Idempotent: databases older than migrations start here too."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS tracks ("
        "path TEXT PRIMARY KEY, title TEXT NOT NULL, artist TEXT NOT NULL, "
        "album TEXT NOT NULL, mtime REAL NOT NULL, duration REAL NOT NULL DEFAULT 0, "
        "duplicate INTEGER NOT NULL DEFAULT 0)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(tracks)")}
    if "duration" not in cols:
        conn.execute("ALTER TABLE tracks ADD COLUMN duration REAL NOT NULL DEFAULT 0")


def _v2_isrc_and_decisions(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE tracks ADD COLUMN isrc TEXT NOT NULL DEFAULT ''")
    # Unchanged files are skipped by mtime; reset it so the next scan stores their ISRC.
    conn.execute("UPDATE tracks SET mtime = -1")
    conn.execute(
        "CREATE TABLE decisions ("
        "track_uri TEXT NOT NULL, path TEXT NOT NULL, accepted INTEGER NOT NULL, "
        "PRIMARY KEY (track_uri, path))"
    )
    # Dedup now respects versions: unhide remixes the old rule marked as duplicates.
    _recompute_duplicates(conn)


# Append only. PRAGMA user_version holds how many of these a database has had.
_MIGRATIONS = [_v1_base_schema, _v2_isrc_and_decisions]


def _migrate(conn: sqlite3.Connection) -> None:
    def version() -> int:
        return conn.execute("PRAGMA user_version").fetchone()[0]

    if version() >= len(_MIGRATIONS):
        return
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        # Read again under the lock: another thread may have just migrated.
        for number, migration in enumerate(_MIGRATIONS[version():], version() + 1):
            migration(conn)
            conn.execute(f"PRAGMA user_version = {number}")


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    _migrate(conn)
    return conn


def _rank_for_path(path: str) -> int:
    return FORMAT_RANK.get(Path(path).suffix.lower(), 0)


def _recompute_duplicates(conn: sqlite3.Connection) -> None:
    """Mark lower-quality copies: same title, artist and version, and about the same length."""
    groups: dict[tuple[str, str, str], list[sqlite3.Row]] = {}
    for row in conn.execute("SELECT path, title, artist, duration FROM tracks"):
        groups.setdefault(track_key(row["title"], row["artist"]), []).append(row)

    conn.execute("UPDATE tracks SET duplicate = 0")
    for members in groups.values():
        members.sort(key=lambda r: _rank_for_path(r["path"]), reverse=True)  # best first
        kept: list[float] = []  # lengths of the files that stay visible
        for row in members:
            length = row["duration"]
            if any(
                not length or not other or abs(length - other) <= DURATION_TOLERANCE_S
                for other in kept
            ):
                conn.execute("UPDATE tracks SET duplicate = 1 WHERE path = ?", (row["path"],))
            else:
                kept.append(length)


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
        isrc=r["isrc"],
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


def save_decision(db_path: Path, track_uri: str, path: str | Path, *, accepted: bool) -> None:
    """Remember that a file is (or is not) the given playlist track."""
    if not track_uri:
        raise ValueError("A decision needs a track uri.")
    conn = _connect(db_path)
    with conn:
        if accepted:  # a track has at most one confirmed file
            conn.execute(
                "DELETE FROM decisions WHERE track_uri = ? AND accepted = 1", (track_uri,)
            )
        conn.execute(
            "INSERT OR REPLACE INTO decisions (track_uri, path, accepted) VALUES (?,?,?)",
            (track_uri, str(path), int(accepted)),
        )
    conn.close()


def load_decisions(db_path: Path) -> dict[str, dict[str, bool]]:
    """Return {track uri: {file path: accepted}}."""
    conn = _connect(db_path)
    decisions: dict[str, dict[str, bool]] = {}
    for row in conn.execute("SELECT track_uri, path, accepted FROM decisions"):
        decisions.setdefault(row["track_uri"], {})[row["path"]] = bool(row["accepted"])
    conn.close()
    return decisions
