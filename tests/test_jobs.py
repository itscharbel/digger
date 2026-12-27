"""Jobs and their progress events survive a page refresh and a server restart."""

import json
import threading

from fastapi.testclient import TestClient

from digger.config import Settings
from digger.jobs.runner import JobRunner
from digger.web.app import create_app


def _events(runner, job_id):
    return [data for _, data in runner.follow(job_id)]


def test_finished_job_keeps_its_events_and_result_after_restart(tmp_path):
    db = tmp_path / "index.db"

    def target(on_progress):
        on_progress({"stage": "scan", "done": 1})
        return {"added": 1}

    first = JobRunner(db)
    job_id = first.start("scan", target)
    seen = _events(first, job_id)

    again = JobRunner(db)
    again.recover()
    assert _events(again, job_id) == seen
    assert seen[-1] == {"stage": "done", "result": {"added": 1}, "error": None}
    assert again.get(job_id)["status"] == "done"


def test_running_job_is_interrupted_by_a_restart(tmp_path):
    db = tmp_path / "index.db"
    release = threading.Event()
    job_id = JobRunner(db).start("match", lambda on_progress: release.wait(5))

    restarted = JobRunner(db)
    restarted.recover()
    try:
        assert restarted.get(job_id)["status"] == "interrupted"
        assert "restarted" in _events(restarted, job_id)[-1]["error"]
    finally:
        release.set()


def test_failure_is_recorded(tmp_path):
    def target(on_progress):
        raise RuntimeError("boom")

    runner = JobRunner(tmp_path / "index.db")
    job_id = runner.start("scan", target)
    assert [e["stage"] for e in _events(runner, job_id)] == ["error", "done"]
    assert runner.get(job_id)["status"] == "error"


def test_follow_resumes_after_the_last_seen_event(tmp_path):
    runner = JobRunner(tmp_path / "index.db")
    job_id = runner.start("scan", lambda p: p({"stage": "scan"}))
    numbers = [seq for seq, _ in runner.follow(job_id)]
    assert [seq for seq, _ in runner.follow(job_id, after=numbers[0])] == numbers[1:]


def test_web_scan_of_real_files_stores_progress(tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    for n in range(3):
        (music / f"track{n}.mp3").write_bytes(b"x")
    s = Settings()
    s.db_path = tmp_path / "index.db"
    s.library_dirs = [music]

    with TestClient(create_app(s), base_url="http://127.0.0.1") as client:
        job_id = client.post("/api/scan").json()["job_id"]
        with client.stream("GET", f"/api/events/{job_id}") as r:
            events = [json.loads(x[6:]) for x in r.iter_lines() if x.startswith("data: ")]
        assert events[-1]["error"] is None and events[-1]["result"]["added"] == 3
        assert [e["done"] for e in events if e["stage"] == "scan"] == [1, 2, 3]
        assert client.get("/api/jobs/running").json() == {"jobs": []}
