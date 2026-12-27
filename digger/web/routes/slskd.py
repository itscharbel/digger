"""Start and stop the managed slskd engine."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from digger.config import ConfigError
from digger.web.context import Context


def router(ctx: Context) -> APIRouter:
    api = APIRouter()
    settings = ctx.settings

    @api.get("/api/slskd/status")
    def slskd_status():
        return {**ctx.manager.status(), "managed_enabled": settings.slskd_managed}

    @api.post("/api/slskd/start")
    def slskd_start():
        try:
            settings.validate_soulseek()
        except ConfigError as exc:
            raise HTTPException(400, str(exc)) from exc

        def target(on_progress):
            return ctx.manager.start(on_progress=on_progress)

        return {"job_id": ctx.jobs.start("engine", target)}

    @api.post("/api/slskd/stop")
    def slskd_stop():
        ctx.manager.stop()
        ctx.forget_slskd()
        return {"ok": True}

    return api
