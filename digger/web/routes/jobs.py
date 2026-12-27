"""Starting scan and match jobs, and following any job."""

from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException

from digger.config import ConfigError
from digger.services import match as matching
from digger.services import scan as scanning
from digger.web.context import Context
from digger.web.payloads import results_payload
from digger.web.schemas import MatchRequest
from digger.web.sse import sse


def router(ctx: Context) -> APIRouter:
    api = APIRouter()
    settings = ctx.settings

    @api.post("/api/scan")
    def scan():
        if not settings.library_dirs:
            raise HTTPException(400, "No library directories configured. Set them in Settings.")

        def target(on_progress):
            return scanning.scan_library(settings, on_progress=on_progress)

        return {"job_id": ctx.jobs.start("scan", target)}

    @api.post("/api/match")
    def match(body: MatchRequest):
        playlists = tuple(body.playlists or [])
        if not playlists and not body.liked_songs:
            raise HTTPException(400, "Provide at least one playlist URL or enable liked songs.")
        if matching.needs_spotify(playlists, body.liked_songs):
            try:
                settings.validate_spotify()
            except ConfigError as exc:
                raise HTTPException(400, str(exc)) from exc
        if body.threshold is not None:
            settings.match_threshold = body.threshold

        def target(on_progress):
            tracks = matching.collect_spotify_tracks(
                settings, playlists, body.liked_songs, on_progress=on_progress
            )
            return results_payload(matching.run_match(settings, tracks, on_progress=on_progress))

        return {"job_id": ctx.jobs.start("match", target)}

    @api.get("/api/jobs/running")
    def running():
        return {"jobs": ctx.jobs.running()}

    @api.get("/api/events/{job_id}")
    def events(job_id: str, last_event_id: int = Header(0)):
        if ctx.jobs.get(job_id) is None:
            raise HTTPException(404, "Unknown job.")
        return sse(ctx.jobs, job_id, last_event_id)

    return api
