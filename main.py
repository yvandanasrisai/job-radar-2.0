"""
Job Radar — main pipeline.

Two run modes:
  python main.py            → full run (all sources, every 2 h)
  python main.py --quick    → quick run (LinkedIn + Gmail only, every 15 min)

Task Scheduler should have two tasks:
  JobRadar-Quick  every 15 min  → python main.py --quick
  JobRadar-Full   every 2 h     → python main.py
"""
import re as _re
import sys
import traceback
from datetime import datetime, timezone, timedelta

from config import SCORE_THRESHOLD, LOG_FILE
from database import (
    init_db, is_seen, mark_seen, save_scored_job,
    mark_notified, get_unnotified_scored_jobs, get_flagged_jobs, rebuild_excel,
    enqueue_application, prune_old_scored_jobs,
)
from fetchers import (
    fetch_greenhouse_jobs, fetch_lever_jobs, fetch_ashby_jobs,
    fetch_rss_jobs, fetch_gmail_jobs,
    fetch_linkedin_jobs, fetch_workday_jobs,
)
from scorer import (
    score_job, is_usa_job, load_blocked_companies,
    _hours_ago_from_text, _hours_from_posted_at,
)
from resume_scorer import best_resume_for_job
from notifier import send_job_alert
import filters
import ghost
import priority
from autofill.router import ats_platform_for

_48H = timedelta(hours=48)
_QUICK_MODE = "--quick" in sys.argv

# Tier routing (spec §1). Uses the deterministic v1 score until Phase 2 adds a
# Haiku fit score. Priority-employer jobs are always Tier A regardless of score.
_TIER_A_SCORE = 85
_TIER_B_SCORE = 70    # below this (but >= SCORE_THRESHOLD) => flag "low_fit"

# Apply strategy (user requirement): queue only jobs posted <= 24h ago;
# <1h + good score jumps the line. Speed-to-apply is the whole point.
_QUEUE_MAX_AGE_H = 24.0
_HOT_AGE_H = 1.0
_JD_TRIM = 6000     # chars of JD stored for queued jobs — must reach past the
                    # "about the company" intro so qualifications survive


def _assign_tier(score: int, is_priority: bool) -> tuple[str | None, str | None]:
    """Return (tier, flag) for a scored, unflagged survivor."""
    if is_priority or score >= _TIER_A_SCORE:
        return "A", None
    if score >= _TIER_B_SCORE:
        return "B", None
    return None, "low_fit"


def _hours_ago(job: dict) -> float | None:
    """Best-effort posting age in hours (LinkedIn relative text > posted_at)."""
    h = _hours_ago_from_text(job.get("posted_ago"))
    if h is None:
        h = _hours_from_posted_at(job.get("posted_at"))
    return h


def _location_rank(location: str) -> int:
    """Which location to keep when the same role is posted to many cities:
    user's state (TX) first, then Remote, then anything else."""
    loc = (location or "").lower()
    if "tx" in loc.split(",")[-1] or "texas" in loc or "plano" in loc \
            or "dallas" in loc or "austin" in loc or "houston" in loc:
        return 0
    if "remote" in loc or "united states" in loc.strip().lower():
        return 1
    return 2


def _collapse_multi_location(jobs: list[dict]) -> tuple[list[dict], int]:
    """Same company+title posted to N locations = ONE application. Keep the
    best-located representative; drop siblings entirely (never scraped again
    this run; per-run only — cross-run repeats are caught by seen/ghost)."""
    import ghost as _ghost
    best: dict[tuple, dict] = {}
    order: list[tuple] = []
    singles: list[dict] = []
    for j in jobs:
        company = (j.get("company") or "").strip()
        title = (j.get("title") or "").strip()
        if not company or not title:
            singles.append(j)      # can't key it — pass through
            continue
        key = (_ghost._normalize(company), _ghost._norm_title(title))
        if key not in best:
            best[key] = j
            order.append(key)
        else:
            if _location_rank(j.get("location", "")) < \
                    _location_rank(best[key].get("location", "")):
                best[key] = j
    kept = singles + [best[k] for k in order]
    return kept, len(jobs) - len(kept)


def _queue_priority(score: int, hours: float | None, is_priority: bool,
                    ghost_sc: int) -> int:
    p = score
    if hours is not None and hours < _HOT_AGE_H:
        p += 50                       # <1h posting: front of the line
    if is_priority:
        p += 30
    p -= ghost_sc // 2                # ghosts sink, never dropped
    return p


def log(msg: str):
    line = f"[{datetime.now(timezone.utc).isoformat()}] {msg}"
    try:
        print(line)
    except UnicodeEncodeError:
        print(line.encode("ascii", errors="replace").decode("ascii"))
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def _is_fresh(posted_at: str | None) -> bool:
    """
    Returns True when the job is recent enough to email.
      - No date / "(scraped)" label  → True  (benefit of doubt)
      - API-provided date < 48 h     → True
      - API-provided date >= 48 h    → False
    """
    if not posted_at:
        return True
    if "(scraped)" in posted_at:
        return True

    now   = datetime.now(timezone.utc)
    clean = _re.sub(r"\s*UTC\s*$", "", posted_at.strip(), flags=_re.IGNORECASE).strip()

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(clean, fmt).replace(tzinfo=timezone.utc)
            return (now - dt) < _48H
        except ValueError:
            continue

    try:
        dt = datetime.fromisoformat(posted_at.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (now - dt) < _48H
    except Exception:
        pass

    return True   # unparseable → include (benefit of doubt)


def main():
    mode = "QUICK" if _QUICK_MODE else "FULL"
    log(f"=== Job Radar run START ({mode}) ===")
    init_db()
    load_blocked_companies()

    # ── Gmail signals (W4 APPLY: intake + W7 outcome capture), every run ──────
    try:
        import gmail_signals
        q = gmail_signals.scan_apply_emails()
        if q:
            log(f"APPLY: emails queued {q} manual job(s)")
        oc = gmail_signals.scan_outcome_emails()
        if oc:
            log(f"Outcome emails matched {oc} application(s)")
    except Exception:
        log(f"Gmail signals FAILED:\n{traceback.format_exc()}")

    # ── Fetch ─────────────────────────────────────────────────────────────
    all_jobs: list[dict] = []

    if _QUICK_MODE:
        # W8: single cheap-GET ATS APIs join the 15-min run so major sources
        # (LinkedIn + Greenhouse/Lever/Ashby + Gmail alerts) all detect <=15 min.
        # seen_jobs dedup prevents the full run from reprocessing them.
        fetchers = [
            ("LinkedIn",    lambda: fetch_linkedin_jobs(quick=True)),
            ("Greenhouse",  fetch_greenhouse_jobs),
            ("Lever",       fetch_lever_jobs),
            ("Ashby",       fetch_ashby_jobs),
            ("Gmail",       fetch_gmail_jobs),
        ]
    else:
        fetchers = [
            ("Greenhouse",  fetch_greenhouse_jobs),
            ("Lever",       fetch_lever_jobs),
            ("Ashby",       fetch_ashby_jobs),
            ("RSS",         fetch_rss_jobs),
            ("Gmail",       fetch_gmail_jobs),
            ("LinkedIn",    lambda: fetch_linkedin_jobs(quick=False)),
            ("Workday",     fetch_workday_jobs),
            # BuiltIn removed — api.builtin.com/jobs returns 404 on every query
            # (endpoint retired). Was contributing 0 jobs and only errors.
        ]

    for name, fetcher in fetchers:
        try:
            jobs = fetcher()
            log(f"{name}: {len(jobs)} jobs")
            all_jobs.extend(jobs)
        except Exception:
            log(f"{name} FAILED: {traceback.format_exc()}")

    log(f"Total fetched: {len(all_jobs)}")

    # ── Multi-location collapse: the same company+title posted to N cities is
    # ONE application — keep a single representative (prefer TX → Remote →
    # first seen) and drop siblings BEFORE mark_seen so they never requeue. ──
    all_jobs, n_collapsed = _collapse_multi_location(all_jobs)
    if n_collapsed:
        log(f"Collapsed {n_collapsed} duplicate multi-location postings")

    # ── Process ────────────────────────────────────────────────────────────
    new_count = skipped_intl = skipped_old = skipped_agency = scored_count = 0
    flagged_count = queued_count = 0

    for job in all_jobs:
        job_id = job.get("job_id", "")
        if not job_id:
            continue
        if is_seen(job_id):
            continue

        mark_seen(job_id, job.get("source", ""), job.get("title", ""),
                  job.get("company", ""), job.get("url", ""))
        new_count += 1

        if not is_usa_job(job):
            skipped_intl += 1
            continue

        posted_at = job.get("posted_at")
        if not posted_at:
            posted_at = datetime.now(timezone.utc).strftime("%Y-%m-%d") + " (scraped)"

        if not _is_fresh(posted_at):
            skipped_old += 1
            continue

        try:
            company    = job.get("company", "")
            is_priority = priority.is_priority_employer(company)

            # ── Hard filters (spec §3): flagged jobs go to the tracker with
            # their flag for auditability, but are never applied/alerted. We only
            # persist flags for on-target titles to keep the audit view useful. ──
            flag = filters.hard_filter(job)
            if flag:
                if filters.is_relevant_title(job.get("title", "")):
                    save_scored_job(
                        job_id            = job_id,
                        score             = 0,
                        title             = job.get("title", ""),
                        company           = company,
                        url               = job.get("url", ""),
                        location          = job.get("location", ""),
                        sponsorship       = "No sponsorship" if flag == "no_sponsor" else "",
                        source            = job.get("source", ""),
                        posted_at         = posted_at,
                        flag              = flag,
                        priority_employer = int(is_priority),
                    )
                    flagged_count += 1
                continue

            result = score_job(job)
            score  = result["score"]

            if "staffing/recruiting" in result.get("notes", ""):
                skipped_agency += 1
                continue

            if score >= SCORE_THRESHOLD:
                desc = job.get("description") or ""
                easy = 1 if ("easy apply" in desc.lower() or "quick apply" in desc.lower()) else 0

                resume_result = best_resume_for_job(desc)
                best_resume   = resume_result.get("name", "")
                ats_score     = resume_result.get("score", 0)

                tier, low_flag = _assign_tier(score, is_priority)
                ghost_sc = ghost.ghost_score(job)
                hours    = _hours_ago(job)

                # Queue rule: tier A/B, unflagged, posted <= 24h. JD text is
                # persisted (trimmed) only for queued jobs to keep the DB lean.
                queue_it = (
                    tier in ("A", "B")
                    and low_flag is None
                    and hours is not None and hours <= _QUEUE_MAX_AGE_H
                )
                # Alert-email jobs (LinkedIn/Indeed) often arrive with a thin or
                # missing JD (rate-limited enrichment) → they score low and get
                # starved. Rescue them: if the title is squarely in the target
                # role family, queue even at low_fit tier (source-scoped).
                src = (job.get("source") or "").lower()
                if (not queue_it and src in ("linkedin", "indeed", "gmail")
                        and scorer.is_role_family(job.get("title", ""))
                        and not scorer.is_off_family_engineer(job.get("title", ""))
                        and low_flag == "low_fit"
                        and (hours is None or hours <= _QUEUE_MAX_AGE_H)):
                    queue_it = True
                    tier = tier or "B"

                save_scored_job(
                    job_id            = job_id,
                    score             = score,
                    title             = job.get("title", ""),
                    company           = company,
                    url               = job.get("url", ""),
                    location          = job.get("location", ""),
                    sponsorship       = result["sponsorship"],
                    source            = job.get("source", ""),
                    posted_at         = posted_at,
                    best_resume       = best_resume,
                    ats_score         = ats_score,
                    easy_apply        = easy,
                    yoe_flag          = result.get("yoe_flag", ""),
                    reposted          = int(result.get("reposted", False)),
                    tier              = tier,
                    flag              = low_flag,
                    priority_employer = int(is_priority),
                    ats_platform      = ats_platform_for(job.get("url", "")),
                    ghost_score       = ghost_sc,
                    description       = desc[:_JD_TRIM] if queue_it else None,
                )
                scored_count += 1

                if queue_it:
                    prio = _queue_priority(score, hours, is_priority, ghost_sc)
                    if enqueue_application(job_id, priority=prio) is not None:
                        queued_count += 1
        except Exception:
            log(f"Error processing {job_id}:\n{traceback.format_exc()}")

    log(
        f"New: {new_count} | Intl: {skipped_intl} | Old: {skipped_old} | "
        f"Agency: {skipped_agency} | Flagged: {flagged_count} | "
        f"Score>={SCORE_THRESHOLD}: {scored_count} | Queued: {queued_count}"
    )

    # ── Push: new jobs hit the queue this run (spec W6 ntfy) ─────────────────
    if queued_count:
        try:
            from notify_push import push
            push(f"{queued_count} new job(s) queued to apply "
                 f"({scored_count} scored this run)",
                 title="JobRadar queue", tags="fire")
        except Exception:
            pass

    # ── Notify ─────────────────────────────────────────────────────────────
    to_notify = get_unnotified_scored_jobs()
    if to_notify:
        try:
            send_job_alert(to_notify, flagged=get_flagged_jobs(since_hours=24))
            for j in to_notify:
                mark_notified(j["job_id"])
            log(f"Alert sent for {len(to_notify)} jobs")
        except Exception:
            log(f"Notification FAILED:\n{traceback.format_exc()}")
    else:
        log("No new high-score jobs to notify")

    try:
        rebuild_excel()
    except Exception:
        log(f"Excel rebuild FAILED:\n{traceback.format_exc()}")

    # ── Data hygiene: prune never-queued low-score history (full runs only) ──
    if not _QUICK_MODE:
        try:
            pruned = prune_old_scored_jobs(days=30)
            if pruned:
                log(f"Pruned {pruned} stale scored_jobs rows (>30d, never queued)")
        except Exception:
            log(f"Prune FAILED:\n{traceback.format_exc()}")

    log("=== Job Radar run COMPLETE ===\n")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        msg = f"FATAL ERROR:\n{traceback.format_exc()}"
        print(msg, file=sys.stderr)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now(timezone.utc).isoformat()}] {msg}\n")
        sys.exit(1)
