"""Deterministic validator for the RESUME_RULES.md checklist.

The rules doc is prompt-only guidance to the LLM — nothing previously checked
in code whether the model actually complied. validate_resume() re-checks the
final JSON against the hard rules that are cheap to verify mechanically
(duplicate metrics, metric stacking, skills count, banned filler, sentence
count, title/role consistency, tool-count in project titles) so violations
surface as warnings instead of silently shipping.

Returns a list of human-readable warning strings; empty list = clean.
"""
from __future__ import annotations

import re

try:
    from resume_optimizer.textclean import end_date_key
except ImportError:
    from textclean import end_date_key

_METRIC_RE = re.compile(
    r"\$\d[\d,.]*\s*[KMBT]?\+?"          # $6B, $800K, $7.5M
    r"|\d[\d,.]*\+?\s*%"                  # 10-15% handled as two matches; fine for dup-detection
    r"|\b\d[\d,.]*\+(?:\s*(?:users?|records?|professionals?|patients?|cases?))?"  # 1M+, 12K+, 60K+
    r"|\bR[\s\-]?(?:squared|2)\b\s*[~=]?\s*0?\.\d+",  # R-squared 0.88 / R2=0.88
    re.IGNORECASE,
)

_BANNED_FILLER = re.compile(
    r"\b(leverage[ds]?|seamless(?:ly)?|delve[ds]?|cutting-edge|end-to-end solution|"
    r"driving outcomes|ever-evolving|realm|testament|elevate[ds]?|unlock(?:ed|ing)?|"
    r"tapestry|AI-first workflows)\b",
    re.IGNORECASE,
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(])")


def _all_bullets(data: dict) -> list[str]:
    out = []
    for exp in data.get("experience") or []:
        out.extend(exp.get("bullets") or [])
    for proj in data.get("projects") or []:
        out.extend(proj.get("bullets") or [])
    out.extend(data.get("leadership") or [])
    return out


def validate_resume(data: dict) -> list[str]:
    warnings: list[str] = []

    role = (data.get("role") or "").strip()
    title = (data.get("title") or "").strip()
    headline = data.get("headline") or ""

    # ── Title/role consistency ───────────────────────────────────────────
    if role and title and role != title:
        warnings.append(f'"title" ({title!r}) does not match "role" ({role!r}).')
    if role:
        head_first = headline.split("|")[0].strip() if headline else ""
        if head_first and head_first != role:
            warnings.append(
                f'Headline opens with {head_first!r}, not the target role {role!r}.'
            )
        for exp in data.get("experience") or []:
            if (exp.get("title") or "").strip() != role:
                warnings.append(
                    f'Experience at {exp.get("company", "?")!r} has title '
                    f'{exp.get("title")!r}, expected {role!r}.'
                )

    # ── Headline format ──────────────────────────────────────────────────
    if headline:
        slots = [p.strip() for p in headline.split("|") if p.strip()]
        if len(slots) < 2:
            warnings.append(f'Headline {headline!r} is missing the "| Specialty | Domain" slots.')
        if len(headline.split()) > 10:
            warnings.append(f'Headline is long ({len(headline.split())} words) — target ~7.')

    # ── Summary sentence count ───────────────────────────────────────────
    summary = data.get("summary") or ""
    if summary:
        n = len(_SENTENCE_SPLIT_RE.split(summary.strip()))
        if n > 4:
            warnings.append(f"Summary has {n} sentences (rule: 3-4 max).")
        if _BANNED_FILLER.search(summary):
            hit = _BANNED_FILLER.search(summary).group(0)
            warnings.append(f'Summary contains banned filler word: "{hit}".')

    # ── Banned filler in bullets ──────────────────────────────────────────
    for b in _all_bullets(data):
        m = _BANNED_FILLER.search(b)
        if m:
            warnings.append(f'Banned filler word "{m.group(0)}" in bullet: "{b[:70]}..."')

    # ── Metric stacking (max 2 per bullet) + repetition (max once overall) ─
    seen: dict[str, int] = {}
    for b in _all_bullets(data):
        hits = _METRIC_RE.findall(b)
        if len(hits) > 2:
            warnings.append(
                f"Metric stacking ({len(hits)} numbers in one bullet): \"{b[:70]}...\""
            )
        for h in hits:
            key = re.sub(r"\s+", "", h.lower())
            seen[key] = seen.get(key, 0) + 1
    for metric, count in seen.items():
        if count > 1:
            warnings.append(f'Metric "{metric}" appears {count} times across bullets (rule: at most once).')

    # ── Skills count ≤ 40 ────────────────────────────────────────────────
    total_skills = sum(
        len([s for s in (grp.get("items") or "").split(",") if s.strip()])
        for grp in data.get("skills") or []
    )
    if total_skills > 40:
        warnings.append(f"Skills section has {total_skills} items (rule: <= 40).")

    # ── Project titles: max 2-3 tools ───────────────────────────────────
    for proj in data.get("projects") or []:
        tools = [t for t in (proj.get("tech") or "").split(",") if t.strip()]
        if len(tools) > 3:
            warnings.append(
                f'Project "{proj.get("name", "?")}" lists {len(tools)} tools '
                f"(rule: 2-3 max) — reads as keyword stuffing."
            )

    # ── Experience reverse-chronological order ──────────────────────────
    exp_list = data.get("experience") or []
    keys = [end_date_key(e.get("dates", "")) for e in exp_list]
    if keys != sorted(keys, reverse=True):
        warnings.append("Experience entries are not in reverse-chronological order (most recent first).")

    return warnings
