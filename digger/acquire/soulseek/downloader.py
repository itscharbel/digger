from __future__ import annotations

from digger.acquire.soulseek.client import SlskdClient
from digger.domain.track import Track

_DEFAULT_FORMAT_RANK = {".flac": 4, ".wav": 3, ".m4a": 2, ".mp3": 1, ".ogg": 0}


def _build_rank_table(format_pref: str) -> dict[str, int]:
    """Return a format-score table, boosting the preferred format above all others."""
    table = dict(_DEFAULT_FORMAT_RANK)
    if format_pref != "any":
        pref_ext = f".{format_pref}"
        if pref_ext in table:
            table[pref_ext] = max(table.values()) + 6  # well above the rest (4 + 6 = 10)
    return table


def _get_format_rank(filename: str, rank_table: dict[str, int]) -> int:
    suffix = "." + filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    return rank_table.get(suffix, 0)


def _flatten_results(
    responses: list[dict],
    format_pref: str = "any",
    min_bitrate: int = 0,
    allowed_formats: list[str] | None = None,
) -> list[dict]:
    """Flatten slskd /responses entries into a scored, sorted list of candidate files.

    Filters locked files and (optionally) files below min_bitrate or outside
    allowed_formats. Scoring priority:
      1. Format quality — boosted if format_pref is set
      2. Bit rate (higher is better)
      3. Free upload slot (True beats False)
      4. Queue length (shorter is better)
    """
    rank_table = _build_rank_table(format_pref)
    allowed_exts = {f".{fmt.lower()}" for fmt in allowed_formats} if allowed_formats else None
    files = []
    for resp in responses:
        username = resp.get("username", "?")
        has_free_slot = resp.get("hasFreeUploadSlot", False)
        queue_length = resp.get("queueLength", 999)
        for f in resp.get("files", []):
            if f.get("isLocked", False):
                continue
            filename = f.get("filename", "")
            if allowed_exts:
                ext = ("." + filename.lower().rsplit(".", 1)[-1]) if "." in filename else ""
                if ext not in allowed_exts:
                    continue
            bit_rate = f.get("bitRate") or 0
            # Skip files whose bitrate is known and below the minimum.
            if min_bitrate > 0 and 0 < bit_rate < min_bitrate:
                continue
            files.append({
                "username": username,
                "filename": f.get("filename", ""),
                "size": f.get("size", 0),
                "bit_rate": bit_rate,
                "has_free_slot": has_free_slot,
                "queue_length": queue_length,
            })

    files.sort(
        key=lambda e: (
            _get_format_rank(e["filename"], rank_table),
            e["bit_rate"],
            e["has_free_slot"],
            -e["queue_length"],
        ),
        reverse=True,
    )
    return files[:20]


def best_match(
    track: Track,
    client: SlskdClient,
    format_pref: str = "any",
    min_bitrate: int = 0,
    allowed_formats: list[str] | None = None,
) -> dict | None:
    """Search slskd for a track and return the top-ranked candidate file, or None."""
    responses = client.search(f"{track.primary_artist} {track.title}")
    files = _flatten_results(responses, format_pref, min_bitrate, allowed_formats)
    return files[0] if files else None


def _safe_best_match(
    track: Track,
    client: SlskdClient,
    format_pref: str = "any",
    min_bitrate: int = 0,
    allowed_formats: list[str] | None = None,
) -> tuple[dict | None, str | None]:
    """Run best_match in a worker thread, capturing errors as a string."""
    try:
        return best_match(track, client, format_pref, min_bitrate, allowed_formats), None
    except Exception as exc:  # noqa: BLE001 - reported per-track, not fatal
        return None, str(exc)
