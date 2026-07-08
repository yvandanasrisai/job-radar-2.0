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
import os
import json
from pathlib import Path

import anthropic
from dotenv import load_dotenv

load_dotenv(dotenv_path=r"C:\JobRadar\.env")

_DIR = Path(__file__).parent
MODEL = "claude-sonnet-4-6"

_SCHEMA = """{
  "title": "exact role title from JD",
  "summary": "3-4 sentence role-focused summary (no tool dump)",
  "skills": [{"category": "Capability Group", "items": "skill1, skill2"}],
  "experience": [{"company": "exact", "title": "exact", "dates": "exact", "bullets": ["..."]}],
  "projects": [{"name": "descriptive name", "tech": "max 2-3 tools", "bullets": ["..."]}],
  "leadership": ["bullet"],
  "education": [{"degree": "exact", "dates": "exact", "school": "exact"}],
  "certifications": "cert1  |  cert2"
}"""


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


def _parse_json(client, raw: str, messages: list) -> dict:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        fix = client.messages.create(
            model=MODEL, max_tokens=8000,
            messages=[*messages,
                      {"role": "assistant", "content": raw},
                      {"role": "user", "content": "The JSON is malformed. "
                       "Return ONLY the corrected, complete JSON starting with "
                       "{ and ending with }."}],
        )
        fixed = fix.content[0].text.strip()
        if fixed.startswith("```"):
            fixed = fixed.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        return json.loads(fixed)


def _call(client, system: str, user: str) -> dict:
    messages = [{"role": "user", "content": user}]
    resp = client.messages.create(model=MODEL, max_tokens=8000,
                                  system=system, messages=messages)
    return _parse_json(client, resp.content[0].text, messages)


def rewrite_resume(jd_text: str, resume_text: str, company: str = "",
                   return_audit: bool = False):
    """Full 3-step rewrite. Returns the resume dict (default) or
    (resume_dict, audit_dict) when return_audit=True."""
    client = anthropic.Anthropic()
    rules = _rules()
    hero = _load("hero_resume.txt", resume_text)
    who = f"the hiring company{f' ({company})' if company else ''}"

    # ── Call A: Step 1 (recruiter analysis) + Step 2 (XYZ rewrite) ──────────
    system_a = f"""You are a senior recruiter at {who}, with 15 years of hiring
for exactly this kind of role. You follow this playbook to the letter:

{rules}

Do TWO steps and output ONE JSON object.

STEP 1 — analyze the base resume against the job description:
- honest match score out of 100
- top 5 missing keywords (JD terms the ATS and recruiter will search for)
- 3 red flags a hiring manager would spot in under 10 seconds

STEP 2 — rewrite the resume to naturally include those keywords and remove the
red flags. Every bullet uses the Google XYZ formula: accomplished X, as measured
by Y, by doing Z. Realign project names/stories to this role. Obey every hard
rule (facts verbatim, metrics traceable and never repeated, no stacking, <=40
skills grouped by capability with irrelevant groups cut, 3-4 sentence summary,
2-3 tools max in project titles, no banned filler).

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
    out_a = _call(client, system_a, user_a)
    draft = out_a.get("resume") or out_a
    analysis = out_a.get("analysis", {})

    # ── Call B: Step 3 (ATS filter + exhausted hiring manager) ──────────────
    system_b = f"""You are two readers at once: an ATS keyword filter, and a
hiring manager at {who} reading resume #147 of 200 in one sitting — tired,
skimming, 6 seconds per resume. You follow this playbook:

{rules}

Scan the rewritten resume against the JD:
1. Name every section/bullet that would get SKIPPED (weak first bullet, buried
   outcome, generic phrasing, wall of tools) and say why in one short phrase.
2. Rewrite those sections so they stop the scroll: strongest, most role-relevant
   outcome first in every section; keep the XYZ formula.
3. Verify the authenticity checklist (no metric repeated anywhere, no stacking,
   no banned filler, facts verbatim, skills <=40). Fix violations.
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
        out_b = _call(client, system_b, user_b)
        final = out_b.get("resume") or draft
        scan = out_b.get("scan", {})
        final_score = out_b.get("final_score")
    except Exception:
        final, scan, final_score = draft, {}, None   # draft is already usable

    if not final.get("experience"):        # never ship a gutted resume
        final = draft if draft.get("experience") else final

    # Deterministic lint: em-dashes in summary prose are banned (RESUME_RULES 10)
    if final.get("summary"):
        import re
        final["summary"] = re.sub(r"\s*[—–]\s*", ", ", final["summary"])

    if return_audit:
        return final, {
            "match_score_before": analysis.get("match_score"),
            "missing_keywords": analysis.get("missing_keywords", []),
            "red_flags": analysis.get("red_flags", []),
            "skipped_sections": scan.get("skipped", []),
            "fixes": scan.get("fixes", []),
            "final_score": final_score,
        }
    return final
