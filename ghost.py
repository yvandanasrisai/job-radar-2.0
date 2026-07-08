"""Ghost-job / repost detection for JobRadar v2 (0 LLM tokens).

Real-world waste: postings that are 45+ days old, reposted monthly, or
evergreen pipelines that never hire. This scores those signals so the queue can
DEPRIORITIZE them — never skip (a ghost-looking job is still worth applying to
if nothing better is around).

Signals (score 0-100):
  +35  same normalized JD text seen before under a different job_id
  +20  source marked the posting as reposted/bumped
  +30  same (company, normalized title) scored 3+ times in the last 60 days
  +15  posting age > 45 days
"""
import hashlib
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from config import DB_PATH

_WS_RE = re.compile(r'[\W_]+')


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize(text: str) -> str:
    return _WS_RE.sub(' ', (text or '').lower()).strip()


def jd_hash(description: str) -> str | None:
    """Stable 16-char hash of the normalized JD text. None if too short to trust."""
    norm = _normalize(description)
    if len(norm) < 200:          # tiny/missing JDs collide too easily
        return None
    return hashlib.md5(norm.encode()).hexdigest()[:16]


def _norm_title(title: str) -> str:
    return _normalize(title)


def ghost_score(job: dict) -> int:
    """Compute 0-100 ghost score AND record this sighting in jd_hashes."""
    score = 0
    company = (job.get("company") or "").lower().strip()
    title_norm = _norm_title(job.get("title") or "")
    h = jd_hash(job.get("description") or "")

    con = sqlite3.connect(DB_PATH)
    try:
        # ── Signal 1: identical JD text seen before (different job_id) ──
        if h:
            row = con.execute(
                "SELECT times_seen FROM jd_hashes WHERE hash=?", (h,)
            ).fetchone()
            if row:
                score += 35
                con.execute(
                    "UPDATE jd_hashes SET last_seen=?, times_seen=times_seen+1 WHERE hash=?",
                    (_now(), h),
                )
            else:
                con.execute(
                    """INSERT INTO jd_hashes (hash, company, title_norm, first_seen,
                                              last_seen, times_seen)
                       VALUES (?,?,?,?,?,1)""",
                    (h, company, title_norm, _now(), _now()),
                )
            con.commit()

        # ── Signal 2: source flagged repost ──
        if job.get("reposted"):
            score += 20

        # ── Signal 3: same company+title scored 3+ times in 60 days ──
        if company and title_norm:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
            n = con.execute(
                """SELECT COUNT(*) FROM scored_jobs
                   WHERE LOWER(company)=? AND scored_at >= ?
                     AND LOWER(REPLACE(REPLACE(title,'-',' '),'/',' ')) LIKE ?""",
                (company, cutoff, f"%{title_norm[:40]}%"),
            ).fetchone()[0]
            if n >= 3:
                score += 30
    finally:
        con.close()

    # ── Signal 4: posting age > 45 days (rare — freshness gate catches most) ──
    posted = job.get("posted_at") or ""
    try:
        clean = re.sub(r'\s*UTC\s*$', '', posted.replace("(scraped)", "").strip())
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(clean, fmt).replace(tzinfo=timezone.utc)
                if (datetime.now(timezone.utc) - dt).days > 45:
                    score += 15
                break
            except ValueError:
                continue
    except Exception:
        pass

    return min(100, score)
