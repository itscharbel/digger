import struct
import wave

import pytest
from mutagen.aiff import AIFF
from mutagen.id3 import TIT2, TPE1, TSRC
from mutagen.wave import WAVE

from digger.library.scanner import _parse_stem, scan_dirs


def _write_aiff(path):
    """One second of silence: mono, 16 bit, 8000 Hz."""
    rate = bytes.fromhex("400bfa00000000000000")  # 8000.0 as an 80-bit float
    comm = b"COMM" + struct.pack(">IhIh", 18, 1, 8000, 16) + rate
    ssnd = b"SSND" + struct.pack(">III", 8 + 16000, 0, 0) + bytes(16000)
    body = b"AIFF" + comm + ssnd
    path.write_bytes(b"FORM" + struct.pack(">I", len(body)) + body)


def _write_wav(path):
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(8000)
        f.writeframes(bytes(16000))


@pytest.mark.parametrize("name, write, tagger", [
    ("song.aiff", _write_aiff, AIFF),
    ("song.aif", _write_aiff, AIFF),
    ("song.wav", _write_wav, WAVE),
])
def test_scan_reads_tags_of_uncompressed_files(tmp_path, name, write, tagger):
    write(tmp_path / name)
    audio = tagger(tmp_path / name)
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=["حبيبي"]))
    audio.tags.add(TPE1(encoding=3, text=["Fairuz"]))
    audio.tags.add(TSRC(encoding=3, text=["USUM70900001"]))
    audio.save()

    [track] = scan_dirs([tmp_path], show_progress=False)

    assert (track.title, track.artist, track.isrc) == ("حبيبي", "Fairuz", "USUM70900001")
    assert track.duration == 1.0


def test_untagged_aiff_falls_back_to_the_file_name(tmp_path):
    _write_aiff(tmp_path / "Artist - Song.aiff")
    [track] = scan_dirs([tmp_path], show_progress=False)
    assert (track.title, track.artist) == ("Artist - Song", "")


def test_aiff_is_kept_over_mp3():
    from pathlib import Path

    from digger.library.models import LocalTrack

    aiff, mp3 = (LocalTrack(Path(n), "", "", "", 1.0) for n in ("a.aiff", "a.mp3"))
    assert aiff.format_rank > mp3.format_rank


def test_parse_stem_simple():
    title, artist = _parse_stem("Creep")
    assert title == "Creep"
    assert artist == ""


def test_parse_stem_with_dashes_leaves_artist_blank():
    # Real-world case: "01 - Radiohead - Creep" should NOT split into a bad artist
    title, artist = _parse_stem("01 - Radiohead - Creep")
    assert title == "01 - Radiohead - Creep"
    assert artist == ""


def test_parse_stem_boc_style():
    title, artist = _parse_stem("Boards of Canada - Geogaddi - 01 - Music Is Math")
    assert title == "Boards of Canada - Geogaddi - 01 - Music Is Math"
    assert artist == ""


def test_parse_stem_strips_whitespace():
    title, artist = _parse_stem("  Spaced Out  ")
    assert title == "Spaced Out"
    assert artist == ""
