"""Canonical keyword identity and literal matching for queries and ranking."""

import re
import unicodedata

# Compatibility normalization also folds fullwidth and small hyphens into ASCII.
_SEPARATORS = str.maketrans(dict.fromkeys("-‐‑‒–—―−", " "))


def normalize(text: str) -> str:
    """Normalize a matching copy, preserving symbols such as + and #."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(folded.translate(_SEPARATORS).split())


def token_pattern(token: str) -> str:
    """Use literal substrings for continuous East Asian text, word boundaries elsewhere."""
    if re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", token):
        return re.escape(token)
    return r"(?<!\w)" + re.escape(token) + r"(?!\w)"
