"""Terminal picker: search each missing track and let the user choose a file."""

from __future__ import annotations

from rich import box
from rich.console import Console
from rich.table import Table

from digger.domain.track import Track
from digger.services import acquire as dl

console = Console()


def _format_size(size: int) -> str:
    if size >= 1_000_000:
        return f"{size / 1_000_000:.1f} MB"
    if size >= 1_000:
        return f"{size / 1_000:.0f} KB"
    return f"{size} B"


def download_interactive(tracks: list[Track], client: dl.SlskdClient) -> None:
    if not tracks:
        console.print("[dim]No tracks to download.[/dim]")
        return

    for i, track in enumerate(tracks, 1):
        query = f"{track.primary_artist} {track.title}"
        console.print(f"\n[bold cyan][{i}/{len(tracks)}][/bold cyan] Searching: [italic]{query}[/italic]")

        try:
            files = dl.search_soulseek(client, query)
        except Exception as exc:
            console.print(f"[red]Search failed: {exc}[/red]")
            continue

        if not files:
            console.print("[yellow]No results found.[/yellow]")
            continue

        t = Table(box=box.SIMPLE_HEAD, show_lines=False)
        t.add_column("#", justify="right", style="dim", width=3)
        t.add_column("Filename", no_wrap=False)
        t.add_column("User", style="dim")
        t.add_column("Size", justify="right", style="dim")
        for idx, f in enumerate(files, 1):
            fname = f["filename"].split("\\")[-1].split("/")[-1]
            t.add_row(str(idx), fname, f["username"], _format_size(f["size"]))
        console.print(t)

        while True:
            raw = console.input(
                f"[bold]Pick[/bold] [1-{len(files)}] / [bold]s[/bold]kip / [bold]q[/bold]uit: "
            ).strip().lower()

            if raw == "q":
                console.print("[dim]Quitting download session.[/dim]")
                return
            if raw == "s":
                console.print("[dim]Skipped.[/dim]")
                break
            if raw.isdigit():
                idx = int(raw)
                if 1 <= idx <= len(files):
                    chosen = files[idx - 1]
                    try:
                        client.queue_download(
                            chosen["username"],
                            chosen["filename"],
                            chosen["size"],
                        )
                        console.print(
                            f"[green]Queued:[/green] {chosen['filename'].split(chr(92))[-1].split('/')[-1]}"
                            f" from [bold]{chosen['username']}[/bold]"
                        )
                    except Exception as exc:
                        console.print(f"[red]Failed to queue: {exc}[/red]")
                    break
                console.print(f"[red]Please enter a number between 1 and {len(files)}.[/red]")
            else:
                console.print("[red]Invalid input.[/red]")
