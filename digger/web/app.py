"""Local web UI for digger — a thin FastAPI layer over ``digger.services.match``.

Long-running work (scan, match, bulk download) runs in background threads that
push progress events onto a per-job queue; the browser consumes them over
Server-Sent Events. Everything else is a plain JSON endpoint.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles

from digger.config import ConfigError, Settings
from digger.domain.track import Track
from digger.services import acquire as dl
from digger.services import settings as prefs
from digger.services.organize import DownloadOrganizer

logger = logging.getLogger(__name__)

_STATIC = Path(__file__).parent / "static"

# --------------------------------------------------------------------------- jobs


@dataclass
class Job:
    id: str
    queue: queue.Queue[dict | None] = field(default_factory=queue.Queue)
    result: Any = None
    error: str | None = None


class JobRegistry:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}

    def start(self, target: Callable[[Callable[[dict], None]], Any]) -> Job:
        job = Job(id=uuid.uuid4().hex)
        self._jobs[job.id] = job

        def _run() -> None:
            def on_progress(event: dict) -> None:
                job.queue.put(event)

            try:
                job.result = target(on_progress)
            except Exception as exc:  # surfaced to the client as an error event
                job.error = str(exc)
                job.queue.put({"stage": "error", "message": str(exc)})
            finally:
                job.queue.put({"stage": "done", "result": job.result, "error": job.error})
                job.queue.put(None)  # stream sentinel

        threading.Thread(target=_run, daemon=True).start()
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)


# ----------------------------------------------------------------- serialization


def _track_payload(track) -> dict:
    return {
        "title": track.title,
        "artist": track.primary_artist,
        "artists": list(track.artists),
        "uri": track.uri,
        "query": f"{track.primary_artist} {track.title}".strip(),
    }


def _results_payload(results: list) -> dict:
    matched = [r for r in results if r.status == "matched"]
    uncertain = [r for r in results if r.status == "uncertain"]
    unmatched = [r for r in results if r.status == "unmatched"]

    def _local(r):
        return str(r.local_track.path) if r.local_track else None

    return {
        "summary": {
            "matched": len(matched),
            "uncertain": len(uncertain),
            "unmatched": len(unmatched),
            "total": len(results),
        },
        "matched": [
            {**_track_payload(r.spotify_track), "score": round(r.score), "local": _local(r)}
            for r in matched
        ],
        "uncertain": [
            {**_track_payload(r.spotify_track), "score": round(r.score), "local": _local(r)}
            for r in uncertain
        ],
        "unmatched": [_track_payload(r.spotify_track) for r in unmatched],
    }


def _env_path() -> Path:
    return Path.cwd() / ".env"


# ------------------------------------------------------------------------ app


def create_app(settings: Settings) -> FastAPI:
    from contextlib import asynccontextmanager

    from digger.acquire.soulseek.manager import SlskdManager

    manager = SlskdManager(settings)
    organizer = DownloadOrganizer(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        manager.stop()  # stop a managed engine when the UI exits

    app = FastAPI(title="digger", lifespan=lifespan)
    app.state.slskd_manager = manager  # shared with `digger serve`
    jobs = JobRegistry()
    state: dict[str, Any] = {"slskd": None}

    # ---- helpers bound to this app's settings -----------------------------

    def _get_slskd():
        """Lazily build and cache an authenticated slskd client."""
        from digger.acquire.soulseek.client import SlskdClient, SlskdError

        client = state.get("slskd")
        if client is not None and client.health_check():
            return client
        try:
            client = SlskdClient(
                settings.slskd_url, settings.slskd_username, settings.slskd_password
            )
        except SlskdError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if not client.health_check():
            raise HTTPException(
                status_code=503, detail=f"Cannot reach slskd at {settings.slskd_url}."
            )
        state["slskd"] = client
        return client

    def _sse(job: Job) -> StreamingResponse:
        def stream():
            while True:
                event = job.queue.get()
                if event is None:
                    break
                yield f"data: {json.dumps(event)}\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream")

    # ---- pages ------------------------------------------------------------

    @app.get("/")
    def index():
        return FileResponse(_STATIC / "index.html")

    @app.get("/api/status")
    def status():
        from digger.sources.spotify import is_authenticated
        from digger.storage.tracks import all_tracks, get_last_scanned

        try:
            count = len(all_tracks(settings.db_path))
        except Exception:
            count = 0
        return {
            "library_count": count,
            "last_scanned": get_last_scanned(settings.db_path),
            "library_dirs": [str(p) for p in settings.library_dirs],
            "spotify_connected": is_authenticated(settings),
            "has_spotify_creds": bool(settings.client_id and settings.client_secret),
            "sc_connected": bool(settings.sc_oauth_token or settings.sc_cookies_file),
            "slskd_url": settings.slskd_url,
            "match_threshold": settings.match_threshold,
        }

    # ---- slskd engine -----------------------------------------------------

    @app.get("/api/slskd/status")
    def slskd_status():
        return {**manager.status(), "managed_enabled": settings.slskd_managed}

    @app.post("/api/slskd/start")
    def slskd_start():
        from digger.config import ConfigError

        try:
            settings.validate_soulseek()
        except ConfigError as exc:
            raise HTTPException(400, str(exc)) from exc

        def target(on_progress):
            return manager.start(on_progress=on_progress)

        return {"job_id": jobs.start(target).id}

    @app.post("/api/slskd/stop")
    def slskd_stop():
        manager.stop()
        state["slskd"] = None  # drop the cached client
        return {"ok": True}

    # ---- scan / match jobs ------------------------------------------------

    @app.post("/api/scan")
    def scan(body: dict | None = None):
        from digger.services.scan import scan_library

        if not settings.library_dirs:
            raise HTTPException(400, "No library directories configured. Set them in Settings.")

        def target(on_progress):
            return scan_library(settings, on_progress=on_progress)

        return {"job_id": jobs.start(target).id}

    @app.post("/api/match")
    def match(body: dict):
        from digger.services.match import collect_spotify_tracks, run_match
        from digger.sources.soundcloud import is_soundcloud_url

        playlists = tuple(body.get("playlists") or [])
        liked = bool(body.get("liked_songs"))
        threshold = body.get("threshold")
        if not playlists and not liked:
            raise HTTPException(400, "Provide at least one playlist URL or enable liked songs.")
        # Only require Spotify credentials when there are non-SoundCloud playlists or liked songs.
        needs_spotify = liked or any(not is_soundcloud_url(u) for u in playlists)
        if needs_spotify:
            try:
                settings.validate_spotify()
            except ConfigError as exc:
                raise HTTPException(400, str(exc)) from exc
        if threshold is not None:
            settings.match_threshold = int(threshold)

        def target(on_progress):
            tracks = collect_spotify_tracks(
                settings, playlists, liked, on_progress=on_progress
            )
            results = run_match(settings, tracks, on_progress=on_progress)
            return _results_payload(results)

        return {"job_id": jobs.start(target).id}

    @app.get("/api/events/{job_id}")
    def events(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Unknown job.")
        return _sse(job)

    # ---- soulseek search & download --------------------------------------

    @app.get("/api/search")
    def search(query: str):
        client = _get_slskd()
        try:
            return {"results": dl.search_soulseek(client, query)}
        except Exception as exc:
            raise HTTPException(502, f"slskd search failed: {exc}") from exc

    @app.post("/api/download/queue")
    def queue_one(body: dict):
        client = _get_slskd()
        try:
            client.queue_download(body["username"], body["filename"], int(body["size"]))
        except KeyError as exc:
            raise HTTPException(400, f"Missing field: {exc}") from exc
        except Exception as exc:
            raise HTTPException(502, f"Queue failed: {exc}") from exc
        return {"ok": True}

    @app.get("/api/download/transfers")
    def download_transfers():
        """Proxy the slskd transfer list; returns empty list if slskd is unreachable."""
        try:
            client = _get_slskd()
            raw = client.transfers()
            return {"transfers": dl.flatten_transfers(raw)}
        except Exception:
            return {"transfers": []}

    @app.post("/api/download/auto")
    def download_auto(body: dict):
        items = body.get("tracks") or []
        if not items:
            raise HTTPException(400, "No tracks provided.")
        playlist_name = body.get("playlist_name") or None
        source = settings.download_source  # "soulseek" | "soundcloud" | "both"
        fp, allowed = dl.format_choice(body.get("allowed_formats"), settings.download_format_pref)

        # Only connect to slskd when it's actually needed.
        client = _get_slskd() if source in ("soulseek", "both") else None
        tracks = [
            Track(title=it.get("title", ""), artists=(it.get("artist", ""),), album="",
                  duration_ms=0, uri=it.get("uri", ""))
            for it in items
        ]
        batch_id = uuid.uuid4().hex

        def target(on_progress):
            counts = dl.acquire(
                tracks,
                soulseek=client and dl.SoulseekSource(
                    client, fp, settings.download_min_bitrate, allowed),
                soundcloud=dl.SoundCloudSource(
                    settings, settings.slskd_downloads_dir, playlist_name)
                if source in ("soundcloud", "both") else None,
                on_progress=on_progress,
            )
            # Start the file organizer for Soulseek downloads.
            if settings.download_organize and counts["queued"] > 0:
                organizer.maybe_start(batch_id)
            return counts

        return {"job_id": jobs.start(target).id}

    # ---- soundcloud ----------------------------------------------------------

    @app.get("/api/soundcloud/search")
    def soundcloud_search(query: str):
        if not query.strip():
            raise HTTPException(400, "query parameter is required.")
        from digger.acquire.soundcloud import SoundCloudDownloader
        sc = SoundCloudDownloader(settings)
        results = sc.search(query)
        return {"results": results}

    @app.post("/api/soundcloud/download")
    def soundcloud_download(body: dict):
        url = (body.get("url") or "").strip()
        if not url:
            raise HTTPException(400, "url is required.")
        try:
            dest_dir = dl.resolve_dest((body.get("dest_dir") or "").strip(), settings)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        playlist_name = body.get("playlist_name") or None

        def target(on_progress):
            from digger.acquire.soundcloud import SoundCloudDownloader
            sc = SoundCloudDownloader(settings)
            return str(sc.download(url, dest_dir, playlist_name=playlist_name, on_progress=on_progress))

        return {"job_id": jobs.start(target).id}

    # ---- spotify oauth ----------------------------------------------------

    @app.get("/api/spotify/login")
    def spotify_login(request: Request):
        from digger.sources.spotify import build_oauth

        if not (settings.client_id and settings.client_secret):
            raise HTTPException(400, "Set your Spotify client ID and secret in Settings first.")
        redirect_uri = str(request.base_url).rstrip("/") + "/api/spotify/callback"
        oauth = build_oauth(settings, redirect_uri=redirect_uri, open_browser=False)
        return RedirectResponse(oauth.get_authorize_url())

    @app.get("/api/spotify/callback")
    def spotify_callback(request: Request, code: str | None = None, error: str | None = None):
        from digger.sources.spotify import build_oauth

        if error or not code:
            return RedirectResponse("/?spotify=error")
        redirect_uri = str(request.base_url).rstrip("/") + "/api/spotify/callback"
        oauth = build_oauth(settings, redirect_uri=redirect_uri, open_browser=False)
        try:
            oauth.get_access_token(code, as_dict=False)
        except Exception:
            return RedirectResponse("/?spotify=error")
        return RedirectResponse("/?spotify=ok")

    @app.get("/api/spotify/redirect-uri")
    def spotify_redirect_uri(request: Request):
        return {"redirect_uri": str(request.base_url).rstrip("/") + "/api/spotify/callback"}

    # ---- settings ---------------------------------------------------------

    # /api/library/export must be registered before /api/library so FastAPI's router
    # doesn't swallow the longer path as a query-param variant of the shorter one.
    @app.get("/api/library/export")
    def library_export():
        from fastapi.responses import Response

        from digger.export.library import to_text
        from digger.storage.tracks import all_tracks
        tracks = all_tracks(settings.db_path, primary_only=False)
        tracks.sort(key=lambda t: (t.artist.lower(), t.title.lower()))
        return Response(
            content=to_text(tracks),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="library.txt"'},
        )

    @app.get("/api/library")
    def library_view(q: str = "", limit: int = 200, offset: int = 0):
        from digger.storage.tracks import all_tracks
        tracks = all_tracks(settings.db_path, primary_only=False)
        if q:
            ql = q.lower()
            tracks = [t for t in tracks
                      if ql in t.title.lower() or ql in t.artist.lower()
                      or ql in t.album.lower() or ql in str(t.path).lower()]
        tracks.sort(key=lambda t: (t.artist.lower(), t.title.lower()))
        total = len(tracks)
        page = tracks[offset: offset + limit]
        return {
            "total": total,
            "tracks": [
                {"artist": t.artist, "title": t.title, "album": t.album,
                 "path": str(t.path), "duplicate": t.duplicate}
                for t in page
            ],
        }

    @app.post("/api/browse/mkdir")
    def browse_mkdir(body: dict):
        try:
            parent = Path(body.get("path", "")).expanduser().resolve()
            name = (body.get("name") or "").strip()
            if not name or "/" in name or "\\" in name:
                raise HTTPException(400, "Invalid folder name.")
            new_dir = parent / name
            new_dir.mkdir(parents=False, exist_ok=False)
            return {"path": str(new_dir)}
        except FileExistsError:
            raise HTTPException(400, "Folder already exists.") from None
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/browse")
    def browse_filesystem(path: str = "~", files: bool = False):
        try:
            p = Path(path).expanduser().resolve()
            if not p.is_dir():
                p = p.parent
            dirs: list[str] = []
            file_list: list[str] = []
            try:
                for item in sorted(p.iterdir(), key=lambda x: x.name.lower()):
                    if item.name.startswith("."):
                        continue
                    if item.is_dir():
                        dirs.append(str(item))
                    elif files and item.is_file():
                        file_list.append(str(item))
            except PermissionError:
                pass
            parent = str(p.parent) if p != p.parent else None
            return {"path": str(p), "parent": parent, "dirs": dirs, "files": file_list}
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/settings")
    def get_settings():
        return prefs.view(settings)

    @app.post("/api/settings")
    def update_settings(body: dict):
        prefs.update(settings, body, _env_path())
        state["slskd"] = None  # force slskd client rebuild with new creds
        return JSONResponse({"ok": True})

    app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")
    return app
