"""Soulseek and SoundCloud search and download."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException

from digger.domain.track import Track
from digger.services import acquire as dl
from digger.web.context import Context
from digger.web.schemas import AutoDownloadRequest, QueueRequest, SoundCloudRequest


def router(ctx: Context) -> APIRouter:
    api = APIRouter()
    settings = ctx.settings

    @api.get("/api/search")
    def search(query: str):
        client = ctx.slskd()
        try:
            return {"results": dl.search_soulseek(client, query)}
        except Exception as exc:
            raise HTTPException(502, f"slskd search failed: {exc}") from exc

    @api.post("/api/download/queue")
    def queue_one(body: QueueRequest):
        client = ctx.slskd()
        try:
            client.queue_download(body.username, body.filename, body.size)
        except Exception as exc:
            raise HTTPException(502, f"Queue failed: {exc}") from exc
        return {"ok": True}

    @api.get("/api/download/transfers")
    def download_transfers():
        """Proxy the slskd transfer list; returns empty list if slskd is unreachable."""
        try:
            return {"transfers": dl.flatten_transfers(ctx.slskd().transfers())}
        except Exception:
            return {"transfers": []}

    @api.post("/api/download/auto")
    def download_auto(body: AutoDownloadRequest):
        if not body.tracks:
            raise HTTPException(400, "No tracks provided.")
        source = settings.download_source  # "soulseek" | "soundcloud" | "both"
        fp, allowed = dl.format_choice(body.allowed_formats, settings.download_format_pref)

        # Only connect to slskd when it's actually needed.
        client = ctx.slskd() if source in ("soulseek", "both") else None
        tracks = [
            Track(title=t.title, artists=(t.artist,), album="", duration_ms=0, uri=t.uri)
            for t in body.tracks
        ]
        batch_id = uuid.uuid4().hex

        def target(on_progress):
            soulseek = soundcloud = None
            if client:
                soulseek = dl.SoulseekSource(client, fp, settings.download_min_bitrate, allowed)
            if source in ("soundcloud", "both"):
                soundcloud = dl.SoundCloudSource(
                    settings, settings.slskd_downloads_dir, body.playlist_name or None)
            counts = dl.acquire(
                tracks, soulseek=soulseek, soundcloud=soundcloud, on_progress=on_progress)
            # Start the file organizer for Soulseek downloads.
            if settings.download_organize and counts["queued"] > 0:
                ctx.organizer.maybe_start(batch_id)
            return counts

        return {"job_id": ctx.jobs.start("download", target)}

    @api.get("/api/soundcloud/search")
    def soundcloud_search(query: str):
        if not query.strip():
            raise HTTPException(400, "query parameter is required.")
        return {"results": dl.search_soundcloud(settings, query)}

    @api.post("/api/soundcloud/download")
    def soundcloud_download(body: SoundCloudRequest):
        url = (body.url or "").strip()
        if not url:
            raise HTTPException(400, "url is required.")
        try:
            dest_dir = dl.resolve_dest((body.dest_dir or "").strip(), settings)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

        def target(on_progress):
            return str(dl.download_soundcloud(
                settings, url, dest_dir, body.playlist_name or None, on_progress))

        return {"job_id": ctx.jobs.start("soundcloud", target)}

    return api
