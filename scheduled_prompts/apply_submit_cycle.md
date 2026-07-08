# JobRadar — Apply + Submit Cycle (scheduled, subscription-first)

You are running via `claude -p` (or an interactive session) on a Windows Task Scheduler
trigger. Working directory is `C:\JobRadar`. This supersedes `apply_cycle.md`: it does
everything that cycle does (tailoring), **then runs the autofill pass** so filled
applications are waiting for one-tap approval in the tracker.

Work quietly and deterministically. Do not ask questions. If a step fails, log it and
move to the next job.

## Steps

### 0. Pause gate (check first, every run)

```
python -c "from database import get_state; print(get_state('autofill_paused','0'))"
```
If this prints `1`, the user pressed **Pause** in the tracker: do step 1
(tailoring is harmless and keeps the queue warm) but **skip steps 2 and 3
entirely** — no filling, no browser driving. Note "paused" in the summary push.

### 1. Tailoring (same as apply_cycle.md)

1a. Cheap paths first — misses auto-park as `needs_rewrite`:
```
python -c "from database import get_applications_by_status as g; print(' '.join(map(str,g('queued'))))"
```
For each id `N`: `python tailor.py N`

1b. Full rewrites yourself (subscription tokens). Get ids:
```
python -c "from database import get_applications_by_status as g; print(' '.join(map(str,g('needs_rewrite'))))"
```
For each id `N`: load the job via `get_application(N)`, write a tailored resume JSON to
`C:\JobRadar\applications\_tmp_N.json` per the schema in `resume_optimizer/rewriter.py`,
then `python tailor.py finalize N C:\JobRadar\applications\_tmp_N.json` and delete the temp.

**Resume-quality contract:** every rewrite MUST follow
`C:\JobRadar\resume_optimizer\RESUME_RULES.md` — read it before the first rewrite of the
session. The 3-step workflow (senior-recruiter score → XYZ rewrite → ATS/200-resume scan)
and all hard rules apply: facts verbatim from `resume_optimizer/hero_resume.txt`, no
metric stacking, no number repeated twice anywhere, ≤40 capability-grouped skills,
narrative projects with 2-3 tools max in titles, 3-4 sentence role-focused summary.

**Humanized-writing contract (hard rules, applies to every bullet/summary you write):**
- No em-dashes or en-dashes in sentence content (date ranges keep their en dash).
- Banned words/phrases: Certainly, Absolutely, Essentially, Very, Really, In order to,
  Due to the fact that, It is important to note that, That being said, As an AI language
  model, I would suggest that, It's worth mentioning that, At the end of the day,
  Generally speaking, In my opinion, To be honest, Quite frankly, Needless to say,
  As a matter of fact, In conclusion.
- No robotic tone: vary sentence structure, no formulaic phrasing, no hedging, no
  over-explaining. Check yourself with:
  `python -c "from autofill.style import lint; print(lint(open(r'C:\JobRadar\applications\_tmp_N.json',encoding='utf-8').read()))"`
- Never fabricate experience, employers, dates, or skills.

### 2. Autofill pass (Tier 1: Greenhouse / Lever / Ashby)

```
python -m autofill.run
```
This fills every `ready` job, uploads the tailored PDF, screenshots the review page, and
parks at `filled_review` for the user's Approve tap. It never submits unless a platform
has earned auto-submit (>= 20 clean approvals AND its `AUTO_SUBMIT_*` flag is on). It
honors `AUTOFILL_KILL_SWITCH` and `DAILY_APPLY_CAP`, parks captchas with a push, and
routes LinkedIn-only postings to `manual_apply`. Workday jobs go through
`autofill/workday.py` (account per tenant via WORKDAY_PASSWORD in .env; an
email-verification wall parks the job with a push — verify once, requeue).

### 3. Indeed pass (Tier 2: Claude-in-Chrome — you drive the browser)

Only if the Claude-in-Chrome extension is connected. Eligibility: **posted < 24h AND
score >= 70**, max **10/day**. Get candidates:
```
python -c "
from database import get_queue
rows = [r for r in get_queue(('ready',)) if r.get('ats_platform')=='indeed' and (r.get('score') or 0)>=70]
import json; print(json.dumps([{k:r[k] for k in ('app_id','title','company','url','resume_filename')} for r in rows[:10]]))"
```
For each: `navigate` to the URL in the user's Chrome → `read_page`/`find` the application
form → `form_input` each field using `autofill.answers.answer_for` values (run it via
python for each label) → `file_upload` the `resume_filename` PDF → screenshot to
`C:\JobRadar\applications\shots\{app_id}.png` → **stop at the review step, never click
submit** → mark it:
```
python -c "from autofill.ats import store_fill, FillResult; store_fill(APP_ID, FillResult('filled', answers=ANSWERS_DICT, screenshot=r'C:\JobRadar\applications\shots\APP_ID.png'))"
```
If Indeed asks for login/OTP/captcha: screenshot, then
`python -c "from database import mark_captcha_parked; mark_captcha_parked(APP_ID)"` and
push via `notify_push.push`. Move on.

### 4. Summary push

```
python -c "from notify_push import push; from database import get_applications_by_status as g; push(f'Cycle done: {len(g(\"filled_review\"))} awaiting approval, {len(g(\"ready\"))} ready, {len(g(\"queued\"))} queued', title='JobRadar', tags='briefcase')"
```

## Rules
- **Never click a submit button yourself.** `filled_review` is the end state; the user's
  Approve tap (or an earned AUTO_SUBMIT flag via `python -m autofill.run`) does the submit.
- Never solve captchas. Never automate LinkedIn. Never exceed the daily cap.
- Never fabricate. Honesty gate over coverage.
