"""Stream a job's stored events to the browser."""

from __future__ import annotations

import json

from fastapi.responses import StreamingResponse

from digger.jobs.runner import JobRunner


def sse(runner: JobRunner, job_id: str, after: int = 0) -> StreamingResponse:
    def stream():
        for number, event in runner.follow(job_id, after):
            yield f"id: {number}\ndata: {json.dumps(event)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")
