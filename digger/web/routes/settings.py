from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter

from digger.services import settings as prefs
from digger.web.context import Context
from digger.web.schemas import SettingsUpdate


def _env_path() -> Path:
    return Path.cwd() / ".env"


def router(ctx: Context) -> APIRouter:
    api = APIRouter()

    @api.get("/api/settings")
    def get_settings():
        return prefs.view(ctx.settings)

    @api.post("/api/settings")
    def update_settings(body: SettingsUpdate):
        prefs.update(ctx.settings, body.model_dump(exclude_none=True), _env_path())
        ctx.forget_slskd()
        return {"ok": True}

    return api
