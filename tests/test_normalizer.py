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
    # Accents stripped, composed or decomposed
    ("Ágætis byrjun", "agætis byrjun"),
    ("Beyonce\u0301", "beyonce"),
    # Arabic: alef forms, alef maqsura, ta marbuta, tatweel, vowel marks
    ("أإآا", "اااا"),
    ("ليلى", "ليلي"),
    ("قهوة", "قهوه"),
    ("حـــب", "حب"),
    ("مُحَمَّد", "محمد"),
    # Marks that are letters in other scripts survive
    ("ガ", "ガ"),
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
