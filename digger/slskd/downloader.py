from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from rich import box
from rich.console import Console
from rich.table import Table

from digger.slskd.client import SlskdClient
from digger.spotify.models import SpotifyTrack

console = Console()

# Parallelism for bulk (auto / web) searches. slskd handles concurrent searches fine;
# keep the pool small to stay polite to the Soulseek network.
_SEARCH_WORKERS = 4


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


def _format_size(size: int) -> str:
    if size >= 1_000_000:
        return f"{size / 1_000_000:.1f} MB"
    if size >= 1_000:
        return f"{size / 1_000:.0f} KB"
    return f"{size} B"


def best_match(
    track: SpotifyTrack,
    client: SlskdClient,
    format_pref: str = "any",
    min_bitrate: int = 0,
    allowed_formats: list[str] | None = None,
) -> dict | None:
    """Search slskd for a track and return the top-ranked candidate file, or None."""
    responses = client.search(f"{track.primary_artist} {track.title}")
    files = _flatten_results(responses, format_pref, min_bitrate, allowed_formats)
    return files[0] if files else None


def download_auto(
    tracks: list[SpotifyTrack],
    client: SlskdClient,
    format_pref: str = "any",
    min_bitrate: int = 0,
) -> None:
    """Queue the best result for each track automatically, skipping tracks with no results.

    Searches run in parallel (slow network round-trips); results are then reported and
    queued in the original track order.
    """
    if not tracks:
        console.print("[dim]No tracks to download.[/dim]")
        return

    with ThreadPoolExecutor(max_workers=_SEARCH_WORKERS) as pool:
        # Preserve input order so the report reads top-to-bottom like the playlist.
        searched = list(pool.map(lambda t: _safe_best_match(t, client, format_pref, min_bitrate), tracks))

    skipped: list[str] = []
    for i, (track, outcome) in enumerate(zip(tracks, searched, strict=True), 1):
        query = f"{track.primary_artist} {track.title}"
        console.print(f"[bold cyan][{i}/{len(tracks)}][/bold cyan] {query}", end=" … ")

        best, error = outcome
        if error is not None:
            console.print(f"[red]search error: {error}[/red]")
            skipped.append(str(track))
            continue
        if best is None:
            console.print("[yellow]no results, skipped[/yellow]")
            skipped.append(str(track))
            continue

        fname = best["filename"].split("\\")[-1].split("/")[-1]
        try:
            client.queue_download(best["username"], best["filename"], best["size"])
            console.print(f"[green]queued[/green] {fname} from [bold]{best['username']}[/bold]")
        except Exception as exc:
            console.print(f"[red]queue failed: {exc}[/red]")
            skipped.append(str(track))

    if skipped:
        console.print(f"\n[yellow]Skipped {len(skipped)} track(s):[/yellow]")
        for s in skipped:
            console.print(f"  [dim]• {s}[/dim]")


def _safe_best_match(
    track: SpotifyTrack,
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


def download_interactive(tracks: list[SpotifyTrack], client: SlskdClient) -> None:
    if not tracks:
        console.print("[dim]No tracks to download.[/dim]")
        return

    for i, track in enumerate(tracks, 1):
        query = f"{track.primary_artist} {track.title}"
        console.print(f"\n[bold cyan][{i}/{len(tracks)}][/bold cyan] Searching: [italic]{query}[/italic]")

        try:
            responses = client.search(query)
        except Exception as exc:
            console.print(f"[red]Search failed: {exc}[/red]")
            continue

        files = _flatten_results(responses)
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
