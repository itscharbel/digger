"""UI-agnostic orchestration shared by the CLI and the web app.

These functions never print. They take a ``Settings`` plus optional callbacks:

- ``on_progress(event: dict)`` receives staged progress events, e.g.
  ``{"stage": "scan", "done": 812, "total": 1024}`` or
  ``{"stage": "spotify", "event": "playlist", "url": ...}``.
- ``confirm(prompt: str, default: bool) -> bool`` decides interactive prompts
  (the CLI passes ``click.confirm``; the web supplies its own decision).
"""

from __future__ import annotations

from collections.abc import Callable

from digger.config import Settings

ProgressFn = Callable[[dict], None] | None


def _emit(on_progress: ProgressFn, **event) -> None:
    if on_progress:
        on_progress(event)


def collect_spotify_tracks(
    settings: Settings,
    playlists: tuple[str, ...] | list[str] = (),
    liked_songs: bool = False,
    *,
    on_progress: ProgressFn = None,
) -> list:
    """Fetch and de-duplicate tracks from Spotify and/or SoundCloud playlists."""
    from digger.sources.soundcloud import fetch_playlist as sc_fetch
    from digger.sources.soundcloud import is_soundcloud_url
    from digger.sources.spotify import fetch_liked_songs, fetch_playlist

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


def needs_spotify(playlists: tuple[str, ...] | list[str], liked_songs: bool) -> bool:
    """SoundCloud playlists work without Spotify credentials; everything else needs them."""
    from digger.sources.soundcloud import is_soundcloud_url

    return liked_songs or any(not is_soundcloud_url(u) for u in playlists)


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
