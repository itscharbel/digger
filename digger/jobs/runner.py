"""Run work in background threads and keep every progress event in the database."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from digger.storage import jobs as store

_POLL_SECONDS = 0.2


class JobRunner:
    def __init__(self, db_path: Path) -> None:
        self._db = db_path
        self._changed = threading.Condition()

    def _wake(self) -> None:
        with self._changed:
            self._changed.notify_all()

    def start(self, kind: str, target: Callable[[Callable[[dict], None]], Any]) -> str:
        job_id = uuid.uuid4().hex
        store.create(self._db, job_id, kind)

        def on_progress(event: dict) -> None:
            store.add_event(self._db, job_id, event)
            self._wake()

        def run() -> None:
            try:
                store.finish(self._db, job_id, "done", result=target(on_progress))
            except Exception as exc:  # surfaced to the client as an error event
                on_progress({"stage": "error", "message": str(exc)})
                store.finish(self._db, job_id, "error", error=str(exc))
            self._wake()

        threading.Thread(target=run, daemon=True).start()
        return job_id

    def get(self, job_id: str) -> dict | None:
        return store.get(self._db, job_id)

    def running(self) -> list[dict]:
        return store.running(self._db)

    def follow(self, job_id: str, after: int = 0) -> Iterator[tuple[int, dict]]:
        """Yield (number, event) from the start, or after ``after``, until the job ends."""
        while True:
            job = store.get(self._db, job_id)
            # Status is read first: once it is final, every event is already stored.
            for number, event in store.events_after(self._db, job_id, after):
                after = number
                yield number, event
            if job is None or job["status"] != "running":
                return
            with self._changed:
                self._changed.wait(_POLL_SECONDS)

    def recover(self) -> None:
        """Call at server start: whatever still says "running" died with the last process."""
        for job in store.running(self._db):
            store.finish(self._db, job["id"], "interrupted",
                         error="Interrupted: digger was restarted.")
