"""ATS platform routing (spec: Auto-Apply step 1).

`ats_platform_for(url)` maps an apply URL to a platform key by host substring.
`resolve_apply_url(url)` best-effort resolves LinkedIn postings to the real
company ATS destination (guest page applyUrl); Easy Apply stays 'linkedin'.
"""
import html
import re
from urllib.parse import unquote, urlparse

import httpx

_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/124.0 Safari/537.36"),
    "Accept-Language": "en-US,en;q=0.9",
}

# host substring → platform key (order matters: first match wins)
_HOST_MAP = [
    ("greenhouse.io", "greenhouse"),
    ("jobs.lever.co", "lever"),
    ("lever.co", "lever"),
    ("ashbyhq.com", "ashby"),
    ("myworkdayjobs.com", "workday"),
    ("myworkdaysite.com", "workday"),
    ("indeed.com", "indeed"),
    ("linkedin.com", "linkedin"),
]


def ats_platform_for(url: str | None) -> str:
    """'greenhouse'|'lever'|'ashby'|'workday'|'indeed'|'linkedin'|'other'."""
    if not url:
        return "other"
    try:
        host = (urlparse(url).netloc or "").lower()
    except Exception:
        return "other"
    for sub, platform in _HOST_MAP:
        if sub in host:
            return platform
    return "other"


def _linkedin_external_apply_url(url: str) -> str | None:
    """Fetch a LinkedIn posting's guest page and pull the external applyUrl.

    The guest HTML embeds it as applyUrl / companyApplyUrl (URL-encoded, often
    wrapped in an externalApply redirect). Returns None when the posting is
    Easy Apply or the fetch fails.
    """
    try:
        m = re.search(r"(\d{8,})", url)
        if not m:
            return None
        guest = (f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/"
                 f"{m.group(1)}")
        r = httpx.get(guest, headers=_HEADERS, timeout=15,
                      follow_redirects=True)
        if r.status_code != 200:
            return None
        text = r.text
        for pat in (r'companyApplyUrl["\s:]+["\']?(https?[^"\'&\s]+)',
                    r'applyUrl["\s:]+["\']?(https?[^"\'\s]+?)["\']',
                    r'"applyUrl"\s*:\s*"([^"]+)"'):
            m2 = re.search(pat, text)
            if m2:
                raw = html.unescape(m2.group(1))
                # externalApply links wrap the real URL in ?url=<encoded>
                m3 = re.search(r"[?&]url=([^&]+)", raw)
                target = unquote(m3.group(1)) if m3 else raw
                target = html.unescape(target).strip()
                if target.startswith("http") and "linkedin.com" not in target:
                    return target
    except Exception:
        pass
    return None


_EMBED_MARKERS = [
    ("greenhouse", ("boards.greenhouse.io", "job-boards.greenhouse.io",
                    "grnhse", "greenhouse.io/embed")),
    ("lever", ("jobs.lever.co",)),
    ("ashby", ("jobs.ashbyhq.com", "ashby_embed", "ashbyhq.com/embed")),
    ("workday", ("myworkdayjobs.com", "myworkdaysite.com")),
]


def sniff_platform(url: str) -> str:
    """Detect an ATS embedded on a company careers page (Airbnb/Coinbase/Brex
    style Greenhouse embeds). Static HTML fetch — cheap, best-effort."""
    try:
        r = httpx.get(url, headers=_HEADERS, timeout=15, follow_redirects=True)
        if r.status_code != 200:
            return "other"
        text = r.text.lower()
        for platform, markers in _EMBED_MARKERS:
            if any(m in text for m in markers):
                return platform
    except Exception:
        pass
    return "other"


def resolve_apply_url(url: str | None,
                      allow_browser: bool = True) -> tuple[str, str]:
    """(final_apply_url, platform). LinkedIn postings re-route to the real ATS
    via the guest page's external apply URL when present, else via a signed-in
    browser click on the Apply button (LinkedIn hid the URL from guest HTML).
    Easy Apply stays 'linkedin' → never automated. Unknown hosts are sniffed
    for embedded ATS forms."""
    platform = ats_platform_for(url)
    if platform == "linkedin" and url:
        external = _linkedin_external_apply_url(url)
        if not external and allow_browser:
            try:
                from autofill.li_session import resolve_external_apply
                external, _easy = resolve_external_apply(url)
            except Exception:
                external = None
        if external:
            url, platform = external, ats_platform_for(external)
    if platform == "other" and url:
        platform = sniff_platform(url)
    return url or "", platform


def backfill_ats_platform() -> int:
    """One-time pass: set scored_jobs.ats_platform where NULL (host match only,
    no network). Returns rows updated."""
    import sqlite3
    from config import DB_PATH
    n = 0
    with sqlite3.connect(DB_PATH) as con:
        rows = con.execute(
            "SELECT job_id, url FROM scored_jobs "
            "WHERE ats_platform IS NULL OR ats_platform=''"
        ).fetchall()
        for job_id, url in rows:
            con.execute("UPDATE scored_jobs SET ats_platform=? WHERE job_id=?",
                        (ats_platform_for(url), job_id))
            n += 1
        con.commit()
    return n


if __name__ == "__main__":
    print(f"backfilled {backfill_ats_platform()} rows")
