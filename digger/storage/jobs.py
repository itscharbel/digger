"""Jobs and their progress events."""

from __future__ import annotations

import json
import time
from pathlib import Path

from digger.storage.db import connect

_KEEP = 50  # older jobs are dropped


def create(db_path: Path, job_id: str, kind: str) -> None:
    conn = connect(db_path)
    with conn:
        conn.execute(
            "INSERT INTO jobs (id, kind, status, created) VALUES (?,?,'running',?)",
            (job_id, kind, time.time()),
        )
        conn.execute(
            "DELETE FROM jobs WHERE status != 'running' AND id NOT IN "
            "(SELECT id FROM jobs ORDER BY created DESC LIMIT ?)", (_KEEP,)
        )
        conn.execute("DELETE FROM job_events WHERE job_id NOT IN (SELECT id FROM jobs)")
    conn.close()


def _append(conn, job_id: str, event: dict) -> None:
    conn.execute(
        "INSERT INTO job_events (job_id, seq, data) "
        "SELECT ?, COALESCE(MAX(seq), 0) + 1, ? FROM job_events WHERE job_id = ?",
        (job_id, json.dumps(event), job_id),
    )


def add_event(db_path: Path, job_id: str, event: dict) -> None:
    conn = connect(db_path)
    with conn:
        _append(conn, job_id, event)
    conn.close()


def finish(db_path: Path, job_id: str, status: str, result=None, error: str | None = None) -> None:
    """Record the outcome and the closing "done" event together."""
    conn = connect(db_path)
    with conn:
        conn.execute(
            "UPDATE jobs SET status = ?, result = ?, error = ? WHERE id = ?",
            (status, json.dumps(result), error, job_id),
        )
        _append(conn, job_id, {"stage": "done", "result": result, "error": error})
    conn.close()


def get(db_path: Path, job_id: str) -> dict | None:
    conn = connect(db_path)
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    conn.close()
    if row is None:
        return None
    return {**dict(row), "result": json.loads(row["result"] or "null")}


def events_after(db_path: Path, job_id: str, seq: int) -> list[tuple[int, dict]]:
    conn = connect(db_path)
    rows = conn.execute(
        "SELECT seq, data FROM job_events WHERE job_id = ? AND seq > ? ORDER BY seq", (job_id, seq)
    ).fetchall()
    conn.close()
    return [(r["seq"], json.loads(r["data"])) for r in rows]


def running(db_path: Path) -> list[dict]:
    conn = connect(db_path)
    rows = conn.execute(
        "SELECT id, kind FROM jobs WHERE status = 'running' ORDER BY created"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]
