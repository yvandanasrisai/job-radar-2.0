# Job Radar — Outreach & Referral System (v2)

Turn "people at **X company**" into a small, targeted set of **personalized** emails —
warm interest to recruiters, direct referral asks to hiring managers, and short
call-me notes to alumni — as **Gmail drafts you review before sending**.

## How it works — agent + deterministic Python (no metered API)

The judgment work (research a verifiable detail, confirm the person still works there,
write + self-critique the message) is done by a **Claude Code agent** on the
subscription using built-in web search — **no pay-per-token API**. Deterministic Python
does everything mechanical. They hand off through JSON files, exactly like
`resume_optimizer/RESUME_RULES.md` → `tailor.py finalize`.

```
Python  verify (email, dedup, layer)        → work_order.json
Agent   research + draft + self-critique     → drafts_out.json   (follows DRAFTING_PLAYBOOK.md)
Python  critic gate → Gmail drafts, tracking, review sheet, send cadence
```

Run it via the **`/outreach`** skill, or the CLI below.

## The three layers

| Layer | Who | Message | Length |
|---|---|---|---|
| **L1** | Recruiters / TA | warm interest in the company + one verifiable reason; soft close | 80–100 w |
| **L2** | Hiring / senior managers | direct referral/opening ask, names the team, easy yes/no | 60–80 w |
| **L3** | Alumni | short + warm; curiosity about their path → soft ask for a **brief call**; subject names the **shared school only** | 50–70 w |

Volume: **~10–15 per company, alumni-first** → senior/hiring managers → recruiters.
Every draft must cite a **real, verifiable** detail found via web search, and the
contact must **still work there now** — otherwise it's flagged for manual review, never
sent as a generic draft. Full rules: **`DRAFTING_PLAYBOOK.md`**.

## Files

```
outreach/
  outreach.py         CLI: plan | contact | ingest | followups | replies | stats | qa
  DRAFTING_PLAYBOOK.md the agent contract (layer specs, gates, rubric, output schema)
  verify.py           #3 pre-draft verification (email, dedup, layer routing)
  critic.py           #2 deterministic critic gate (word count, AI-tells, subject, detail)
  cadence.py          #5 staggered send-schedule recommendation
  followups.py        #6 5-business-day silence detection
  replies.py          #6 IMAP reply detection
  stats.py            #6 reply correlation by layer + personalization type
  review.py           writes outreach_review.xlsx (+ html) with the detail visible
  outreach_db.py      contacts + outreach_log (v2 columns) in jobs.db
  gmail_draft.py      Gmail DRAFT push via IMAP APPEND (CRLF-safe — see below)
  email_sender.py     Gmail SMTP send (used only if you send from Python)
  classify.py         title → layer routing + seniority
  apollo_api.py       optional Apollo people-search (discovery only)
  templates.py        LEGACY — retained ONLY for the yc/ founder flow; not used by v2
  resume_content.py   LEGACY — retained ONLY for the yc/ flow; not used by v2
```

## CLI

```
# Batch
python outreach/outreach.py plan "<Company>" "<Role>" --people people.json
#   → work_order.json ; agent drafts per DRAFTING_PLAYBOOK.md → drafts_out.json
python outreach/outreach.py ingest outreach/drafts_out.json
#   → Gmail drafts + tracking + review sheet + suggested send cadence

# One person (#1)
python outreach/outreach.py contact "<Name>" "<Company>" [--role R --title T --email E --linkedin URL --alum --school S]

# Follow-ups after 5 business days of silence
python outreach/outreach.py replies      # mark anyone who replied first
python outreach/outreach.py followups     # work order of due contacts → agent → ingest

# Feedback + QA
python outreach/outreach.py stats         # reply rate by layer + detail type
python outreach/outreach.py qa personas.json   # 5 sample drafts to grade, NO real contacts (#7)
```

Drafts are created in **Gmail Drafts only — never auto-sent**. Review
`outreach_review.xlsx` (each row shows the personalization detail) and send in the
suggested waves.

## The truncation fix (why drafts used to clip)

`gmail_draft.py` now serializes messages with **CRLF** line endings (`_rfc822_bytes`,
SMTP policy). Python's default `msg.as_bytes()` emits bare `\n`; Gmail's IMAP APPEND
then mis-parses the base64 body and truncated drafts mid-sentence. Do not revert to a
bare `as_bytes()` here. Bodies are plain, unwrapped paragraphs — no manual line-wrap.

## Config (`.env`)
`OUTREACH_EMAIL`, `OUTREACH_EMAIL_PASSWORD` (Gmail app password), optional `APOLLO_API_KEY`.
IMAP must be ON for the account (Gmail → Settings → Forwarding and POP/IMAP → Enable IMAP).
