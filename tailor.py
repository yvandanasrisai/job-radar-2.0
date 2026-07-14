"""JobRadar v2 — tailoring service + resume library (spec §W5).

"Train once, reuse." The first time we tailor for a (company, role-family) we do
the expensive work; after that we swap keywords into the cached version for near-0
tokens. Three paths, cheapest first:

  1. REUSE      — same company + role_family already in the library.
                  Deterministic keyword swap into the skills line + title mirror.
                  0 API tokens.
  2. MICRO-DIFF — same role_family (different company) with coverage >= 0.85.
                  One tiny Haiku call swaps 5-8 keywords / rewrites the summary.
                  ~cents.
  3. FULL       — library miss. Interactive runs call rewrite_resume() (Sonnet API);
                  scheduled runs park the job as `needs_rewrite` so the local Claude
                  Code session (Max subscription, $0 marginal) does the rewrite.

Every result is stored in `resume_library` so the next similar job is cheap.

Budget-first: heavy rewrites belong in the scheduled subscription session, so the
default (non-interactive) full-path behaviour is to PARK, not to spend API tokens.
"""
import json
import os
import re
from datetime import datetime

from database import (
    get_application, update_application_tailoring,
    library_lookup, library_best_for_family, library_save, library_bump_use,
)
from resume_optimizer.classifier import classify_jd, RESUME_MAP
from resume_optimizer.pdf_writer import write_pdf
from resume_optimizer.docx_writer import write_docx
from resume_scorer import coverage as jd_coverage, extract_jd_skills, missing_keywords
import llm

APPLICATIONS_DIR = r"C:\JobRadar\applications"

COVERAGE_GATE = 0.90        # spec §W5.3 — below this we escalate, then park
MICRO_DIFF_MIN_COVERAGE = 0.85

# Lint (spec §8 subset): AI-tell words + em-dash in summary prose. 0 tokens to
# detect; one scoped Haiku fix loop max.
_BANNED = re.compile(
    r"\b(delve|tapestry|seamless(?:ly)?|ever-evolving|realm|underscore|"
    r"testament|robustly|cutting-edge|leverage the power|in today's|"
    r"navigate the landscape|elevate|unlock the potential)\b|—",
    re.IGNORECASE,
)


def _norm_company(company: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (company or "").lower()).strip()


def _safe(part: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "", part or "").strip() or "X"


def _resume_text_from_json(data: dict) -> str:
    """Flatten a resume JSON into plain text for deterministic coverage scoring."""
    chunks = [
        data.get("role", ""),
        data.get("headline", ""),
        data.get("title", ""),
        data.get("summary", ""),
    ]
    for grp in data.get("skills", []):
        chunks.append(grp.get("category", "")); chunks.append(grp.get("items", ""))
    for exp in data.get("experience", []):
        chunks.extend(exp.get("bullets", []))
    for proj in data.get("projects", []):
        chunks.append(proj.get("name", "")); chunks.append(proj.get("tech", ""))
        chunks.extend(proj.get("bullets", []))
    chunks.extend(data.get("leadership", []))
    return "\n".join(c for c in chunks if c)


def _load_base_resume(role_family: str) -> str:
    path = RESUME_MAP.get(role_family, RESUME_MAP["data_scientist"])
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""


# Route a missing JD keyword into the existing skills group it credibly belongs
# to — never a "Job-Aligned" dump group (reads as keyword stuffing to recruiters;
# see resume_optimizer/RESUME_RULES.md rule 7).
_GROUP_HINTS = (
    (("cloud", "mlops", "devops", "serving", "infra"),
     ("aws", "gcp", "azure", "docker", "kubernetes", "terraform", "lambda",
      "sagemaker", "mlflow", "ci/cd", "airflow", "vertex")),
    (("visual", "bi", "analytics", "intelligence"),
     ("tableau", "power bi", "looker", "quicksight", "excel", "dashboards")),
    (("genai", "llm", "ai", "nlp"),
     ("langchain", "rag", "llm", "bedrock", "hugging face", "transformers",
      "prompt", "openai", "gpt", "faiss", "vector")),
    (("programming", "data", "engineering"),
     ("python", "sql", "r", "spark", "pyspark", "scala", "snowflake",
      "databricks", "dbt", "bigquery", "redshift", "etl")),
)


def _inject_keywords(data: dict, missing: list[str], jd_title: str) -> dict:
    """0-token reuse: set ATS `title` from a clean role string (never paste raw
    JD grades into the visible headline) and blend at most 8 missing keywords
    into the existing skill groups they plausibly belong to."""
    out = json.loads(json.dumps(data))     # deep copy
    if jd_title:
        # ATS coverage uses `title`; keep authored `role`/`headline` intact.
        # Only fill title when missing — never clobber a clean role with a
        # scraped "Software Engineer III, Google Ads"-style JD title.
        if not out.get("title") and not out.get("role"):
            out["title"] = jd_title
        elif not out.get("title") and out.get("role"):
            out["title"] = out["role"]
    skills = out.setdefault("skills", [])
    if not missing or not skills:
        return out

    have = {s.strip().lower()
            for g in skills for s in (g.get("items") or "").split(",")}
    for kw in list(dict.fromkeys(missing))[:8]:
        if kw.strip().lower() in have:
            continue
        target = skills[0]
        for grp in skills:
            cat = (grp.get("category") or "").lower()
            for cat_words, kw_words in _GROUP_HINTS:
                if any(c in cat for c in cat_words) and \
                   any(k in kw.lower() for k in kw_words):
                    target = grp
                    break
            else:
                continue
            break
        target["items"] = (target.get("items", "").rstrip(", ") + f", {kw}").lstrip(", ")
        have.add(kw.strip().lower())
    return out


def _micro_diff(base_json: dict, jd: str, missing: list[str]) -> dict:
    """One small Haiku call: swap keywords + retune summary for a same-family JD."""
    system = (
        "You adapt a resume JSON to a new job with MINIMAL edits. Rules: keep every "
        "company, date, school VERBATIM. Allowed role family only: Data Scientist, "
        "Data Analyst, ML Engineer, AI Engineer, Applied Scientist, Data Engineer. "
        "Update (a) \"role\" to ONE adjacent-family target role, (b) \"title\" to that "
        "same role (clean ATS string — no grades/levels/team names from the JD), "
        "(c) \"headline\" as \"Role | Specialty | Domain\" (no Associate/Senior/III/"
        "Corporate/Experienced Hire/team names), (d) every experience \"title\" to that "
        "same role, (e) rewrite the \"summary\" (exactly 3 sentences; open with the "
        "same role; use '4+ years' unless the JD is junior/associate — then omit the "
        "year count; no em-dashes, no filler, no tool dump), and (f) work the listed "
        "missing keywords into the skills groups they credibly belong to (never a new "
        "dump group, never an industry word as a skill). Do NOT invent experience or "
        "metrics, and never repeat the same number twice in the resume. "
        "Output ONLY the full resume JSON."
    )
    user = (
        f"MISSING KEYWORDS TO WORK IN: {', '.join(missing) or '(none)'}\n\n"
        f"JOB DESCRIPTION:\n{jd[:2000]}\n\n"
        f"CURRENT RESUME JSON:\n{json.dumps(base_json)}"
    )
    return llm.call_json(system, user, model=llm.HAIKU, max_tokens=3000,
                         purpose="tailor_micro_diff")


def _lint_fix(data: dict) -> dict:
    """If the summary trips the banned-word/em-dash scan, one Haiku fix of the summary."""
    summary = data.get("summary", "")
    if not _BANNED.search(summary):
        return data
    system = ("Rewrite this resume summary in exactly 3 sentences. No em-dashes, no "
              "AI-cliché words (delve, tapestry, seamless, elevate, unlock, realm, "
              "testament, cutting-edge). Plain, concrete, professional. Output ONLY the "
              "rewritten summary text.")
    try:
        fixed = llm.call(system, summary, model=llm.HAIKU, max_tokens=300,
                         purpose="tailor_lint_fix").strip()
        if fixed and not _BANNED.search(fixed):
            data["summary"] = fixed
    except Exception:
        pass
    return data


def _render(data: dict, company: str, role_family: str) -> tuple[str, str]:
    """Render PDF + DOCX to the applications dir. Returns (pdf_path, docx_path)."""
    os.makedirs(APPLICATIONS_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    stem = f"{_safe(company)}_{_safe(role_family)}_{stamp}"
    pdf_path  = os.path.join(APPLICATIONS_DIR, stem + ".pdf")
    docx_path = os.path.join(APPLICATIONS_DIR, stem + ".docx")
    write_pdf(data, pdf_path)
    try:
        write_docx(data, docx_path)
    except Exception:
        docx_path = ""      # DOCX is best-effort; PDF is the deliverable
    return pdf_path, docx_path


def tailor_for(application_id: int, interactive: bool = False) -> dict:
    """Run the tailoring pipeline for one queued application.

    interactive=True  → do full rewrites now via the Sonnet API (urgent/manual).
    interactive=False → library miss parks as `needs_rewrite` for the scheduled
                        subscription session (default; budget-first).

    Returns {"status": ..., "path": <chosen path>, "coverage": ...}.
    """
    app = get_application(application_id)
    if not app:
        return {"status": "error", "error": "application not found"}

    jd = app.get("description") or ""
    company = app.get("company") or ""
    jd_title = app.get("title") or ""
    company_norm = _norm_company(company)

    # Self-heal a missing/short/truncated JD for LinkedIn rows via the guest
    # API (0 login, 0 tokens). <2000 chars usually means the old 1500-char
    # storage cap chopped off the qualifications — re-fetch the full text.
    url = app.get("url") or ""
    if len(jd) < 2000 and "linkedin.com" in url:
        m = re.search(r"(\d{7,})", url)
        if m:
            try:
                from fetchers import fetch_linkedin_jd_guest
                from database import set_job_description
                got = fetch_linkedin_jd_guest(m.group(1))
                if got and len(got) > len(jd):
                    jd = got
                    set_job_description(app["job_id"], jd)
            except Exception:
                pass

    if len(jd) < 120:
        # Not enough JD to tailor honestly — leave for the rewrite session to fetch.
        update_application_tailoring(application_id, status="needs_rewrite",
                                     error="JD too short to tailor deterministically")
        return {"status": "needs_rewrite", "path": "insufficient_jd"}

    role_family = classify_jd(jd)                 # one cheap Haiku call
    path_used = None
    data = None

    # ── Path 1: exact reuse (0 tokens) ──────────────────────────────────────
    lib = library_lookup(company_norm, role_family)
    if lib and lib.get("resume_json"):
        base_json = json.loads(lib["resume_json"])
        miss = missing_keywords(jd, _resume_text_from_json(base_json))
        data = _inject_keywords(base_json, miss, jd_title)
        library_bump_use(lib["id"])
        path_used = "reuse"
    else:
        # ── Path 2: micro-diff off the best same-family resume (Haiku) ──────
        fam = library_best_for_family(role_family)
        if fam and fam.get("resume_json"):
            base_json = json.loads(fam["resume_json"])
            fam_cov = jd_coverage(jd, _resume_text_from_json(base_json))
            if fam_cov >= MICRO_DIFF_MIN_COVERAGE:
                miss = missing_keywords(jd, _resume_text_from_json(base_json))
                try:
                    data = _micro_diff(base_json, jd, miss)
                    path_used = "micro_diff"
                except Exception:
                    data = None
        # ── Path 3: full rewrite ────────────────────────────────────────────
        if data is None:
            if interactive:
                from resume_optimizer.rewriter import rewrite_resume
                try:
                    data = rewrite_resume(jd, _load_base_resume(role_family),
                                          company=company)
                    path_used = "full_rewrite_api"
                except Exception as e:
                    # Credits / API down: fall back to best same-family library
                    # resume with keyword injection (0 tokens) so autofill can
                    # still proceed with a usable PDF.
                    fam = library_best_for_family(role_family)
                    if fam and fam.get("resume_json"):
                        base_json = json.loads(fam["resume_json"])
                        miss = missing_keywords(jd, _resume_text_from_json(base_json))
                        data = _inject_keywords(base_json, miss, jd_title)
                        path_used = "family_fallback_no_api"
                    else:
                        raise
            else:
                # Budget-first: hand off to the scheduled subscription session.
                update_application_tailoring(application_id, status="needs_rewrite",
                                             base_resume=role_family)
                return {"status": "needs_rewrite", "path": "handoff_to_session",
                        "role_family": role_family}

    # ── Coverage gate (deterministic) ───────────────────────────────────────
    cov = jd_coverage(jd, _resume_text_from_json(data))
    if cov < COVERAGE_GATE:
        # One escalation pass: inject the still-missing required keywords.
        miss = missing_keywords(jd, _resume_text_from_json(data))
        data = _inject_keywords(data, miss, jd_title)
        cov = jd_coverage(jd, _resume_text_from_json(data))
        if cov < COVERAGE_GATE:
            gaps = ", ".join(missing_keywords(jd, _resume_text_from_json(data))[:12])
            update_application_tailoring(
                application_id, status="low_honest_fit",
                base_resume=role_family, ats_coverage_score=round(cov, 3),
                keyword_gaps=gaps,
                error=f"coverage {cov:.0%} < {COVERAGE_GATE:.0%} after escalation",
            )
            return {"status": "low_honest_fit", "path": path_used, "coverage": cov}

    # ── Lint (0-token scan, one Haiku fix at most) ──────────────────────────
    data = _lint_fix(data)

    # ── Render + persist ────────────────────────────────────────────────────
    pdf_path, _docx = _render(data, company, role_family)
    resume_link = "file:///" + pdf_path.replace("\\", "/")
    gaps = ", ".join(missing_keywords(jd, _resume_text_from_json(data))[:12])

    update_application_tailoring(
        application_id, status="ready",
        resume_filename=pdf_path, resume_link=resume_link,
        base_resume=role_family, ats_coverage_score=round(cov, 3),
        keyword_gaps=gaps,
    )

    # Store/refresh the library entry for next time (skip on pure reuse — already there).
    if path_used != "reuse":
        skills = extract_jd_skills(jd)
        library_save(
            company_norm=company_norm, role_family=role_family,
            base_resume=role_family, resume_json=json.dumps(data),
            pdf_path=pdf_path, keywords=", ".join(skills["all"]),
            coverage=round(cov, 3),
        )

    return {"status": "ready", "path": path_used, "coverage": cov,
            "pdf": pdf_path, "role_family": role_family}


def finalize_rewrite(application_id: int, resume_json_path: str) -> dict:
    """Finalize a rewrite the scheduled Claude session produced (spec §W6).

    The session writes the tailored resume JSON to a file (subscription tokens,
    $0 marginal); this loads it, gates coverage, lints, renders the PDF/DOCX, and
    flips the application to `ready` — the same finishing steps as tailor_for.
    """
    app = get_application(application_id)
    if not app:
        return {"status": "error", "error": "application not found"}
    with open(resume_json_path, encoding="utf-8") as f:
        data = json.load(f)

    jd = app.get("description") or ""
    company = app.get("company") or ""
    role_family = classify_jd(jd) if jd else (app.get("base_resume") or "data_scientist")
    company_norm = _norm_company(company)

    cov = jd_coverage(jd, _resume_text_from_json(data)) if jd else 1.0
    if jd and cov < COVERAGE_GATE:
        # This resume was already authored (human/session rewrite) with a
        # deliberate, RESUME_RULES-compliant title — never clobber it with
        # the raw scraped JD title (which can be misspelled/malformed, e.g.
        # "AI Enginner"). Title-mirroring is only for the fast 0-token paths
        # in tailor_for() where no authored title exists yet.
        jd_title_fallback = "" if data.get("title") else (app.get("title") or "")
        data = _inject_keywords(data, missing_keywords(jd, _resume_text_from_json(data)),
                                jd_title_fallback)
        cov = jd_coverage(jd, _resume_text_from_json(data))

    data = _lint_fix(data)
    pdf_path, _docx = _render(data, company, role_family)
    resume_link = "file:///" + pdf_path.replace("\\", "/")
    gaps = ", ".join(missing_keywords(jd, _resume_text_from_json(data))[:12]) if jd else ""

    update_application_tailoring(
        application_id, status="ready",
        resume_filename=pdf_path, resume_link=resume_link,
        base_resume=role_family, ats_coverage_score=round(cov, 3),
        keyword_gaps=gaps,
    )
    library_save(company_norm=company_norm, role_family=role_family,
                 base_resume=role_family, resume_json=json.dumps(data),
                 pdf_path=pdf_path, keywords="", coverage=round(cov, 3))
    return {"status": "ready", "path": "session_rewrite", "coverage": cov,
            "pdf": pdf_path}


if __name__ == "__main__":
    import sys
    if len(sys.argv) >= 3 and sys.argv[1] == "finalize":
        # python tailor.py finalize <app_id> <resume_json_path>
        print(json.dumps(finalize_rewrite(int(sys.argv[2]), sys.argv[3]), indent=2))
    elif len(sys.argv) > 1 and sys.argv[1].isdigit():
        app_id = int(sys.argv[1])
        interactive = "--interactive" in sys.argv
        print(json.dumps(tailor_for(app_id, interactive=interactive), indent=2))
    else:
        print("usage: python tailor.py <application_id> [--interactive]")
        print("       python tailor.py finalize <application_id> <resume_json_path>")
