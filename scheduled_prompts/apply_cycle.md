# JobRadar — Apply Cycle (scheduled, subscription-first)

You are running headless via `claude -p` on a Windows Task Scheduler trigger. Working
directory is `C:\JobRadar`. Your job: turn queued jobs into **ready** tailored resumes
so a stack of apply-ready items is waiting each morning. Heavy resume rewrites run
**here on the Max subscription** (not the API) — that is the whole point of this cycle.

Work quietly and deterministically. Do not ask questions. If a step fails, log it and
move to the next job.

## Steps

1. **Run the cheap tailoring paths first (reuse / micro-diff).**
   Get queued application ids and tailor each — misses will auto-park as `needs_rewrite`:
   ```
   python -c "from database import get_applications_by_status as g; print(' '.join(map(str,g('queued'))))"
   ```
   For each id `N`:
   ```
   python tailor.py N
   ```
   This does 0-token reuse or a tiny Haiku micro-diff when possible. Anything it cannot
   do cheaply is now `needs_rewrite`.

2. **Do the full rewrites yourself (subscription tokens).**
   Get the `needs_rewrite` ids:
   ```
   python -c "from database import get_applications_by_status as g; print(' '.join(map(str,g('needs_rewrite'))))"
   ```
   For each id `N`:
   a. Load the job + JD and the suggested base resume:
      ```
      python -c "import json;from database import get_application as a;print(json.dumps(a(N)))"
      ```
      The `description` field is the JD; `base_resume` is the role family. Read the
      matching base resume text under `C:\JobRadar\resumes\` (see
      `resume_optimizer/classifier.py` RESUME_MAP for the family→file mapping).
   b. Write a **tailored resume JSON** to `C:\JobRadar\applications\_tmp_N.json` following
      the exact schema and rules in `resume_optimizer/rewriter.py` (`_SYSTEM`): preserve
      every company/title/date/school verbatim, inject the hiring company's domain
      language into every bullet, mirror the JD's exact tool names, 3-sentence summary,
      **no em-dashes, no AI-cliché filler, never fabricate experience.**
   c. Finalize (renders PDF+DOCX, gates coverage, flips to `ready`, saves to library):
      ```
      python tailor.py finalize N C:\JobRadar\applications\_tmp_N.json
      ```
   d. Delete the temp JSON.

3. **Push a summary.**
   ```
   python -c "from notify_push import push; from database import get_applications_by_status as g; push(f'Apply cycle done: {len(g(\"ready\"))} ready, {len(g(\"queued\"))} queued', title='JobRadar', tags='briefcase')"
   ```

## Rules
- Never auto-submit. End state per job = `ready` (tailored resume + apply link in the tracker).
- Never fabricate experience, employers, dates, or skills. Honesty gate over coverage.
- Keep API use to the tiny classify/micro-diff calls `tailor.py` already makes; the
  rewrites in step 2 are yours (subscription), not API calls.
