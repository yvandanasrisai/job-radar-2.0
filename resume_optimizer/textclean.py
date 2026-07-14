"""Shared text sanitizer for resume PDF/DOCX renderers and rewriter post-pass.

Every field that reaches a renderer must go through sanitize() so Helvetica
(PDF) and Arial (DOCX) never see en/em-dashes, smart quotes, or superscripts.
prose() is for summary + bullets only: after range-safe normalization, remaining
dash asides become commas (numeric ranges stay as ASCII hyphens).
"""
from __future__ import annotations

import re

# Em dash U+2014, en dash U+2013 � use escapes so the source file stays ASCII-safe
_EM = "\u2014"
_EN = "\u2013"
_DASH_CLASS = f"[{_EM}{_EN}]"

# Superscript / fancy digits -> ASCII
_SUPERS = str.maketrans({
    "\u00b2": "2", "\u00b3": "3", "\u00b9": "1",
    "\u2070": "0", "\u2071": "1", "\u2074": "4", "\u2075": "5",
    "\u2076": "6", "\u2077": "7", "\u2078": "8", "\u2079": "9",
})

# Smart quotes / ellipsis / misc typography -> ASCII
_SMART = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"',
    "\u2026": "...",
    "\u00a0": " ",   # nbsp
    "\u2009": " ",   # thin space
    "\u200b": "",    # zero-width space
})

# Alphanumeric / currency ranges with en/em dash -> ASCII hyphen
# e.g. 10-15% -> 10-15%, $800K-$1M -> $800K-$1M
_RANGE_DASH = re.compile(
    rf"(\$?\d[\d.,]*\s*[A-Za-z%+]*)\s*{_DASH_CLASS}\s*(\$?\d)",
)
# Date-like left side (month/year) before an en/em dash
_DATE_RANGE = re.compile(
    rf"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)"
    rf"[a-z]*\.?\s+\d{{4}}|\d{{4}})\s*{_DASH_CLASS}\s*"
    rf"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)"
    rf"[a-z]*\.?\s+\d{{4}}|\d{{4}}|Present|Current)",
    re.IGNORECASE,
)

_MULTI_SPACE = re.compile(r"\s{2,}")
_ASIDE_DASH = re.compile(rf"\s*{_DASH_CLASS}\s*")

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}
# Matches the END of a date range: "Aug 2024 - Dec 2025", "Sept 2021 - Mar 2024",
# "Jan 2023 - Present". Falls back to the START month/year if there's no range.
_DATE_END_RE = re.compile(
    r"(?:[-–—]\s*)?(present|current|"
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)\.?\s*(\d{4})?",
    re.IGNORECASE,
)


def end_date_key(dates: str) -> tuple[int, int]:
    """Sort key for reverse-chronological ordering (most recent first).
    'Present'/'Current' sort as the future; unparseable dates sort last."""
    text = dates or ""
    matches = list(_DATE_END_RE.finditer(text))
    if not matches:
        return (0, 0)
    m = matches[-1]  # last date-like token = the range's end
    word, year = m.group(1).lower(), m.group(2)
    if word in ("present", "current"):
        return (9999, 12)
    month = _MONTHS.get(word[:3], 0)
    return (int(year) if year else 0, month)


def _normalize(t: str) -> str:
    """Quotes, supers, and numeric/date ranges -> ASCII. Leaves other em/en intact."""
    if not t:
        return ""
    s = str(t).translate(_SUPERS).translate(_SMART)
    s = _RANGE_DASH.sub(r"\1-\2", s)
    s = _DATE_RANGE.sub(r"\1 - \2", s)
    return s


def sanitize(t: str) -> str:
    """Always-safe pass for every resume field before render.

    Ranges become ASCII hyphens; any remaining em/en-dash becomes ' - '
    (titles/dates keep a hyphen, never a comma).
    """
    s = _normalize(t)
    if not s:
        return ""
    s = _ASIDE_DASH.sub(" - ", s)
    return _MULTI_SPACE.sub(" ", s).strip()


def prose(t: str) -> str:
    """Summary/bullets: normalize ranges first, then turn remaining dash asides
    into commas so 'lifted 10-15% - a big win' -> 'lifted 10-15%, a big win'.
    """
    s = _normalize(t)
    if not s:
        return ""
    s = _ASIDE_DASH.sub(", ", s)
    return _MULTI_SPACE.sub(" ", s).strip()
