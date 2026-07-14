"""Resume rewriter — 3-step senior-recruiter pipeline (RESUME_RULES.md).

Call A (Sonnet): Step 1 senior-recruiter analysis (match score /100, top-5
                 missing keywords, 3 red flags) + Step 2 XYZ rewrite.
Call B (Sonnet): Step 3 ATS filter + hiring-manager-reading-200-resumes scan,
                 rewrites any section that would get skipped, returns final
                 resume + post-rewrite score.

Rules and the authenticity checklist live in RESUME_RULES.md (single source of
truth, shared with Claude sessions); hero_resume.txt is the canonical fact base.
rewrite_resume() keeps its original signature/return so tailor.py, optimize.py
and web_app.py keep working; pass return_audit=True to also get the analysis.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import anthropic
from dotenv import load_dotenv

try:
    from resume_optimizer.textclean import prose, sanitize, end_date_key
    from resume_optimizer.validate import validate_resume
except ImportError:
    from textclean import prose, sanitize, end_date_key
    from validate import validate_resume

# llm.py lives at the project root (C:\JobRadar), one level above this
# package. web_app.py/optimize.py only put resume_optimizer/ on sys.path, so
# a bare `import llm` silently fails there and spend never gets logged —
# ensure the project root is importable regardless of entry point.
_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)
try:
    from llm import log_spend
except ImportError:
    def log_spend(*a, **k):   # pragma: no cover — spend logging is best-effort
        pass

load_dotenv(dotenv_path=r"C:\JobRadar\.env")

_DIR = Path(__file__).parent
MODEL = "claude-sonnet-5"

# Adjacent role family — experience titles / summary opener / headline Role slot
_ALLOWED_ROLES = (
    "Data Scientist", "Data Analyst", "ML Engineer", "Machine Learning Engineer",
    "AI Engineer", "Applied Scientist", "Data Engineer",
)

_SCHEMA = """{
  "role": "ONE canonical target role from the allowed family (e.g. AI Engineer)",
  "headline": "Role | Specialty | Domain  (visible subtitle, no grades/levels/teams)",
  "title": "clean ATS role string matching role (no grades/levels/team names)",
  "summary": "3-4 sentence role-focused summary (no tool dump)",
  "skills": [{"category": "Capability Group", "items": "skill1, skill2"}],
  "experience": [{"company": "exact", "title": "SAME as role", "dates": "exact", "bullets": ["..."]}],
  "projects": [{"name": "descriptive name", "tech": "max 2-3 tools", "bullets": ["..."]}],
  "leadership": ["bullet"],
  "education": [{"degree": "exact", "dates": "exact", "school": "exact"}],
  "certifications": "cert1  |  cert2"
}"""

# The 4 real projects in hero_resume.txt's PROJECTS AND LEADERSHIP section
# (names may be reframed; underlying systems/metrics stay real). Work
# experience (UT Dallas, Accenture) is NEVER a project — it belongs only in
# the experience[] array. Listing it here previously caused the model to
# duplicate/garble the UTD job as a fake "project" entry.
_HERO_PROJECTS = (
    "Text-to-SQL RAG Architecture (Capstone — claims analytics)",
    "LLMOps Project (Groq API, LangChain, GCP Kubernetes)",
    "AI-Powered Medical Documentation Tool (WhisperX, BioBERT, FHIR)",
    "Healthcare Case Study Competition (Humana — patient risk modeling)",
)

_JUNIOR_RE = re.compile(
    r"(?i)\b(?:0[\s\-\u2013\u2014to]+2|1[\s\-\u2013\u2014to]+2|"
    r"2[\s\-\u2013\u2014to]+4)\s*years?\b"
    r"|\b(?:associate|entry[\s\-]?level|junior|new[\s\-]?grad|"
    r"early[\s\-]?career)\b",
)

_BANNED_HEADLINE = re.compile(
    r"(?i)\b(?:I{1,3}|IV|Associate|Senior|Staff|Lead|Principal|Junior|"
    r"Experienced\s+Hire|Corporate|Contract|Intern)\b"
    r"|\bGoogle\s+Ads\b",
)

_YEARS_PHRASE_RE = re.compile(
    r"\b\d+\+?\s+years?(?:\s+of\s+experience)?\b", re.IGNORECASE,
)
# "with 4+ years of experience " / "with 4+ years " — trailing space consumed
_YEARS_WITH_RE = re.compile(
    r"\bwith\s+\d+\+?\s+years?(?:\s+of\s+experience)?\s*", re.IGNORECASE,
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(])")


def _cap_sentences(text: str, max_sentences: int = 4) -> str:
    """Deterministic safety net for RESUME_RULES.md rule 11 (summary <= 4
    sentences). The prompt asks for this, but nothing enforced it in code —
    the model could (and did) drift to 5-6 sentences."""
    if not text:
        return text
    parts = _SENTENCE_SPLIT_RE.split(text.strip())
    if len(parts) <= max_sentences:
        return text
    return " ".join(parts[:max_sentences]).strip()


def _load(name: str, fallback: str = "") -> str:
    try:
        return (_DIR / name).read_text(encoding="utf-8")
    except Exception:
        return fallback


def _rules() -> str:
    return _load("RESUME_RULES.md",
                 "Follow the XYZ formula; never invent facts or metrics; no "
                 "metric stacking or repetition; skills <= 40; narrative "
                 "projects; summary 3-4 role-focused sentences.")


def hero_years_phrase(hero_text: str | None = None) -> str:
    """Read the hero's years phrase (e.g. '4+ years') so it stays in sync
    with hero_resume.txt — never hardcode a different number in callers."""
    text = hero_text if hero_text is not None else _load("hero_resume.txt")
    m = re.search(r"\b(\d+\+?\s+years?)(?:\s+of\s+experience)?\b", text or "",
                  re.IGNORECASE)
    return m.group(1) if m else "4+ years"


def is_junior_jd(jd_text: str) -> bool:
    """True when the JD targets junior/associate/entry-level experience."""
    return bool(_JUNIOR_RE.search(jd_text or ""))


def _clean_headline(headline: str, role: str) -> str:
    """Strip banned seniority/team tokens; ensure Role | Specialty | Domain shape."""
    h = sanitize(headline or "")
    h = _BANNED_HEADLINE.sub("", h)
    h = re.sub(r"\s*\|\s*", " | ", h)
    h = re.sub(r"\s{2,}", " ", h).strip(" |")
    parts = [p.strip() for p in h.split("|") if p.strip()]
    if not parts:
        return role
    # Force first slot to the canonical role
    parts[0] = role
    # Cap at 3 slots
    return " | ".join(parts[:3])


def _normalize_resume(data: dict, jd_text: str, hero_text: str) -> dict:
    """Deterministic post-pass: title consistency, years guard, textclean."""
    years = hero_years_phrase(hero_text)
    junior = is_junior_jd(jd_text)

    role = (data.get("role") or data.get("title") or "Data Scientist").strip()
    # Soft-clamp to allowed family wording when model drifts into stretch titles
    role_l = role.lower()
    if not any(a.lower() in role_l or role_l in a.lower() for a in _ALLOWED_ROLES):
        # Map common stretch titles back into the family
        if "quant" in role_l or "researcher" in role_l:
            role = "Data Scientist"
        elif "software" in role_l:
            role = "ML Engineer" if any(k in (jd_text or "").lower()
                                        for k in ("ml", "machine learning", "ai")) \
                   else "Data Engineer"
        else:
            role = "Data Scientist"

    data["role"] = role
    data["title"] = role
    data["headline"] = _clean_headline(data.get("headline") or "", role)

    # Reverse-chronological order, most recent first — never trust the model
    # to preserve the base resume's order (it doesn't reliably).
    experience = data.get("experience") or []
    experience.sort(key=lambda e: end_date_key(e.get("dates", "")), reverse=True)
    data["experience"] = experience

    for exp in experience:
        exp["title"] = role
        exp["company"] = sanitize(exp.get("company", ""))
        exp["dates"] = sanitize(exp.get("dates", ""))
        exp["bullets"] = [prose(b) for b in (exp.get("bullets") or [])]

    summary = data.get("summary") or ""
    if junior:
        # "with 4+ years of experience in X" -> "with experience in X"
        # "with 3 years building Y" -> "with building Y" then tidy
        summary = _YEARS_WITH_RE.sub("with ", summary, count=1)
        summary = re.sub(r"\bwith\s+(?=in\b)", "with experience ", summary,
                         count=1, flags=re.IGNORECASE)
        summary = _YEARS_PHRASE_RE.sub("", summary, count=1)
        summary = re.sub(r"\bwith\s+with\b", "with", summary, flags=re.IGNORECASE)
        summary = re.sub(r"\s{2,}", " ", summary).strip()
        summary = re.sub(r"\s+,", ",", summary)
    else:
        summary = _YEARS_PHRASE_RE.sub(years, summary, count=1)

    data["summary"] = _cap_sentences(prose(summary), max_sentences=4)

    for proj in data.get("projects") or []:
        proj["name"] = sanitize(proj.get("name", ""))
        proj["tech"] = sanitize(proj.get("tech", ""))
        proj["bullets"] = [prose(b) for b in (proj.get("bullets") or [])]

    if data.get("leadership"):
        data["leadership"] = [prose(b) for b in data["leadership"]]

    for edu in data.get("education") or []:
        edu["degree"] = sanitize(edu.get("degree", ""))
        edu["school"] = sanitize(edu.get("school", ""))
        edu["dates"] = sanitize(edu.get("dates", ""))

    if data.get("certifications"):
        data["certifications"] = sanitize(data["certifications"])

    for grp in data.get("skills") or []:
        grp["category"] = sanitize(grp.get("category", ""))
        grp["items"] = sanitize(grp.get("items", ""))

    return data


def _text_of(response) -> str:
    """Extract the text block from a Messages response, ignoring any
    ThinkingBlock/other block types. claude-sonnet-5 runs adaptive thinking by
    default when `thinking` is omitted, which puts a ThinkingBlock at
    content[0] — blind `content[0].text` crashes with
    'ThinkingBlock' object has no attribute 'text'."""
    for block in response.content:
        if block.type == "text":
            return block.text
    raise ValueError("No text block in response (stop_reason="
                     f"{getattr(response, 'stop_reason', None)!r})")


def _parse_json(client, raw: str, messages: list) -> dict:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        fix = client.messages.create(
            model=MODEL, max_tokens=8000,
            thinking={"type": "disabled"},
            messages=[*messages,
                      {"role": "assistant", "content": raw},
                      {"role": "user", "content": "The JSON is malformed. "
                       "Return ONLY the corrected, complete JSON starting with "
                       "{ and ending with }."}],
        )
        log_spend(MODEL, "resume_rewrite_json_fix",
                 fix.usage.input_tokens, fix.usage.output_tokens)
        fixed = _text_of(fix).strip()
        if fixed.startswith("```"):
            fixed = fixed.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        return json.loads(fixed)


def _call(client, system: str, user: str, purpose: str) -> dict:
    messages = [{"role": "user", "content": user}]
    resp = client.messages.create(model=MODEL, max_tokens=8000,
                                  thinking={"type": "disabled"},
                                  system=system, messages=messages)
    log_spend(MODEL, purpose, resp.usage.input_tokens, resp.usage.output_tokens)
    return _parse_json(client, _text_of(resp), messages)


def rewrite_resume(jd_text: str, resume_text: str, company: str = "",
                   return_audit: bool = False):
    """Full 3-step rewrite. Returns the resume dict (default) or
    (resume_dict, audit_dict) when return_audit=True."""
    client = anthropic.Anthropic()
    rules = _rules()
    hero = _load("hero_resume.txt", resume_text)
    years = hero_years_phrase(hero)
    junior = is_junior_jd(jd_text)
    who = f"the hiring company{f' ({company})' if company else ''}"

    years_rule = (
        f"YEARS: this JD is junior/associate — OMIT any year-count from the "
        f"summary opener (never write a lower number like '2+' that contradicts "
        f"the ~4 years of employment dates on the resume). Open with the role "
        f"and differentiator only."
        if junior else
        f"YEARS: use the hero phrase '{years}' verbatim in the summary opener "
        f"— never invent a different number (no '3 years', no inflation)."
    )

    role_rules = f"""TITLE CONSISTENCY (mandatory):
- Pick ONE `role` from this adjacent family only: {', '.join(_ALLOWED_ROLES)}.
  Never invent stretch titles (Quantitative Researcher, Software Engineer III, etc.).
- The SAME `role` string MUST (a) open the summary sentence 1, (b) be the
  `title` of EVERY experience entry, and (c) be the first slot of `headline`.
- `headline` format: "Role | Specialty | Domain" (e.g. "AI Engineer | LLMs &
  Agentic Systems | Healthcare AI"). ≤ ~7 words total. NEVER include seniority
  grades (II/III), level words (Associate/Senior/Staff), team names (Google Ads),
  or req-status (Corporate, Experienced Hire).
- `title` is the clean ATS role string (= `role`); do not paste the raw JD title.
- {years_rule}
- No fabrication: every metric/project must be traceable to the hero. Allowed
  hero project systems (reframe names, keep facts): {'; '.join(_HERO_PROJECTS)}.
  Work experience (UT Dallas, Accenture) is NEVER a project — it belongs only
  in `experience`, never duplicated into `projects`.
- `experience` MUST be reverse-chronological (most recent first, by end date).
  UT Dallas (Aug 2024 - Dec 2025) always precedes Accenture (Sept 2021 - Mar 2024).
- Numeric ranges use ASCII hyphens (10-15%, $800K-$1M), never en/em dashes."""

    # ── Call A: Step 1 (recruiter analysis) + Step 2 (XYZ rewrite) ──────────
    system_a = f"""You are a senior recruiter at {who}, with 15 years of hiring
for exactly this kind of role. You follow this playbook to the letter:

{rules}

{role_rules}

Do TWO steps and output ONE JSON object.

STEP 1 — analyze the base resume against the job description:
- honest match score out of 100
- top 5 missing keywords (JD terms the ATS and recruiter will search for)
- 3 red flags a hiring manager would spot in under 10 seconds

STEP 2 — rewrite the resume to naturally include those keywords and remove the
red flags. Every bullet uses the Google XYZ formula: accomplished X, as measured
by Y, by doing Z. Realign project names/stories to this role. Obey every hard
rule (facts verbatim for companies/dates/schools/degrees/contact, metrics
traceable and never repeated, no stacking, <=40 skills grouped by capability
with irrelevant groups cut, 3-4 sentence summary, 2-3 tools max in project
titles, no banned filler). Adapt every experience title to the ONE chosen role.

OUTPUT: valid JSON only, no markdown fences, exactly this shape:
{{
  "analysis": {{"match_score": <int 0-100>,
                "missing_keywords": ["k1","k2","k3","k4","k5"],
                "red_flags": ["r1","r2","r3"]}},
  "resume": {_SCHEMA}
}}"""
    user_a = (f"JOB DESCRIPTION:\n{jd_text}\n\n{'=' * 60}\n\n"
              f"BASE RESUME (role-family framing):\n{resume_text}\n\n{'=' * 60}\n\n"
              f"HERO RESUME (canonical fact base — every fact/metric must be "
              f"traceable to this):\n{hero}")
    out_a = _call(client, system_a, user_a, purpose="resume_rewrite_step1_2")
    draft = out_a.get("resume") or out_a
    analysis = out_a.get("analysis", {})

    # ── Call B: Step 3 (ATS filter + exhausted hiring manager) ──────────────
    system_b = f"""You are two readers at once: an ATS keyword filter, and a
hiring manager at {who} reading resume #147 of 200 in one sitting — tired,
skimming, 6 seconds per resume. You follow this playbook:

{rules}

{role_rules}

Scan the rewritten resume against the JD:
1. Name every section/bullet that would get SKIPPED (weak first bullet, buried
   outcome, generic phrasing, wall of tools) and say why in one short phrase.
2. Rewrite those sections so they stop the scroll: strongest, most role-relevant
   outcome first in every section; keep the XYZ formula.
3. Verify the authenticity checklist (no metric repeated anywhere, no stacking,
   no banned filler, facts verbatim, skills <=40, title consistency across
   headline / summary opener / every experience title). Fix violations.
4. Re-score the final resume out of 100 as the recruiter.

OUTPUT: valid JSON only, no markdown fences, exactly this shape:
{{
  "scan": {{"skipped": ["section/bullet — why", ...],
            "fixes": ["what you changed", ...]}},
  "final_score": <int 0-100>,
  "resume": {_SCHEMA}
}}"""
    user_b = (f"JOB DESCRIPTION:\n{jd_text}\n\n{'=' * 60}\n\n"
              f"REWRITTEN RESUME JSON:\n{json.dumps(draft, indent=1)}")
    try:
        out_b = _call(client, system_b, user_b, purpose="resume_rewrite_step3_scan")
        final = out_b.get("resume") or draft
        scan = out_b.get("scan", {})
        final_score = out_b.get("final_score")
    except Exception:
        final, scan, final_score = draft, {}, None   # draft is already usable

    if not final.get("experience"):        # never ship a gutted resume
        final = draft if draft.get("experience") else final

    final = _normalize_resume(final, jd_text, hero)
    warnings = validate_resume(final)

    if return_audit:
        return final, {
            "match_score_before": analysis.get("match_score"),
            "missing_keywords": analysis.get("missing_keywords", []),
            "red_flags": analysis.get("red_flags", []),
            "skipped_sections": scan.get("skipped", []),
            "fixes": scan.get("fixes", []),
            "final_score": final_score,
            "validation_warnings": warnings,
        }
    return final
