"""Local web UI for digger — a thin FastAPI layer over ``digger.core``.

Long-running work (scan, match, bulk download) runs in background threads that
push progress events onto a per-job queue; the browser consumes them over
Server-Sent Events. Everything else is a plain JSON endpoint.
"""

from __future__ import annotations

import json
import logging
import queue
import shutil
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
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

logger = logging.getLogger(__name__)

# Characters unsafe for filesystem path components.
_PATH_UNSAFE = set(r'\/:*?"<>|')


def _safe_name(name: str) -> str:
    cleaned = "".join(c for c in name if c not in _PATH_UNSAFE).strip(". ")
    return cleaned[:64] or "_"

_STATIC = Path(__file__).parent / "static"

# --------------------------------------------------------------------------- transfers

_TRANSFER_STATE_MAP = {
    "None": "Queued",
    "Requested": "Queued",
    "Initializing": "Queued",
    "Queued": "Queued",
    "InProgress": "InProgress",
    "Completed": "Completed",
    "Succeeded": "Completed",
    "Errored": "Errored",
    "TimedOut": "Errored",
    "Cancelled": "Cancelled",
    "Rejected": "Errored",
}
_AUDIO_EXTS = {".flac", ".wav", ".mp3", ".m4a", ".ogg"}


def _normalize_transfer(file_rec: dict, username: str) -> dict:
    """Convert a raw slskd transfer file record to a normalized dict."""
    state_raw = str(file_rec.get("state") or "")
    state_key = state_raw.split(",")[0].strip()
    state = _TRANSFER_STATE_MAP.get(state_key, "Queued")

    size = file_rec.get("size") or 0
    transferred = file_rec.get("bytesTransferred") or 0
    pct_raw = file_rec.get("percentComplete")
    if pct_raw is not None:
        pct = min(100, max(0, int(round(float(pct_raw)))))
    elif size > 0:
        pct = min(100, int(round(transferred / size * 100)))
    else:
        pct = 0

    raw_speed = file_rec.get("averageSpeed") or 0
    if raw_speed >= 1_000_000:
        speed = f"{raw_speed / 1_000_000:.1f} MB/s"
    elif raw_speed >= 1_000:
        speed = f"{raw_speed / 1_000:.0f} KB/s"
    elif raw_speed > 0:
        speed = f"{raw_speed} B/s"
    else:
        speed = ""

    filename = file_rec.get("filename") or ""
    display = filename.replace("\\", "/").rsplit("/", 1)[-1] if filename else "?"
    return {"display": display, "state": state, "pct": pct, "speed": speed, "username": username}


def _flatten_transfers(raw: list[dict]) -> list[dict]:
    """Flatten nested slskd transfer response (grouped by user+directory) to a flat list."""
    result: list[dict] = []
    for user_group in raw:
        username = user_group.get("username", "?")
        for directory in user_group.get("directories") or []:
            for file_rec in directory.get("files") or []:
                result.append(_normalize_transfer(file_rec, username))
    return result


# ----------------------------------------------------------------------- organizer


class DownloadOrganizer:
    """Watches the downloads directory and moves completed files into Artist/Album/ folders."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._active_batches: set[str] = set()
        self._lock = threading.Lock()

    def maybe_start(self, batch_id: str) -> None:
        """Start a background organizer thread for this batch if not already running."""
        if not self._settings.download_organize:
            return
        with self._lock:
            if batch_id in self._active_batches:
                return
            self._active_batches.add(batch_id)
        threading.Thread(target=self._run, args=(batch_id,), daemon=True).start()

    def _run(self, batch_id: str) -> None:
        import time
        seen: set[Path] = set()
        deadline = time.monotonic() + 600  # watch for up to 10 minutes per batch
        while time.monotonic() < deadline:
            time.sleep(5)
            try:
                self._sweep(seen)
            except Exception as exc:
                logger.warning("Organizer sweep error (batch %s): %s", batch_id, exc)
        with self._lock:
            self._active_batches.discard(batch_id)

    def _sweep(self, seen: set[Path]) -> None:
        dl_dir = self._settings.slskd_downloads_dir
        if not dl_dir.exists():
            return
        for f in dl_dir.rglob("*"):
            if f.suffix.lower() not in _AUDIO_EXTS or not f.is_file():
                continue
            if f in seen:
                continue
            seen.add(f)
            self._organize(f)

    def _organize(self, path: Path) -> None:
        try:
            from mutagen import File as MutagenFile
            audio = MutagenFile(path, easy=True)
            if audio is None:
                return
            tags = audio.tags or {}
            artist = (tags.get("artist") or tags.get("albumartist") or ["Unknown Artist"])[0]
            album = (tags.get("album") or [""])[0]
            artist_dir = self._settings.slskd_downloads_dir / _safe_name(str(artist))
            dest_dir = artist_dir / _safe_name(str(album)) if album else artist_dir
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / path.name
            if dest == path or dest.exists():
                return
            shutil.move(str(path), str(dest))
            logger.info("Organized: %s → %s", path.name, dest.relative_to(self._settings.slskd_downloads_dir))
        except Exception as exc:
            logger.warning("Failed to organize %s: %s", path.name, exc)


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


def _write_env(updates: dict[str, str]) -> None:
    """Merge key=value pairs into the project .env file."""
    path = _env_path()
    lines = path.read_text().splitlines() if path.exists() else []
    keys = set(updates)
    out: list[str] = []
    seen: set[str] = set()
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key = line.split("=", 1)[0].strip()
            if key in keys:
                out.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        out.append(line)
    for key in keys - seen:
        out.append(f"{key}={updates[key]}")
    path.write_text("\n".join(out) + "\n")


# ------------------------------------------------------------------------ app


def create_app(settings: Settings) -> FastAPI:
    from contextlib import asynccontextmanager

    from digger.slskd.manager import SlskdManager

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
        from digger.slskd.client import SlskdClient, SlskdError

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
        from digger.spotify.client import is_authenticated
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
        from digger.core import scan_library

        if not settings.library_dirs:
            raise HTTPException(400, "No library directories configured. Set them in Settings.")

        def target(on_progress):
            return scan_library(settings, on_progress=on_progress)

        return {"job_id": jobs.start(target).id}

    @app.post("/api/match")
    def match(body: dict):
        from digger.core import collect_spotify_tracks, run_match
        from digger.soundcloud.downloader import is_soundcloud_url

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
        from digger.slskd.downloader import _flatten_results

        client = _get_slskd()
        try:
            responses = client.search(query)
        except Exception as exc:
            raise HTTPException(502, f"slskd search failed: {exc}") from exc
        files = _flatten_results(responses)
        for f in files:
            f["display"] = f["filename"].split("\\")[-1].split("/")[-1]
        return {"results": files}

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
            return {"transfers": _flatten_transfers(raw)}
        except Exception:
            return {"transfers": []}

    @app.post("/api/download/auto")
    def download_auto(body: dict):
        from digger.domain.track import Track as SpotifyTrack
        from digger.slskd.downloader import _safe_best_match

        items = body.get("tracks") or []
        playlist_name = body.get("playlist_name") or None
        if not items:
            raise HTTPException(400, "No tracks provided.")

        source = settings.download_source  # "soulseek" | "soundcloud" | "both"
        mb = settings.download_min_bitrate

        # allowed_formats from the per-download checklist; fall back to global pref.
        _FORMAT_RANK = ["flac", "wav", "mp3", "m4a", "ogg"]
        raw_allowed = body.get("allowed_formats") or None
        if raw_allowed:
            allowed = [f for f in _FORMAT_RANK if f in raw_allowed]  # keep quality order
            fp = allowed[0] if allowed else settings.download_format_pref
        else:
            allowed = None
            fp = settings.download_format_pref

        # Only connect to slskd when it's actually needed.
        slsk_client = None
        if source in ("soulseek", "both"):
            slsk_client = _get_slskd()

        tracks = [
            SpotifyTrack(
                title=it.get("title", ""),
                artists=(it.get("artist", ""),),
                album="",
                duration_ms=0,
                uri=it.get("uri", ""),
            )
            for it in items
        ]

        batch_id = uuid.uuid4().hex

        def target(on_progress):
            queued, skipped, sc_downloaded = 0, 0, 0
            total = len(tracks)

            # Phase 1: run Soulseek searches in parallel when needed.
            soulseek_outcomes: list[tuple[dict | None, str | None]] = [(None, None)] * total
            if source in ("soulseek", "both") and slsk_client:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    future_to_idx = {
                        pool.submit(_safe_best_match, t, slsk_client, fp, mb, allowed): i
                        for i, t in enumerate(tracks)
                    }
                    search_done = 0
                    for future in as_completed(future_to_idx):
                        idx = future_to_idx[future]
                        soulseek_outcomes[idx] = future.result()
                        search_done += 1
                        slabel = f"{tracks[idx].primary_artist} {tracks[idx].title}".strip()
                        on_progress({"stage": "auto", "done": search_done, "total": total,
                                     "track": slabel, "status": "searching"})

            sc_downloader = None
            if source in ("soundcloud", "both"):
                from digger.soundcloud.downloader import SoundCloudDownloader
                sc_downloader = SoundCloudDownloader(settings)

            for i, track in enumerate(tracks, 1):
                label = f"{track.primary_artist} {track.title}".strip()
                best, slsk_error = soulseek_outcomes[i - 1]

                if source == "soulseek":
                    # Soulseek only — existing behaviour.
                    if best is None:
                        skipped += 1
                        on_progress({"stage": "auto", "done": i, "total": total,
                                     "track": label, "status": "skipped" if slsk_error is None else "error",
                                     "error": slsk_error})
                        continue
                    try:
                        slsk_client.queue_download(best["username"], best["filename"], best["size"])
                        queued += 1
                        on_progress({"stage": "auto", "done": i, "total": total,
                                     "track": label, "status": "queued"})
                    except Exception as exc:
                        skipped += 1
                        on_progress({"stage": "auto", "done": i, "total": total,
                                     "track": label, "status": "error", "error": str(exc)})

                elif source == "soundcloud":
                    # SoundCloud only.
                    on_progress({"stage": "auto", "done": i, "total": total,
                                 "track": label, "status": "searching_sc"})
                    sc_results = sc_downloader.search(f"{track.primary_artist} {track.title}")
                    if not sc_results:
                        skipped += 1
                        on_progress({"stage": "auto", "done": i, "total": total,
                                     "track": label, "status": "skipped"})
                        continue
                    try:
                        sc_downloader.download(
                            sc_results[0]["url"],
                            settings.slskd_downloads_dir,
                            playlist_name=playlist_name,
                            on_progress=on_progress,
                        )
                        sc_downloaded += 1
                        on_progress({"stage": "auto", "done": i, "total": total,
                                     "track": label, "status": "downloaded"})
                    except Exception as exc:
                        skipped += 1
                        on_progress({"stage": "auto", "done": i, "total": total,
                                     "track": label, "status": "error", "error": str(exc)})

                else:  # "both" — Soulseek first, SoundCloud fallback
                    if best is not None:
                        try:
                            slsk_client.queue_download(best["username"], best["filename"], best["size"])
                            queued += 1
                            on_progress({"stage": "auto", "done": i, "total": total,
                                         "track": label, "status": "queued"})
                        except Exception as exc:
                            skipped += 1
                            on_progress({"stage": "auto", "done": i, "total": total,
                                         "track": label, "status": "error", "error": str(exc)})
                    else:
                        # SoundCloud fallback.
                        logger.info("SoundCloud fallback: %s", label)
                        on_progress({"stage": "auto", "done": i, "total": total,
                                     "track": label, "status": "sc_fallback"})
                        sc_results = sc_downloader.search(f"{track.primary_artist} {track.title}")
                        if not sc_results:
                            skipped += 1
                            on_progress({"stage": "auto", "done": i, "total": total,
                                         "track": label, "status": "skipped"})
                            continue
                        try:
                            sc_downloader.download(
                                sc_results[0]["url"],
                                settings.slskd_downloads_dir,
                                playlist_name=playlist_name,
                                on_progress=on_progress,
                            )
                            sc_downloaded += 1
                            on_progress({"stage": "auto", "done": i, "total": total,
                                         "track": label, "status": "downloaded"})
                        except Exception as exc:
                            skipped += 1
                            on_progress({"stage": "auto", "done": i, "total": total,
                                         "track": label, "status": "error", "error": str(exc)})

            # Start the file organizer for Soulseek downloads.
            if settings.download_organize and source in ("soulseek", "both") and queued > 0:
                organizer.maybe_start(batch_id)

            return {"queued": queued, "skipped": skipped, "sc_downloaded": sc_downloaded}

        return {"job_id": jobs.start(target).id}

    # ---- soundcloud ----------------------------------------------------------

    @app.get("/api/soundcloud/search")
    def soundcloud_search(query: str):
        if not query.strip():
            raise HTTPException(400, "query parameter is required.")
        from digger.soundcloud.downloader import SoundCloudDownloader
        sc = SoundCloudDownloader(settings)
        results = sc.search(query)
        return {"results": results}

    @app.post("/api/soundcloud/download")
    def soundcloud_download(body: dict):
        url = (body.get("url") or "").strip()
        if not url:
            raise HTTPException(400, "url is required.")
        raw_dest = (body.get("dest_dir") or "").strip()
        dest_dir = Path(raw_dest).expanduser() if raw_dest else settings.slskd_downloads_dir
        # Validate dest_dir is under a trusted root (prevent path traversal).
        try:
            dest_dir.resolve().relative_to(Path.home())
        except ValueError:
            raise HTTPException(400, "dest_dir must be within your home directory.") from None
        playlist_name = body.get("playlist_name") or None

        def target(on_progress):
            from digger.soundcloud.downloader import SoundCloudDownloader
            sc = SoundCloudDownloader(settings)
            return str(sc.download(url, dest_dir, playlist_name=playlist_name, on_progress=on_progress))

        return {"job_id": jobs.start(target).id}

    # ---- spotify oauth ----------------------------------------------------

    @app.get("/api/spotify/login")
    def spotify_login(request: Request):
        from digger.spotify.client import build_oauth

        if not (settings.client_id and settings.client_secret):
            raise HTTPException(400, "Set your Spotify client ID and secret in Settings first.")
        redirect_uri = str(request.base_url).rstrip("/") + "/api/spotify/callback"
        oauth = build_oauth(settings, redirect_uri=redirect_uri, open_browser=False)
        return RedirectResponse(oauth.get_authorize_url())

    @app.get("/api/spotify/callback")
    def spotify_callback(request: Request, code: str | None = None, error: str | None = None):
        from digger.spotify.client import build_oauth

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

        from digger.storage.tracks import all_tracks
        tracks = all_tracks(settings.db_path, primary_only=False)
        tracks.sort(key=lambda t: (t.artist.lower(), t.title.lower()))
        lines = [f"# digger library — {len(tracks)} tracks", ""]
        for t in tracks:
            label = f"{t.artist} — {t.title}" if t.artist else t.title
            if t.album:
                label += f" [{t.album}]"
            if t.duplicate:
                label += " (duplicate)"
            lines.append(label)
            lines.append(f"  {t.path}")
            lines.append("")
        return Response(
            content="\n".join(lines),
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
        return {
            "client_id": settings.client_id,
            "client_secret": settings.client_secret,
            "library_dirs": ",".join(str(p) for p in settings.library_dirs),
            "slsk_username": settings.slsk_username,
            "slsk_password": settings.slsk_password,
            "slskd_downloads_dir": str(settings.slskd_downloads_dir),
            "slskd_managed": settings.slskd_managed,
            "slskd_share_dirs": ",".join(str(p) for p in settings.slskd_share_dirs),
            "slskd_url": settings.slskd_url,
            "slskd_username": settings.slskd_username,
            "slskd_password": settings.slskd_password,
            "sc_oauth_token": settings.sc_oauth_token,
            "sc_cookies_file": settings.sc_cookies_file,
            "download_source": settings.download_source,
            "download_format_pref": settings.download_format_pref,
            "download_min_bitrate": settings.download_min_bitrate,
            "download_organize": settings.download_organize,
            "download_playlist_folder": settings.download_playlist_folder,
        }

    @app.post("/api/settings")
    def update_settings(body: dict):
        env_updates: dict[str, str] = {}
        # field_name -> (env_key, kind) where kind is "str" | "dirs" | "dir" | "bool"
        mapping = {
            "client_id": ("SPOTIPY_CLIENT_ID", "str"),
            "client_secret": ("SPOTIPY_CLIENT_SECRET", "str"),
            "slskd_url": ("SLSKD_URL", "str"),
            "slskd_username": ("SLSKD_USERNAME", "str"),
            "slskd_password": ("SLSKD_PASSWORD", "str"),
            "library_dirs": ("LIBRARY_DIRS", "dirs"),
            "slsk_username": ("SLSK_USERNAME", "str"),
            "slsk_password": ("SLSK_PASSWORD", "str"),
            "slskd_downloads_dir": ("SLSKD_DOWNLOADS_DIR", "dir"),
            "slskd_share_dirs": ("SLSKD_SHARE_DIRS", "dirs"),
            "slskd_managed": ("SLSKD_MANAGED", "bool"),
            # SoundCloud auth.
            "sc_oauth_token": ("SC_OAUTH_TOKEN", "str"),
            "sc_cookies_file": ("SC_COOKIES_FILE", "str"),
            # Download preferences.
            "download_source": ("DOWNLOAD_SOURCE", "str"),
            "download_format_pref": ("DOWNLOAD_FORMAT_PREF", "str"),
            "download_min_bitrate": ("DOWNLOAD_MIN_BITRATE", "int"),
            "download_organize": ("DOWNLOAD_ORGANIZE", "bool"),
            "download_playlist_folder": ("DOWNLOAD_PLAYLIST_FOLDER", "bool"),
        }
        for field_name, (env_key, kind) in mapping.items():
            if field_name not in body or body[field_name] is None:
                continue
            raw = body[field_name]
            if kind == "bool":
                value = bool(raw)
                env_updates[env_key] = "true" if value else "false"
                setattr(settings, field_name, value)
            elif kind == "int":
                value = int(raw)
                env_updates[env_key] = str(value)
                setattr(settings, field_name, value)
            elif kind == "dirs":
                value = str(raw)
                env_updates[env_key] = value
                setattr(settings, field_name, Settings._parse_dirs(value))
            elif kind == "dir":
                value = str(raw)
                env_updates[env_key] = value
                setattr(settings, field_name, Path(value).expanduser())
            else:
                value = str(raw)
                env_updates[env_key] = value
                setattr(settings, field_name, value)
        if env_updates:
            _write_env(env_updates)
        state["slskd"] = None  # force slskd client rebuild with new creds
        return JSONResponse({"ok": True})

    app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")
    return app
