"""SiteAnalyzer agent — detect the ATS platform from the LIVE page.

URL host mapping (router.ats_platform_for) is the first signal, but after
LinkedIn hops, tracker redirects, and iframe embeds the host is often wrong or
generic. This inspects the actual DOM so the orchestrator routes correctly and
custom portals (iCIMS / SuccessFactors / Oracle) stop collapsing to "generic".
"""
import os

from autofill.router import ats_platform_for

_DEBUG = os.getenv("AUTOFILL_DEBUG", "").strip().lower() in (
    "1", "true", "yes", "on")

# canonical platform keys the orchestrator/fillers understand
KNOWN = ("greenhouse", "lever", "ashby", "workday",
         "icims", "successfactors", "oracle", "generic")

# host substring → platform (extends router's map with the custom portals)
_HOST_EXTRA = [
    ("greenhouse.io", "greenhouse"),
    ("lever.co", "lever"),
    ("ashbyhq.com", "ashby"),
    ("myworkdayjobs.com", "workday"),
    ("myworkdaysite.com", "workday"),
    ("icims.com", "icims"),
    ("successfactors.com", "successfactors"),
    ("successfactors.eu", "successfactors"),
    ("oraclecloud.com", "oracle"),
    ("taleo.net", "oracle"),
]

# DOM probes (selector, platform). Order = most specific first.
_DOM_PROBES = [
    ("[data-automation-id='jobPostingHeader'], [data-automation-id]", "workday"),
    ("#application-form, #application_form, [action*='greenhouse']", "greenhouse"),
    ("div.application-form, form[action*='lever'], .postings-btn", "lever"),
    ("[class*='ashby'], [data-highlight-id], .ashby-application-form-container", "ashby"),
    ("[id*='icims'], iframe[src*='icims']", "icims"),
    (".careerSiteBody, [id*='careersection'], iframe[src*='careersection']",
     "successfactors"),
    ("[id*='oracle'], iframe[src*='oraclecloud']", "oracle"),
]


def _host(page) -> str:
    from urllib.parse import urlparse
    try:
        return (urlparse(page.url).netloc or "").lower()
    except Exception:
        return ""


def detect_platform(page) -> tuple[str, str]:
    """Return (platform, how) where how ∈ {host, dom, router-fallback}."""
    host = _host(page)
    for sub, plat in _HOST_EXTRA:
        if sub in host:
            _dbg(f"host match {sub} -> {plat}")
            return plat, "host"

    # walk top document + same-origin iframes for ATS markers
    for sel, plat in _DOM_PROBES:
        try:
            if page.locator(sel).count() > 0:
                _dbg(f"dom match {sel!r} -> {plat}")
                return plat, "dom"
        except Exception:
            continue
    for fr in _iter_frames(page):
        u = (getattr(fr, "url", "") or "").lower()
        for sub, plat in _HOST_EXTRA:
            if sub in u:
                _dbg(f"iframe host {sub} -> {plat}")
                return plat, "dom"

    # fall back to router's URL classification, normalising "other"→"generic"
    plat = ats_platform_for(page.url)
    if plat == "other" or plat not in KNOWN:
        plat = "generic"
    _dbg(f"router fallback -> {plat}")
    return plat, "router-fallback"


def _iter_frames(page):
    try:
        return page.frames
    except Exception:
        return []


def has_application_form(page) -> bool:
    """Rough check: a fillable form is present (file input or >=3 fields)."""
    try:
        if page.locator("input[type=file]").count():
            return True
        return page.locator(
            "input[type=text]:visible, textarea:visible, select:visible, "
            "input[type=email]:visible, input[role=combobox]:visible"
        ).count() >= 3
    except Exception:
        return False


def _dbg(msg: str):
    if _DEBUG:
        try:
            print(f"[analyze] {msg}", flush=True)
        except Exception:
            pass
