from __future__ import annotations

from pathlib import Path

from digger.storage.db import connect


def save_decision(db_path: Path, track_uri: str, path: str | Path, *, accepted: bool) -> None:
    """Remember that a file is (or is not) the given playlist track."""
    if not track_uri:
        raise ValueError("A decision needs a track uri.")
    conn = connect(db_path)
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
    conn = connect(db_path)
    decisions: dict[str, dict[str, bool]] = {}
    for row in conn.execute("SELECT track_uri, path, accepted FROM decisions"):
        decisions.setdefault(row["track_uri"], {})[row["path"]] = bool(row["accepted"])
    conn.close()
    return decisions
