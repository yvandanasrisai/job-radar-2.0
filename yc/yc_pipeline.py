"""
YC Work at a Startup — full outreach pipeline.

Usage:
    python yc/yc_pipeline.py              # scrape → score → show → approve → draft
    python yc/yc_pipeline.py --from-cache # skip scrape, use existing yc_jobs.json

Workflow:
  1. Scrape workatastartup.com for AI/ML/Data roles (0-3 YOE, US/Remote, visa OK)
  2. Score and rank companies (1-10) with "why apply" blurb
  3. Print ranked list to terminal
  4. Prompt: "Approve (1,3,5 or 'all' or 'none'):"
  5. Find founder emails for approved companies
  6. Create Gmail DRAFTS instantly (bedapuditharun@gmail.com → Vandana's drafts)
  7. Log to jobs.db for dedup (won't re-draft same person twice)
"""
import sys
import os
import json
import argparse

# Make C:\JobRadar importable
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from yc.yc_scraper import fetch_yc_jobs, save_jobs
from yc.yc_scorer import score_jobs, format_terminal_card
from yc.yc_founder_finder import find_founders_for_jobs
from outreach.templates import build_yc_founder_message
from outreach.outreach_db import init_outreach_db, upsert_contact, add_draft, already_contacted, make_contact_id
from outreach.gmail_draft import create_draft

JOBS_CACHE = r"C:\JobRadar\yc\yc_jobs.json"
TOP_N = 30  # max companies to show in one run

DIVIDER = "=" * 68


def _load_cache() -> list[dict]:
    if os.path.exists(JOBS_CACHE):
        with open(JOBS_CACHE, encoding="utf-8") as f:
            return json.load(f)
    return []


def _parse_approval(answer: str, total: int) -> list[int]:
    answer = answer.strip().lower()
    if answer in ("all", "a"):
        return list(range(1, total + 1))
    if answer in ("none", "n", "0", ""):
        return []
    nums: list[int] = []
    for tok in answer.replace(",", " ").split():
        try:
            n = int(tok)
            if 1 <= n <= total:
                nums.append(n)
        except ValueError:
            pass
    return sorted(set(nums))


def _create_drafts_for_job(job: dict, contacts: list[dict]) -> int:
    """Create Gmail drafts for approved contacts at one company. Returns # created."""
    company = job.get("company", "")
    role = job.get("role", "")
    one_liner = job.get("one_liner", "")
    why_apply = job.get("why_apply", "")
    created = 0

    for contact in contacts:
        email = contact.get("email", "")
        if not email or "@" not in email:
            print(f"    SKIP {contact.get('full_name', '?')} — no verified email")
            continue

        # Dedup: skip if already drafted/sent
        cid = make_contact_id(contact.get("full_name", ""), company)
        if already_contacted(cid, company, role, "email"):
            print(f"    SKIP {contact.get('full_name', '?')} — already contacted")
            continue

        # Build message
        msg = build_yc_founder_message(
            person=contact,
            company=company,
            role=role,
            company_description=one_liner,
            why_apply=why_apply,
        )

        # Create Gmail draft
        ok, detail = create_draft(
            to_addr=email,
            subject=msg["subject"],
            body=msg["body"],
        )

        if ok:
            # Log to DB
            upsert_contact({**contact, "contact_id": cid})
            add_draft(cid, company, role, "email", msg["subject"], msg["body"], status="draft_created")
            print(f"    ✓ Draft created → {contact.get('full_name', '?')} <{email}>")
            created += 1
        else:
            print(f"    ✗ Draft failed → {email}: {detail}")

    return created


def run(use_cache: bool = False):
    print(DIVIDER)
    print("  YC Work at a Startup - Outreach Pipeline")
    print(DIVIDER)

    # ── Step 1: Scrape or load cache ─────────────────────────────────────
    if use_cache and os.path.exists(JOBS_CACHE):
        print("\n[1/5] Loading from cache ...")
        jobs = _load_cache()
        print(f"  Loaded {len(jobs)} cached jobs from {JOBS_CACHE}")
    else:
        print("\n[1/5] Scraping workatastartup.com ...")
        jobs = fetch_yc_jobs(verbose=True)
        if not jobs:
            print("\n  ⚠  No jobs returned. Possible causes:")
            print("     - YC API requires login session (see below)")
            print("     - Network/rate limit issue")
            print("")
            print("  Manual fallback: browse")
            print("  https://www.workatastartup.com/jobs?query=data+scientist&exp[]=0_1&exp[]=1_3&usVisaNotRequired=true")
            print("  then save the results to", JOBS_CACHE, "and re-run with --from-cache")
            return
        save_jobs(jobs)

    if not jobs:
        print("  No eligible jobs found. Exiting.")
        return

    # ── Step 2: Score ────────────────────────────────────────────────────
    print(f"\n[2/5] Scoring {len(jobs)} jobs ...")
    scored = score_jobs(jobs)
    top = scored[:TOP_N]

    # ── Step 3: Display ranked list ──────────────────────────────────────
    print(f"\n[3/5] Top {len(top)} YC opportunities for you:\n")
    print(DIVIDER)
    for i, job in enumerate(top, 1):
        print(format_terminal_card(i, job))
        print()
    print(DIVIDER)

    # ── Step 4: Approval prompt ──────────────────────────────────────────
    print("\n[4/5] Which companies do you want to reach out to?")
    print("  Enter numbers separated by commas (e.g. 1,3,5), 'all', or 'none'")
    try:
        answer = input("  Approve: ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\nAborted.")
        return

    approved_indices = _parse_approval(answer, len(top))
    if not approved_indices:
        print("  No companies approved. Done.")
        return

    approved_jobs = [top[i - 1] for i in approved_indices]
    print(f"\n  Approved {len(approved_jobs)} companies:")
    for j in approved_jobs:
        print(f"    • {j['company']} — {j['role']}")

    # ── Step 5: Find founders ────────────────────────────────────────────
    print(f"\n[5/6] Finding founder / hiring lead contacts ...")
    init_outreach_db()
    contacts_by_company = find_founders_for_jobs(approved_jobs, verbose=True)

    # ── Step 6: Create Gmail drafts ──────────────────────────────────────
    print(f"\n[6/6] Creating Gmail drafts ...")
    total_created = 0
    for job in approved_jobs:
        company = job.get("company", "")
        contacts = contacts_by_company.get(company, [])
        print(f"\n  {company} ({len(contacts)} contact(s))")
        created = _create_drafts_for_job(job, contacts)
        total_created += created

    print(f"\n{DIVIDER}")
    print(f"  Done! {total_created} Gmail draft(s) created.")
    print("  → Open Gmail → Drafts → review and hit Send")
    print(f"  → YC apply: https://www.workatastartup.com")
    print(f"    Tip: Apply on YC the SAME day you send founder emails (double signal).")
    print(DIVIDER)


def main():
    parser = argparse.ArgumentParser(description="YC outreach pipeline")
    parser.add_argument("--from-cache", action="store_true",
                        help="Skip scraping, use existing yc_jobs.json")
    args = parser.parse_args()
    run(use_cache=args.from_cache)


if __name__ == "__main__":
    main()
