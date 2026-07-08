# JobRadar — Outreach Cycle (scheduled, nightly)

You are running headless via `claude -p` on a Windows Task Scheduler trigger (21:00).
Working directory is `C:\JobRadar`. Your job: for today's applied Tier A jobs, create
**Gmail drafts** (recruiter cold emails + UTD alumni referral asks) for review — the
user sends them manually. **Drafts only. Never send.**

Follow the standing outreach workflow (see `outreach/README_OUTREACH.md` and the
`outreach/` module). Do not ask questions; log failures and continue.

## Steps

1. **Find today's Tier A applications.**
   ```
   python -c "import sqlite3,datetime;c=sqlite3.connect(r'C:\JobRadar\jobs.db');d=datetime.date.today().isoformat();rows=c.execute(\"SELECT sj.company, sj.title, sj.url FROM applications app JOIN scored_jobs sj ON app.job_id=sj.job_id WHERE sj.tier='A' AND (app.applied_at LIKE ? OR app.queued_at LIKE ?)\",(d+'%',d+'%')).fetchall();print(rows)"
   ```

2. **For each (company, role), run the existing outreach draft flow.**
   Use the `outreach/` module the same way `batch_drafts.py` does:
   - discover recruiter + UTD-alumni contacts (`outreach/apollo_api.py`, `outreach/people.json`),
   - render the cold-email + referral templates (`outreach/templates.py`,
     `outreach/resume_content.py`),
   - create Gmail drafts via `outreach/gmail_draft.py` `create_drafts(items)`.
   Cap per the config (`OUTREACH_MAX_PER_JOB`, `LINKEDIN_PER_COMPANY_CAP`). LinkedIn
   messages go to `outreach_review.xlsx` (Pending) — do NOT automate LinkedIn sends.

3. **Push a summary.**
   ```
   python -c "from notify_push import push; push('Outreach drafts ready for review in Gmail Drafts', title='JobRadar Outreach', tags='email')"
   ```

## Rules
- Drafts only — the user reviews and sends. Never call any send function.
- Respect per-company/per-job caps. Skip companies with no discoverable contacts.
- Personalize from the JD; never send a generic template.
