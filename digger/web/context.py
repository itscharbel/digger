"""What the route modules share: settings, jobs and the download engine."""

from __future__ import annotations

from fastapi import HTTPException

from digger.config import Settings
from digger.jobs.runner import JobRunner
from digger.services import acquire as dl
from digger.services.organize import DownloadOrganizer


class Context:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.jobs = JobRunner(settings.db_path)
        self.manager = dl.SlskdManager(settings)
        self.organizer = DownloadOrganizer(settings)
        self._client = None

    def slskd(self):
        """Lazily build and cache an authenticated slskd client."""
        if self._client is not None and self._client.health_check():
            return self._client
        try:
            self._client = dl.connect(self.settings)
        except dl.SlskdError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return self._client

    def forget_slskd(self) -> None:
        """Rebuild the client next time, e.g. after the credentials changed."""
        self._client = None
