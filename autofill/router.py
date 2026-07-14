"""ATS platform routing (spec: Auto-Apply step 1).

`ats_platform_for(url)` maps an apply URL to a platform key by host substring.
`resolve_apply_url(url)` best-effort resolves LinkedIn postings to the real
company ATS destination (guest page applyUrl); Easy Apply stays 'linkedin'.
"""
import html
import logging
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from config import ERROR_LOG

_log = logging.getLogger("autofill.router")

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
    ("oraclecloud.com", "other"),
    ("amazon.jobs", "other"),
    ("successfactors.com", "other"),
    ("successfactors.eu", "other"),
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


def _normalize_apply_url(url: str) -> str:
    """Unwrap tracker redirects (Recruitics → Meta careers, etc.)."""
    try:
        q = parse_qs(urlparse(url).query)
        for key in ("rx_url", "url", "redirect", "destination"):
            if key in q and q[key]:
                cand = unquote(q[key][0])
                if cand.startswith("http"):
                    return cand
    except Exception:
        pass
    return url


def warm_linkedin_cache(linkedin_urls: list[str]) -> dict[str, tuple[str, str]]:
    """Batch-resolve LinkedIn URLs in one logged-in session.

    Returns {linkedin_url: (final_url, platform_key)} including linkedin_closed.
    """
    from autofill.li_session import resolve_linkedin_batch
    cache: dict[str, tuple[str, str]] = {}
    unique = list(dict.fromkeys(u for u in linkedin_urls if u))
    if not unique:
        return cache
    batch = resolve_linkedin_batch(unique)
    for src, (external, easy, hint) in batch.items():
        if hint == "closed":
            cache[src] = (src, "linkedin_closed")
        elif easy:
            cache[src] = (src, "linkedin")
        elif external:
            final = _normalize_apply_url(external)
            plat = ats_platform_for(final)
            if plat == "other":
                plat = sniff_platform(final)
            cache[src] = (final, plat)
        elif hint == "login_failed":
            cache[src] = (src, "linkedin")
        else:
            cache[src] = (src, "linkedin")
    return cache


def resolve_apply_url(url: str | None,
                      allow_browser: bool = True,
                      li_cache: dict | None = None) -> tuple[str, str]:
    """(final_apply_url, platform). LinkedIn postings re-route to the real ATS
    via the guest page's external apply URL when present, else via a signed-in
    browser click on the Apply button (LinkedIn hid the URL from guest HTML).
    Easy Apply stays 'linkedin' → never automated. Unknown hosts are sniffed
    for embedded ATS forms."""
    platform = ats_platform_for(url)
    if platform == "linkedin" and url:
        if li_cache and url in li_cache:
            return li_cache[url]
        external = _linkedin_external_apply_url(url)
        if not external and allow_browser:
            try:
                from autofill.li_session import resolve_external_apply
                external, easy, hint = resolve_external_apply(url)
                if hint == "closed":
                    return url or "", "linkedin_closed"
            except Exception as e:
                _log.warning(
                    "LinkedIn browser resolution failed for %s: %s",
                    url, e, exc_info=True)
                try:
                    with open(ERROR_LOG, "a", encoding="utf-8") as f:
                        f.write(f"[{datetime.now(timezone.utc).isoformat()}] "
                                f"autofill.router: LinkedIn browser resolution "
                                f"failed for {url}: {e}\n")
                except Exception:
                    pass
                external = None
        if external:
            url = _normalize_apply_url(external)
            platform = ats_platform_for(url)
    if url:
        url = _normalize_apply_url(url)
    if platform == "other" and url:
        platform = sniff_platform(url)
    # A linkedin.com URL is never a fillable destination — if resolution
    # bounced back to LinkedIn, report it unresolved so callers retry
    # instead of caching (and filling/screenshotting) the LinkedIn page.
    if (url and platform not in ("linkedin", "linkedin_closed")
            and "linkedin.com" in (urlparse(url).netloc or "").lower()):
        platform = "linkedin"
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
