"""Turn match results into JSON for the browser."""

from __future__ import annotations


def track_payload(track) -> dict:
    return {
        "title": track.title,
        "artist": track.primary_artist,
        "artists": list(track.artists),
        "uri": track.uri,
        "query": f"{track.primary_artist} {track.title}".strip(),
    }


def results_payload(results: list) -> dict:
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
            {**track_payload(r.spotify_track), "score": round(r.score), "local": _local(r)}
            for r in matched
        ],
        "uncertain": [
            {**track_payload(r.spotify_track), "score": round(r.score), "local": _local(r)}
            for r in uncertain
        ],
        "unmatched": [track_payload(r.spotify_track) for r in unmatched],
    }
