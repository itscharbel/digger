"""Local web UI for digger: a thin FastAPI layer over ``digger.services``."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from digger.config import Settings
from digger.web.context import Context
from digger.web.guard import guard
from digger.web.routes import download, jobs, library, pages, settings, slskd, spotify


def create_app(config: Settings) -> FastAPI:
    ctx = Context(config)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        ctx.jobs.recover()
        yield
        ctx.manager.stop()  # stop a managed engine when the UI exits

    app = FastAPI(title="digger", lifespan=lifespan)
    app.state.slskd_manager = ctx.manager  # shared with `digger serve`
    app.middleware("http")(guard)

    @app.exception_handler(RequestValidationError)
    def invalid_body(_request, exc: RequestValidationError) -> JSONResponse:
        fields = ", ".join(str(e["loc"][-1]) for e in exc.errors())
        return JSONResponse({"detail": f"Missing or invalid field: {fields}"}, status_code=400)

    for module in (pages, jobs, library, download, slskd, spotify, settings):
        app.include_router(module.router(ctx))
    app.mount("/static", StaticFiles(directory=str(pages.STATIC)), name="static")
    return app
