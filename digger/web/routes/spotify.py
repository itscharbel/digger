"""Spotify OAuth, handled on the web server's own URL."""

from __future__ import annotations

import secrets

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from digger.services import spotify_auth
from digger.web.context import Context

# Ties the callback to the browser that started the login.
_STATE = "spotify_oauth_state"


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
        state = secrets.token_urlsafe(32)
        response = RedirectResponse(oauth.get_authorize_url(state=state))
        response.set_cookie(
            _STATE, state, max_age=600, httponly=True, samesite="lax", path="/api/spotify")
        return response

    @api.get("/api/spotify/callback")
    def spotify_callback(
        request: Request, code: str | None = None, state: str | None = None,
        error: str | None = None,
    ):
        expected = request.cookies.get(_STATE)
        outcome = "error"
        if (code and state and expected and not error
                and secrets.compare_digest(state.encode(), expected.encode())):
            oauth = spotify_auth.build_oauth(
                settings, redirect_uri=_callback_url(request), open_browser=False)
            try:
                oauth.get_access_token(code, as_dict=False)
                outcome = "ok"
            except Exception:
                pass
        response = RedirectResponse(f"/?spotify={outcome}")
        response.delete_cookie(_STATE, path="/api/spotify")
        return response

    @api.get("/api/spotify/redirect-uri")
    def spotify_redirect_uri(request: Request):
        return {"redirect_uri": _callback_url(request)}

    return api
