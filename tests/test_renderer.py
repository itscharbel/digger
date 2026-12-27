from pathlib import Path

from rich.console import Console

import digger.report.renderer as renderer
from digger.domain.track import Track
from digger.library.models import LocalTrack
from digger.matcher.engine import match_tracks


def test_report_shows_the_owned_original_and_reason_for_a_missing_remix(monkeypatch):
    console = Console(width=200, record=True, quiet=False)
    monkeypatch.setattr(renderer, "console", console)
    wanted = Track("Strobe (Dimension Remix)", ("deadmau5",), "", 0, "uri:1")
    owned = LocalTrack(Path("/m/original.flac"), "Strobe (Original Mix)", "deadmau5", "", 1.0)

    renderer.render_report(match_tracks([wanted], [owned]))

    text = console.export_text()
    assert "/m/original.flac" in text
    assert "same title, different remix" in text
