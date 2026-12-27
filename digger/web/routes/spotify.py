"""Spotify OAuth, handled on the web server's own URL."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from digger.services import spotify_auth
from digger.web.context import Context


def _callback_url(request: Request) -> str:
    return str(request.base_url).rstrip("/") + "/api/spotify/callback"


def router(ctx: Context) -> APIRouter:
    api = APIRouter()
    settings = ctx.settings

    @api.get("/api/spotify/login")
    def spotify_login(request: Request):
        if not (settings.client_id and settings.client_secret):
            raise HTTPException(400, "Set your Spotify client ID and secret in Settings first.")
        oauth = spotify_auth.build_oauth(
            settings, redirect_uri=_callback_url(request), open_browser=False)
        return RedirectResponse(oauth.get_authorize_url())

    @api.get("/api/spotify/callback")
    def spotify_callback(request: Request, code: str | None = None, error: str | None = None):
        if error or not code:
            return RedirectResponse("/?spotify=error")
        oauth = spotify_auth.build_oauth(
            settings, redirect_uri=_callback_url(request), open_browser=False)
        try:
            oauth.get_access_token(code, as_dict=False)
        except Exception:
            return RedirectResponse("/?spotify=error")
        return RedirectResponse("/?spotify=ok")

    @api.get("/api/spotify/redirect-uri")
    def spotify_redirect_uri(request: Request):
        return {"redirect_uri": _callback_url(request)}

    return api
