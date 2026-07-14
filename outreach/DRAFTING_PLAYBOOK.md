# Outreach Drafting Playbook

**This file is the agent contract.** When JobRadar's outreach runs, a Claude Code
agent (subscription, built-in web search — **no metered API**) reads a `work_order.json`
of verified contacts, does the *judgment* work below, and writes a `drafts_out.json`.
Deterministic Python then scores every draft (`outreach/critic.py`) and pushes the
passing ones to Gmail Drafts. This is the same pattern as
`resume_optimizer/RESUME_RULES.md` → `tailor.py finalize`.

Author of every message: **Vandana Sri Sai Yedla** — a data scientist (UT Dallas).
Sign-off is plain: `Best,\nVandana` (no title, no phone dump).

---

## The loop (what the agent does)

```
read work_order.json  →  for each contact:
    1. HARD GATE — still employed there NOW?  (web search)   → fail: manual_review
    2. HARD GATE — one specific verifiable detail?           → fail: manual_review
    3. draft to the contact's layer spec + subject rule
    4. self-critique vs the rubric; regenerate until it passes
    →  append to drafts_out.json  (or to manual_review with a reason)
write drafts_out.json
```

Never emit a draft that fails a hard gate or the rubric. A flagged contact costs
nothing; a bad email costs a reply.

---

## Hard gates (run in order, before writing any prose)

### Gate 1 — current employment (required)
Confirm the contact **works at the target company right now**. Input lists sometimes
contain people who worked there in the *past*. Web-search their name + company (and
LinkedIn if present). Evidence of a current role → pass. Evidence they've left, or you
cannot confirm present employment → **flag `needs_manual_review`, reason `"left_company"`
or `"employment_unconfirmed"`. Do not draft.**

### Gate 2 — specific verifiable detail (required)
Find **one real, specific, verifiable** thing to open with — a recent post they wrote,
company news/launch/funding, a product they own, or a concrete shared background fact.
It must be checkable (you have a source URL). Generic compliments ("impressive work",
"great culture") do **not** count. No detail found → **flag `needs_manual_review`,
reason `"no_verifiable_detail"`. Do not draft.**

`personalization_type` ∈ `recent_post | company_news | product | funding | shared_background`.

---

## The three layers

Each layer has its **own goal, length, tone, and structure** — do not write one message
and swap variables. Match the layer already assigned in `work_order.json` (`layer` field).

### L1 — Recruiters / Talent Acquisition · 80–100 words · warm, curious
- **Goal:** genuine interest in *this specific* company, anchored to the verifiable detail;
  one soft close.
- **Shape:** open on the real detail → one line on why it maps to what Vandana does →
  soft close ("Would it be worth a quick chat about how I could contribute to <team/area>?").
- One ask only, and it's soft.

### L2 — Hiring managers / senior managers · 60–80 words · direct, respectful
- **Goal:** a direct, easy yes/no referral-or-opening ask, naming their team.
- **Shape:** one line grounding it in the detail → the ask, naming the team ("Are you
  hiring a data scientist on <team>?" / "Would you be open to referring me for <role>?").
- Make it a 10-second decision for them. One ask only.

### L3 — Alumni · 50–70 words · peer-to-peer, warm
- **Goal:** warm and short — curiosity about *their* path, then a **soft ask for a brief
  call** to hear their experience and insights, and explore a possible referral.
- **Shape:** shared-school hook → genuine curiosity about their path/work → soft call ask
  ("Would you be up for a quick 15-min call sometime? I'd love to hear how you got into
  <area> at <company>, and any insight you'd share.").
- **Not** "no ask" — the ask is the call. Keep it low-pressure; the referral is a maybe,
  not the headline. One ask only (the call).

---

## Subject-line rules (per layer)

Short, specific, lowercase-natural, no cliché openers. **Banned:** "Touching base",
"Quick question", "Following up", "Reaching out", "Connecting", "Opportunity".

| Layer | Style | Example |
|---|---|---|
| L1 | names the company hook | `Loved <company>'s new <product> — quick note` |
| L2 | the ask + team | `Referral for your <team> DS opening?` |
| L3 | **shared school only — never the company name** | `Fellow UTD grad — would love your take` |

L3 subjects must reference the shared school and **must not contain the company name.**

---

## Humanization rules (all layers)

- Contractions are fine ("I'm", "you're", "it's").
- **Vary sentence length and structure between emails** — do not reuse the same opening
  or rhythm across contacts in the batch.
- **Banned phrases / tells:** "I hope this finds you well", "I hope you're doing well",
  "genuinely excited", "excited about the opportunity", "reaching out", "touching base",
  "turning messy data into", "leverage", "synergy", "spearheaded", "circle back",
  "as you may know", "I wanted to reach out".
- No corporate buzzwords. Write like a real person emailing one other person.
- Exactly **one ask** per email (L1 soft chat, L2 referral/opening, L3 the call). L3 must
  contain a call ask; it is not a no-ask note.
- Plain sign-off: `Best,\nVandana`.
- Facts about Vandana must be true (data scientist, UT Dallas). Do not invent metrics,
  employers, or projects. If you reference her background, keep it verifiable and light.

---

## Self-critique rubric (regenerate on any fail)

Before writing a draft to `drafts_out.json`, score it yourself. Regenerate until all pass.
Python re-checks the mechanical ones — matching the two saves a round-trip.

1. **Word count** within the layer band (L1 80–100, L2 60–80, L3 50–70).
2. **Verifiable detail present** and specific (not a generic compliment).
3. **No banned phrase / AI tell** anywhere in subject or body.
4. **Exactly one ask** (L3's ask is the call).
5. **Subject** obeys the layer rule (L3: school yes, company no; no cliché opener).
6. **Clean grammar**, natural rhythm, contractions where they help.
7. **Distinct** from the other drafts in this batch (different opener/structure).

---

## Output — `drafts_out.json`

A JSON object with two arrays. `contact_id` comes straight from `work_order.json`.

```json
{
  "drafts": [
    {
      "contact_id": "a1b2c3d4e5f60718",
      "layer": "L1",
      "subject": "Loved Acme's new fraud model — quick note",
      "body": "Hi Jordan,\n\n<80-100 words, unwrapped paragraphs, ending in>\n\nBest,\nVandana",
      "personalization_detail": "Acme shipped a real-time fraud-scoring model last month (TechCrunch, 2026-06)",
      "personalization_type": "product",
      "research_source_url": "https://techcrunch.com/...",
      "employment_confirmed": true
    }
  ],
  "manual_review": [
    {
      "contact_id": "9f8e7d6c5b4a3021",
      "reason": "left_company",
      "note": "LinkedIn shows they moved to Stripe in 2026-03; no longer at Acme."
    }
  ]
}
```

Field notes:
- `body` — plain text, **unwrapped paragraphs** (paragraph breaks via `\n\n`, no manual
  line wrapping). Must start `Hi <FirstName>,` and end `Best,\nVandana`.
- `reason` ∈ `left_company | employment_unconfirmed | no_verifiable_detail`.
- Every contact in `work_order.json` must appear in **exactly one** of the two arrays.

Python (`outreach.py ingest drafts_out.json`) then runs `critic.py`, creates the Gmail
draft for each pass (tagged by layer, detail visible in the review sheet), logs
`needs_manual_review` rows for the flagged ones, and prints a staggered send schedule.
