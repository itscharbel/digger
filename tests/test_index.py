import sqlite3
from pathlib import Path

from digger.library.index import (
    _connect,
    all_tracks,
    duplicate_tracks,
    get_last_scanned,
    sync,
)
from digger.library.models import LocalTrack


def _track(path, title, artist, mtime=1.0, duration=0.0, album="A"):
    return LocalTrack(path=Path(path), title=title, artist=artist, album=album,
                      mtime=mtime, duration=duration)


def test_sync_add_update_remove(tmp_path):
    db = tmp_path / "index.db"

    stats = sync(db, iter([_track("/m/a.mp3", "A", "X", mtime=1.0)]))
    assert stats == {"added": 1, "updated": 0, "removed": 0}

    # Same mtime → no update; changed mtime → update.
    stats = sync(db, iter([_track("/m/a.mp3", "A", "X", mtime=1.0)]))
    assert stats["updated"] == 0
    stats = sync(db, iter([_track("/m/a.mp3", "A2", "X", mtime=2.0)]))
    assert stats["updated"] == 1

    # Missing from new scan → removed.
    stats = sync(db, iter([]))
    assert stats["removed"] == 1
    assert all_tracks(db) == []


def test_dedup_keeps_highest_format_rank(tmp_path):
    db = tmp_path / "index.db"
    sync(db, iter([
        _track("/m/song.mp3", "Song", "Artist"),
        _track("/m/song.flac", "Song", "Artist"),
    ]))
    primary = all_tracks(db, primary_only=True)
    dups = duplicate_tracks(db)
    assert len(primary) == 1 and primary[0].path.suffix == ".flac"
    assert len(dups) == 1 and dups[0].path.suffix == ".mp3"


def test_duration_round_trip(tmp_path):
    db = tmp_path / "index.db"
    sync(db, iter([_track("/m/a.flac", "A", "X", duration=212.5)]))
    assert all_tracks(db)[0].duration == 212.5


def test_get_last_scanned(tmp_path):
    db = tmp_path / "index.db"
    assert get_last_scanned(db) is None
    sync(db, iter([_track("/m/a.mp3", "A", "X")]))
    assert isinstance(get_last_scanned(db), float)


def test_migration_adds_duration_column(tmp_path):
    """A pre-existing DB without the duration column must be upgraded in place."""
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        "CREATE TABLE tracks (path TEXT PRIMARY KEY, title TEXT NOT NULL, "
        "artist TEXT NOT NULL, album TEXT NOT NULL, mtime REAL NOT NULL, "
        "duplicate INTEGER NOT NULL DEFAULT 0);"
        "CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
    )
    conn.execute(
        "INSERT INTO tracks (path, title, artist, album, mtime) VALUES (?,?,?,?,?)",
        ("/m/a.mp3", "A", "X", "Al", 1.0),
    )
    conn.commit()
    conn.close()

    # _connect runs the migration; the legacy row should now read duration 0.
    conn = _connect(db)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(tracks)")}
    conn.close()
    assert "duration" in cols
    assert all_tracks(db)[0].duration == 0.0
