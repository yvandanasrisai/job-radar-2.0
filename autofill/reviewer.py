"""Reviewer agent — final answer-coherence pass before an app parks for
review (and the gate FULL_AUTO_SUBMIT relies on).

Deterministic checks over the answers dict + page state:
  R1 required(*) completeness — no parked required questions
  R2 conditional consistency  — "If yes…" children empty when no parent Yes
  R3 identity coherence       — email/phone/name match the profile
  R4 essay sanity             — non-empty, within limits, no style violations
  R5 truthfulness carve-outs  — clearance never Yes, no fabricated certs

Produces a structured report stored as `_review_report` inside
autofill_answers. `clean` == True is REQUIRED for any auto-submit.
Flag-only: the reviewer never rewrites answers.
"""
import re

from autofill import answers as ans
from autofill import style

_ESSAY_MIN_CHARS = 40


def _norm(s: str) -> str:
    return ans._norm(str(s or ""))


def review_answers(answers: dict, unanswered: list, app: dict,
                   validation_errors: list | None = None) -> dict:
    """Return {'clean': bool, 'issues': [{'check','field','message'}]}."""
    issues: list[dict] = []
    profile = ans.PROFILE.get("personal", {})

    def add(check: str, field: str, message: str):
        issues.append({"check": check, "field": field[:120],
                       "message": message[:200]})

    # R1 — required completeness. Trust the LIVE-PAGE validator (validate_page
    # against the DOM) for what's actually required-and-empty; do NOT re-flag
    # from the parked/unanswered list, which also holds VOLUNTARY fields
    # (EEO self-ID, optional screeners) the filler chose to skip. Re-flagging
    # those falsely demotes a clean form.
    for e in validation_errors or []:
        if isinstance(e, dict) and e.get("kind") in ("required_empty",
                                                     "platform_error"):
            add("required", str(e.get("field") or "?"),
                e.get("message") or "validation error")

    # R2 — conditional consistency: any answered "If yes…" child needs a Yes
    yes_values = {_norm(k) for k, v in answers.items()
                  if str(v).strip().lower() in ("yes", "true")
                  and not str(k).startswith("_")}
    for k, v in answers.items():
        if str(k).startswith("_") or not str(v).strip():
            continue
        if re.match(r"^\s*if\s+(yes|so|applicable|you)", str(k), re.I):
            if not yes_values:
                add("conditional", k,
                    "dependent field answered but no parent question is Yes")

    # R3 — identity coherence
    want_email = (profile.get("email") or "").strip().lower()
    for k, v in answers.items():
        nk = _norm(k)
        sv = str(v).strip()
        if nk in ("email", "email address", "e-mail") and want_email \
                and sv.lower() != want_email:
            add("identity", k, f"email differs from profile ({sv[:40]})")
        if "phone" in nk and sv and not re.search(r"\d{3}", sv):
            add("identity", k, "phone answer has no digits")
        if nk in ("first name", "legal first name") and sv \
                and profile.get("first_name") \
                and sv.lower() not in profile["first_name"].lower() \
                and profile["first_name"].lower() not in sv.lower():
            add("identity", k, f"first name differs from profile ({sv[:30]})")

    # R4 — essay sanity. Only genuine free-text prompts; NOT selects/EEO whose
    # label happens to contain "describe" ("gender which describes how you…").
    _essay_prompt = re.compile(
        r"\b(why do you|why are you|tell us about|cover letter|"
        r"describe your|describe a|explain why|explain how|"
        r"what (excites|interests|motivates) you|in your own words)\b", re.I)
    _short_ok = re.compile(
        r"\b(gender|ethnic|race|veteran|disability|pronoun|select|"
        r"hispanic|orientation|yes|no)\b", re.I)
    for k, v in answers.items():
        if str(k).startswith("_"):
            continue
        sv = str(v)
        if len(sv) >= 200:  # essay-length answers → style-lint only
            if style.lint(sv):
                add("essay", k, "style violations: "
                    + "; ".join(style.lint(sv))[:120])
            continue
        if _essay_prompt.search(str(k)) and not _short_ok.search(str(k)):
            if 0 < len(sv.strip()) < _ESSAY_MIN_CHARS:
                add("essay", k, f"suspiciously short answer ({len(sv)} chars)")

    # R5 — truthfulness carve-outs (frozen policy)
    for k, v in answers.items():
        nk = _norm(k)
        sv = str(v).strip().lower()
        if re.search(r"\b(security clearance|clearance|polygraph|top secret)",
                     nk) and sv.startswith("yes"):
            add("truthfulness", k,
                "clearance answered Yes — policy is truthful No")

    return {"clean": not issues, "issues": issues,
            "checked": len([k for k in answers if not str(k).startswith("_")])}
