"""JobRadar v2 — manual job intake (spec §W4).

One code path for "I found this myself, queue it now" — used by both the tracker's
Paste-a-Job form and the `APPLY:` email scanner. Paste a URL or raw JD text; we
best-effort fetch the page, create a Manual scored_jobs row (Tier A, scoring
skipped per spec §7), record the ghost hash, and enqueue at priority 999 so it
jumps to the front of the queue.
"""
import hashlib
import html
import re
from datetime import datetime, timezone

import ghost
from database import (
    mark_seen, save_scored_job, enqueue_application, is_seen,
)

_MANUAL_PRIORITY = 999
_URL_RE = re.compile(r"https?://[^\s<>\"')]+")


def clean_jd(text: str) -> str:
    """Turn raw/HTML-escaped JD text into readable plain text.

    Handles the common cases we store: JSON-LD descriptions with HTML entities
    (&lt;strong&gt;), literal HTML tags, and collapsed whitespace. Idempotent.
    """
    if not text:
        return ""
    t = html.unescape(html.unescape(text))     # double-unescape: &amp;lt; -> <
    t = re.sub(r"<\s*(br|/p|/li|/div|/tr)\s*/?>", "\n", t, flags=re.IGNORECASE)
    t = re.sub(r"<[^>]+>", " ", t)             # strip remaining tags
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n\n", t)
    return t.strip()


def _now_scraped() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d") + " (scraped)"


def extract_url(text: str) -> str | None:
    m = _URL_RE.search(text or "")
    return m.group(0) if m else None


def _fetch_page_text(url: str) -> tuple[str, str]:
    """Best-effort (title, body_text) from a job URL. Never raises."""
    try:
        import httpx
        r = httpx.get(url, timeout=15, follow_redirects=True,
                      headers={"User-Agent": "Mozilla/5.0 (JobRadar intake)"})
        html = r.text
    except Exception:
        return "", ""
    title = ""
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    if m:
        title = re.sub(r"\s+", " ", m.group(1)).strip()[:200]
    # crude tag strip
    body = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html,
                  flags=re.IGNORECASE | re.DOTALL)
    body = re.sub(r"<[^>]+>", " ", body)
    body = re.sub(r"&[a-z]+;", " ", body)
    body = re.sub(r"\s+", " ", body).strip()
    return title, body


def _job_id_for(url: str | None, jd_text: str) -> str:
    seed = (url or "") + "|" + (jd_text or "")[:200]
    return "manual-" + hashlib.md5(seed.encode()).hexdigest()[:16]


def intake(url: str | None = None, jd_text: str = "",
           company: str = "", title: str = "") -> dict:
    """Queue a manually-supplied job. Returns {status, job_id, ...}.

    Provide a URL, raw JD text, or both. Company/title are optional overrides;
    when a URL is given we try to fill them from the page.
    """
    url = (url or "").strip() or None
    jd_text = (jd_text or "").strip()

    if not url and not jd_text:
        return {"status": "error", "error": "provide a URL or JD text"}

    fetched_title = ""
    if url and len(jd_text) < 200:
        fetched_title, body = _fetch_page_text(url)
        if body and len(body) > len(jd_text):
            jd_text = body
        if not title and fetched_title:
            title = fetched_title

    title = (title or "Manual entry").strip()[:200]
    company = (company or "").strip()[:120]
    job_id = _job_id_for(url, jd_text)

    if is_seen(job_id):
        return {"status": "duplicate", "job_id": job_id}

    mark_seen(job_id, "Manual", title, company, url or "")

    job = {
        "job_id": job_id, "title": title, "company": company,
        "url": url or "", "description": jd_text, "posted_at": _now_scraped(),
        "source": "Manual",
    }
    ghost_sc = ghost.ghost_score(job)      # records the JD hash, may deprioritize

    save_scored_job(
        job_id=job_id, score=100, title=title, company=company,
        url=url or "", location="", sponsorship="", source="Manual",
        posted_at=job["posted_at"], tier="A", flag=None,
        ghost_score=ghost_sc, description=clean_jd(jd_text)[:1500] or None,
    )

    prio = _MANUAL_PRIORITY - ghost_sc // 2
    app_id = enqueue_application(job_id, priority=prio)
    if app_id is None:
        return {"status": "already_queued", "job_id": job_id}
    return {"status": "queued", "job_id": job_id, "app_id": app_id,
            "priority": prio, "ghost_score": ghost_sc, "title": title}


if __name__ == "__main__":
    import sys, json
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg.startswith("http"):
        print(json.dumps(intake(url=arg), indent=2))
    else:
        print(json.dumps(intake(jd_text=arg), indent=2))
