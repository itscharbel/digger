import sqlite3
from pathlib import Path

import pytest

from digger.domain.local import LocalTrack
from digger.storage.db import connect
from digger.storage.decisions import load_decisions, save_decision
from digger.storage.tracks import all_tracks, duplicate_tracks, get_last_scanned, sync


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


def test_files_of_clearly_different_length_are_not_duplicates(tmp_path):
    db = tmp_path / "index.db"
    sync(db, iter([
        _track("/m/short.flac", "Zap (Original Mix) (Dirty) 148", "Leopard77", duration=175.0),
        _track("/m/full.mp3", "Zap (Original Mix)", "Leopard77", duration=227.0),
        _track("/m/copy.ogg", "Zap", "Leopard77", duration=228.0),
        _track("/m/unknown.ogg", "Zap", "Leopard77", duration=0.0),
    ]))
    assert {t.path.name for t in duplicate_tracks(db)} == {"copy.ogg", "unknown.ogg"}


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
    conn = connect(db)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(tracks)")}
    conn.close()
    assert "duration" in cols
    assert all_tracks(db)[0].duration == 0.0


def test_isrc_round_trip(tmp_path):
    db = tmp_path / "index.db"
    track = _track("/m/a.flac", "A", "X")
    track.isrc = "USUM70900001"
    sync(db, iter([track]))
    assert all_tracks(db)[0].isrc == "USUM70900001"


def test_upgrade_keeps_rows_and_rereads_tags_on_next_scan(tmp_path):
    """Rows from before the ISRC column must pick it up although the file is unchanged."""
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        "CREATE TABLE tracks (path TEXT PRIMARY KEY, title TEXT NOT NULL, "
        "artist TEXT NOT NULL, album TEXT NOT NULL, mtime REAL NOT NULL, "
        "duration REAL NOT NULL DEFAULT 0, duplicate INTEGER NOT NULL DEFAULT 0);"
        "INSERT INTO tracks VALUES ('/m/o.flac', 'Strobe', 'X', '', 1.0, 5.0, 0);"
        "INSERT INTO tracks VALUES ('/m/r.mp3', 'Strobe (Y Remix)', 'X', '', 1.0, 5.0, 1);"
    )
    conn.close()

    # The remix was wrongly hidden by the old dedup: visible again without a rescan.
    assert len(all_tracks(db)) == 2

    rescanned = _track("/m/o.flac", "Strobe", "X", mtime=1.0)
    rescanned.isrc = "USUM70900001"
    sync(db, iter([rescanned]))
    assert all_tracks(db)[0].isrc == "USUM70900001"


def test_decisions_survive_a_rescan(tmp_path):
    db = tmp_path / "index.db"
    save_decision(db, "uri:1", "/m/a.mp3", accepted=True)
    save_decision(db, "uri:1", "/m/b.mp3", accepted=False)
    sync(db, iter([]))
    assert load_decisions(db) == {"uri:1": {"/m/a.mp3": True, "/m/b.mp3": False}}


def test_accepting_another_file_replaces_the_first(tmp_path):
    db = tmp_path / "index.db"
    save_decision(db, "uri:1", "/m/a.mp3", accepted=True)
    save_decision(db, "uri:1", "/m/b.mp3", accepted=True)
    assert load_decisions(db) == {"uri:1": {"/m/b.mp3": True}}


def test_changing_your_mind_overwrites(tmp_path):
    db = tmp_path / "index.db"
    save_decision(db, "uri:1", "/m/a.mp3", accepted=True)
    save_decision(db, "uri:1", "/m/a.mp3", accepted=False)
    assert load_decisions(db) == {"uri:1": {"/m/a.mp3": False}}


def test_decision_needs_a_track_uri(tmp_path):
    """Tracks without a uri would all share one decision."""
    with pytest.raises(ValueError):
        save_decision(tmp_path / "index.db", "", "/m/a.mp3", accepted=True)
