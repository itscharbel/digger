"""Only this machine's browser, on this app's own pages, may talk to the server."""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse

_LOCAL = {"127.0.0.1", "localhost"}
_READS = {"GET", "HEAD", "OPTIONS"}


def _reason_to_reject(request: Request) -> str:
    host = request.headers.get("host", "")
    # A foreign name pointing at 127.0.0.1 (DNS rebinding) still sends that name here.
    if urlsplit(f"//{host}").hostname not in _LOCAL:
        return "Unknown host."
    origin = request.headers.get("origin")
    if request.method not in _READS and origin is not None and origin != f"http://{host}":
        return "Cross-origin request refused."
    return ""


async def guard(request: Request, call_next):
    reason = _reason_to_reject(request)
    if reason:
        return JSONResponse({"detail": reason}, status_code=403)
    return await call_next(request)
