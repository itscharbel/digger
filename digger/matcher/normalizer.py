from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple

# Patterns that indicate featured artists or version suffixes — remove before matching
_FEAT_RE = re.compile(
    r"\((?:feat|ft|with|featuring)\.?\s[^)]*\)"
    r"|(?:\s+(?:feat|ft|featuring)\.?\s+.+)$",
    re.IGNORECASE,
)
_PARENS_RE = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_PUNCTUATION_RE = re.compile(r"[^\w\s-]")
_MULTI_SPACE_RE = re.compile(r"\s+")

# Latin accents and Arabic vowel marks. Only these: in Japanese or Hindi a combining
# mark is part of the letter. Decomposition already splits the hamza off أ إ آ ؤ ئ.
_MARKS_RE = re.compile("[\u0300-\u036f\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed]")
_LETTERS = str.maketrans({"ٱ": "ا", "ى": "ي", "ی": "ي", "ک": "ك", "ة": "ه", "ـ": None})


# Titles come from the internet. Several patterns here take quadratic time on very long
# input or long runs of spaces, so every entry point goes through _tidy first.
_MAX_LENGTH = 512


def _tidy(text: str) -> str:
    return " ".join(text.split())[:_MAX_LENGTH].rstrip()


def normalize(text: str) -> str:
    """Return a normalized, comparable string for fuzzy matching."""
    text = _tidy(text)
    if not text:
        return ""
    text = _MARKS_RE.sub("", unicodedata.normalize("NFKD", text)).translate(_LETTERS)
    text = unicodedata.normalize("NFC", text)
    # Strip featured artist patterns before lowercasing (handles ALL CAPS feat. tags)
    text = _FEAT_RE.sub("", text)
    # Remove remaining parenthetical content (remasters, live versions, etc.)
    text = _PARENS_RE.sub("", text)
    text = text.lower()
    # Strip punctuation except hyphens embedded within words
    text = _PUNCTUATION_RE.sub(" ", text)
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    return text


# ------------------------------------------------------------------ versions

_BRACKET_RE = re.compile(r"\(([^()\[\]]*)\)|\[([^()\[\]]*)\]")
_DASH_RE = re.compile(r"\s+[-–—]\s+")
_SEGMENT_FEAT_RE = re.compile(r"^(?:(?i:feat|ft|featuring)\.?|with)\s+(.+)$")
_INLINE_FEAT_RE = re.compile(
    r"\s+(?:feat|ft|featuring)\.?\s+(.+?)(?=\s+[-–—]\s|$)", re.IGNORECASE
)
_REMASTER_RE = re.compile(
    r"(?:\b\d{4}\s+)?(?:\bdigital(?:ly)?\s+)?\bremaster(?:ed)?\b(?:\s+version)?(?:\s+\d{4})?",
    re.IGNORECASE,
)
# Position matters: "Live at X" and "Club Edit" are versions, while "Live Forever" and
# "Dub Be Good to Me" are titles.
_VERSION_RE = re.compile(
    r"^live(?:$|\s+(?:at|from|in|on|version|session|\d+)\b)"
    r"|\b(?:remix(?:ed)?|rmx)\b"
    r"|\b(?:mix|mixed|re-?edit|edit|dub|version|extended|instrumental|vip|bootleg|rework"
    r"|refix|flip|mashup|acoustic|a ?cappella|acapella|demo|reprise|slowed|sped up)"
    r"(?:\s+v?\d[\d.]*)?$",
    re.IGNORECASE,
)
# Leftovers of download sites and DJ pools: web addresses, then a trailing Camelot key
# with BPM ("10A 148", "122 - 4A") or a BPM right after a bracket ("(X Remix) 127").
_URL_RE = re.compile(r"[(\[]?\s*(?:(?:https?://|www\.)\S+|\S+\.(?:com|net|org)\b)[)\]]?", re.IGNORECASE)
_DJ_SUFFIX_RE = re.compile(
    r"\s+(?:\d{1,2}[AB]\s+\d{2,3}|\d{2,3}\s*-\s*\d{1,2}[AB]|(?<=[)\]]\s)\d{2,3})\s*$"
)
_TRACK_NUMBER_RE = re.compile(r"^\d{1,2}(?:\.| -)\s+")
_ARTIST_SPLIT_RE = re.compile(
    r"[,;/&]|\s(?:x|vs\.?|feat\.?|ft\.?|f\.|featuring|and)\s", re.IGNORECASE
)
_NOISE_RE = re.compile(
    r"^official\b|\b(?:audio|video|lyrics?|visuali[sz]er|soundtrack)$|^from [\"“']"
    r"|^(?:explicit|(?:intro )?(?:clean|dirty)|hq|hd|mono|stereo|free (?:download|dl)|out now|premiere|bonus track)$",
    re.IGNORECASE,
)


class ParsedTitle(NamedTuple):
    title: str
    version: str  # "" when the title names none
    featured: tuple[str, ...]


def _split_artists(text: str) -> list[str]:
    return [a.strip() for a in re.split(r",|\s&\s", text) if a.strip()]


def parse_title(raw: str) -> ParsedTitle:
    """Split "Strobe (Dimension Remix) [feat. X]" into title, version and featured artists.

    Bracketed text that is neither a version nor noise, like "(Part 1)", stays in the title.
    """
    # ponytail: an untagged "Artist - Song Remix" file reads as version "Song Remix" of
    # "Artist", since it looks just like "Song - Someone Remix". Needs a tag to tell apart.
    raw = _tidy(raw)
    cleaned = _DJ_SUFFIX_RE.sub("", _URL_RE.sub("", raw))
    versions: list[str] = []
    featured: list[str] = []

    def classify(segment: str) -> str | None:
        """Return the version, "" for noise, or None when it belongs to the title."""
        segment = segment.strip()
        if m := _SEGMENT_FEAT_RE.match(segment):
            featured.extend(_split_artists(m[1]))
            return ""
        if (m := _INLINE_FEAT_RE.search(segment)) and _VERSION_RE.search(segment[:m.start()]):
            featured.extend(_split_artists(m[1]))
            segment = segment[:m.start()]
        rest, remastered = _REMASTER_RE.subn("", segment)
        rest = rest.strip(" -–—/,;")
        if _VERSION_RE.search(rest):
            return rest
        return "" if remastered else None

    def bracket(m: re.Match) -> str:
        segment = m[1] if m[1] is not None else m[2]
        version = classify(segment)
        if version is None and not _NOISE_RE.search(segment.strip()):
            return f" {segment} "
        if version:
            versions.append(version)
        return " "

    title, found = _BRACKET_RE.subn(bracket, cleaned)
    while found:  # nested brackets
        title, found = _BRACKET_RE.subn(bracket, title)

    while dashes := list(_DASH_RE.finditer(title)):
        version = classify(title[dashes[-1].end():])
        if version is None:
            break
        if version:
            versions.insert(0, version)
        title = title[:dashes[-1].start()]

    if m := _INLINE_FEAT_RE.search(title):
        featured.extend(_split_artists(m[1]))
        title = title[:m.start()] + title[m.end():]

    title = _MULTI_SPACE_RE.sub(" ", title).strip()
    if not title:  # nothing but a version: treat it as the title
        return ParsedTitle(raw, "", ())
    return ParsedTitle(title, " ".join(versions), tuple(featured))


def version_key(version: str) -> str:
    """Comparable form of a version. "" means the original."""
    words = ["remix" if w == "rmx" else w for w in normalize(version).split()]
    key = " ".join(w for w in words if w not in ("mix", "version"))
    return "" if key in ("original", "orig", "album") else key


def track_key(title: str, artist: str, version: str = "") -> tuple[str, str, str]:
    """(title, artist, version), equal for two copies of the same recording.

    ``version`` overrides the one written in the title.
    """
    parsed = parse_title(title if artist else _TRACK_NUMBER_RE.sub("", title))
    name = normalize(parsed.title) or parsed.title.lower()
    artist = normalize(artist)
    return (
        name.removeprefix(f"{artist} - "),  # some files repeat the artist in the title
        artist,
        version_key(version or parsed.version),
    )


def artist_names(*credits: str) -> list[str]:
    """Every single artist in credits like "ABC-D & goatbooY", normalized."""
    names = (normalize(n) for credit in credits for n in _ARTIST_SPLIT_RE.split(credit))
    return [n for n in names if n]


# ------------------------------------------------------------------ consonant skeleton

_ARABIC_RE = re.compile("[\u0620-\u064a]")
_ARABIZI_RE = re.compile(r"\b(?=[a-z2357]*[a-z])[a-z]*[2357][a-z2357]*\b")
_DOUBLED_RE = re.compile(r"([^\W\d])\1")
_SOUND_RE = re.compile(r"kh|sh|ch|gh|th|dh|.")

# Letters that sound alike share a code; anything absent (vowels, و ي ا ء ع) is dropped.
# ع goes too because plain Latin spelling omits it ("Eini" for عيني).
_SOUNDS = {
    code: letter
    for letter, codes in {
        "b": "b p ب پ", "t": "t th ت ث ط", "g": "g j gh ج غ گ", "h": "h 7 ح ه",
        "x": "kh 5 خ", "d": "d dh د ذ ض", "r": "r ر", "z": "z ز ظ", "s": "s س ص",
        "c": "sh ch ش چ", "f": "f v ف ڤ", "k": "k q c ق ك", "l": "l ل", "m": "m م",
        "n": "n ن", "ks": "x",
    }.items()
    for code in codes.split()
}


def script(text: str) -> str:
    """"arabic", "arabizi" (Latin with 7 3 5 2 as letters) or "latin" for normalized text."""
    if _ARABIC_RE.search(text):
        return "arabic"
    return "arabizi" if _ARABIZI_RE.search(text) else "latin"


def skeleton(text: str) -> str:
    """Consonants of a title in Arabic, Latin or Arabizi, comparable across scripts.

    Unrelated words collide (Nour and نار are both "nr"), so this may only suggest a match.
    """
    out = ""
    for word in re.split(r"[\s_-]+", normalize(text)):
        if word.isdigit():
            out += word
            continue
        sounds = "".join(
            _SOUNDS.get(s, "") for s in _SOUND_RE.findall(_DOUBLED_RE.sub(r"\1", word))
        )
        # A final h is usually silent: Fatma(h), فاطمة
        out += sounds.removesuffix("h")
    return out
