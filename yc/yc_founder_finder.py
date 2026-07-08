"""
Discover founder / hiring lead contact info for approved YC companies.

Sources (tried in order):
  1. YC company API page (/companies/{slug}) → founder names already in job dict
  2. YC company website → infer email from common patterns
  3. Hunter.io free API (if HUNTER_API_KEY set in .env)
  4. Print instructions for Apollo browser step

Returns list[dict] in people.json schema compatible with existing outreach system.
"""
import re
import os
import sys
import json
import time
import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import DB_PATH
try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=r"C:\JobRadar\.env")
except Exception:
    pass

HUNTER_API_KEY = os.getenv("HUNTER_API_KEY", "")
YC_COMPANY_API = "https://www.workatastartup.com/companies/{slug}"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

EMAIL_PATTERNS = [
    "{first}@{domain}",
    "{first}.{last}@{domain}",
    "{f}{last}@{domain}",
    "{first}{last}@{domain}",
]


def _clean_name(name: str) -> tuple[str, str, str]:
    """Returns (full, first, last)."""
    parts = name.strip().split()
    if not parts:
        return ("", "", "")
    first = parts[0].lower()
    last = parts[-1].lower() if len(parts) > 1 else ""
    return (name.strip(), first, last)


def _guess_emails(full_name: str, domain: str) -> list[str]:
    if not domain:
        return []
    _, first, last = _clean_name(full_name)
    if not first:
        return []
    patterns: list[str] = []
    for pat in EMAIL_PATTERNS:
        try:
            email = pat.format(
                first=first,
                last=last or first,
                f=first[0],
                domain=domain,
            )
            if email not in patterns:
                patterns.append(email)
        except Exception:
            pass
    return patterns


def _fetch_yc_company(slug: str) -> dict:
    """Try to get company + founder data from YC's company API."""
    if not slug:
        return {}
    url = f"https://www.workatastartup.com/companies/{slug}"
    try:
        with httpx.Client(headers=HEADERS, timeout=10) as client:
            resp = client.get(url)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _hunter_find(first: str, last: str, domain: str) -> str:
    """Use Hunter.io email finder API (free tier: 25/month)."""
    if not HUNTER_API_KEY or not domain:
        return ""
    try:
        url = "https://api.hunter.io/v2/email-finder"
        params = {
            "domain": domain,
            "first_name": first,
            "last_name": last,
            "api_key": HUNTER_API_KEY,
        }
        with httpx.Client(timeout=8) as client:
            resp = client.get(url, params=params)
        if resp.status_code == 200:
            data = resp.json()
            email = data.get("data", {}).get("email", "")
            score = data.get("data", {}).get("score", 0)
            if email and score >= 50:
                return email
    except Exception:
        pass
    return ""


def find_founders(job: dict, verbose: bool = True) -> list[dict]:
    """
    Given a job dict (from yc_scraper), return a list of founder/lead contact dicts
    suitable for outreach_db.upsert_contact and gmail_draft.create_draft.

    Falls back gracefully: at minimum returns a dict with guessed emails.
    """
    company = job.get("company", "")
    slug = job.get("slug", "")
    domain = job.get("domain", "") or job.get("website", "")
    domain = re.sub(r"^https?://", "", domain).rstrip("/").split("/")[0].lower()

    # Start with founders already in the job dict (from YC API response)
    founders_raw = list(job.get("founders") or [])

    # Try fetching more from YC company page
    if slug and not founders_raw:
        company_data = _fetch_yc_company(slug)
        for key in ("founders", "team", "people"):
            for f in company_data.get(key, []):
                if isinstance(f, dict) and f.get("name"):
                    founders_raw.append({
                        "full_name": f.get("name", ""),
                        "first_name": f.get("name", "").split()[0],
                        "title": f.get("title") or f.get("role") or "Founder",
                        "linkedin_url": f.get("linkedin_url") or f.get("linkedin") or "",
                    })
        time.sleep(0.5)

    contacts: list[dict] = []
    if not founders_raw:
        if verbose:
            print(f"    [{company}] No founder data — adding placeholder for Apollo step")
        founders_raw = [{"full_name": "Founder", "first_name": "Founder", "title": "Founder/CEO", "linkedin_url": ""}]

    for f in founders_raw[:3]:  # cap at 3 per company
        full_name = f.get("full_name", "")
        first_name = f.get("first_name") or (full_name.split()[0] if full_name else "")
        title = f.get("title", "Founder")
        li_url = f.get("linkedin_url", "")

        # Email discovery
        email = ""

        # Hunter first (highest confidence)
        if not email and HUNTER_API_KEY and domain:
            _, fn, ln = _clean_name(full_name)
            email = _hunter_find(fn, ln, domain)
            if email and verbose:
                print(f"    [{company}] Hunter found: {email}")

        # Fallback: guess primary pattern firstname@domain
        guessed = _guess_emails(full_name, domain) if domain else []
        primary_guess = guessed[0] if guessed else ""

        if not email:
            email = primary_guess
            if email and verbose:
                print(f"    [{company}] Guessed email: {email} (verify before sending)")

        contacts.append({
            "full_name": full_name or "Founder",
            "first_name": first_name or "Founder",
            "title": title,
            "email": email,
            "guessed_emails": guessed,
            "linkedin_url": li_url,
            "company": company,
            "domain": domain,
            "is_utd_alum": False,
            "office_city": "",
            "source": "yc_api",
            "kind": "founder",
        })

    return contacts


def find_founders_for_jobs(approved_jobs: list[dict], verbose: bool = True) -> dict[str, list[dict]]:
    """
    Run find_founders for each approved job.
    Returns {company_name: [contact, ...]}
    """
    results: dict[str, list[dict]] = {}
    for job in approved_jobs:
        company = job.get("company", "")
        if verbose:
            print(f"  Finding contacts for: {company} ...")
        contacts = find_founders(job, verbose=verbose)
        results[company] = contacts
        time.sleep(0.5)

    _print_apollo_instructions(approved_jobs, results)
    return results


def _print_apollo_instructions(jobs: list[dict], found: dict[str, list[dict]]):
    """Print manual Apollo steps for companies where email is still guessed."""
    needs_verify = [
        j["company"] for j in jobs
        if any(not c.get("email") or c.get("source") == "yc_api"
               for c in found.get(j["company"], []))
    ]
    if not needs_verify:
        return
    print("\n" + "─" * 60)
    print("MANUAL STEP (Apollo verification):")
    print("Some founder emails are pattern-guessed — verify with Apollo or LinkedIn.")
    for company in needs_verify:
        contacts = found.get(company, [])
        for c in contacts:
            guesses = c.get("guessed_emails", [])
            if guesses:
                print(f"  {company}: search '{c['full_name']}' → confirm {guesses[0]}")
    print("─" * 60 + "\n")
