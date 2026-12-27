"""The library viewer and the folder picker."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from digger.services import browse, library
from digger.web.context import Context
from digger.web.schemas import FolderRequest


def router(ctx: Context) -> APIRouter:
    api = APIRouter()
    settings = ctx.settings

    # /api/library/export must be registered before /api/library so FastAPI's router
    # doesn't swallow the longer path as a query-param variant of the shorter one.
    @api.get("/api/library/export")
    def library_export():
        return Response(
            content=library.export_text(settings),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="library.txt"'},
        )

    @api.get("/api/library")
    def library_view(q: str = "", limit: int = 200, offset: int = 0):
        total, page = library.search(settings, q, limit, offset)
        return {
            "total": total,
            "tracks": [
                {"artist": t.artist, "title": t.title, "album": t.album,
                 "path": str(t.path), "duplicate": t.duplicate}
                for t in page
            ],
        }

    @api.post("/api/browse/mkdir")
    def browse_mkdir(body: FolderRequest):
        try:
            return {"path": browse.make_folder(body.path, body.name or "")}
        except (ValueError, OSError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.get("/api/browse")
    def browse_filesystem(path: str = "~", files: bool = False):
        try:
            return browse.listing(path, files)
        except (ValueError, OSError, RuntimeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    return api
