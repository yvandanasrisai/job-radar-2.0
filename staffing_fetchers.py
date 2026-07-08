"""
staffing_fetchers.py — job scrapers for 8 US staffing agency websites.

All filters (title match, clearance, no-visa, USA location, 24-hour freshness)
are applied inside each fetcher. Every function returns list[dict] and never
raises — callers get an empty list on any network/parse error.

Job dict keys: job_id, title, agency, url, location, job_type, posted_at
  job_type values: "Contract" | "Contract-to-Hire" | "Full-time" | ""
"""

import hashlib
import json
import re
import time
from datetime import datetime, timezone, timedelta

import httpx

from config import TARGET_TITLES, ERROR_LOG

# ── Shared constants ──────────────────────────────────────────────────────────
_TIMEOUT = 20

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/html, */*;q=0.9",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
}

# Role keywords to send to each agency's search box
_SEARCH_TERMS = [
    "data scientist",
    "machine learning engineer",
    "data engineer",
    "AI engineer",
    "data analyst",
    "analytics engineer",
    "NLP engineer",
    "LLM engineer",
]

# Non-US location patterns — used to exclude international listings
_NON_USA_RE = re.compile(
    r'\b(?:india|uk|united\s+kingdom|canada|australia|germany|france|'
    r'singapore|uae|dubai|mexico|brazil|netherlands|poland|ireland|'
    r'offshore|bangalore|hyderabad|mumbai|london|toronto|sydney|'
    r'kolkata|chennai|pune|delhi|noida|gurugram)\b',
    re.IGNORECASE,
)

# ── Utility helpers ───────────────────────────────────────────────────────────
def _log(fn: str, msg: str):
    ts = datetime.now(timezone.utc).isoformat()
    with open(ERROR_LOG, "a", encoding="utf-8") as f:
        f.write(f"[{ts}] staffing_fetchers.{fn}: {msg}\n")
    print(f"  [staffing:{fn}] {msg}")


def _jid(agency: str, uid: str) -> str:
    slug = re.sub(r"[^a-z0-9]", "", agency.lower())
    h = hashlib.md5(uid.encode("utf-8")).hexdigest()[:10]
    return f"sf_{slug}_{h}"


def _matches_title(title: str) -> bool:
    t = title.lower()
    return any(kw in t for kw in TARGET_TITLES)


def _is_clearance(text: str) -> bool:
    from scorer import _CLEARANCE_RE
    return bool(_CLEARANCE_RE.search(text or ""))


def _is_no_visa(text: str) -> bool:
    from scorer import _SPONS_NO_RE
    return bool(_SPONS_NO_RE.search(text or ""))


def _is_usa(location: str) -> bool:
    if not location:
        return True  # unknown location → include
    return not bool(_NON_USA_RE.search(location))


def _normalize_job_type(raw: str | None) -> str:
    if not raw:
        return ""
    r = raw.lower()
    if any(x in r for x in ["contract to hire", "c2h", "cth", "contract-to-hire",
                              "temp to perm", "temp-to-perm", "contract_to_hire"]):
        return "Contract-to-Hire"
    if any(x in r for x in ["contract", "temporary", "temp ", "w2 contract",
                              "1099", "c2c", "corp to corp"]):
        return "Contract"
    if any(x in r for x in ["full time", "full-time", "fulltime", "permanent",
                              "direct hire", "direct-hire", "fte", "regular"]):
        return "Full-time"
    return ""


def _parse_date(raw) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        # Unix timestamp — could be ms or s
        ts = raw / 1000 if raw > 1e10 else raw
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
    s = str(raw).strip()
    for fmt in [
        "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S+00:00", "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d",
    ]:
        try:
            dt = datetime.strptime(s[:len(fmt)], fmt)
            return dt.strftime("%Y-%m-%d %H:%M")
        except Exception:
            continue
    return None


def _is_fresh(posted_at: str | None, hours: int = 24) -> bool:
    """True if job was posted within the last `hours` hours, or if date is unknown."""
    if not posted_at:
        return True
    try:
        dt = datetime.strptime(posted_at, "%Y-%m-%d %H:%M")
        cutoff = datetime.utcnow() - timedelta(hours=hours)
        return dt >= cutoff
    except Exception:
        return True


def _get(url: str, params=None, headers=None) -> httpx.Response | None:
    hdrs = {**_HEADERS, **(headers or {})}
    try:
        r = httpx.get(url, params=params, headers=hdrs, timeout=_TIMEOUT,
                      follow_redirects=True)
        r.raise_for_status()
        return r
    except Exception:
        return None


def _post(url: str, json_data=None, data=None, headers=None) -> httpx.Response | None:
    hdrs = {**_HEADERS, **(headers or {})}
    try:
        r = httpx.post(url, json=json_data, data=data, headers=hdrs,
                       timeout=_TIMEOUT, follow_redirects=True)
        r.raise_for_status()
        return r
    except Exception:
        return None


def _try_json(r: httpx.Response) -> dict | list | None:
    try:
        return r.json()
    except Exception:
        return None


# ── Robert Half ───────────────────────────────────────────────────────────────
def fetch_roberthalf_jobs() -> list[dict]:
    """
    Robert Half job search via their internal JSON API.
    Endpoint: GET /bin/jobSearch.json (Oracle CX backend pattern).
    """
    results, seen = [], set()
    try:
        for term in _SEARCH_TERMS:
            r = _get(
                "https://www.roberthalf.com/bin/jobSearch.json",
                params={
                    "keyword": term,
                    "location": "United States",
                    "pageSize": "50",
                    "type": "technology",
                    "pageNum": "1",
                    "country": "us",
                },
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
            if not r:
                continue
            data = _try_json(r)
            if not data:
                continue

            # Robert Half returns jobs under various keys depending on API version
            jobs = (
                (data.get("jobs") if isinstance(data.get("jobs"), list) else None)
                or (data.get("data", {}).get("jobs") if isinstance(data.get("data"), dict) else None)
                or (data.get("jobList") if isinstance(data.get("jobList"), list) else None)
                or (data.get("results") if isinstance(data.get("results"), list) else None)
                or []
            )

            for j in jobs:
                jid = str(j.get("jobId") or j.get("id") or j.get("requisitionId") or "")
                if not jid or jid in seen:
                    continue
                seen.add(jid)

                title = j.get("title") or j.get("jobTitle") or ""
                if not _matches_title(title):
                    continue

                loc = (j.get("location") or j.get("city") or
                       j.get("cityState") or j.get("locationText") or "")
                if not _is_usa(loc):
                    continue

                desc = (j.get("description") or j.get("jobDescription") or "").lower()
                if _is_clearance(desc) or _is_no_visa(desc):
                    continue

                url = (j.get("jobUrl") or j.get("url") or j.get("applyUrl") or
                       f"https://www.roberthalf.com/us/en/job/{jid}")
                posted_at = _parse_date(
                    j.get("datePosted") or j.get("postedDate") or
                    j.get("postDate") or j.get("publishedDate")
                )
                if not _is_fresh(posted_at):
                    continue

                results.append({
                    "job_id": _jid("Robert Half", jid),
                    "title": title,
                    "agency": "Robert Half",
                    "url": url,
                    "location": loc,
                    "job_type": _normalize_job_type(
                        j.get("jobType") or j.get("employmentType") or j.get("category") or ""
                    ),
                    "posted_at": posted_at,
                })
            time.sleep(0.4)
    except Exception as e:
        _log("fetch_roberthalf_jobs", str(e))

    print(f"  [Robert Half] {len(results)} matched jobs")
    return results


# ── Kforce ────────────────────────────────────────────────────────────────────
def fetch_kforce_jobs() -> list[dict]:
    """
    Kforce job search. Tries their JSON search API first, falls back to
    scraping link + title tags from their HTML search results.
    """
    results, seen = [], set()
    try:
        for term in _SEARCH_TERMS:
            # Primary: Kforce internal API (discovered via browser DevTools pattern)
            r = _get(
                "https://www.kforce.com/jobs/search",
                params={
                    "keywords": term,
                    "location": "United States",
                    "pageSize": "50",
                    "pageNumber": "1",
                    "distance": "2000",
                },
                headers={"Accept": "application/json"},
            )
            if not r:
                # Fallback: HTML search page
                r = _get(
                    "https://www.kforce.com/jobs/",
                    params={"q": term, "l": "United States"},
                )
            if not r:
                continue

            data = _try_json(r)
            if data:
                # JSON path
                jobs = (data.get("jobs") or data.get("results") or
                        data.get("data") or [])
                if isinstance(jobs, dict):
                    jobs = jobs.get("jobs") or jobs.get("results") or []
                for j in (jobs if isinstance(jobs, list) else []):
                    jid = str(j.get("jobId") or j.get("id") or j.get("requisitionId") or "")
                    if not jid or jid in seen:
                        continue
                    seen.add(jid)

                    title = j.get("title") or j.get("jobTitle") or ""
                    if not _matches_title(title):
                        continue

                    loc = j.get("location") or j.get("city") or j.get("cityState") or ""
                    if not _is_usa(loc):
                        continue

                    desc = (j.get("description") or j.get("jobDescription") or "").lower()
                    if _is_clearance(desc) or _is_no_visa(desc):
                        continue

                    url = j.get("url") or j.get("jobUrl") or j.get("applyUrl") or ""
                    if not url:
                        url = f"https://www.kforce.com/jobs/{jid}"
                    posted_at = _parse_date(j.get("datePosted") or j.get("postedDate"))
                    if not _is_fresh(posted_at):
                        continue

                    results.append({
                        "job_id": _jid("Kforce", jid),
                        "title": title,
                        "agency": "Kforce",
                        "url": url,
                        "location": loc,
                        "job_type": _normalize_job_type(
                            j.get("jobType") or j.get("employmentType") or ""
                        ),
                        "posted_at": posted_at,
                    })
            else:
                # HTML fallback: look for JSON data embedded in script tags
                html = r.text
                m = re.search(r'window\.__(?:INITIAL_STATE|DATA)__\s*=\s*(\{.+?\})\s*;',
                               html, re.DOTALL)
                if m:
                    try:
                        page_data = json.loads(m.group(1))
                        jobs_raw = (page_data.get("jobs") or page_data.get("jobList") or
                                    page_data.get("results") or [])
                        for j in (jobs_raw if isinstance(jobs_raw, list) else []):
                            title = j.get("title") or ""
                            if not _matches_title(title):
                                continue
                            jid = str(j.get("id") or j.get("jobId") or title[:20])
                            if jid in seen:
                                continue
                            seen.add(jid)
                            url = j.get("url") or j.get("jobUrl") or ""
                            if not url:
                                continue
                            loc = j.get("location") or ""
                            if not _is_usa(loc):
                                continue
                            posted_at = _parse_date(j.get("datePosted") or j.get("postedDate"))
                            if not _is_fresh(posted_at):
                                continue
                            results.append({
                                "job_id": _jid("Kforce", jid),
                                "title": title,
                                "agency": "Kforce",
                                "url": url,
                                "location": loc,
                                "job_type": _normalize_job_type(j.get("jobType") or ""),
                                "posted_at": posted_at,
                            })
                    except Exception:
                        pass
            time.sleep(0.4)
    except Exception as e:
        _log("fetch_kforce_jobs", str(e))

    print(f"  [Kforce] {len(results)} matched jobs")
    return results


# ── Collabera ─────────────────────────────────────────────────────────────────
def fetch_collabera_jobs() -> list[dict]:
    """
    Collabera job search via their REST API endpoint.
    """
    results, seen = [], set()
    try:
        for term in _SEARCH_TERMS:
            r = _get(
                "https://www.collabera.com/api/jobs/search",
                params={
                    "query": term,
                    "location": "United States",
                    "pageSize": "50",
                    "pageNo": "1",
                },
                headers={"Accept": "application/json"},
            )
            if not r:
                # Try alternative URL
                r = _get(
                    "https://www.collabera.com/search-results/",
                    params={"q": term, "location": "United States"},
                )
            if not r:
                continue

            data = _try_json(r)
            if not data:
                continue

            jobs = (data.get("jobs") or data.get("results") or
                    data.get("data") or data.get("jobList") or [])
            if isinstance(jobs, dict):
                jobs = jobs.get("jobs") or jobs.get("items") or []

            for j in (jobs if isinstance(jobs, list) else []):
                jid = str(j.get("jobId") or j.get("id") or j.get("requisitionId") or "")
                if not jid or jid in seen:
                    continue
                seen.add(jid)

                title = j.get("title") or j.get("jobTitle") or ""
                if not _matches_title(title):
                    continue

                loc = (j.get("location") or j.get("city") or
                       j.get("cityState") or j.get("jobLocation") or "")
                if not _is_usa(loc):
                    continue

                desc = (j.get("description") or j.get("jobDescription") or "").lower()
                if _is_clearance(desc) or _is_no_visa(desc):
                    continue

                url = j.get("url") or j.get("jobUrl") or j.get("applyUrl") or ""
                if not url:
                    url = f"https://www.collabera.com/jobs/{jid}"
                posted_at = _parse_date(j.get("datePosted") or j.get("postedDate") or j.get("createdDate"))
                if not _is_fresh(posted_at):
                    continue

                results.append({
                    "job_id": _jid("Collabera", jid),
                    "title": title,
                    "agency": "Collabera",
                    "url": url,
                    "location": loc,
                    "job_type": _normalize_job_type(
                        j.get("jobType") or j.get("employmentType") or j.get("duration") or ""
                    ),
                    "posted_at": posted_at,
                })
            time.sleep(0.4)
    except Exception as e:
        _log("fetch_collabera_jobs", str(e))

    print(f"  [Collabera] {len(results)} matched jobs")
    return results


# ── Inovasolutions ────────────────────────────────────────────────────────────
def fetch_inovasolutions_jobs() -> list[dict]:
    """
    Inovasolutions (inovasolutions.com) — tries their JSON API first, then
    scrapes embedded JSON from their job listing HTML page.
    """
    results, seen = [], set()
    try:
        # Try their API endpoint
        for term in _SEARCH_TERMS:
            r = _get(
                "https://www.inovasolutions.com/wp-json/wp/v2/jobs",
                params={"search": term, "per_page": "50", "_embed": "1"},
                headers={"Accept": "application/json"},
            )
            if not r:
                # Try the main jobs page (HTML)
                r = _get(
                    "https://www.inovasolutions.com/job-openings/",
                    params={"search_keywords": term},
                )
            if not r:
                continue

            data = _try_json(r)
            if isinstance(data, list):
                # WordPress REST API returns a list of post objects
                for j in data:
                    jid = str(j.get("id") or j.get("slug") or "")
                    if not jid or jid in seen:
                        continue
                    seen.add(jid)

                    title = (j.get("title", {}).get("rendered") or
                             j.get("title") or "")
                    if not _matches_title(title):
                        continue

                    # WP custom fields typically in 'meta' or 'acf'
                    meta = j.get("meta") or j.get("acf") or {}
                    loc = meta.get("location") or meta.get("job_location") or ""
                    if not _is_usa(loc):
                        continue

                    desc = ""
                    content = j.get("content", {})
                    if isinstance(content, dict):
                        desc = content.get("rendered") or ""
                    desc = re.sub(r"<[^>]+>", " ", desc).lower()
                    if _is_clearance(desc) or _is_no_visa(desc):
                        continue

                    url = j.get("link") or j.get("url") or ""
                    posted_at = _parse_date(j.get("date") or j.get("date_gmt"))
                    if not _is_fresh(posted_at):
                        continue

                    results.append({
                        "job_id": _jid("Inovasolutions", jid),
                        "title": re.sub(r"<[^>]+>", "", title).strip(),
                        "agency": "Inovasolutions",
                        "url": url,
                        "location": loc,
                        "job_type": _normalize_job_type(
                            meta.get("job_type") or meta.get("employment_type") or ""
                        ),
                        "posted_at": posted_at,
                    })
            time.sleep(0.5)
    except Exception as e:
        _log("fetch_inovasolutions_jobs", str(e))

    print(f"  [Inovasolutions] {len(results)} matched jobs")
    return results


# ── Michael Page ──────────────────────────────────────────────────────────────
def fetch_michaelpage_jobs() -> list[dict]:
    """
    Michael Page (PageGroup) via their public REST API.
    PageGroup uses the same API structure across all country sites.
    """
    results, seen = [], set()
    try:
        for term in _SEARCH_TERMS:
            r = _get(
                "https://www.michaelpage.com/api/jobs",
                params={
                    "keyWords": term,
                    "countryCode": "usa",
                    "language": "en",
                    "pageNum": "0",
                    "pageSize": "50",
                    "sort": "date",
                },
                headers={
                    "Accept": "application/json",
                    "Referer": "https://www.michaelpage.com/",
                },
            )
            if not r:
                # Try alternative path
                r = _get(
                    "https://www.michaelpage.com/api/jobs/search",
                    params={
                        "keywords": term,
                        "country": "us",
                        "page": "0",
                        "size": "50",
                    },
                )
            if not r:
                continue

            data = _try_json(r)
            if not data:
                continue

            jobs = (
                data.get("jobs")
                or data.get("results")
                or (data.get("content") if isinstance(data.get("content"), list) else None)
                or data.get("data")
                or []
            )
            if isinstance(jobs, dict):
                jobs = jobs.get("jobs") or jobs.get("items") or []

            for j in (jobs if isinstance(jobs, list) else []):
                jid = str(j.get("jobId") or j.get("id") or j.get("reference") or "")
                if not jid or jid in seen:
                    continue
                seen.add(jid)

                title = j.get("title") or j.get("jobTitle") or ""
                if not _matches_title(title):
                    continue

                loc = (j.get("location") or j.get("city") or
                       j.get("locationName") or j.get("area") or "")
                if not _is_usa(loc):
                    continue

                desc = (j.get("description") or j.get("jobDescription") or
                        j.get("snippet") or "").lower()
                if _is_clearance(desc) or _is_no_visa(desc):
                    continue

                url = j.get("url") or j.get("jobUrl") or ""
                if url and not url.startswith("http"):
                    url = "https://www.michaelpage.com" + url
                if not url:
                    url = f"https://www.michaelpage.com/jobs/united-states/{jid}"

                posted_at = _parse_date(
                    j.get("datePosted") or j.get("postedDate") or
                    j.get("publishedDate") or j.get("createdAt")
                )
                if not _is_fresh(posted_at):
                    continue

                results.append({
                    "job_id": _jid("Michael Page", jid),
                    "title": title,
                    "agency": "Michael Page",
                    "url": url,
                    "location": loc,
                    "job_type": _normalize_job_type(
                        j.get("jobType") or j.get("workType") or j.get("contractType") or ""
                    ),
                    "posted_at": posted_at,
                })
            time.sleep(0.4)
    except Exception as e:
        _log("fetch_michaelpage_jobs", str(e))

    print(f"  [Michael Page] {len(results)} matched jobs")
    return results


# ── ManpowerGroup ─────────────────────────────────────────────────────────────
def fetch_manpower_jobs() -> list[dict]:
    """
    ManpowerGroup US jobs via jobs.manpower.com search API.
    """
    results, seen = [], set()
    try:
        for term in _SEARCH_TERMS:
            r = _get(
                "https://jobs.manpower.com/api/jobs/search",
                params={
                    "keyword": term,
                    "location": "United States",
                    "radius": "2000",
                    "pageSize": "50",
                    "pageNumber": "1",
                    "language": "en_US",
                },
                headers={"Accept": "application/json"},
            )
            if not r:
                # Fallback: try their main search URL
                r = _get(
                    "https://jobs.manpower.com/en-US/search",
                    params={
                        "q": term,
                        "location": "United States",
                        "radius": "2000",
                    },
                )
            if not r:
                continue

            data = _try_json(r)
            if not data:
                # Try to extract JSON from HTML
                html = r.text
                m = re.search(
                    r'"jobs"\s*:\s*(\[.+?\])\s*[,}]',
                    html, re.DOTALL
                )
                if m:
                    try:
                        data = {"jobs": json.loads(m.group(1))}
                    except Exception:
                        continue
                else:
                    continue

            jobs = (data.get("jobs") or data.get("results") or
                    data.get("data") or data.get("jobList") or [])
            if isinstance(jobs, dict):
                jobs = jobs.get("jobs") or jobs.get("items") or []

            for j in (jobs if isinstance(jobs, list) else []):
                jid = str(j.get("jobId") or j.get("id") or j.get("requisitionId") or "")
                if not jid or jid in seen:
                    continue
                seen.add(jid)

                title = j.get("title") or j.get("jobTitle") or j.get("positionTitle") or ""
                if not _matches_title(title):
                    continue

                loc = (j.get("location") or j.get("city") or
                       j.get("locationName") or j.get("address") or "")
                if not _is_usa(loc):
                    continue

                desc = (j.get("description") or j.get("jobDescription") or "").lower()
                if _is_clearance(desc) or _is_no_visa(desc):
                    continue

                url = j.get("url") or j.get("jobUrl") or j.get("applyUrl") or ""
                if url and not url.startswith("http"):
                    url = "https://jobs.manpower.com" + url
                if not url:
                    url = f"https://jobs.manpower.com/en-US/job/{jid}"

                posted_at = _parse_date(
                    j.get("datePosted") or j.get("postedDate") or
                    j.get("postDate") or j.get("createdDate")
                )
                if not _is_fresh(posted_at):
                    continue

                results.append({
                    "job_id": _jid("ManpowerGroup", jid),
                    "title": title,
                    "agency": "ManpowerGroup",
                    "url": url,
                    "location": loc,
                    "job_type": _normalize_job_type(
                        j.get("jobType") or j.get("employmentType") or j.get("workType") or ""
                    ),
                    "posted_at": posted_at,
                })
            time.sleep(0.4)
    except Exception as e:
        _log("fetch_manpower_jobs", str(e))

    print(f"  [ManpowerGroup] {len(results)} matched jobs")
    return results


# ── Insight Global ────────────────────────────────────────────────────────────
def fetch_insightglobal_jobs() -> list[dict]:
    """
    Insight Global — tries their Greenhouse ATS board first (if they use it),
    then falls back to their custom jobs site at jobs.insightglobal.com.
    """
    results, seen = [], set()
    try:
        # Attempt 1: Greenhouse board (common ATS for staffing firms)
        r = _get(
            "https://boards-api.greenhouse.io/v1/boards/insightglobal/jobs",
            params={"content": "true"},
            headers={"Accept": "application/json"},
        )
        if r:
            data = _try_json(r)
            if data and isinstance(data.get("jobs"), list):
                for j in data["jobs"]:
                    jid = str(j.get("id") or "")
                    if not jid or jid in seen:
                        continue
                    seen.add(jid)
                    title = j.get("title") or ""
                    if not _matches_title(title):
                        continue
                    loc = j.get("location", {}).get("name") or ""
                    if not _is_usa(loc):
                        continue
                    content = j.get("content") or ""
                    content_lower = re.sub(r"<[^>]+>", " ", content).lower()
                    if _is_clearance(content_lower) or _is_no_visa(content_lower):
                        continue
                    url = j.get("absolute_url") or f"https://boards.greenhouse.io/insightglobal/jobs/{jid}"
                    posted_at = _parse_date(j.get("updated_at") or j.get("first_published") or j.get("created_at"))
                    if not _is_fresh(posted_at):
                        continue
                    results.append({
                        "job_id": _jid("Insight Global", jid),
                        "title": title,
                        "agency": "Insight Global",
                        "url": url,
                        "location": loc,
                        "job_type": "",  # Greenhouse doesn't reliably expose job type
                        "posted_at": posted_at,
                    })
                print(f"  [Insight Global] {len(results)} matched jobs (Greenhouse)")
                return results

        # Attempt 2: Their own job site
        for term in _SEARCH_TERMS:
            r = _get(
                "https://jobs.insightglobal.com/api/jobs/search",
                params={
                    "keywords": term,
                    "location": "United States",
                    "pageSize": "50",
                    "pageNumber": "1",
                },
                headers={"Accept": "application/json"},
            )
            if not r:
                r = _get(
                    "https://jobs.insightglobal.com/search",
                    params={"keywords": term, "location": "United States"},
                )
            if not r:
                continue

            data = _try_json(r)
            if not data:
                continue

            jobs = (data.get("jobs") or data.get("results") or
                    data.get("data") or [])
            if isinstance(jobs, dict):
                jobs = jobs.get("jobs") or jobs.get("items") or []

            for j in (jobs if isinstance(jobs, list) else []):
                jid = str(j.get("jobId") or j.get("id") or j.get("reference") or "")
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                title = j.get("title") or j.get("jobTitle") or ""
                if not _matches_title(title):
                    continue
                loc = j.get("location") or j.get("city") or ""
                if not _is_usa(loc):
                    continue
                desc = (j.get("description") or j.get("jobDescription") or "").lower()
                if _is_clearance(desc) or _is_no_visa(desc):
                    continue
                url = j.get("url") or j.get("jobUrl") or j.get("applyUrl") or ""
                posted_at = _parse_date(j.get("datePosted") or j.get("postedDate"))
                if not _is_fresh(posted_at):
                    continue
                results.append({
                    "job_id": _jid("Insight Global", jid),
                    "title": title,
                    "agency": "Insight Global",
                    "url": url,
                    "location": loc,
                    "job_type": _normalize_job_type(j.get("jobType") or j.get("employmentType") or ""),
                    "posted_at": posted_at,
                })
            time.sleep(0.4)
    except Exception as e:
        _log("fetch_insightglobal_jobs", str(e))

    print(f"  [Insight Global] {len(results)} matched jobs")
    return results


# ── Randstad ──────────────────────────────────────────────────────────────────
def fetch_randstad_jobs() -> list[dict]:
    """
    Randstad US — uses cloudscraper to bypass Cloudflare WAF (if installed),
    otherwise falls back to plain httpx (may get blocked).
    Parses JSON embedded in their page HTML or API response.
    """
    results, seen = [], set()
    try:
        try:
            import cloudscraper
            scraper = cloudscraper.create_scraper(browser="chrome")

            def _cs_get(url, params=None):
                try:
                    r = scraper.get(url, params=params, timeout=_TIMEOUT,
                                    headers={"Accept-Language": "en-US,en;q=0.9"})
                    if r.ok:
                        return r
                except Exception:
                    pass
                return None

        except ImportError:
            _cs_get = None

        for term in _SEARCH_TERMS:
            term_slug = term.replace(" ", "-")
            url = f"https://www.randstad.com/jobs/q-{term_slug}/l-usa/"

            if _cs_get:
                r_obj = _cs_get(url)
                html = r_obj.text if r_obj else ""
            else:
                resp = _get(url)
                html = resp.text if resp else ""

            if not html:
                # Also try their API directly
                r2 = _get(
                    "https://www.randstad.com/api/search-jobs",
                    params={
                        "query": term,
                        "location": "usa",
                        "pageSize": "50",
                        "pageNumber": "1",
                    },
                    headers={"Accept": "application/json"},
                )
                if r2:
                    html = r2.text

            if not html:
                continue

            # Try JSON API response first
            try:
                data = json.loads(html)
                jobs = (data.get("jobs") or data.get("results") or
                        data.get("data") or [])
                if isinstance(jobs, dict):
                    jobs = jobs.get("jobs") or []
                for j in (jobs if isinstance(jobs, list) else []):
                    jid = str(j.get("jobId") or j.get("id") or j.get("reference") or "")
                    if not jid or jid in seen:
                        continue
                    seen.add(jid)
                    title = j.get("title") or j.get("jobTitle") or ""
                    if not _matches_title(title):
                        continue
                    loc = j.get("location") or j.get("city") or j.get("address") or ""
                    if not _is_usa(loc):
                        continue
                    desc = (j.get("description") or j.get("jobDescription") or "").lower()
                    if _is_clearance(desc) or _is_no_visa(desc):
                        continue
                    job_url = j.get("url") or j.get("jobUrl") or j.get("applyUrl") or url
                    posted_at = _parse_date(j.get("datePosted") or j.get("postedDate"))
                    if not _is_fresh(posted_at):
                        continue
                    results.append({
                        "job_id": _jid("Randstad", jid),
                        "title": title,
                        "agency": "Randstad",
                        "url": job_url,
                        "location": loc,
                        "job_type": _normalize_job_type(
                            j.get("jobType") or j.get("employmentType") or j.get("workType") or ""
                        ),
                        "posted_at": posted_at,
                    })
                continue
            except (json.JSONDecodeError, AttributeError):
                pass

            # HTML fallback: extract embedded JSON from <script> tag
            for pattern in [
                r'window\.__(?:INITIAL_STATE|DATA|NUXT)__\s*=\s*(\{.+?\})\s*;',
                r'"jobs"\s*:\s*(\[.+?\])\s*[,}]',
                r'application/ld\+json[^>]*>\s*(\[.+?\])\s*</script>',
            ]:
                m = re.search(pattern, html, re.DOTALL)
                if not m:
                    continue
                try:
                    chunk = json.loads(m.group(1))
                    if isinstance(chunk, list):
                        job_items = chunk
                    elif isinstance(chunk, dict):
                        job_items = (chunk.get("jobs") or chunk.get("results") or
                                     chunk.get("jobList") or [])
                    else:
                        continue
                    for j in job_items:
                        if not isinstance(j, dict):
                            continue
                        jid = str(j.get("id") or j.get("jobId") or j.get("identifier") or "")
                        if not jid or jid in seen:
                            continue
                        seen.add(jid)
                        title = j.get("title") or j.get("name") or ""
                        if not _matches_title(title):
                            continue
                        loc = j.get("location") or j.get("jobLocation") or ""
                        if isinstance(loc, dict):
                            loc = loc.get("address", {}).get("addressLocality") or ""
                        if not _is_usa(str(loc)):
                            continue
                        desc = (j.get("description") or j.get("jobDescription") or "").lower()
                        if _is_clearance(desc) or _is_no_visa(desc):
                            continue
                        job_url = j.get("url") or j.get("jobUrl") or url
                        posted_at = _parse_date(j.get("datePosted") or j.get("postedDate"))
                        if not _is_fresh(posted_at):
                            continue
                        results.append({
                            "job_id": _jid("Randstad", jid),
                            "title": title,
                            "agency": "Randstad",
                            "url": job_url,
                            "location": str(loc),
                            "job_type": _normalize_job_type(
                                j.get("employmentType") or j.get("jobType") or ""
                            ),
                            "posted_at": posted_at,
                        })
                    break
                except Exception:
                    continue

            time.sleep(1.0)  # Slower for Randstad due to anti-bot
    except Exception as e:
        _log("fetch_randstad_jobs", str(e))

    print(f"  [Randstad] {len(results)} matched jobs")
    return results


# ── Master list for orchestrator ──────────────────────────────────────────────
ALL_FETCHERS = [
    ("Robert Half",    fetch_roberthalf_jobs),
    ("Kforce",         fetch_kforce_jobs),
    ("Collabera",      fetch_collabera_jobs),
    ("Inovasolutions", fetch_inovasolutions_jobs),
    ("Michael Page",   fetch_michaelpage_jobs),
    ("ManpowerGroup",  fetch_manpower_jobs),
    ("Insight Global", fetch_insightglobal_jobs),
    ("Randstad",       fetch_randstad_jobs),
]
