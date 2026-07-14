"""Deterministic hard-filter layer for JobRadar v2 (spec §3), 0 LLM tokens.

Runs on raw title + JD text BEFORE scoring. Unlike scorer.py (which drops bad
jobs by returning score 0), this returns a *flag* so the caller can still write
the job to the tracker for auditability — spec: "All flagged jobs are written to
the tracker with their flag ... Never silently dropped."

Reuses the compiled regexes already in scorer.py — no duplicate patterns here.

Flags returned:
  "no_sponsor" — JD says no visa sponsorship / citizen-only  (never apply)
  "senior"     — title is senior/lead/etc. OR JD requires many years  (never apply)
  None         — passes to scoring

Note: staffing-mill and security-clearance jobs are still hard-dropped inside
scorer.score_job() (they return score 0 and are not surfaced). Only the two
flags above are lifted into the tracker, per the spec's Phase-1 intent.
"""
import re

from config import TARGET_TITLES
from scorer import _SPONS_NO_RE, _YOE_SKIP_RE, _PARTIAL_TITLE_WORDS
import priority

# Spec §3 seniority-kill: any of these in the title => hard "senior" flag.
# Stricter than scorer.py's title *penalty* — here it removes the job.
# "Tech Lead" is intentionally killed too (matches "\bLead\b").
# Roman-numeral levels III+ and L4+ are senior (I/II stay — entry/mid).
_SENIOR_TITLE_RE = re.compile(
    r'\b(?:Senior|Sr\.?|Staff|Principal|Lead|Manager|Director|Head\s+of|VP'
    r'|III|IV|V|VI|L[4-9])\b',
    re.IGNORECASE,
)


def hard_filter(job: dict) -> str | None:
    """Return a flag string ('no_sponsor' | 'senior') or None if the job passes."""
    title = job.get("title") or ""
    description = job.get("description") or ""

    # ── No sponsorship / citizen-only (reuse scorer's exhaustive regex) ──
    if _SPONS_NO_RE.search(description):
        return "no_sponsor"

    # ── Seniority: title signal OR years-of-experience threshold ──
    if _SENIOR_TITLE_RE.search(title):
        return "senior"
    if _YOE_SKIP_RE.search(description):     # v1's 5+ years kill (per user)
        return "senior"

    # ── Role family: engineer/developer titles outside DS/ML/AI are dropped
    # ("HCM Engineer", "Sales Engineer" — user rule: only DS/ML/AI-adjacent) ──
    from scorer import is_off_family_engineer
    if is_off_family_engineer(title):
        return "off_family"

    return None


def is_relevant_title(title: str) -> bool:
    """True if the title looks like one of the user's target roles.

    Used to decide whether a flagged (no_sponsor/senior) job is worth writing to
    the tracker. Keeps the flagged audit view meaningful and stops raw feeds
    (thousands of off-target senior roles per run) from flooding the DB/Excel.
    """
    t = (title or "").lower()
    if not t:
        return False
    if any(target in t for target in TARGET_TITLES):
        return True
    return any(w in t for w in _PARTIAL_TITLE_WORDS)


def is_priority_employer(company: str) -> bool:
    """Convenience passthrough so callers can import one module (spec §3 bypass)."""
    return priority.is_priority_employer(company)
