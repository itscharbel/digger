"""Turn slskd transfer records into flat, display-ready rows."""

from __future__ import annotations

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

def normalize_transfer(file_rec: dict, username: str) -> dict:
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


def flatten_transfers(raw: list[dict]) -> list[dict]:
    """Flatten nested slskd transfer response (grouped by user+directory) to a flat list."""
    result: list[dict] = []
    for user_group in raw:
        username = user_group.get("username", "?")
        for directory in user_group.get("directories") or []:
            for file_rec in directory.get("files") or []:
                result.append(normalize_transfer(file_rec, username))
    return result
