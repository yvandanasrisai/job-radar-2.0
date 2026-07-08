"""
Formal, structured outreach message templates.

Rules (per user requirements):
  - Professional cold outreach, not a casual "please look at my application".
  - A structured paragraph highlighting role-relevant work.
  - NO resume attached — end with an offer to share it on request.
  - Email and LinkedIn variants. LinkedIn connection notes are <= 300 chars.

build_message(...) returns {'subject', 'body', 'channel'} ready to queue.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import MY_NAME, MY_FIRST_NAME, MY_PHONE, MY_LINKEDIN, OUTREACH_EMAIL, UTD_SCHOOL_NAME
from outreach.resume_content import (build_relevant_para, linkedin_relevant_phrase,
                                     build_brief_para)


def _signature() -> str:
    parts = [MY_NAME]
    contact = " | ".join(p for p in [OUTREACH_EMAIL, MY_PHONE, MY_LINKEDIN] if p)
    if contact:
        parts.append(contact)
    return "\n".join(parts)


# ── EMAIL: recruiter ────────────────────────────────────────────────────────
def recruiter_email(person: dict, company: str, role: str) -> dict:
    first = person.get("first_name") or "there"
    brief = build_brief_para(role)
    subject = f"Following Up on {company} - {role} - Application"
    body = f"""Hi {first},

I recently applied for the {role} role at {company} and wanted to reach out directly — it's an opportunity I'm genuinely excited about.

A little about me: I'm a data scientist (UT Dallas), and most recently I {brief}. I love turning messy data into things teams can actually use, and from the role I really think I'd be a strong fit.

If you'd be open to taking a look at my application, I'd so appreciate it. And if you're not the right person for this one, I'd be grateful for a referral — it's a tough market right now, so even a small nudge would mean a lot. Happy to share my resume whenever it's helpful.

Thank you so much!

Best,
{_signature()}"""
    return {"subject": subject, "body": body, "channel": "email"}


# ── EMAIL: alumni referral ──────────────────────────────────────────────────
def alum_referral_email(person: dict, company: str, role: str) -> dict:
    first = person.get("first_name") or "there"
    brief = build_brief_para(role)
    subject = f"Would Appreciate Your Advice on {role}"
    body = f"""Hi {first},

I came across your profile and saw we're both UT Dallas grads — always nice to meet a fellow Comet, especially one at {company}!

I recently applied for the {role} role at {company} and would really value your advice. A quick bit about me: I'm a data scientist, and most recently I {brief} — it's the kind of work I love, and I genuinely think I'd be a good fit here.

If you're open to it, I'd be grateful for a referral, or even just your read on the team. Happy to share my resume so you have everything you need. Either way, thank you — it means a lot!

Best,
{_signature()}"""
    return {"subject": subject, "body": body, "channel": "email"}


# ── EMAIL: local (non-alum) referral ────────────────────────────────────────
def local_referral_email(person: dict, company: str, role: str) -> dict:
    first = person.get("first_name") or "there"
    brief = build_brief_para(role)
    subject = f"Applied for {role} – Would Love Your Advice"
    body = f"""Hi {first},

I hope you're doing well! I recently applied for the {role} role at {company} and wanted to reach out to someone on the team.

A quick bit about me: I'm a data scientist (UT Dallas), and most recently I {brief}. From what I've seen of the role, I genuinely think I'd be a strong fit.

If you're open to it, I'd really appreciate a referral or any advice you can share about the team — it's a tough market right now. Happy to send over my resume if that's helpful. Thank you so much!

Best,
{_signature()}"""
    return {"subject": subject, "body": body, "channel": "email"}


# ── EMAIL: networking (NOT applied — Netflix/Meta/Apple etc.) ────────────────
def networking_recruiter_email(person: dict, company: str, role: str) -> dict:
    first = person.get("first_name") or "there"
    brief = build_brief_para(role)
    subject = f"Exploring {role} Opportunities at {company}"
    body = f"""Hi {first},

I'm a data scientist (UT Dallas) and a big admirer of what {company} is building — I'm actively exploring {role} opportunities there.

A little about me: most recently I {brief}, and I love turning data into things teams can actually use. From what I've seen, I think I'd be a strong fit for this kind of role.

I'd love to connect, and if something relevant opens up I'd be grateful to be considered — or for a referral if you think I'd be a fit. It's a competitive market, so any guidance means a lot. Happy to share my resume anytime.

Thank you so much!

Best,
{_signature()}"""
    return {"subject": subject, "body": body, "channel": "email"}


def networking_alum_email(person: dict, company: str, role: str) -> dict:
    first = person.get("first_name") or "there"
    brief = build_brief_para(role)
    subject = f"Would Appreciate Your Advice on {role} at {company}"
    body = f"""Hi {first},

I came across your profile and saw we're both UT Dallas grads — always great to meet a fellow Comet, especially one doing such cool work at {company}!

I'm exploring {role} opportunities at {company} and would love your perspective. A quick bit about me: I'm a data scientist, and most recently I {brief} — I think I'd be a good fit for this kind of work.

If you're open to it, I'd be grateful for any advice — and a referral, if a relevant role opens up. It's a tough market right now, so it would genuinely mean a lot. Happy to share my resume whenever helpful.

Thanks so much!

Best,
{_signature()}"""
    return {"subject": subject, "body": body, "channel": "email"}


# ── LINKEDIN: recruiter (connection note, <=300 chars) ──────────────────────
def recruiter_linkedin(person: dict, company: str, role: str) -> dict:
    first = person.get("first_name") or "there"
    phrase = linkedin_relevant_phrase(role)
    note = (f"Hi {first}, I just applied for the {role} role at {company}. "
            f"Background: {phrase}. I'd love to connect and am happy to share my "
            f"resume if helpful. Thank you! - {MY_FIRST_NAME}")
    return {"subject": "", "body": _cap300(note), "channel": "linkedin"}


# ── LINKEDIN: alumni referral (connection note, <=300 chars) ────────────────
def alum_linkedin(person: dict, company: str, role: str) -> dict:
    first = person.get("first_name") or "there"
    note = (f"Hi {first}, fellow UT Dallas grad here! I just applied for the {role} "
            f"role at {company} and would love to connect. If you're open to it, a "
            f"referral would mean a lot - happy to share my resume. Thanks! - {MY_FIRST_NAME}")
    return {"subject": "", "body": _cap300(note), "channel": "linkedin"}


# ── LINKEDIN: local employee (applied, NOT a UTD alum) ──────────────────────
def local_linkedin(person: dict, company: str, role: str) -> dict:
    first = person.get("first_name") or "there"
    note = (f"Hi {first}, I just applied for the {role} role at {company} and would love "
            f"to connect with someone on the team. If you're open to it, a referral would "
            f"mean a lot — happy to share my resume. Thank you! - {MY_FIRST_NAME}")
    return {"subject": "", "body": _cap300(note), "channel": "linkedin"}


# ── LINKEDIN: networking (NOT applied) ──────────────────────────────────────
def networking_linkedin(person: dict, company: str, role: str) -> dict:
    first = person.get("first_name") or "there"
    is_alum = person.get("kind") == "alum"
    lead = ("fellow UT Dallas grad here — I'm exploring" if is_alum
            else "I'm a UT Dallas data scientist exploring")
    note = (f"Hi {first}, {lead} {role} roles at {company} and would love to connect. "
            f"If a relevant role opens up, a referral would mean a lot — happy to share "
            f"my resume. Thank you! - {MY_FIRST_NAME}")
    return {"subject": "", "body": _cap300(note), "channel": "linkedin"}


def _cap300(text: str) -> str:
    if len(text) <= 300:
        return text
    cut = text[:297]
    return cut[:cut.rfind(" ")] + "..."


def build_message(person: dict, company: str, role: str, applied: bool = True) -> dict:
    """Route to the right template based on kind + available channel.

    person needs: kind ('recruiter'|'alum'|'local'), email, linkedin_url.
    Channel rule: email if a verified email exists, else LinkedIn.
    applied=False → networking variants that do NOT claim an application
    (used for companies you haven't applied to, e.g. Netflix/Meta/Apple).
    """
    kind = person.get("kind", "employee")
    has_email = bool(person.get("email"))

    if not applied:
        # Networking mode. Email variants only differ; LinkedIn notes already
        # read as soft connect requests, so reuse them.
        if has_email:
            return networking_alum_email(person, company, role) if kind == "alum" \
                else networking_recruiter_email(person, company, role)
        return networking_linkedin(person, company, role)

    if kind == "recruiter":
        return recruiter_email(person, company, role) if has_email \
            else recruiter_linkedin(person, company, role)
    if kind == "alum":
        return alum_referral_email(person, company, role) if has_email \
            else alum_linkedin(person, company, role)
    # local / generic employee (NOT a UTD alum — must not claim "fellow grad")
    return local_referral_email(person, company, role) if has_email \
        else local_linkedin(person, company, role)


# Map a company's product domain to a genuine, specific "why I'm interested" hook.
_INTEREST_THEMES = [
    (("llm", "large language model", "foundation model", "generative", "gen ai", "gpt", "rag"),
     "building applied LLM systems — RAG pipelines, retrieval, and agentic workflows"),
    (("nlp", "language", "text", "speech", "conversation"),
     "working on NLP and language understanding problems end to end"),
    (("computer vision", "image", "video", "perception", "vision"),
     "applying ML to perception and unstructured visual data"),
    (("healthcare", "clinical", "patient", "medical", "health", "biotech", "ehr"),
     "using data science to move the needle on real healthcare outcomes"),
    (("fintech", "payments", "banking", "credit", "lending", "finance", "fraud"),
     "applying ML to high-stakes financial decisioning and risk"),
    (("recommendation", "personalization", "ranking", "search", "discovery"),
     "building recommendation and ranking systems that shape what users see"),
    (("mlops", "ml platform", "ml infrastructure", "model serving", "deployment"),
     "building the infrastructure that gets models reliably into production"),
    (("data platform", "analytics", "data infrastructure", "warehouse", "etl", "pipeline"),
     "building the data foundations that make analytics and ML possible"),
    (("agent", "automation", "copilot", "assistant", "autonomous"),
     "designing agentic systems that automate real knowledge work"),
]
_INTEREST_DEFAULT = "turning messy data into ML products people actually rely on"


def _interest_phrase(company_description: str, role: str) -> str:
    """A specific phrase describing what about this company excites Vandana,
    inferred from the company's product domain (falls back to a sensible default)."""
    text = (company_description or "").lower()
    for keys, phrase in _INTEREST_THEMES:
        if any(k in text for k in keys):
            return phrase
    return _INTEREST_DEFAULT


# ── EMAIL: YC founder / hiring lead (short, direct, startup-appropriate) ────
def build_yc_founder_message(
    person: dict,
    company: str,
    role: str,
    company_description: str = "",
    why_apply: str = "",
    highlight: str = "",
    interest: str = "",
) -> dict:
    """
    Short, personalised cold email to a YC startup founder or early team member.
    Intentionally less formal than the recruiter/alum templates — founders at
    seed/A read their own email and value brevity, but it now leads with a
    genuine, company-specific reason Vandana is interested before the credentials.

    person needs: first_name, email
    Optional curated overrides (used by yc/ healthcare outreach):
      highlight – a ready-made "On my background:" sentence (skips resume extraction)
      interest  – a ready-made "why I'm interested" paragraph (skips domain inference)
    """
    first = (person.get("first_name") or "there").strip()

    # Pick the single strongest resume highlight for this role (unless curated).
    # A curated `highlight` is a hand-written full sentence and is used verbatim —
    # only auto-extracted highlights get trimmed to a punchy clause.
    from outreach.resume_content import extract_highlights, build_brief_para
    if highlight:
        top_highlight = highlight.strip().rstrip(".")
    else:
        highlights = extract_highlights(role, n=1)
        top_highlight = highlights[0] if highlights else ""

        # Trim to a punchy clause if it's long
        if len(top_highlight) > 120:
            cut = top_highlight[:120]
            for sep in (";", ","):
                if sep in cut:
                    top_highlight = cut[:cut.rfind(sep)].strip()
                    break
            else:
                top_highlight = cut[:cut.rfind(" ")].strip()
        # Drop a dangling unbalanced "(" so we never end with "...SageMaker (XGBoost"
        if top_highlight.count("(") > top_highlight.count(")"):
            top_highlight = top_highlight[:top_highlight.rfind("(")].strip().rstrip(",")

    # ── "Why I'm interested in THIS company + role" (the personalisation) ──
    if interest:
        # Curated interest paragraph supplied by caller — use as-is.
        why_interested = interest.strip()
    else:
        desc_clean = (company_description or "").strip().rstrip(".")
        interest_phrase = _interest_phrase(company_description, role)
        if desc_clean:
            why_interested = (
                f"What drew me to {company} specifically is that you're {desc_clean.lower()} "
                f"— that's exactly the kind of problem I want to work on, since I'm most "
                f"energised by {interest_phrase}. Stepping in as your {role} would let me do "
                f"that from day one."
            )
        else:
            why_interested = (
                f"I'm reaching out about {company} specifically because the {role} role lines "
                f"up with what I care about most — {interest_phrase}."
            )

    # Optional extra "why apply" nuance from the scorer, if it adds a skill-fit line.
    skill_fit_line = ""
    if why_apply and "align" in why_apply.lower():
        # keep only the skill-alignment sentence, not the company restatement
        for sent in why_apply.split("."):
            if "align" in sent.lower() or "skill" in sent.lower():
                skill_fit_line = sent.strip() + "."
                break

    middle = top_highlight + "." if top_highlight else ""
    if skill_fit_line:
        middle = (middle + " " + skill_fit_line).strip()

    body = f"""Hi {first},

I saw {company}'s listing on YC's job board and wanted to reach out directly about the {role} role.

{why_interested}

On my background: {middle}

I'd love to share my resume and find 15 minutes to chat if there's a fit.

Best,
{MY_NAME}
{OUTREACH_EMAIL}"""

    subject = f"{role} at {company} — Vandana"
    return {"subject": subject, "body": body.strip(), "channel": "email"}


if __name__ == "__main__":
    rec = {"first_name": "Jordan", "kind": "recruiter", "email": "jordan@acme.com"}
    alum = {"first_name": "Priya", "kind": "alum", "email": "", "linkedin_url": "x"}
    print("=== RECRUITER EMAIL ===")
    m = build_message(rec, "Acme Corp", "Data Scientist")
    print("SUBJECT:", m["subject"]); print(m["body"])
    print("\n=== ALUM LINKEDIN ===")
    m = build_message(alum, "Acme Corp", "AI Engineer")
    print(f"({len(m['body'])} chars) {m['body']}")
