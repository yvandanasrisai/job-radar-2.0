"""
Score each YC job on a 1-10 scale and generate a "why apply" blurb.

Dimensions (weights from the approved plan):
  Role–resume match        35%   title + required skills vs Vandana's stack
  Company AI/ML relevance  25%   product is AI-native vs AI as a feature
  Visa / sponsorship fit   25%   visa_ok or sponsor → full; unclear → partial
  Hiring signal strength   10%   # of open ML/data roles at the same company
  Stage sweet spot          5%   seed–series B preferred

Output: sorted list of job dicts with 'score', 'score_breakdown', 'why_apply' added.
"""
import re
import sys
import os
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from outreach.resume_content import extract_highlights, pick_resume

# ---------------------------------------------------------------------------
# Role–resume match signals (what Vandana is strongest at)
# ---------------------------------------------------------------------------
VANDANA_SKILLS = {
    "llm", "rag", "langchain", "generative ai", "gen ai", "nlp", "vector",
    "xgboost", "scikit", "pytorch", "tensorflow", "transformers", "hugging face",
    "mlflow", "sagemaker", "mlops", "model deploy", "fastapi", "docker",
    "spark", "snowflake", "redshift", "databricks", "aws", "azure",
    "sql", "python", "pandas", "numpy", "power bi", "tableau",
    "a/b test", "causal inference", "propensity", "segmentation", "shap",
    "feature engineering", "time series", "forecasting", "classification",
    "regression", "clustering", "recommendation", "deep learning",
}

TITLE_SCORE = {
    "data scientist": 10,
    "machine learning engineer": 10,
    "ml engineer": 10,
    "ai engineer": 10,
    "applied scientist": 9,
    "research scientist": 9,
    "nlp engineer": 9,
    "llm engineer": 9,
    "analytics engineer": 8,
    "data engineer": 7,
    "product data scientist": 9,
    "marketing data scientist": 8,
    "healthcare data scientist": 8,
    "associate data scientist": 10,
    "junior data scientist": 10,
    "associate machine learning": 10,
}

# ---------------------------------------------------------------------------
# AI/ML company relevance signals
# ---------------------------------------------------------------------------
AI_NATIVE_SIGNALS = [
    "llm", "large language model", "foundation model", "generative ai", "gen ai",
    "nlp", "computer vision", "ai-powered", "ai-native", "machine learning platform",
    "ml platform", "data platform", "mlops", "vector database", "embedding",
    "autonomous", "copilot", "intelligent automation", "ai assistant",
    "recommendation engine", "predictive analytics platform",
]

AI_FEATURE_SIGNALS = [
    "uses ai", "powered by ai", "ai features", "data-driven", "analytics",
    "insights", "intelligence", "smart", "automated",
]

STAGE_SCORES = {
    "seed": 10,
    "series a": 9,
    "series b": 8,
    "series c": 6,
    "series d": 5,
    "series e": 4,
    "public": 3,
    "acquired": 2,
    "": 7,
}

_METRIC_RE = re.compile(r"\d")


def _role_match_score(job: dict) -> float:
    """0–10: how well does this role match Vandana's skill profile."""
    title = job.get("role", "").lower()
    desc = (job.get("description") or "").lower()
    text = f"{title} {desc}"

    # Title base score
    base = 5.0
    for t_kw, t_score in TITLE_SCORE.items():
        if t_kw in title:
            base = float(t_score)
            break

    # Skill overlap with JD
    overlap = sum(1 for sk in VANDANA_SKILLS if sk in text)
    skill_bonus = min(overlap * 0.4, 3.0)

    # job_match badge from YC
    match_bonus = 1.0 if job.get("is_job_match") else 0.0

    raw = base + skill_bonus + match_bonus
    return round(min(raw, 10.0), 1)


def _ai_ml_relevance(job: dict) -> float:
    """0–10: is the company's product AI/ML-centric?"""
    text = (
        (job.get("one_liner") or "") + " " + (job.get("description") or "")
    ).lower()

    native_hits = sum(1 for sig in AI_NATIVE_SIGNALS if sig in text)
    feature_hits = sum(1 for sig in AI_FEATURE_SIGNALS if sig in text)

    if native_hits >= 3:
        return 10.0
    if native_hits >= 2:
        return 9.0
    if native_hits == 1:
        return 7.5
    if feature_hits >= 2:
        return 5.0
    if feature_hits == 1:
        return 3.0
    return 2.0


def _visa_score(job: dict) -> float:
    """0–10: sponsorship / visa situation."""
    if job.get("visa_ok"):
        return 10.0
    desc = (job.get("description") or "").lower()
    if any(x in desc for x in ("will sponsor", "sponsorship available", "h1b", "visa sponsorship")):
        return 10.0
    if any(x in desc for x in ("no sponsorship", "us citizen only", "citizens only",
                                "will not sponsor", "cannot sponsor")):
        return 0.0
    return 6.0  # unclear → partial


def _hiring_signal(job: dict, company_role_counts: dict[str, int]) -> float:
    """0–10: how actively is this company hiring ML/Data people?"""
    company = job.get("company", "")
    count = company_role_counts.get(company, 1)
    if count >= 4:
        return 10.0
    if count == 3:
        return 8.0
    if count == 2:
        return 6.0
    return 4.0


def _stage_score(job: dict) -> float:
    """0–10: preferred funding stage."""
    stage = (job.get("stage") or "").lower()
    for key, score in STAGE_SCORES.items():
        if key and key in stage:
            return float(score)
    return float(STAGE_SCORES.get("", 7))


def _build_why_apply(job: dict) -> str:
    """One or two sentences explaining why Vandana should apply to this role."""
    company = job.get("company", "this company")
    role = job.get("role", "this role")
    one_liner = job.get("one_liner") or ""
    desc = job.get("description") or ""
    stage = job.get("stage") or ""
    team_size = job.get("team_size")

    # Best resume bullet for this role
    highlights = extract_highlights(role, n=2)
    hi = highlights[0] if highlights else ""

    # Match company tech signals to Vandana's skills
    text = (one_liner + " " + desc).lower()
    matched_skills = [sk for sk in VANDANA_SKILLS if sk in text][:3]
    skill_line = (
        f"Your skills in {', '.join(matched_skills)} align directly with their stack."
        if matched_skills else ""
    )

    # Company description line
    company_line = f"{company} is {one_liner.rstrip('.')}." if one_liner else ""

    # Team size / stage context
    context = ""
    if stage and ("seed" in stage or "series a" in stage.lower()):
        context = f"As a {stage}-stage team" + (
            f" of {team_size}" if team_size else ""
        ) + ", you'd have real ownership over the ML roadmap."

    parts = [p for p in [company_line, skill_line, context] if p]
    return " ".join(parts[:2]) if parts else f"Strong title-role alignment for {role}."


def score_jobs(jobs: list[dict]) -> list[dict]:
    """
    Add 'score' (1-10), 'score_breakdown', and 'why_apply' to each job dict.
    Returns sorted by score descending.
    """
    # Count how many ML/Data roles each company has in this batch (hiring signal)
    company_role_counts: dict[str, int] = Counter(j.get("company", "") for j in jobs)

    scored = []
    for job in jobs:
        rm = _role_match_score(job)
        ai = _ai_ml_relevance(job)
        vs = _visa_score(job)
        hs = _hiring_signal(job, company_role_counts)
        st = _stage_score(job)

        # Weighted composite: 35/25/25/10/5
        composite = (rm * 0.35 + ai * 0.25 + vs * 0.25 + hs * 0.10 + st * 0.05)
        score = round(composite, 1)

        j = dict(job)
        j["score"] = score
        j["score_breakdown"] = {
            "role_match": rm,
            "ai_ml_relevance": ai,
            "visa_fit": vs,
            "hiring_signal": hs,
            "stage": st,
        }
        j["why_apply"] = _build_why_apply(job)
        scored.append(j)

    scored.sort(key=lambda x: (x["score"], x.get("is_job_match", False)), reverse=True)
    return scored


def format_terminal_card(rank: int, job: dict) -> str:
    """Return a formatted terminal string for one job listing."""
    company = job.get("company", "Unknown")
    role = job.get("role", "")
    score = job.get("score", 0)
    batch = job.get("batch", "")
    team_size = job.get("team_size", "?")
    stage = job.get("stage", "").title() or "?"
    one_liner = job.get("one_liner", "")
    why = job.get("why_apply", "")
    has_salary = job.get("has_salary", False)
    has_equity = job.get("has_equity", False)
    visa_ok = job.get("visa_ok", False)
    is_match = job.get("is_job_match", False)

    stars = "*" * int(round(score / 2))
    badges = []
    if is_match:
        badges.append("[Job Match]")
    if visa_ok:
        badges.append("[Visa OK]")
    if has_salary:
        badges.append("[Has Salary]")
    if has_equity:
        badges.append("[Has Equity]")
    badge_str = "  ".join(badges)

    founders = job.get("founders", [])
    founder_line = ""
    if founders:
        f = founders[0]
        founder_line = f"  Founder: {f['full_name']} ({f['title']})"

    lines = [
        f"#{rank}  {company}  {stars} {score}/10  [{batch} | {stage} | {team_size} people]",
        f"    Role: {role}",
    ]
    if one_liner:
        lines.append(f"    Company: {one_liner}")
    if why:
        lines.append(f"    Why apply: {why}")
    if badge_str:
        lines.append(f"    {badge_str}")
    if founder_line:
        lines.append(founder_line)
    return "\n".join(lines)
