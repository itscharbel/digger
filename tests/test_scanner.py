from digger.library.scanner import _parse_stem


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
