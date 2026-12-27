from __future__ import annotations

from rich import box
from rich.console import Console
from rich.table import Table

from digger.library.models import LocalTrack
from digger.matcher.engine import MatchResult

console = Console()


def _short_path(track: LocalTrack) -> str:
    p = track.path
    try:
        return str(p.relative_to(p.home()))
    except ValueError:
        return str(p)


def render_report(results: list[MatchResult], duplicates: list[LocalTrack] | None = None) -> None:
    matched = [r for r in results if r.status == "matched"]
    uncertain = [r for r in results if r.status == "uncertain"]
    unmatched = [r for r in results if r.status == "unmatched"]

    if matched:
        t = Table(title="Matched", box=box.SIMPLE_HEAD, show_lines=False)
        t.add_column("Spotify Track", style="green", no_wrap=False)
        t.add_column("Local File", style="dim", no_wrap=False)
        t.add_column("Score", justify="right", style="green")
        for r in matched:
            t.add_row(str(r.spotify_track), _short_path(r.local_track), f"{r.score:.0f}")
        console.print(t)

    if uncertain:
        t = Table(title="Uncertain — review manually", box=box.SIMPLE_HEAD, show_lines=False)
        t.add_column("Spotify Track", style="yellow", no_wrap=False)
        t.add_column("Best Local Match", style="dim", no_wrap=False)
        t.add_column("Score", justify="right", style="yellow")
        t.add_column("Why", style="dim", no_wrap=False)
        for r in uncertain:
            local_str = _short_path(r.local_track) if r.local_track else "—"
            why = r.candidates[0].reason if r.candidates else ""
            t.add_row(str(r.spotify_track), local_str, f"{r.score:.0f}", why)
        console.print(t)

    if unmatched:
        t = Table(title="Unmatched — not found locally", box=box.SIMPLE_HEAD, show_lines=False)
        t.add_column("Spotify Track", style="red", no_wrap=False)
        t.add_column("Artists", style="dim", no_wrap=False)
        t.add_column("Closest files you own", style="dim", no_wrap=False)
        for r in unmatched:
            owned = "\n".join(f"{_short_path(c.local_track)} ({c.reason})" for c in r.candidates)
            t.add_row(r.spotify_track.title, ", ".join(r.spotify_track.artists), owned)
        console.print(t)

    if duplicates:
        t = Table(title="Duplicate local files (lower-quality copy)", box=box.SIMPLE_HEAD, show_lines=False)
        t.add_column("Title", style="dim", no_wrap=False)
        t.add_column("Path", style="dim", no_wrap=False)
        for d in duplicates:
            t.add_row(str(d), _short_path(d))
        console.print(t)

    total = len(results)
    console.print(
        f"\n[bold]Summary:[/bold] "
        f"[green]{len(matched)} matched[/green], "
        f"[yellow]{len(uncertain)} uncertain[/yellow], "
        f"[red]{len(unmatched)} unmatched[/red] "
        f"out of {total} tracks."
    )
