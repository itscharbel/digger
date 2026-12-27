from __future__ import annotations

import sqlite3
from pathlib import Path

from digger.domain.local import DURATION_TOLERANCE_S, FORMAT_RANK
from digger.text.normalizer import track_key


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
    recompute_duplicates(conn)


def _v3_jobs(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE jobs (id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, "
        "result TEXT, error TEXT, created REAL NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE job_events (job_id TEXT NOT NULL, seq INTEGER NOT NULL, "
        "data TEXT NOT NULL, PRIMARY KEY (job_id, seq))"
    )


# Append only. PRAGMA user_version holds how many of these a database has had.
_MIGRATIONS = [_v1_base_schema, _v2_isrc_and_decisions, _v3_jobs]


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


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    _migrate(conn)
    return conn


def _rank_for_path(path: str) -> int:
    return FORMAT_RANK.get(Path(path).suffix.lower(), 0)


def recompute_duplicates(conn: sqlite3.Connection) -> None:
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
