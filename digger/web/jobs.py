"""Background jobs whose progress the browser follows over Server-Sent Events."""

from __future__ import annotations

import json
import queue
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi.responses import StreamingResponse


@dataclass
class Job:
    id: str
    queue: queue.Queue[dict | None] = field(default_factory=queue.Queue)
    result: Any = None
    error: str | None = None


class JobRegistry:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}

    def start(self, target: Callable[[Callable[[dict], None]], Any]) -> Job:
        job = Job(id=uuid.uuid4().hex)
        self._jobs[job.id] = job

        def _run() -> None:
            def on_progress(event: dict) -> None:
                job.queue.put(event)

            try:
                job.result = target(on_progress)
            except Exception as exc:  # surfaced to the client as an error event
                job.error = str(exc)
                job.queue.put({"stage": "error", "message": str(exc)})
            finally:
                job.queue.put({"stage": "done", "result": job.result, "error": job.error})
                job.queue.put(None)  # stream sentinel

        threading.Thread(target=_run, daemon=True).start()
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)


def sse(job: Job) -> StreamingResponse:
    def stream():
        while True:
            event = job.queue.get()
            if event is None:
                break
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")
