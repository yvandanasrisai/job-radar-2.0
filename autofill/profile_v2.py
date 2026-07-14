"""Migrate profile.json to schema v2 and purge contaminated learned answers."""
import json
import re
from pathlib import Path

PROFILE_PATH = Path(r"C:\JobRadar\profile.json")

_ESSAY_KEY_RE = re.compile(
    r"\b(why |describe |explain |tell us|research pitch|cover letter|"
    r"additional information|anything else|compel|motivation|pitch)\b", re.I)

_CONTAMINATED_VALUE_RE = re.compile(
    r"\b(quora|anthropic|claude|life sciences)\b", re.I)


def _essay_like(key: str, value: str) -> bool:
    if len(value) > 120:
        return True
    if _ESSAY_KEY_RE.search(key):
        return True
    if _CONTAMINATED_VALUE_RE.search(value) and len(value) > 80:
        return True
    return False


def purge_contaminated_globals(profile: dict) -> int:
    """Remove essay-length and company-specific entries from learned global bank."""
    learned = profile.setdefault("learned_answers", {})
    global_bank = learned.get("global", {})
    if not isinstance(global_bank, dict):
        return 0
    removed = 0
    keep = {}
    for key, entry in global_bank.items():
        if key.startswith("_"):
            keep[key] = entry
            continue
        val = entry.get("value", "") if isinstance(entry, dict) else str(entry)
        if _essay_like(key, str(val)):
            removed += 1
            continue
        keep[key] = entry
    learned["global"] = keep
    return removed


def migrate_profile_v2(profile: dict) -> dict:
    """Upgrade in-memory profile to schema v2 (idempotent)."""
    if profile.get("schema_version", 1) >= 2:
        return profile

    personal = profile.setdefault("personal", {})
    urls = personal.setdefault("urls", {})
    urls.setdefault("linkedin", personal.get("linkedin", ""))
    urls.setdefault("github", "")
    urls.setdefault("portfolio", personal.get("linkedin", ""))

    app = profile.get("application_answers", {})
    screeners = profile.setdefault("screeners", {})
    screeners.setdefault("how_did_you_hear", "LinkedIn")
    screeners.setdefault("ai_policy_acknowledge", True)
    screeners.setdefault("willing_weekends", None)
    screeners.setdefault("willing_nights", None)
    screeners.setdefault("willing_overtime", None)
    for k in ("willing_to_relocate", "open_to_remote", "open_to_onsite",
              "open_to_hybrid", "shift_availability"):
        if k in app and k not in screeners:
            screeners[k] = app.get(k)

    if "skill_screeners_default" in app:
        del app["skill_screeners_default"]
    if app.get("how_did_you_hear") == "Job board":
        app["how_did_you_hear"] = "LinkedIn"

    skills = profile.setdefault("skills", [])
    if not skills:
        skills.extend([
            {"name": "Python", "years": 4},
            {"name": "SQL", "years": 4},
            {"name": "Machine Learning", "years": 3},
            {"name": "AWS", "years": 3},
            {"name": "Spark", "years": 2},
            {"name": "Pandas", "years": 4},
            {"name": "Scikit-learn", "years": 3},
            {"name": "XGBoost", "years": 3},
        ])

    essays = profile.setdefault("essays", {})
    if not essays.get("facts"):
        facts = []
        for exp in profile.get("experience", []):
            for b in exp.get("bullets", [])[:2]:
                facts.append(b[:500])
        for edu in profile.get("education", [])[:1]:
            facts.append(
                f"{edu.get('degree', '')} from {edu.get('school', '')}")
        essays["facts"] = facts
    essays.setdefault("templates", {
        "why_company": (
            "I am interested in {company} because the role aligns with my "
            "background in data science and ML engineering."
        ),
    })
    essays.setdefault("llm_enabled", True)

    purge_contaminated_globals(profile)
    profile["schema_version"] = 2
    return profile


def ensure_profile_v2(save: bool = True) -> dict:
    with open(PROFILE_PATH, encoding="utf-8") as f:
        profile = json.load(f)
    if profile.get("schema_version", 1) >= 2:
        return profile
    profile = migrate_profile_v2(profile)
    if save:
        with open(PROFILE_PATH, "w", encoding="utf-8") as f:
            json.dump(profile, f, indent=2, ensure_ascii=False)
            f.write("\n")
    return profile
