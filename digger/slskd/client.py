from __future__ import annotations

import time
import uuid

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Default per-request timeout (connect, read) in seconds.
_TIMEOUT = 15


class SlskdError(RuntimeError):
    """Raised when slskd cannot be reached or rejects a request."""


def _make_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "POST"}),
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


class SlskdClient:
    def __init__(self, base_url: str, username: str, password: str) -> None:
        self._base = base_url.rstrip("/")
        self._session = _make_session()
        self._authenticate(username, password)

    def _authenticate(self, username: str, password: str) -> None:
        try:
            resp = self._session.post(
                self._url("session"),
                json={"username": username, "password": password},
                timeout=_TIMEOUT,
            )
            resp.raise_for_status()
        except requests.RequestException as exc:
            raise SlskdError(
                f"Could not authenticate with slskd at {self._base}: {exc}"
            ) from exc
        token = resp.json().get("token")
        if not token:
            raise SlskdError("slskd returned no token in session response")
        self._session.headers["Authorization"] = f"Bearer {token}"

    def _url(self, path: str) -> str:
        return f"{self._base}/api/v0/{path.lstrip('/')}"

    def search(self, query: str, timeout_s: int = 60) -> list[dict]:
        search_id = str(uuid.uuid4())
        resp = self._session.post(
            self._url("searches"),
            json={"id": search_id, "searchText": query},
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()

        # Give slskd a moment to start collecting results before polling
        time.sleep(2)

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            r = self._session.get(self._url(f"searches/{search_id}"), timeout=_TIMEOUT)
            r.raise_for_status()
            data = r.json()
            if data.get("isComplete"):
                return self._fetch_search_responses(search_id)
            time.sleep(2)

        return self._fetch_search_responses(search_id)

    def _fetch_search_responses(self, search_id: str) -> list[dict]:
        r = self._session.get(
            self._url(f"searches/{search_id}/responses"), timeout=_TIMEOUT
        )
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def queue_download(self, username: str, filename: str, size: int) -> None:
        resp = self._session.post(
            self._url(f"transfers/downloads/{username}"),
            json=[{"filename": filename, "size": size}],
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()

    def transfers(self) -> list[dict]:
        """Return all download transfer records from slskd."""
        r = self._session.get(self._url("transfers/downloads"), timeout=_TIMEOUT)
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def health_check(self) -> bool:
        try:
            r = self._session.get(self._url("application"), timeout=5)
            return r.status_code == 200
        except requests.RequestException:
            return False
