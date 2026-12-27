"""20 playlist entries, written the way Spotify writes them, against messy file tags.

The names are invented; the patterns come from real downloads.
"""

from pathlib import Path

import pytest

from digger.domain.track import Track
from digger.library.models import LocalTrack
from digger.matcher.engine import match_tracks

FILES = {
    "samra-kobalt": ("Samra (DJ Kobalt remix)", "Cedar Circuit"),
    "nassaytak": ("Nassaytak", "Cedar Circuit feat. Rana Test"),
    "nassaytak-m4rkab": ("Nassaytak (M4rkab Remix) 127", "Cedar Circuit & M4rkab F. Rana Test"),
    "ras": ("Bab El Bahr (Feat. Omar Example)", "Cedar Circuit"),
    "ras-4volt": ("Bab El Bahr (4Volt Remix)", "Cedar Circuit"),
    "sun": ("Sun Kett...", "Lina Placeholder"),
    "sun-sample": ("Sun Kett (Vera Sample Remix)", "Lina Placeholder"),
    "gravity-4volt": ("Gravity", "4Volt"),
    "gravity-mad": ("Gravity", "Mad Speaker & testluft"),
    "near-that": ("Near That (Orig. Mix) (Clean) 10A 148", "Orionis"),
    "goat": ("One Small Grey Goat", "ABC-D & goatbooY"),
    "enta-qamari": ("Enta Qamari  www.example-music.com", "Marlo K, Dalia Example"),
    "shapes": ("NOVALIAH - Shapes (feat. Max Muster) (Official Audio)", "NOVALIAH"),
    "quiet": ("Walking Hands - Quiet Thriller (DE MUSTER REMIX)", ""),
    "velvet": ("Velvet Bazaar", "Casbah Collective"),
    "variety": ("Variety (Tara Sample Remix) example-dj.com", "Hijazkar"),
    "dal-oi": ("Dal Oi", "Şputniks"),
    "zahr": ("Zahr", "Aria Test, Kian Test"),
    "zaffeh": ("09. Zaffeh", ""),
    "walad": ("Walad", "Cedar Circuit;Nader 909"),
}


@pytest.mark.parametrize("title, artists, status, file", [
    ("Samra - DJ Kobalt Remix", ("Cedar Circuit", "DJ Kobalt"), "matched", "samra-kobalt"),
    ("Samra", ("Cedar Circuit",), "unmatched", None),
    ("Nassaytak", ("Cedar Circuit", "Rana Test"), "matched", "nassaytak"),
    ("Nassaytak - M4RKAB Remix", ("Cedar Circuit", "M4RKAB"), "matched", "nassaytak-m4rkab"),
    ("Bab El Bahr (feat. Omar Example)", ("Cedar Circuit", "Omar Example"), "matched", "ras"),
    ("Bab El Bahr - 4Volt Remix", ("Cedar Circuit", "4Volt"), "matched", "ras-4volt"),
    ("Sun Kett - Vera Sample Remix", ("Lina Placeholder",), "matched", "sun-sample"),
    ("Gravity", ("4Volt",), "matched", "gravity-4volt"),
    ("Gravity", ("Mad Speaker", "testluft"), "matched", "gravity-mad"),
    ("Near That", ("Orionis",), "matched", "near-that"),
    ("One Small Grey Goat", ("ABC-D", "goatbooY"), "matched", "goat"),
    ("Enta Qamari", ("Marlo K", "Dalia Example"), "matched", "enta-qamari"),
    ("Shapes (feat. Max Muster)", ("NOVALIAH", "Max Muster"), "matched", "shapes"),
    ("Quiet Thriller - De Muster Remix", ("Walking Hands",), "matched", "quiet"),
    ("Quiet Thriller - 2005 Remaster", ("Walking Hands",), "unmatched", None),
    ("Velvet Bazaar", ("Casbah Collective",), "matched", "velvet"),
    ("Variety - Tara Sample Remix", ("Hijazkar", "Tara Sample"), "matched", "variety"),
    ("Dal Oi", ("Sputniks",), "matched", "dal-oi"),
    ("زهر", ("Aria Test", "Kian Test"), "uncertain", "zahr"),
    ("Zaffeh", ("Sami Example",), "uncertain", "zaffeh"),
])
def test_playlist_entry(title, artists, status, file):
    files = [LocalTrack(Path(name), t, a, "", 1.0) for name, (t, a) in FILES.items()]
    [result] = match_tracks([Track(title, artists, "", 0, "uri:1")], files)
    assert (result.status, result.local_track and result.local_track.path.name) == (status, file)
