"""
Deterministic critic gate (#2, mechanical half).

The Claude Code agent drafts + self-critiques per DRAFTING_PLAYBOOK.md; this module
re-checks every draft with cheap, deterministic rules before a Gmail draft is ever
created. A failing draft never passes through — it goes back to the agent's regen
queue with concrete reasons. No LLM/API here.

score_draft(draft) -> CriticResult(passed, reasons)
  draft = {"layer","subject","body","personalization_detail","personalization_type"}
"""
import re
from dataclasses import dataclass, field

# Word-count band per layer (counts the message core, excluding greeting + sign-off).
LAYER_WORDS = {
    "L1": (80, 100),
    "L2": (60, 80),
    "L3": (50, 70),
}
# A little slack so we don't bounce a 79-word L1 forever.
WORD_SLACK = 8

# AI-tells / buzzwords banned anywhere in subject or body (lowercase substring).
BANNED_PHRASES = [
    "i hope this finds you well", "i hope you're doing well", "hope you are doing well",
    "i hope you are well", "genuinely excited", "excited about the opportunity",
    "excited about this opportunity", "reaching out", "reach out", "touching base",
    "touch base", "turning messy data into", "leverage", "synergy", "synergies",
    "spearheaded", "circle back", "as you may know", "i wanted to reach out",
    "to whom it may concern", "dear hiring manager", "game-changer", "game changer",
    "move the needle", "low-hanging fruit", "boil the ocean", "at the end of the day",
]

# Cliché subject openers (banned as the START of the subject).
BANNED_SUBJECT_OPENERS = [
    "touching base", "quick question", "following up", "follow up", "reaching out",
    "connecting", "opportunity", "checking in", "just checking",
]

# Generic "details" that don't count as verifiable personalization.
GENERIC_DETAILS = [
    "great culture", "impressive work", "your work", "your background", "your profile",
    "your experience", "amazing company", "great company", "your company", "the company",
    "cool stuff", "great things", "interesting work",
]

_STOP = {
    "the", "and", "for", "with", "your", "their", "this", "that", "from", "into",
    "about", "recent", "new", "last", "month", "year", "you", "they", "was", "were",
    "has", "have", "had", "a", "an", "of", "in", "on", "at", "to", "is", "it",
}


@dataclass
class CriticResult:
    passed: bool
    reasons: list[str] = field(default_factory=list)


def _core_words(body: str) -> list[str]:
    """Words in the message core — drop the greeting line and the sign-off block."""
    lines = [ln for ln in (body or "").splitlines()]
    # drop a leading "Hi X," greeting
    if lines and re.match(r"^\s*(hi|hey|hello|dear)\b", lines[0], re.I):
        lines = lines[1:]
    text = "\n".join(lines)
    # drop everything from the sign-off onward
    text = re.split(r"\n\s*(best|thanks|thank you|cheers|regards|warmly|sincerely)\b",
                    text, maxsplit=1, flags=re.I)[0]
    return re.findall(r"[A-Za-z0-9']+", text)


def _distinctive_tokens(detail: str) -> list[str]:
    return [w for w in re.findall(r"[A-Za-z0-9]+", (detail or "").lower())
            if len(w) > 4 and w not in _STOP]


def score_draft(draft: dict) -> CriticResult:
    layer = (draft.get("layer") or "").upper()
    subject = (draft.get("subject") or "").strip()
    body = draft.get("body") or ""
    detail = (draft.get("personalization_detail") or "").strip()
    reasons: list[str] = []

    if layer not in LAYER_WORDS:
        return CriticResult(False, [f"unknown layer {layer!r}"])

    # 1. word count within band (+ slack)
    n = len(_core_words(body))
    lo, hi = LAYER_WORDS[layer]
    if not (lo - WORD_SLACK <= n <= hi + WORD_SLACK):
        reasons.append(f"word count {n} outside {layer} band {lo}-{hi}")

    # 2. verifiable detail present + specific + actually used in the body
    low_detail = detail.lower()
    if len(detail) < 15:
        reasons.append("personalization detail missing or too short")
    elif any(g in low_detail for g in GENERIC_DETAILS):
        reasons.append("personalization detail is generic, not verifiable")
    else:
        toks = _distinctive_tokens(detail)
        blow = body.lower()
        if toks and not any(t in blow for t in toks):
            reasons.append("personalization detail not reflected in the body")

    # 3. no banned phrase / AI tell
    hay = (subject + "\n" + body).lower()
    hit = [p for p in BANNED_PHRASES if p in hay]
    if hit:
        reasons.append("banned phrase(s): " + ", ".join(sorted(set(hit))))

    # 4. exactly one ask (heuristic): more than one question mark = multiple asks
    q = body.count("?")
    if q > 1:
        reasons.append(f"{q} question marks — more than one ask")
    if layer == "L3":
        # L3's single ask is a short call; require a call cue.
        if not re.search(r"\b(call|chat|talk|15|fifteen|coffee|connect)\b", body, re.I):
            reasons.append("L3 must include a soft call ask")

    # 5. subject rules
    slow = subject.lower()
    if not subject:
        reasons.append("empty subject")
    else:
        opener_hit = [o for o in BANNED_SUBJECT_OPENERS if slow.startswith(o)]
        if opener_hit:
            reasons.append(f"cliché subject opener: {opener_hit[0]}")
        if len(subject) > 72:
            reasons.append("subject too long (>72 chars)")

    # 6. structure: greeting + plain sign-off
    if not re.match(r"^\s*(hi|hey|hello)\b", body, re.I):
        reasons.append("body should open with a 'Hi <name>,' greeting")
    if not re.search(r"\n\s*best\s*,?\s*\n\s*vandana\s*$", body, re.I):
        reasons.append("body should end with a plain 'Best,\\nVandana' sign-off")

    return CriticResult(passed=not reasons, reasons=reasons)


def score_batch(drafts: list[dict]) -> dict:
    """Score many drafts; also flag near-duplicate openings across the batch (#7:
    'vary structure between emails'). Returns {contact_id: CriticResult}."""
    results = {}
    openings = {}
    for d in drafts:
        cid = d.get("contact_id", "")
        res = score_draft(d)
        # crude duplicate-opening check: first 6 core words
        first6 = " ".join(_core_words(d.get("body", ""))[:6]).lower()
        if first6 and first6 in openings.values():
            res.reasons.append("opening nearly identical to another draft in the batch")
            res.passed = False
        openings[cid] = first6
        results[cid] = res
    return results


if __name__ == "__main__":
    good = {
        "layer": "L2", "subject": "Referral for your fraud DS team?",
        "personalization_detail": "Acme shipped a real-time fraud-scoring model in June 2026",
        "body": "Hi Jordan,\n\nSaw Acme rolled out that real-time fraud-scoring model in "
                "June — the kind of high-stakes decisioning work I love. I'm a data "
                "scientist (UT Dallas) and I'd bring hands-on model-deployment experience "
                "to a team like yours. Are you open to referring me for the data scientist "
                "opening on your fraud team, or pointing me to the right person?\n\n"
                "Best,\nVandana",
    }
    bad = {
        "layer": "L1", "subject": "Touching base about an opportunity",
        "personalization_detail": "great company",
        "body": "Hi Sam,\n\nI hope this finds you well! I'm genuinely excited about the "
                "opportunity to leverage synergies.\n\nBest,\nVandana",
    }
    for name, d in (("GOOD", good), ("BAD", bad)):
        r = score_draft(d)
        print(f"{name}: passed={r.passed}")
        for reason in r.reasons:
            print("   -", reason)
