import pytest

from digger.matcher.normalizer import normalize


@pytest.mark.parametrize("raw, expected", [
    # Basic lowercasing
    ("CREEP", "creep"),
    # Punctuation stripped
    ("Mr. Brightside", "mr brightside"),
    # Featured artist in parens
    ("Alright (feat. Pharrell Williams)", "alright"),
    # Featured artist inline
    ("Alright feat. Pharrell Williams", "alright"),
    # ft. variant
    ("Song ft. Someone", "song"),
    # Remaster parenthetical
    ("God Only Knows (2015 Remaster)", "god only knows"),
    # ALL CAPS with feat
    ("SONG FEAT. ARTIST", "song"),
    # Accented chars: NFC normalized + lowercased
    ("Ágætis byrjun", "ágætis byrjun"),
    # Hyphens within words preserved
    ("Lo-fi beats", "lo-fi beats"),
    # Extra whitespace collapsed
    ("  spaced   out  ", "spaced out"),
    # Empty string
    ("", ""),
    # Brackets
    ("Track [Live Version]", "track"),
])
def test_normalize(raw, expected):
    assert normalize(raw) == expected
