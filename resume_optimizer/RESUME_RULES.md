# RESUME_RULES.md — Global Resume Optimization Playbook

**This file is the single source of truth for every resume JobRadar generates.**
It is loaded at runtime by `resume_optimizer/rewriter.py` (API path) and must be
read by any Claude session (any subscription, any API key) doing a resume rewrite.
The canonical fact base is `resume_optimizer/hero_resume.txt` — the resume that
actually got interviews. Facts come from there; framing comes from the JD.

---

## THE 3-STEP WORKFLOW (mandatory for every resume)

### Step 1 — Senior recruiter analysis
Act as a senior recruiter **at the exact hiring company**. Analyze the base resume
against the job description and produce:
- A **match score out of 100** (honest, not inflated)
- The **top 5 missing keywords** (JD terms absent from the resume that the ATS and
  the recruiter will search for)
- **3 red flags** a hiring manager would spot in under 10 seconds
  (metric stacking, keyword dumps, B2C language for a B2B role, tool lists as
  titles, repeated metrics, vague impact, irrelevant skill sections)

### Step 2 — Rewrite with the Google XYZ formula
Rewrite the experience and project sections to naturally include the missing
keywords and remove the red flags. Every bullet follows:
**"Accomplished X, as measured by Y, by doing Z."**
Keywords must appear where they are *credible* — inside a real accomplishment,
never as a bolted-on list.

### Step 3 — ATS filter + exhausted hiring manager scan
Now act as an ATS filter AND a hiring manager reading 200 resumes in one sitting.
Scan the rewritten resume, name the sections that would get **skipped**, and
rewrite them so they stop the scroll: the first bullet of every section must carry
the strongest, most role-relevant outcome.

---

## HARD RULES — AUTHENTICITY (violating any of these makes the resume fake-looking)

1. **Facts are sacred.** Company names, job titles, employment dates, school names,
   degrees, phone, email, LinkedIn — verbatim from the base resume. No invented
   employers, roles, dates, or credentials.
2. **Every metric must be traceable to the base resume.** Never invent numbers.
   Reframe them, pick the most role-relevant subset, but do not fabricate.
3. **No metric stacking.** Max 1–2 metrics per bullet. "1M+ records + R²=0.88 +
   12K users + sub-second latency" in one line reads as fabricated.
4. **No metric repetition.** Each specific number (R²=0.88, $7.5M, 12K+ users…)
   appears **at most once** across the experience/projects sections. If two
   projects shared a metric in the base, keep it in the stronger project and drop
   it from the other. Sole exception: the summary may echo ONE headline metric
   that also lives in an experience bullet.
5. **Project titles carry max 2–3 tools** in parentheses — descriptive title first,
   tools second. Seven tools in a title = keyword stuffing.
6. **Every project has a narrative arc:** problem/context → what was built → one
   clear measurable outcome + who benefited. If you couldn't talk about the bullet
   for 2–3 minutes in an interview, it isn't real enough — rewrite it.
7. **Skills section ≤ 40 items, grouped by capability** (not by tool type), tools
   listed once each. Cut skill groups irrelevant to the target role (e.g. drop
   Data Engineering and GenAI groups for an AR/payments analytics role; drop
   heavy stats groups for an MLOps role). Never include concepts-as-skills padding
   or an industry word as a skill (no "Job-Aligned: Fintech").
8. **No aspirational tools.** A tool appears in Skills only if it appears in a
   real project or job bullet.
9. **Summary: 3–4 sentences, role-focused, zero tool dumps.**
   - Sentence 1: role + years + core differentiator in the target domain
   - Sentence 2: ONE signature skill + real outcome
   - Sentence 3: how model output becomes business decisions (their language)
   - Match the JD's market: B2B language for B2B roles (no "customer acquisition"
     for an accounts-receivable role).
10. **Banned filler:** leverage(d), seamless, delve, cutting-edge, end-to-end
    solution, driving outcomes, ever-evolving, realm, testament, elevate, unlock,
    tapestry, "AI-first workflows", em-dashes in summary prose. "Enabled" sparingly.
11. **Projects realign to the role.** Rename and reframe each hero project so its
    story serves the target role (the claims-data RAG project becomes a
    "self-service analytics" story for a BI role, an "LLM platform" story for an
    AI-engineer role) — but the underlying system, data, and numbers stay real.
12. **Exact JD vocabulary, credibly placed.** Use the JD's exact tool names and
    terms (never synonyms) but only where the underlying experience genuinely
    supports them.

## VALIDATION CHECKLIST (run before rendering)

- [ ] Summary ≤ 4 sentences, role-focused, no tool list
- [ ] Each project: problem → solution → one outcome; 2–3 tools max in title
- [ ] No number appears twice anywhere in the resume
- [ ] Skills ≤ 40, capability-grouped, no irrelevant groups, no duplicates
- [ ] Every bullet = XYZ formula with strong past-tense verb
- [ ] First bullet of every section is the strongest (stop-the-scroll)
- [ ] No banned filler words
- [ ] All facts verbatim from base resume; all metrics traceable
- [ ] Could the candidate talk 2–3 min about every bullet? (the "real enough" test)

## REFERENCE FILES

- `hero_resume.txt` — canonical fact base (Vandana_resume_DS_new content)
- `resumes/resume1..7.txt` — role-family base resumes (framing variants of the
  same facts; the hero facts always win on conflicts)
- Structure model: summary → skills → experience → projects → leadership →
  education → certifications (the JSON schema in rewriter.py)
