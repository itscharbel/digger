from __future__ import annotations

import re
import unicodedata

# Patterns that indicate featured artists or version suffixes — remove before matching
_FEAT_RE = re.compile(
    r"\((?:feat|ft|with|featuring)\.?\s[^)]*\)"
    r"|(?:\s+(?:feat|ft|featuring)\.?\s+.+)$",
    re.IGNORECASE,
)
_PARENS_RE = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_PUNCTUATION_RE = re.compile(r"[^\w\s-]")
_MULTI_SPACE_RE = re.compile(r"\s+")


def normalize(text: str) -> str:
    """Return a normalized, comparable string for fuzzy matching."""
    if not text:
        return ""
    # Unicode NFC → consistent representation of accented chars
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
