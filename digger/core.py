"""UI-agnostic orchestration shared by the CLI and the web app.

These functions never print. They take a ``Settings`` plus optional callbacks:

- ``on_progress(event: dict)`` receives staged progress events, e.g.
  ``{"stage": "scan", "done": 812, "total": 1024}`` or
  ``{"stage": "spotify", "event": "playlist", "url": ...}``.
- ``confirm(prompt: str, default: bool) -> bool`` decides interactive prompts
  (the CLI passes ``click.confirm``; the web supplies its own decision).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from digger.config import Settings

ProgressFn = Callable[[dict], None] | None
ConfirmFn = Callable[[str, bool], bool] | None

DEFAULT_MAX_AGE = 60  # minutes


def _emit(on_progress: ProgressFn, **event) -> None:
    if on_progress:
        on_progress(event)


def scan_library(
    settings: Settings,
    dirs: list[Path] | None = None,
    *,
    show_progress: bool = False,
    on_progress: ProgressFn = None,
) -> dict[str, int]:
    """Scan directories and sync the index. Returns added/updated/removed counts."""
    from digger.library.scanner import scan_dirs
    from digger.storage.tracks import sync

    targets = list(dirs) if dirs else settings.library_dirs
    if not targets:
        raise ValueError("No directories to scan. Pass dirs or set LIBRARY_DIRS.")

    def _file_progress(done: int, total: int) -> None:
        _emit(on_progress, stage="scan", done=done, total=total)

    tracks = scan_dirs(targets, show_progress=show_progress, on_progress=_file_progress)
    stats = sync(settings.db_path, tracks)
    _emit(on_progress, stage="scan_done", **stats)
    return stats


def smart_scan(
    settings: Settings,
    *,
    skip: bool = False,
    force: bool = False,
    max_age_minutes: int = DEFAULT_MAX_AGE,
    confirm: ConfirmFn = None,
    show_progress: bool = False,
    on_progress: ProgressFn = None,
) -> bool:
    """Run an incremental scan with age-aware prompting. Returns True if it scanned."""
    if skip and force:
        raise ValueError("skip and force are mutually exclusive.")
    if skip or not settings.library_dirs:
        return False

    from digger.storage.tracks import get_last_scanned

    def _run() -> bool:
        scan_library(settings, show_progress=show_progress, on_progress=on_progress)
        return True

    last = get_last_scanned(settings.db_path)
    if last is None:
        _emit(on_progress, stage="scan_initial")
        return _run()
    if force:
        return _run()

    age_minutes = (time.time() - last) / 60
    age_str = f"{age_minutes:.0f} minute{'s' if age_minutes != 1 else ''}"
    default = age_minutes >= max_age_minutes
    prompt = f"Index last updated {age_str} ago. Rescan?"

    decided = confirm(prompt, default) if confirm else default
    if not decided:
        return False
    return _run()


def collect_spotify_tracks(
    settings: Settings,
    playlists: tuple[str, ...] | list[str] = (),
    liked_songs: bool = False,
    *,
    on_progress: ProgressFn = None,
) -> list:
    """Fetch and de-duplicate tracks from Spotify and/or SoundCloud playlists."""
    from digger.soundcloud.downloader import fetch_playlist as sc_fetch
    from digger.soundcloud.downloader import is_soundcloud_url
    from digger.spotify.client import fetch_liked_songs, fetch_playlist

    tracks: list = []
    seen_uris: set[str] = set()

    def _add(t) -> None:
        if t.uri not in seen_uris:
            seen_uris.add(t.uri)
            tracks.append(t)

    for url in playlists:
        if is_soundcloud_url(url):
            _emit(on_progress, stage="soundcloud", event="playlist", url=url)
            for t in sc_fetch(url, settings=settings, on_progress=on_progress):
                _add(t)
        else:
            _emit(on_progress, stage="spotify", event="playlist", url=url)
            for t in fetch_playlist(url, settings):
                _add(t)

    if liked_songs:
        _emit(on_progress, stage="spotify", event="liked")
        for t in fetch_liked_songs(settings):
            _add(t)

    _emit(on_progress, stage="spotify", event="loaded", count=len(tracks))
    return tracks


def run_match(
    settings: Settings,
    spotify_tracks: list,
    local_tracks: list | None = None,
    *,
    on_progress: ProgressFn = None,
) -> list:
    """Match Spotify tracks against the local index. Returns list[MatchResult]."""
    from digger.matching.engine import match_tracks
    from digger.storage.decisions import load_decisions
    from digger.storage.tracks import all_tracks

    local = local_tracks if local_tracks is not None else all_tracks(settings.db_path)
    decisions = load_decisions(settings.db_path) if settings.db_path.exists() else {}

    # A file the user confirmed stays available even when dedup hides it.
    accepted = {path for files in decisions.values() for path, ok in files.items() if ok}
    hidden = accepted - {str(t.path) for t in local}
    if hidden:
        everything = all_tracks(settings.db_path, primary_only=False)
        local = [*local, *(t for t in everything if str(t.path) in hidden)]

    def _match_progress(done: int, total: int) -> None:
        _emit(on_progress, stage="match", done=done, total=total)

    return match_tracks(
        spotify_tracks,
        local,
        threshold=settings.match_threshold,
        on_progress=_match_progress,
        decisions=decisions,
    )
