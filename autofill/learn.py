"""Learn autofill answers from successful fills and persist to profile.json.

v3: per-company by default; global promotion only for generic short answers
from profile/learned sources (never LLM essays).
"""
import json
import re
from datetime import datetime, timezone

from rapidfuzz import fuzz

PROFILE_PATH = r"C:\JobRadar\profile.json"
_MATCH_THRESHOLD = 88
_MAX_GLOBAL_LEN = 120

# Labels safe to promote to global learned bank
_GLOBAL_WHITELIST = (
    "pronoun", "notice period", "how did you hear", "hear about", "referral source",
    "start date", "earliest start", "preferred name", "middle name",
    "legal first", "legal last", "first name", "last name", "email", "phone",
    "country", "linkedin", "website", "gender", "veteran", "disability",
    "hispanic", "race", "degree", "field of study", "school",
)

_ESSAY_KEY_RE = re.compile(
    r"\b(why |describe |explain |tell us|research pitch|cover letter|"
    r"additional information|anything else|pitch)\b", re.I)


def _norm(label: str) -> str:
    label = re.sub(r"[*]|\(optional\)|\(required\)", " ", (label or "").lower())
    return re.sub(r"\s+", " ", label).strip(" :?")


def _load_profile() -> dict:
    from autofill.profile_v2 import ensure_profile_v2
    return ensure_profile_v2(save=False)


def _save_profile(profile: dict):
    with open(PROFILE_PATH, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)
        f.write("\n")


def _is_global_whitelisted(label: str) -> bool:
    n = _norm(label)
    return any(w in n for w in _GLOBAL_WHITELIST)


def _value_suits_label(norm_label: str, value: str) -> bool:
    """Shape guard: reject learned values that clearly came from a DIFFERENT
    field type (e.g. phone-country 'United States +1' replayed into a plain
    Country select — the #341 bug)."""
    if not value:
        return False
    if "country" in norm_label and "+" in value:
        return False  # phone-country artifact
    if any(k in norm_label for k in ("email", "e-mail")) and "@" not in value:
        return False
    if "phone" in norm_label and not re.search(r"\d{3}", value):
        return False
    if any(k in norm_label for k in ("linkedin", "website", "portfolio",
                                     "github", "url")) \
            and not value.lower().startswith("http"):
        return False
    return True


def _should_promote_global(label: str, value: str, source: str,
                           company: str | None) -> bool:
    if source == "llm":
        return False
    if len(value) > _MAX_GLOBAL_LEN:
        return False
    if _ESSAY_KEY_RE.search(label):
        return False
    if company and company.strip().lower() in value.lower():
        return False
    return _is_global_whitelisted(label)


def record_answer(label: str, value: str, company: str | None = None,
                  source: str = "profile"):
    """Persist one label-to-answer mapping (per-company always; global if safe)."""
    if not label or not value or value in ("", "None"):
        return
    profile = _load_profile()
    learned = profile.setdefault("learned_answers", {})
    key = _norm(label)[:200]
    entry = {
        "value": str(value),
        "label": label[:300],
        "source": source,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    if company:
        by_co = learned.setdefault("by_company", {})
        co_key = company.strip().lower()[:80]
        co_bank = by_co.setdefault(co_key, {})
        co_bank[key] = entry
    if _should_promote_global(label, str(value), source, company):
        global_bank = learned.setdefault("global", {})
        global_bank[key] = entry
    _save_profile(profile)


def learned_answer_for(label: str, options: list[str] | None = None,
                       company: str | None = None) -> str | None:
    """Look up a previously learned answer; fuzzy-match label text."""
    if not label:
        return None
    try:
        profile = _load_profile()
    except Exception:
        return None
    learned = profile.get("learned_answers", {})
    norm = _norm(label)
    candidates: list[tuple[str, dict]] = []

    if company:
        co_bank = learned.get("by_company", {}).get(company.strip().lower()[:80], {})
        candidates.extend(co_bank.items())
    candidates.extend(learned.get("global", {}).items())

    best_val, best_score = None, 0
    for key, entry in candidates:
        if not isinstance(entry, dict):
            continue
        if entry.get("source") == "llm" and len(str(entry.get("value", ""))) > 120:
            continue
        if not _value_suits_label(norm, str(entry.get("value", ""))):
            continue
        # token_set_ratio scores 100 for token SUBSETS ("country" ⊂ a long
        # visa question) — require comparable token counts to prevent short
        # labels matching unrelated long questions.
        nt, kt = len(norm.split()), len(key.split())
        if min(nt, kt) / max(nt, kt, 1) < 0.5:
            continue
        score = fuzz.token_set_ratio(norm, key)
        if score > best_score:
            best_score, best_val = score, entry.get("value")
    if best_score < _MATCH_THRESHOLD or not best_val:
        return None
    if options:
        from autofill.answers import _pick_option
        picked = _pick_option([str(o) for o in options], [best_val])
        return picked or (best_val if best_val in options else None)
    return best_val


def record_fill_batch(answers: dict, company: str | None = None,
                      sources: dict | None = None):
    """After a successful fill, learn non-meta answers with source tracking."""
    sources = sources or {}
    for label, value in answers.items():
        if label.startswith("_") or label == "resume":
            continue
        if value:
            record_answer(label, str(value), company=company,
                          source=sources.get(label, "profile"))


def purge_contaminated_globals() -> int:
    """One-shot cleanup of essay entries in learned_answers.global."""
    from autofill.profile_v2 import purge_contaminated_globals as _purge
    profile = _load_profile()
    n = _purge(profile)
    if n:
        _save_profile(profile)
    return n
