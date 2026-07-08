"""
Scrape workatastartup.com for AI/ML/Data Science roles.

Applies the exact filters Vandana wants:
  - Keywords: data scientist (+ broad ML/AI title list post-scrape)
  - Experience: 0-1 years, 1-3 years
  - Location: US + Remote
  - US visa not required: checked
  - Excludes: senior/staff/principal/director with 4+ YOE explicitly required

Usage:
    from yc.yc_scraper import fetch_yc_jobs
    jobs = fetch_yc_jobs()   # returns list[dict]
"""
import re
import sys
import os
import json
import time
import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ---------------------------------------------------------------------------
# Role filter
# ---------------------------------------------------------------------------
ELIGIBLE_TITLES = [
    "data scientist", "associate data scientist", "junior data scientist",
    "machine learning engineer", "ml engineer", "ml research scientist",
    "machine learning research scientist", "applied scientist",
    "ai engineer", "research scientist", "product data scientist",
    "marketing data scientist", "healthcare data scientist",
    "analytics engineer", "data engineer",
    "nlp engineer", "llm engineer", "nlp", "llm",
    "data science", "machine learning", "artificial intelligence",
]

SENIOR_TITLE_RE = re.compile(
    r"\b(senior|sr\.?|staff|principal|lead|director|head of|vp|vice president)\b",
    re.I
)

HIGH_EXP_RE = re.compile(r"\b([4-9]|\d{2,})\+?\s*years?\s*(of\s*)?(experience|exp)\b", re.I)

YC_API_BASE = "https://www.workatastartup.com"
YC_ROLES_ENDPOINT = f"{YC_API_BASE}/company_roles"

COMMON_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.workatastartup.com/jobs",
    "X-Requested-With": "XMLHttpRequest",
}

# YC API filter params
SEARCH_QUERIES = ["data scientist", "machine learning", "ai engineer"]
EXP_LEVELS = ["0_1", "1_3"]


def _is_eligible_title(title: str) -> bool:
    t = title.lower()
    return any(et in t for et in ELIGIBLE_TITLES)


def _is_too_senior(title: str, description: str) -> bool:
    t = title.lower()
    if SENIOR_TITLE_RE.search(t):
        return True
    if description and HIGH_EXP_RE.search(description):
        return True
    return False


def _extract_domain(url: str) -> str:
    if not url:
        return ""
    url = re.sub(r"^https?://", "", url).rstrip("/")
    return url.split("/")[0].lower()


def _fetch_page(query: str, page: int = 1) -> list[dict]:
    """Fetch one page of results for a query. Returns raw role dicts."""
    params = {
        "commitment": "any",
        "exp[]": EXP_LEVELS,
        "industry": "any",
        "location": "us",
        "query": query,
        "remote": "true",
        "role": "any",
        "usVisaNotRequired": "true",
        "page": str(page),
    }
    try:
        with httpx.Client(headers=COMMON_HEADERS, timeout=20, follow_redirects=True) as client:
            resp = client.get(YC_ROLES_ENDPOINT, params=params)
        if resp.status_code != 200:
            return []
        data = resp.json()
        # YC API can return top-level list or {startup_roles: [...]} or {roles: [...]}
        if isinstance(data, list):
            return data
        for key in ("startup_roles", "roles", "company_roles", "jobs", "results"):
            if key in data and isinstance(data[key], list):
                return data[key]
        return []
    except Exception as e:
        print(f"  [scraper] fetch error for '{query}' page {page}: {e}")
        return []


def _parse_role(raw: dict) -> dict | None:
    """
    Normalise a raw API role dict into a clean job dict.
    Returns None if it should be skipped.
    """
    company = raw.get("company") or {}
    if isinstance(company, int):
        company = {}

    title = (
        raw.get("title") or raw.get("role") or raw.get("job_title") or ""
    ).strip()
    if not title:
        return None

    description = raw.get("description") or raw.get("job_description") or ""

    if not _is_eligible_title(title):
        return None
    if _is_too_senior(title, description):
        return None

    company_name = (
        company.get("name") or raw.get("company_name") or ""
    ).strip()
    slug = company.get("slug") or raw.get("company_slug") or ""
    one_liner = (
        company.get("one_liner") or company.get("tagline") or
        raw.get("company_one_liner") or ""
    )
    batch = company.get("batch") or raw.get("batch") or ""
    team_size = company.get("team_size") or raw.get("team_size")
    stage = (company.get("stage") or raw.get("stage") or "").lower()
    website = (
        company.get("url") or company.get("website") or
        raw.get("company_url") or ""
    )
    domain = _extract_domain(website) or (f"{slug}.com" if slug else "")

    visa_ok = bool(
        raw.get("us_visa_not_required") or
        raw.get("usVisaNotRequired") or
        raw.get("visa_sponsorship")
    )
    has_salary = bool(raw.get("salary_min") or raw.get("salary_max") or raw.get("salary"))
    has_equity = bool(raw.get("equity_min") or raw.get("equity_max") or raw.get("equity"))
    is_job_match = bool(raw.get("job_match") or raw.get("is_job_match"))

    # Founders: YC sometimes nests under company
    founders_raw = (
        company.get("founders") or raw.get("founders") or []
    )
    founders = []
    for f in founders_raw:
        if isinstance(f, dict):
            fname = f.get("name") or f.get("full_name") or ""
            if fname:
                founders.append({
                    "full_name": fname,
                    "first_name": fname.split()[0],
                    "title": f.get("title") or "Founder",
                    "linkedin_url": f.get("linkedin_url") or f.get("linkedin") or "",
                })

    job_url = (
        raw.get("url") or
        (f"{YC_API_BASE}/companies/{slug}/roles/{raw.get('id', '')}" if slug else "")
    )

    exp_max = raw.get("max_exp") or raw.get("experience_max") or 3

    return {
        "company": company_name,
        "slug": slug,
        "role": title,
        "description": description[:1000],
        "one_liner": one_liner,
        "batch": batch,
        "team_size": team_size,
        "stage": stage,
        "website": website,
        "domain": domain,
        "job_url": job_url,
        "is_job_match": is_job_match,
        "visa_ok": visa_ok,
        "has_salary": has_salary,
        "has_equity": has_equity,
        "exp_years_max": exp_max,
        "founders": founders,
        "raw_id": raw.get("id") or raw.get("role_id") or "",
    }


def fetch_yc_jobs(verbose: bool = True) -> list[dict]:
    """
    Fetch and filter YC jobs. Returns a deduplicated list of job dicts.
    """
    seen_ids: set = set()
    jobs: list[dict] = []

    for query in SEARCH_QUERIES:
        if verbose:
            print(f"  Searching YC for: '{query}' ...")
        for page in range(1, 6):  # up to 5 pages per query
            raw_roles = _fetch_page(query, page)
            if not raw_roles:
                break
            added = 0
            for raw in raw_roles:
                rid = str(raw.get("id") or raw.get("role_id") or "")
                dedup_key = rid or f"{raw.get('company_name','')}-{raw.get('title','')}"
                if dedup_key in seen_ids:
                    continue
                seen_ids.add(dedup_key)
                parsed = _parse_role(raw)
                if parsed:
                    jobs.append(parsed)
                    added += 1
            if verbose:
                print(f"    page {page}: {len(raw_roles)} raw → {added} kept")
            if len(raw_roles) < 20:
                break
            time.sleep(0.5)
        time.sleep(1.0)

    if verbose:
        print(f"\n  Total eligible YC jobs: {len(jobs)}")
    return jobs


def save_jobs(jobs: list[dict], path: str = r"C:\JobRadar\yc\yc_jobs.json"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(jobs, f, indent=2, ensure_ascii=False)
    print(f"  Saved {len(jobs)} jobs → {path}")


if __name__ == "__main__":
    jobs = fetch_yc_jobs(verbose=True)
    save_jobs(jobs)
