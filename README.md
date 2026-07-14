<div align="center">

# 🎯 Job Radar v2

### Automated Intelligence + Auto-Apply for Data Science & ML Job Hunting

*Stop refreshing. Stop retyping the same form. Start getting notified — and applied.*

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows-0078D4?style=flat-square&logo=windows&logoColor=white)](https://www.microsoft.com/windows)
[![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B?style=flat-square&logo=streamlit&logoColor=white)](https://streamlit.io/)
[![Playwright](https://img.shields.io/badge/Autofill-Playwright-2EAD33?style=flat-square&logo=playwright&logoColor=white)](https://playwright.dev/)
[![License](https://img.shields.io/badge/License-MIT-yellow?style=flat-square)](LICENSE)

</div>

---

## What this is

Job Radar is a two-stage system:

1. **Discovery** — silently monitors 100+ employers across 7 sources, scores every posting against your target profile, and queues the strong matches.
2. **Auto-apply (v2)** — a Playwright-driven agent that opens each queued application, detects the ATS (Greenhouse, Lever, Ashby, Workday, iCIMS, SuccessFactors, or a generic portal), signs in or creates an account if the portal requires one, fills every required and optional field, attaches your tailored resume, and **parks it for your review** in a Streamlit tracker — you approve, it submits.

> **You stop searching *and* stop retyping the same form 50 times. Job Radar does both, and never submits anything without your say-so unless you explicitly turn that off.**

---

## System Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                    DISCOVER  (main.py, every 15 min / 2 h)          │
│  LinkedIn · Greenhouse · Lever · Ashby · Workday · RSS · Gmail IMAP │
└───────────────────────────────────┬─────────────────────────────────┘
                                    │ new + deduped (multi-location collapsed)
                                    ▼
┌───────────────────────────────────────────────────────────────────┐
│                    SCORE  (100-point engine + role-family gate)    │
│  Title match · Recency · Skill overlap · Sponsorship · Company     │
│  DS/ML/AI-family bonus · off-family "engineer" titles dropped      │
└───────────────────────────────────┬───────────────────────────────┘
                                    │ score ≥ threshold → queued
                                    ▼
┌───────────────────────────────────────────────────────────────────┐
│              TAILOR  (tailor.py — resume library, near-0 tokens)   │
└───────────────────────────────────┬───────────────────────────────┘
                                    │
                                    ▼
┌───────────────────────────────────────────────────────────────────┐
│         AUTOFILL ORCHESTRATOR  (autofill/orchestrator.py)          │
│                                                                     │
│   ANALYZE → NAVIGATE → AUTH → FILL → VALIDATE(per page) → REVIEW   │
│   detect     reach      sign-in/  every    live-page      answer- │
│   the ATS    the form   create    field    error scan     coherence│
│                         account                            agent   │
│                                                                     │
│   checkpoint logged at every step — a stuck run names the exact   │
│   failing stage, never an opaque error                             │
└───────────────────────────────────┬───────────────────────────────┘
                                    │ status = filled_review
                                    ▼
┌───────────────────────────────────────────────────────────────────┐
│         STREAMLIT TRACKER  (tracker_app.py — localhost:8501)       │
│  Review the screenshot + every answer → ✅ Approve & Submit        │
│  (deterministic replay of exactly what you reviewed, 0 new LLM     │
│  calls) — or edit an answer first, or leave it parked              │
└─────────────────────────────────────────────────────────────────────┘
```

---

## Features

### Discovery & scoring
| Feature | Description |
|---|---|
| **Multi-source aggregation** | 7 concurrent sources, 100+ employers, 48-hour freshness window |
| **100-point scoring engine** | Title + Recency + Skills + Sponsorship + Company quality |
| **Role-family gate** | Data Science / ML / AI titles get a bonus; off-family "engineer" roles (e.g. *HCM Engineer*) are dropped instead of leaking through on a bare keyword match |
| **Sponsorship hard-filter** | Any "no sponsorship / citizens only" phrasing → SKIP, never queued |
| **Agency auto-blocklist** | 105+ staffing firms detected via industry tags, name patterns, JD signals — grows automatically |
| **Multi-location dedupe** | The same company + title posted to N cities becomes **one** queued application (prefers your home state → Remote → first seen), not N |
| **Reposted-job detection** | Parses LinkedIn's "Reposted" signal and posting age → deprioritized, not hidden |
| **Excel + SQLite tracking** | Every scored job persisted with score, ATS %, sponsorship, status |

### Auto-apply engine (v2)
| Feature | Description |
|---|---|
| **Multi-agent orchestrator** | ANALYZE → NAVIGATE → AUTH → FILL → VALIDATE → REVIEW state machine, one checkpoint logged per stage |
| **Platform-specific fillers** | Greenhouse, Lever, Ashby, Workday (full multi-page wizard), iCIMS, SuccessFactors, and a generic fallback |
| **Account creation + email verification** | Signs in first; creates a portal account only if none exists; completes email-verification codes automatically via Gmail IMAP |
| **Every field, required and optional** | Text, native `<select>`, React comboboxes (with a read-back check that a pick actually committed before moving on), radio groups, Yes/No button pairs, checkboxes, resume/file upload |
| **Truthful by construction** | Never claims a security clearance, never fabricates a certification it doesn't hold, never invents work history — unknown or sensitive screeners are **parked for you**, not guessed |
| **Review-agent coherence pass** | A final pass checks every required field is answered, conditional ("If yes…") fields aren't filled off a No parent, identity fields match your profile, and essay answers aren't suspiciously short — before it's ever shown to you as done |
| **Review-gate safety** | `fill` never submits. **Approve & Submit** in the tracker replays exactly what you reviewed (or edited) — zero new LLM calls, so what you approved is what gets sent |
| **Opt-in full automation** | A single toggle (`FULL_AUTO_SUBMIT`, off by default) submits automatically, but only for applications whose review-agent report came back completely clean |
| **One-time manual login helper** | For portals that actively block automation (hCaptcha, Amazon/Uber-class anti-bot walls), opens a real visible browser once so you log in — the session is then reused automatically |
| **Phone control** | The tracker binds to `0.0.0.0:8501`; start/pause/approve autofill from your phone over the same Wi-Fi or [Tailscale](https://tailscale.com/) while your laptop does the work |
| **Push notifications** | [ntfy.sh](https://ntfy.sh/) alerts for captchas, email verification, portal logins, and anything parked for your attention — nothing fails silently |

---

## Data Sources

| # | Source | Type | Coverage | Refresh |
|---|--------|------|----------|---------|
| **1** | **LinkedIn** | Guest API + scrape | All public DS/ML postings, US-only | Every 15 min |
| **2** | **Greenhouse** | REST API | 30 companies — Airbnb, Twilio, Dropbox, Figma, Databricks… | Every 2 hours |
| **3** | **Lever** | REST API | 20 companies — Palantir, Veeva, Shield AI, Carta… | Every 2 hours |
| **4** | **Ashby** | REST API | 15 AI-native firms — OpenAI, Anthropic, Cohere, Scale AI, HuggingFace… | Every 2 hours |
| **5** | **Workday** | POST API | Large employers (tenant list configurable in `fetchers.py`) | Every 2 hours |
| **6** | **RSS Feeds** | XML/JSON | RemoteOK, WeWorkRemotely, Jobicy, RemoteLeaf | Every 2 hours |
| **7** | **Gmail IMAP** | IMAP search | LinkedIn Job Alerts + Indeed Digest (7-day look-back, redirect-aware key extraction) | Every 15 min |

---

## Scoring Algorithm

Every job that passes the hard filters receives a score from 0 to 100. Only jobs at or above `SCORE_THRESHOLD` (default: 55) get queued/alerted.

```
┌─────────────────────────────────────────────────────────┐
│                  100-POINT BREAKDOWN                    │
├──────────────────────┬────────────────────────────────┤
│  Title relevance     │  25 pts  exact match             │
│                      │  15 pts  partial match           │
│                      │ +10 pts  DS/ML/AI family bonus    │
│                      │   0 pts  off-family "engineer"   │
│                      │ –15 pts  penalty (Senior/Lead)   │
│                      │  +3 pts  bonus (Entry/Associate) │
├──────────────────────┼────────────────────────────────┤
│  Recency             │  25 pts  < 1 hour old           │
│                      │  18 pts  1–2 hours              │
│                      │  12 pts  2–6 hours              │
│                      │   8 pts  6–24 hours             │
│                      │   4 pts  24–48 hours             │
│                      │  ≤ 6 pts  reposted job (capped)  │
├──────────────────────┼────────────────────────────────┤
│  Skill keywords      │  20 pts  10+ keywords matched    │
│                      │  15 pts  7–9 keywords            │
│                      │  10 pts  4–6 keywords            │
│                      │   5 pts  1–3 keywords            │
├──────────────────────┼────────────────────────────────┤
│  Visa sponsorship    │  20 pts  "will sponsor / H-1B"   │
│                      │  10 pts  unclear / not stated    │
│                      │   0 pts  HARD SKIP               │
├──────────────────────┼────────────────────────────────┤
│  Company quality     │  10 pts  FAANG / Tier-1 startup  │
│                      │   5 pts  all other companies     │
└──────────────────────┴────────────────────────────────┘

HARD SKIPS (score = 0, never queued):
  • No/unclear visa sponsorship         • "US citizens only" any phrasing
  • Security clearance required          • 5+ years experience required
  • Staffing / consulting agency         • Fake / misspelled job title
  • Company in dynamic blocklist (105+)  • Non-US location
  • Off-family "engineer" title (e.g. HCM Engineer, Sales Engineer)
  • Seniority III/IV+ or L4+ level markers
```

---

## Auto-Apply — how a single application actually runs

1. **Tailor** — `tailor.py` picks the best-fit resume from your library (or does a cheap keyword micro-diff, or a full rewrite if nothing close exists yet) and produces a tailored PDF.
2. **ANALYZE** — `autofill/site_analyzer.py` inspects the live page's DOM (not just the URL host) to identify the ATS, since embeds, redirects, and career-page wrappers routinely lie about what platform is actually rendering the form.
3. **NAVIGATE** — reaches the real application form; a bounded LLM fallback (`AUTOFILL_LLM_NAV_BUDGET`, default 4 calls) handles portals with no hardcoded selectors.
4. **AUTH** — `autofill/portal_auth.py` signs in with your `APPLY_EMAIL`/`APPLY_PASSWORD`; if no account exists, creates one; if email verification is required, fetches the code from your Gmail inbox automatically.
5. **FILL** — every required (`*`) and optional field: identity, work history, EEO (voluntary — never guessed), essay questions (LLM constrained to facts you provided in `profile.json`, never invented), resume upload.
6. **VALIDATE** — after every page (Workday is a multi-page wizard), a live-page scan checks for empty required fields or platform error banners and retries before advancing.
7. **REVIEW** — the review agent (`autofill/reviewer.py`) does a final coherence pass: required fields complete, conditional fields consistent, identity matches your profile, essays aren't suspiciously short, and it will never let a clearance/certification claim slip through untruthfully.
8. **Park** — status becomes `filled_review` with a screenshot and every answer visible in the tracker.
9. **You approve** — click **Approve & Submit**; the deterministic-replay submit re-opens the page and fills it *strictly from what you reviewed/edited* — zero new LLM calls, so nothing changes between what you approved and what's sent.

If anything blocks — a captcha, an unrecognized required field, a portal that flags automation — the application parks as `needs_attention` or `captcha_parked` with the exact stage and reason, plus a push notification and a one-click "open a real browser to log in / solve it once" button.

---

## Cold Outreach System

> Full documentation: [`outreach/README_OUTREACH.md`](outreach/README_OUTREACH.md)

For high-scoring roles, Job Radar can build a personalised outreach queue targeting:
- **Recruiters** at the hiring company (discovered via Apollo.io, ranked by seniority)
- **Alumni connections** — your university's alumni working at the company
- **Local employees** — same-city employees for in-person networking

Every contact is deduplicated across roles and companies so you never message the same person twice. Messages are generated as **Gmail drafts** — you review and send manually.

There's also `yc/` — a separate pipeline for Y Combinator's "Work at a Startup" board (scrape → score → founder-email lookup via Hunter.io → Gmail drafts).

---

## Tech Stack

| Layer | Technology | Purpose |
|---|---|---|
| **Language** | Python 3.12 | Core pipeline + autofill engine |
| **Browser automation** | [Playwright](https://playwright.dev/) (real Chrome channel, Chromium fallback) | Auto-apply engine |
| **Fuzzy matching** | [rapidfuzz](https://github.com/rapidfuzz/RapidFuzz) | Answer/option/label matching |
| **Web UI** | [Streamlit](https://streamlit.io/) | Live application tracker + queue control (mobile-friendly) |
| **HTTP Client** | [httpx](https://www.python-httpx.org/) | API calls, LinkedIn/Workday scraping |
| **HTML Parser** | [BeautifulSoup4](https://www.crummy.com/software/BeautifulSoup/) | LinkedIn job cards, JD parsing |
| **Database** | SQLite via `sqlite3` | Jobs, applications, checkpoints, queue state |
| **Email — send** | `smtplib` + Gmail SMTP | HTML job alert delivery |
| **Email — fetch** | `imaplib` + Gmail IMAP | Job-alert ingestion, OTP/verification-code fetch |
| **Push notifications** | [ntfy.sh](https://ntfy.sh/) | Phone alerts for anything needing your attention |
| **Spreadsheet** | [openpyxl](https://openpyxl.readthedocs.io/) | `applications.xlsx` export |
| **AI** | [Anthropic Claude API](https://docs.anthropic.com/) | Resume tailoring, essay-question answers (facts-constrained) |
| **PDF output** | [ReportLab](https://www.reportlab.com/) | Tailored resume PDFs |
| **Scheduler** | Windows Task Scheduler | Discovery cycles + always-on tracker |
| **Env config** | [python-dotenv](https://pypi.org/project/python-dotenv/) | Credentials isolation |

---

## Project Structure

```
JobRadar/
│
├── main.py                     # Discovery pipeline (fetch → score → notify)
├── fetchers.py                 # All source integrations
├── scorer.py                   # 100-point scoring engine + role-family gate
├── filters.py                  # Hard filters (sponsorship, seniority, off-family)
├── ghost.py                    # Repost/duplicate-posting detection
├── priority.py                 # Priority-employer matching
├── database.py                 # SQLite schema, queue, checkpoints, Excel sync
├── config.py                   # TARGET_TITLES, POSITIVE_KEYWORDS, env vars
├── intake.py                   # Manual "paste a job" intake (URL canonicalization)
├── tailor.py                   # Resume tailoring service (library / micro-diff / full rewrite)
├── queue_order.py               # Queue sort-order helpers
├── notifier.py / notify_push.py # Gmail HTML alerts + ntfy.sh phone pushes
├── tracker_app.py               # Streamlit tracker — the control surface (localhost:8501)
│
├── autofill/                    # v2 auto-apply engine
│   ├── orchestrator.py          #   the conductor: ANALYZE→NAVIGATE→AUTH→FILL→VALIDATE→REVIEW
│   ├── site_analyzer.py         #   live-DOM ATS detection
│   ├── portal_auth.py           #   sign-in / create-account / email-OTP verification
│   ├── ats.py                   #   Greenhouse / Lever / Ashby fillers + deterministic-replay submit
│   ├── workday.py                #   Workday multi-page wizard filler
│   ├── answers.py                #   the answer engine (profile.json → field values)
│   ├── validate.py               #   per-page required-field / error-banner scan
│   ├── reviewer.py               #   final answer-coherence pass
│   ├── learn.py                  #   learns safe, reusable answers from past fills
│   ├── agent.py                  #   navigation helpers + bounded LLM fallback
│   ├── checkpoints.py            #   per-application stage telemetry
│   ├── control.py                #   pause/resume/kill-switch for the pipeline
│   ├── login_helper.py           #   one-time manual-login browser opener
│   ├── browser_bootstrap.py / browser_lock.py  # Playwright provisioning + single-instance lock
│   ├── gmail_otp.py              #   IMAP verification-code fetch
│   ├── run.py                    #   CLI entry: `python -m autofill.run [pipeline|submit <id>]`
│   ├── test_one.py               #   `python -m autofill.test_one <app_id>` — fill one app, no pipeline
│   └── doctor.py                 #   `python -m autofill.doctor [--fix|--test]` — health check
│
├── resume_optimizer/            # AI-powered resume tailoring
│   ├── RESUME_RULES.md           #   MANDATORY rewrite rules (see CLAUDE.md)
│   ├── rewriter.py                #   Claude API resume rewrite
│   ├── pdf_writer.py / docx_writer.py  # Rendered output
│   └── web_app.py                #   standalone Flask UI (optional, on-demand)
│
├── outreach/                     # Cold outreach subsystem (see outreach/README_OUTREACH.md)
├── yc/                           # Y Combinator "Work at a Startup" outreach pipeline
│
├── blocked_companies.json        # Dynamic staffing-agency blocklist
├── requirements.txt
├── .env.example                  # Credential + config template → copy to .env
├── profile.example.json          # Autofill answer-bank template → copy to profile.json
│
├── run_tracker.bat               # Launch the Streamlit tracker on :8501
├── setup_autofill.bat            # One-time: install Playwright Chromium + health check
├── setup_tracker_task.ps1        # One-time: register tracker as an at-logon Scheduled Task
├── run_quick.bat / run_full.bat  # Task Scheduler triggers for the discovery pipeline
└── make_drafts.bat               # Generate Gmail outreach drafts
```

---

## Quick Start

### Prerequisites

- Python 3.12+
- Windows 10/11 (batch scripts + Task Scheduler are Windows-specific; the core Python pipeline is cross-platform)
- A Gmail account with **App Passwords** enabled (2FA required)
- Google Chrome installed (the autofill engine prefers the real Chrome channel; falls back to a bundled Chromium automatically)

### 1. Clone & install

```bash
git clone https://github.com/yvandanasrisai/job-radar-2.0.git
cd job-radar-2.0
pip install -r requirements.txt
```

### 2. Install the autofill browser (one-time)

```bash
setup_autofill.bat
```

This installs Playwright's bundled Chromium as a fallback and runs a smoke test. You can re-run it any time with `python -m autofill.doctor --fix`.

### 3. Configure credentials

```bash
copy .env.example .env
```

Open `.env` and fill in at minimum:
- `ALERT_EMAIL_ADDRESS` / `ALERT_EMAIL_PASSWORD` — sends job-alert emails
- `MY_EMAIL` / `MY_EMAIL_PASSWORD` — receives alerts, and is used to auto-fetch portal email-verification codes
- `SCORE_THRESHOLD` — minimum score to queue a job (default `55`)
- `APPLY_EMAIL` / `APPLY_PASSWORD` — the identity/credentials the autofill engine uses to sign in to or create accounts on employer job portals
- `ANTHROPIC_API_KEY` — powers resume tailoring and essay-question answers

> **Gmail App Password:** Google Account → Security → 2-Step Verification → App Passwords → Select "Mail" → Generate

Everything else in `.env.example` (outreach, Apollo/Hunter keys, full-auto toggles, autofill tuning) is optional and documented inline with sane defaults.

### 4. Set up your autofill profile

```bash
copy profile.example.json profile.json
```

Open `profile.json` and fill in your real name, address, work history, work authorization, and the true facts the essay-answering LLM is allowed to draw from. This file is gitignored — it stays local. See the inline `_note` fields for what each section controls; `null` anywhere means "never guess this, park it for me."

### 5. Add your resume(s)

- **Discovery/ATS-matching:** plain-text resume variants in `resumes/*.txt` (used by `resume_scorer.py` to pick the best-fit resume per job description).
- **Tailoring pipeline:** your canonical fact base in `resume_optimizer/hero_resume.txt`, used by `tailor.py`/`resume_optimizer/` to generate a tailored PDF per application. Rewrite rules live in `resume_optimizer/RESUME_RULES.md` — read it before editing anything here.

### 6. Run the discovery pipeline

```bash
# Quick run: LinkedIn + Gmail only (~2 min)
python main.py --quick

# Full run: all 7 sources (~8 min)
python main.py
```

### 7. Start the tracker

```bash
run_tracker.bat
```

Open **http://localhost:8501**. This is the control surface: 🔥 **Queue** to start/pause autofill and review parked applications, 📥 **Paste a Job** for manual intake, ✅ **Applied**, 📊 **Stats**, 🗂 **History**.

### 8. Run autofill

From the Queue tab, press **🚀 Start Autofilling**. Applications land in `filled_review` — review the screenshot and every answer, then **✅ Approve & Submit**. Nothing is ever submitted without this step unless you explicitly opt into `FULL_AUTO_SUBMIT` (see below).

### 9. (Optional) Control it from your phone

```powershell
# Run once, as Administrator — registers the tracker as an always-on
# Scheduled Task and disables sleep on AC power
powershell -ExecutionPolicy Bypass -File setup_tracker_task.ps1
```

Then reach the tracker from your phone at `http://<laptop-name-or-IP>:8501` over the same Wi-Fi, or install [Tailscale](https://tailscale.com/) on both devices for access from anywhere. Starting autofill from your phone runs it on the laptop — leave the laptop powered on.

### 10. Schedule the discovery pipeline

```
Quick run  — every 15 minutes  → run_quick.bat
Full run   — every 2 hours     → run_full.bat
```

See [Automated Scheduling](#automated-scheduling) below for exact `Register-ScheduledTask` commands.

---

## Safety model — read this before turning anything on

- **`fill` never submits.** Every autofilled application stops at `filled_review` — a screenshot and every answer, waiting for you.
- **Approve & Submit replays what you reviewed.** It does not regenerate answers or make a fresh LLM call — it re-fills strictly from the JSON you saw (and could have edited) in the tracker, so there is no gap between "what I approved" and "what got sent."
- **Truthfulness is structural, not a prompt instruction.** Clearance questions are answered truthfully (no); certifications are only claimed if they're in your `profile.json`; work history on multi-page wizards (Workday) is pulled from your real `experience[]`, never the job title you're applying for; unknown or sensitive screeners (weekends, relocation specifics, background checks) are parked for your explicit answer rather than guessed.
- **`FULL_AUTO_SUBMIT`** is the one true auto-submit switch, off by default, settable in `.env` or live from the tracker's Queue tab toggle (the tracker toggle always wins). Even when on, it only submits applications whose review-agent report came back completely clean — anything with a parked question or validation issue still stops for you.
- **The graduated alternative** (`AUTO_SUBMIT_GREENHOUSE` etc. + `REVIEW_BATCH_MIN`) lets you turn on auto-submit per-platform only after a number of your own manual approvals on that platform, if you'd rather earn trust incrementally than flip one global switch.
- **Anti-bot honeypots are respected, not defeated.** Fields designed to trap bots are detected and left untouched; portals that actively block automation (hCaptcha, some Amazon/Uber-class walls) are parked with a one-click "open a real browser and log in once" — the session is then reused, not re-attempted blindly.

---

## Automated Scheduling

Job Radar's discovery pipeline is designed to run unattended via Windows Task Scheduler; the tracker is designed to run always-on (step 9 above handles this for you).

| Task Name | Script | Interval | Sources |
|---|---|---|---|
| `JobRadar-Quick` | `run_quick.bat` | Every 15 min | LinkedIn + Gmail |
| `JobRadar-Full` | `run_full.bat` | Every 2 hours | All 7 sources |
| `JobRadar Tracker` | `run_tracker.bat` | At logon, always-on | (registered by `setup_tracker_task.ps1`) |

**Setup steps for the discovery pipeline (PowerShell, run as Administrator):**

```powershell
# Quick run — every 15 minutes
$action = New-ScheduledTaskAction -Execute "C:\JobRadar\run_quick.bat"
$trigger = New-ScheduledTaskTrigger -RepetitionInterval (New-TimeSpan -Minutes 15) -Once -At (Get-Date)
Register-ScheduledTask -TaskName "JobRadar-Quick" -Action $action -Trigger $trigger -RunLevel Highest

# Full run — every 2 hours
$action2 = New-ScheduledTaskAction -Execute "C:\JobRadar\run_full.bat"
$trigger2 = New-ScheduledTaskTrigger -RepetitionInterval (New-TimeSpan -Hours 2) -Once -At (Get-Date)
Register-ScheduledTask -TaskName "JobRadar-Full" -Action $action2 -Trigger $trigger2 -RunLevel Highest
```

---

## Environment Variables

Full reference lives in [`.env.example`](.env.example) with inline comments. Summary:

| Variable | Required | Description |
|---|:---:|---|
| `ALERT_EMAIL_ADDRESS` / `ALERT_EMAIL_PASSWORD` | ✅ | Gmail that sends job-alert emails |
| `MY_EMAIL` / `MY_EMAIL_PASSWORD` | ✅ | Receives alerts; also used to auto-fetch portal verification codes |
| `SCORE_THRESHOLD` | ✅ | Min score to queue/alert a job (default `55`) |
| `ANTHROPIC_API_KEY` | ✅ | Resume tailoring + essay-question answers |
| `APPLY_EMAIL` / `APPLY_PASSWORD` | ⬜ | Identity for portal sign-in / account creation during autofill |
| `WORKDAY_PASSWORD` | ⬜ | Falls back from `APPLY_PASSWORD` for Workday tenants specifically |
| `NTFY_TOPIC` | ⬜ | Phone push notifications via ntfy.sh |
| `LINKEDIN_EMAIL` / `LINKEDIN_PASSWORD` | ⬜ | Resolves the real company apply URL behind a LinkedIn posting |
| `FULL_AUTO_SUBMIT` | ⬜ | Submit clean-reviewed applications with no approval (off by default) |
| `AUTO_SUBMIT_GREENHOUSE` / `_LEVER` / `_ASHBY` / `_INDEED` + `REVIEW_BATCH_MIN` | ⬜ | Graduated per-platform auto-submit after N manual approvals |
| `DAILY_APPLY_CAP` / `AUTOFILL_KILL_SWITCH` | ⬜ | Pipeline guardrails |
| `AUTOFILL_HEADLESS` / `AUTOFILL_DEBUG` / `AUTOFILL_LLM_NAV_BUDGET` / `AUTOFILL_CDP_URL` / `AUTOFILL_FORCE_CHROMIUM` | ⬜ | Autofill engine tuning — see `.env.example` |
| `OUTREACH_EMAIL` / `OUTREACH_EMAIL_PASSWORD` / `APOLLO_API_KEY` / `HUNTER_API_KEY` | ⬜ | Cold outreach + YC pipeline |
| `MY_NAME` / `MY_FIRST_NAME` / `MY_PHONE` / `MY_LINKEDIN` / `UTD_SCHOOL_NAME` | ⬜ | Outreach email signatures + alumni targeting |

---

## Company Blocklist Logic

Job Radar maintains `blocked_companies.json` — a dynamic blocklist that starts pre-seeded with known staffing firms and **grows automatically** as new ones are detected.

```
Detection methods (applied in order):
  1. LinkedIn industry tag  →  "Staffing and Recruiting" / "IT Services and IT Consulting"
  2. Company name keywords  →  "staffing", "recruiter", "placement agency", "headhunter"
  3. JD description signals →  "our client is looking", "corp-to-corp", "c2c only", "bill rate"

On detection: company is auto-added to blocked_companies.json
On next run: blocked company is silently skipped before scoring
```

---

## Limitations & Notes

- **LinkedIn scraping** uses the guest (non-authenticated) API where possible, rate-limited intentionally. The autofill engine additionally supports a logged-in LinkedIn session (`LINKEDIN_EMAIL`/`LINKEDIN_PASSWORD`) to resolve postings the guest API can't.
- **Windows-only automation surface:** batch scripts, Task Scheduler, and the phone-control keep-awake settings are Windows-specific. The core Python pipeline and Playwright engine are cross-platform.
- **Real Chrome preferred:** the autofill engine tries the installed Chrome browser channel first (closer to a real user fingerprint, better with anti-bot portals) and falls back to bundled Chromium automatically if Chrome isn't found.
- **Some portals actively resist automation** (hCaptcha, certain Amazon/Uber-class anti-bot walls). These are parked honestly with a one-time manual-login recovery path rather than silently retried or faked.
- **Workday is a multi-page wizard** and the hardest platform to fully automate end-to-end; the engine walks all pages with per-page validation and is actively improving, but a few widget types (notably some date pickers) may still need manual finishing on certain tenants — the application still parks cleanly with the specific blocking field named.
- **Gmail App Passwords** require 2FA enabled on the account. Standard OAuth isn't used (simpler for local automation).
- **Resume optimizer** requires an Anthropic API key and is run on-demand — not part of the scheduled discovery pipeline.

---

## Why I Built This

I was applying to Data Science roles during an active job search and kept seeing the same pattern: strong-match jobs posted at 9 AM, 300 applicants by noon, closed in 48 hours. Even after I started catching jobs early, the actual application form — the same 40 fields, the same essay questions, the same EEO section — was the real time sink.

Job Radar v1 solved discovery: monitor the firehose, filter aggressively, score rigorously, only interrupt me for real matches. **v2 closes the loop** — an orchestrated agent that fills the form itself, truthfully, and hands me a screenshot to approve instead of a blank page to fill.

---

## Contributing

This project was built for personal use but is open-sourced in case others find it useful. If you adapt it for your own job search:

1. Update `TARGET_TITLES` / `POSITIVE_KEYWORDS` in `config.py` to match your role targets
2. Update `SCORE_THRESHOLD` in `.env` based on the alert/queue volume you want
3. Replace the `Greenhouse` / `Lever` / `Ashby` / `Workday` company lists in `fetchers.py` with companies relevant to your industry
4. Fill in `profile.json` (from `profile.example.json`) with your own facts
5. Add your own resume files to `resumes/` and `resume_optimizer/hero_resume.txt`

Pull requests welcome — new job source integrations, additional ATS fillers, improved scoring logic, or macOS/Linux scheduling.

---

## License

MIT — see [LICENSE](LICENSE) for details.

---

<div align="center">

**Built with Python + Playwright · Powered by curiosity · Refined by necessity**

*Vandana Sri Sai Yedla — [LinkedIn](https://linkedin.com/in/vandana-yedla) · [GitHub](https://github.com/yvandanasrisai)*

</div>
