from __future__ import annotations

from pathlib import Path

import click
from rich.console import Console
from tqdm import tqdm

from digger.config import ConfigError, Settings
from digger.services.scan import DEFAULT_MAX_AGE

console = Console()


_bar = None


def _scan_bar(done: int, total: int) -> None:
    global _bar
    if _bar is None:
        _bar = tqdm(total=total, desc="Scanning", unit="file")
    _bar.update(done - _bar.n)
    if done >= total:
        _bar.close()
        _bar = None


def _cli_progress(event: dict) -> None:
    """Render core progress events as the CLI's familiar console output."""
    stage = event.get("stage")
    if stage == "scan":
        _scan_bar(event["done"], event["total"])
    elif stage == "scan_initial":
        console.print("[dim]No index found. Running initial scan…[/dim]")
    elif stage == "scan_done":
        console.print(
            f"[dim]Index updated: {event['added']} added, "
            f"{event['updated']} updated, {event['removed']} removed.[/dim]"
        )
    elif stage == "spotify":
        ev = event.get("event")
        if ev == "playlist":
            console.print(f"[dim]Fetching playlist: {event['url']}[/dim]")
        elif ev == "liked":
            console.print("[dim]Fetching liked songs…[/dim]")
        elif ev == "loaded":
            console.print(f"[bold]{event['count']}[/bold] Spotify tracks loaded.")


def _confirm(prompt: str, default: bool) -> bool:
    return click.confirm(prompt, default=default)


def _validate_spotify(settings: Settings) -> None:
    try:
        settings.validate_spotify()
    except ConfigError as exc:
        raise click.ClickException(str(exc)) from exc


# Shared scan option decorators
_scan_options = [
    click.option("--skip-scan", is_flag=True, default=False, help="Use existing index without scanning."),
    click.option("--force-scan", is_flag=True, default=False, help="Always rescan without prompting."),
    click.option("--max-age", default=DEFAULT_MAX_AGE, show_default=True, metavar="MINUTES",
                 help="Threshold in minutes: prompt defaults to Yes above this age."),
]


def _add_scan_options(f):
    for opt in reversed(_scan_options):
        f = opt(f)
    return f


@click.group()
def main() -> None:
    """Digger — match your Spotify library against local audio files."""


@main.command()
@click.argument("dirs", nargs=-1, type=click.Path(exists=True, file_okay=False))
@click.option("--db", default=None, help="Path to SQLite index (overrides DB_PATH env var)")
def scan(dirs: tuple[str, ...], db: str | None) -> None:
    """Scan DIRS for audio files and update the local index."""
    from digger.services.scan import scan_library

    settings = Settings()
    if db:
        settings.db_path = Path(db).expanduser()

    scan_dirs_list = [Path(d) for d in dirs] if dirs else settings.library_dirs
    if not scan_dirs_list:
        raise click.UsageError("No directories to scan. Pass dirs or set LIBRARY_DIRS in .env.")

    console.print(f"Scanning {len(scan_dirs_list)} director(y/ies)…")
    stats = scan_library(settings, scan_dirs_list, on_progress=_cli_progress)
    console.print(
        f"[green]Done.[/green] "
        f"{stats['added']} added, {stats['updated']} updated, {stats['removed']} removed."
    )


@main.command()
@click.option("--playlist", "-p", multiple=True, metavar="URL", help="Spotify playlist URL (repeatable)")
@click.option("--liked-songs", is_flag=True, help="Include your Liked Songs library")
@click.option("--threshold", "-t", default=None, type=int, help="Match threshold 0-100 (default 85)")
@click.option("--db", default=None, help="Path to SQLite index")
@click.option("--show-duplicates", is_flag=True, default=False, help="Show duplicate local files in report")
@_add_scan_options
def match(
    playlist: tuple[str, ...],
    liked_songs: bool,
    threshold: int | None,
    db: str | None,
    show_duplicates: bool,
    skip_scan: bool,
    force_scan: bool,
    max_age: int,
) -> None:
    """Fetch Spotify tracks and match against the local index."""
    from digger.report.renderer import render_report
    from digger.services.match import collect_spotify_tracks, run_match
    from digger.services.scan import smart_scan
    from digger.storage.tracks import all_tracks, duplicate_tracks

    if not playlist and not liked_songs:
        raise click.UsageError("Provide at least one --playlist URL or --liked-songs.")

    settings = Settings()
    _validate_spotify(settings)
    if db:
        settings.db_path = Path(db).expanduser()
    if threshold is not None:
        settings.match_threshold = threshold

    smart_scan(
        settings, skip=skip_scan, force=force_scan, max_age_minutes=max_age,
        confirm=_confirm, on_progress=_cli_progress,
    )

    local = all_tracks(settings.db_path)
    if not local:
        raise click.ClickException(
            "Local index is empty. Run `digger scan <dir>` first or set LIBRARY_DIRS."
        )
    console.print(f"[bold]{len(local)}[/bold] local tracks in index.")

    sp_tracks = collect_spotify_tracks(settings, playlist, liked_songs, on_progress=_cli_progress)
    if not sp_tracks:
        raise click.ClickException("No Spotify tracks fetched.")

    results = run_match(settings, sp_tracks, local)
    dups = duplicate_tracks(settings.db_path) if show_duplicates else None
    render_report(results, duplicates=dups)


@main.command()
@click.option("--playlist", "-p", multiple=True, metavar="URL", help="Spotify playlist URL (repeatable)")
@click.option("--liked-songs", is_flag=True, help="Include your Liked Songs library")
@click.option("--threshold", "-t", default=None, type=int, help="Match threshold 0-100 (default 85)")
@click.option("--db", default=None, help="Path to SQLite index")
@click.option("--slskd-url", default=None, help="slskd base URL (overrides SLSKD_URL)")
@click.option("--slskd-user", default=None, help="slskd username (overrides SLSKD_USERNAME)")
@click.option("--slskd-pass", default=None, help="slskd password (overrides SLSKD_PASSWORD)")
@click.option("--auto-download", is_flag=True, default=False,
              help="Auto-pick best result per track (flac > mp3, most files shared) without prompting.")
@_add_scan_options
def download(
    playlist: tuple[str, ...],
    liked_songs: bool,
    threshold: int | None,
    db: str | None,
    slskd_url: str | None,
    slskd_user: str | None,
    slskd_pass: str | None,
    auto_download: bool,
    skip_scan: bool,
    force_scan: bool,
    max_age: int,
) -> None:
    """Match tracks then queue unmatched ones via slskd (interactive by default)."""
    from digger.acquire.soulseek.downloader import download_interactive
    from digger.report.renderer import render_report
    from digger.services import acquire as dl
    from digger.services.match import collect_spotify_tracks, run_match
    from digger.services.scan import smart_scan
    from digger.storage.tracks import all_tracks

    if not playlist and not liked_songs:
        raise click.UsageError("Provide at least one --playlist URL or --liked-songs.")

    settings = Settings()
    _validate_spotify(settings)
    if db:
        settings.db_path = Path(db).expanduser()
    if threshold is not None:
        settings.match_threshold = threshold
    if slskd_url:
        settings.slskd_url = slskd_url
    if slskd_user:
        settings.slskd_username = slskd_user
    if slskd_pass:
        settings.slskd_password = slskd_pass

    smart_scan(
        settings, skip=skip_scan, force=force_scan, max_age_minutes=max_age,
        confirm=_confirm, on_progress=_cli_progress,
    )

    local = all_tracks(settings.db_path)
    if not local:
        raise click.ClickException(
            "Local index is empty. Run `digger scan <dir>` first or set LIBRARY_DIRS."
        )

    sp_tracks = collect_spotify_tracks(settings, playlist, liked_songs, on_progress=_cli_progress)
    if not sp_tracks:
        raise click.ClickException("No Spotify tracks fetched.")

    results = run_match(settings, sp_tracks, local)
    render_report(results)

    unmatched = [r.spotify_track for r in results if r.status == "unmatched"]
    if not unmatched:
        console.print("[green]Nothing to download — all tracks matched![/green]")
        return

    try:
        client = dl.connect(settings)
    except dl.SlskdError as exc:
        raise click.ClickException(f"{exc} Is it running?") from exc

    console.print(f"\n[bold]{len(unmatched)}[/bold] unmatched tracks — starting download session.\n")
    if auto_download:
        _auto_download(unmatched, client)
    else:
        download_interactive(unmatched, client)


def _auto_download(tracks: list, client) -> None:
    from digger.services import acquire as dl

    skipped: list[str] = []

    def _report(event: dict) -> None:
        if event["status"] == "searching":
            return
        console.print(
            f"[bold cyan][{event['done']}/{event['total']}][/bold cyan] {event['track']}", end=" … ")
        if event["status"] == "queued":
            best = event["candidate"]
            fname = best["filename"].split("\\")[-1].split("/")[-1]
            console.print(f"[green]queued[/green] {fname} from [bold]{best['username']}[/bold]")
            return
        if event["status"] == "skipped":
            console.print("[yellow]no results, skipped[/yellow]")
        else:
            what = "queue failed" if event.get("queue_failed") else "search error"
            console.print(f"[red]{what}: {event['error']}[/red]")
        skipped.append(event["playlist_track"])

    dl.acquire(tracks, soulseek=dl.SoulseekSource(client), on_progress=_report)
    if skipped:
        console.print(f"\n[yellow]Skipped {len(skipped)} track(s):[/yellow]")
        for s in skipped:
            console.print(f"  [dim]• {s}[/dim]")


@main.command()
@click.option(
    "--format", "fmt",
    type=click.Choice(["csv", "json"], case_sensitive=False),
    default="csv",
    show_default=True,
    help="Output format.",
)
@click.option("--db", default=None, help="Path to SQLite index")
@click.option("--all", "include_duplicates", is_flag=True, default=False, help="Include duplicate files")
def export(fmt: str, db: str | None, include_duplicates: bool) -> None:
    """Export the local index to digger-library.csv or digger-library.json."""
    from digger.export.library import write_file
    from digger.storage.tracks import all_tracks

    settings = Settings()
    if db:
        settings.db_path = Path(db).expanduser()

    tracks = all_tracks(settings.db_path, primary_only=not include_duplicates)
    if not tracks:
        raise click.ClickException("Index is empty. Run `digger scan` first.")

    out = Path(f"digger-library.{fmt}")
    write_file(tracks, out, fmt)

    console.print(f"[green]Exported {len(tracks)} tracks →[/green] {out}")


@main.command()
@click.option("--host", default="127.0.0.1", show_default=True, help="Host to bind the web server.")
@click.option("--port", default=8765, show_default=True, type=int, help="Port to bind the web server.")
@click.option("--no-open", is_flag=True, default=False, help="Do not open a browser automatically.")
@click.option("--no-slskd", is_flag=True, default=False, help="Do not auto-start the managed slskd engine.")
def serve(host: str, port: int, no_open: bool, no_slskd: bool) -> None:
    """Launch the local web UI in your browser."""
    try:
        import uvicorn  # noqa: F401
    except ImportError as exc:
        raise click.ClickException(
            "Web dependencies are not installed. Run: pip install 'digger[web]'"
        ) from exc

    import threading
    import webbrowser

    from digger.web.app import create_app

    settings = Settings()
    app = create_app(settings)

    # Auto-start the download engine if configured, so it's ready when the page loads.
    if not no_slskd and settings.slskd_managed and settings.slsk_username and settings.slsk_password:
        from digger.acquire.soulseek.manager import SlskdError

        def _boot_engine() -> None:
            try:
                app.state.slskd_manager.start()
                console.print("[dim]Download engine (slskd) started.[/dim]")
            except SlskdError as exc:
                console.print(f"[yellow]Could not start slskd engine:[/yellow] {exc}")

        threading.Thread(target=_boot_engine, daemon=True).start()

    url = f"http://{host}:{port}"
    console.print(f"[bold green]digger[/bold green] web UI → [link={url}]{url}[/link]")
    if not no_open:
        # Open the browser shortly after the server starts accepting connections.
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    import uvicorn

    uvicorn.run(app, host=host, port=port, log_level="warning")


@main.group()
def slskd() -> None:
    """Manage the local slskd download engine."""


@slskd.command("start")
def slskd_start() -> None:
    """Download (if needed) and start the slskd engine."""
    from digger.acquire.soulseek.manager import SlskdError, SlskdManager
    from digger.config import ConfigError

    settings = Settings()
    mgr = SlskdManager(settings)

    def _progress(ev: dict) -> None:
        if ev.get("status") == "downloading" and ev.get("total"):
            pct = ev["done"] / ev["total"] * 100
            console.print(f"[dim]Downloading slskd… {pct:.0f}%[/dim]", end="\r")
        elif ev.get("status") == "extracting":
            console.print("[dim]Extracting…[/dim]")

    try:
        settings.validate_soulseek()
        status = mgr.start(on_progress=_progress)
    except (ConfigError, SlskdError) as exc:
        raise click.ClickException(str(exc)) from exc
    console.print(f"[green]slskd running[/green] on port {status['port']}.")


@slskd.command("stop")
def slskd_stop() -> None:
    """Stop the slskd engine started by digger."""
    from digger.acquire.soulseek.manager import SlskdManager

    SlskdManager(Settings()).stop()
    console.print("[green]Stopped.[/green]")


@slskd.command("status")
def slskd_status_cmd() -> None:
    """Show slskd engine status."""
    from digger.acquire.soulseek.manager import SlskdManager

    status = SlskdManager(Settings()).status()
    state = "running" if status["running"] else "stopped"
    console.print(
        f"slskd: [bold]{state}[/bold] · port {status['port']} · "
        f"binary {'present' if status['binary_present'] else 'not downloaded'}"
    )


@slskd.command("install")
def slskd_install() -> None:
    """Pre-download the slskd binary without starting it."""
    from digger.acquire.soulseek.manager import SlskdError, SlskdManager

    try:
        path = SlskdManager(Settings()).ensure_binary()
    except SlskdError as exc:
        raise click.ClickException(str(exc)) from exc
    console.print(f"[green]slskd ready →[/green] {path}")


@main.command("run")
@click.argument("dirs", nargs=-1, type=click.Path(exists=True, file_okay=False))
@click.option("--playlist", "-p", multiple=True, metavar="URL")
@click.option("--liked-songs", is_flag=True)
@click.option("--threshold", "-t", default=None, type=int)
@click.option("--db", default=None)
@click.option("--slskd-url", default=None)
@click.option("--slskd-user", default=None)
@click.option("--slskd-pass", default=None)
@click.pass_context
def run_all(ctx: click.Context, dirs, playlist, liked_songs, threshold, db, slskd_url, slskd_user, slskd_pass) -> None:
    """Scan, match, and download in one shot."""
    ctx.invoke(scan, dirs=dirs, db=db)
    ctx.invoke(
        download,
        playlist=playlist,
        liked_songs=liked_songs,
        threshold=threshold,
        db=db,
        slskd_url=slskd_url,
        slskd_user=slskd_user,
        slskd_pass=slskd_pass,
        skip_scan=True,   # scan already ran above
        force_scan=False,
        max_age=DEFAULT_MAX_AGE,
    )
