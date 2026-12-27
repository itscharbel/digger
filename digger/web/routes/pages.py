from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

from digger.services import library, spotify_auth
from digger.web.context import Context

STATIC = Path(__file__).parent.parent / "static"


def router(ctx: Context) -> APIRouter:
    api = APIRouter()
    settings = ctx.settings

    @api.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @api.get("/api/status")
    def status():
        count, last_scanned = library.status(settings)
        return {
            "library_count": count,
            "last_scanned": last_scanned,
            "library_dirs": [str(p) for p in settings.library_dirs],
            "spotify_connected": spotify_auth.is_authenticated(settings),
            "has_spotify_creds": bool(settings.client_id and settings.client_secret),
            "sc_connected": bool(settings.sc_oauth_token or settings.sc_cookies_file),
            "slskd_url": settings.slskd_url,
            "match_threshold": settings.match_threshold,
        }

    return api
