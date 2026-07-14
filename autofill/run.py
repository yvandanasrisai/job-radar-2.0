"""Autofill orchestrator.

    python -m autofill.run                → fill cycle (ready → filled_review)
    python -m autofill.run pipeline       → queued/ready: exists check → tailor → fill
    python -m autofill.run submit <id>    → review-gate approved submit
    python -m autofill.run backfill       → one-time ats_platform backfill
"""
import autofill.browser_bootstrap  # noqa: F401 - PLAYWRIGHT_BROWSERS_PATH first

import sys
from urllib.parse import urlparse

from config import (AUTO_SUBMIT, AUTOFILL_KILL_SWITCH, DAILY_APPLY_CAP,
                    FULL_AUTO_SUBMIT_DEFAULT as _FULL_AUTO_DEFAULT,
                    RESOLVE_MAX_ATTEMPTS, REVIEW_BATCH_MIN)
from database import (bump_resolve_attempt, clear_resolved_apply,
                      count_clean_approvals, count_fills_today,
                      get_application, get_queue, get_state,
                      mark_captcha_parked, mark_fill_failed,
                      repair_poisoned_apply_cache, set_application_status,
                      set_resolved_apply, skip_application)
from autofill import ats
from autofill.control import (clear_process_registration, is_paused,
                              register_current_process)
from autofill.router import (ats_platform_for, backfill_ats_platform,
                             resolve_apply_url)
from queue_order import DEFAULT_SORT, SORT_STATE_KEY, sort_queue

_TIER1 = ("greenhouse", "lever", "ashby")
_FILLABLE = _TIER1 + ("workday", "other")


def _log(msg: str):
    try:
        print(f"[autofill] {msg}", flush=True)
    except UnicodeEncodeError:
        print(f"[autofill] {msg}".encode("ascii", "replace").decode(), flush=True)


def _push(msg: str, title: str = "JobRadar autofill", priority: str = "default"):
    try:
        from notify_push import push
        push(msg, title=title, priority=priority)
    except Exception:
        pass


def _check_paused(stage: str = "") -> bool:
    if is_paused():
        tag = f" at {stage}" if stage else ""
        _log(f"PAUSED{tag} — stopping pipeline.")
        return True
    return False



def _is_linkedin_url(url: str | None) -> bool:
    try:
        return "linkedin.com" in (urlparse(url or "").netloc or "").lower()
    except Exception:
        return False


def _resolve_app(app: dict, li_cache: dict) -> tuple[str, str, bool]:
    """Returns (apply_url, platform, should_continue). False → already handled."""
    aid = app["app_id"]
    cached_url = app.get("apply_url")
    cached_platform = app.get("apply_platform")
    if cached_url and cached_platform:
        if _is_linkedin_url(cached_url):
            # poisoned cache (resolver bug scanned the wrong page) — a
            # linkedin.com URL is never a fillable destination; re-resolve.
            clear_resolved_apply(aid)
            _log(f"#{aid} cleared poisoned linkedin.com apply cache")
        else:
            return cached_url, cached_platform, True

    src = app.get("url")
    apply_url, platform = resolve_apply_url(src, li_cache=li_cache)

    if platform == "linkedin_closed":
        skip_application(aid, "LinkedIn posting closed or unavailable")
        _log(f"#{aid} skipped — posting no longer available")
        return "", platform, False

    if platform != "linkedin" and not _is_linkedin_url(apply_url):
        set_resolved_apply(aid, apply_url, platform)
        _log(f"#{aid} resolved + cached -> {platform}")
        return apply_url, platform, True

    attempts = bump_resolve_attempt(aid)
    _log(f"#{aid} LinkedIn resolution failed (attempt {attempts}/"
         f"{RESOLVE_MAX_ATTEMPTS})")
    if attempts < RESOLVE_MAX_ATTEMPTS:
        return "", platform, False
    set_application_status(aid, "manual_apply")
    _log(f"#{aid} -> manual_apply after {attempts} failed resolves")
    return "", platform, False


def _fill_one(app: dict, apply_url: str, platform: str, stats: dict) -> bool:
    aid = app["app_id"]
    src = app.get("url") or ""
    is_linkedin = ats_platform_for(src) == "linkedin"

    if platform == "indeed":
        stats["indeed_deferred"] += 1
        return True
    if platform == "linkedin" and not is_linkedin:
        stats["manual"] += 1
        return True
    if not is_linkedin and platform not in _FILLABLE:
        set_application_status(aid, "manual_apply")
        stats["manual"] += 1
        return True
    if not is_linkedin and _is_linkedin_url(apply_url):
        clear_resolved_apply(aid)
        _log(f"#{aid} apply_url still points at linkedin.com — "
             "cleared cache, will re-resolve next cycle")
        stats["manual"] += 1
        return True

    set_application_status(aid, "filling")
    # Orchestrated end-to-end fill: ANALYZE→NAVIGATE→AUTH→FILL→VALIDATE→REVIEW,
    # with a checkpoint logged per state. Handles LinkedIn hop, Workday wizard,
    # and direct ATS URLs internally.
    if apply_url and not is_linkedin:
        app = dict(app)
        app["apply_url"] = apply_url
    from autofill import orchestrator
    result = orchestrator.apply(app)

    if _check_paused("fill"):
        set_application_status(aid, "ready")
        return False

    if result.status == "needs_attention":
        ats.store_fill(aid, result)
        stats["needs_attention"] = stats.get("needs_attention", 0) + 1
        n_err = len(result.validation_errors or [])
        _log(f"#{aid} needs_attention ({n_err} validation issue(s), "
             f"{len(result.unanswered)} unanswered)")
        reason = (result.error or "validation issues")[:120]
        _push(f"{app.get('company')} — {app.get('title')}: needs you. "
              f"{reason}. Open the tracker; if it's a login wall use "
              f"'Open browser to log in' then Requeue.",
              title="JobRadar — needs attention", priority="high")
        return True
    if result.status == "captcha":
        mark_captcha_parked(aid, result.screenshot)
        ats._push_captcha(app)
        stats["captcha"] += 1
        return True
    if result.status == "error":
        err = result.error or "unknown"
        if "Easy Apply" in err:
            set_application_status(aid, "manual_apply")
            stats["manual"] += 1
        elif "posting closed" in err.lower():
            skip_application(aid, err)
            stats["skipped_closed"] += 1
        else:
            from autofill.browser_bootstrap import launch_error_hint
            err = launch_error_hint(result.error or "unknown")
            mark_fill_failed(aid, err)
            _log(f"#{aid} fill failed: {err}")
            if "playwright" in err.lower() or "chromium" in err.lower():
                _push(err, title="JobRadar autofill setup", priority="urgent")
            stats["failed"] += 1
        return True

    ats.store_fill(aid, result)
    stats["filled"] += 1
    _log(f"#{aid} filled_review ({len(result.answers)} answers, "
         f"{len(result.unanswered)} unanswered)")

    # FULL AUTO MODE (user-enabled toggle): clean reviewer report → submit
    # with no human approval. Anything not clean stays parked for review.
    report = getattr(result, "review_report", None) or {}
    full_auto = get_state("full_auto_submit",
                          "1" if _FULL_AUTO_DEFAULT else "0") == "1"
    earned = (AUTO_SUBMIT.get(platform)
              and count_clean_approvals(platform) >= REVIEW_BATCH_MIN)
    if (full_auto and report.get("clean")) or earned:
        mode = "full-auto" if full_auto else "earned"
        set_application_status(aid, "submitting")
        res = ats.submit(aid)
        if res["ok"]:
            stats["auto_submitted"] += 1
            _log(f"#{aid} auto-submitted ({mode}): {res['detail']}")
            _push(f"Submitted: {app.get('company')} — {app.get('title')} "
                  f"({mode} mode)", title="JobRadar — application submitted")
        else:
            _log(f"#{aid} auto-submit fell back to review: {res['detail']}")
    return True


def run_fill_cycle(*, pipeline: bool = False) -> dict:
    if AUTOFILL_KILL_SWITCH:
        _log("KILL SWITCH is on — doing nothing.")
        return {"halted": "kill_switch"}

    if _check_paused("startup"):
        return {"halted": "paused"}

    repaired = repair_poisoned_apply_cache()
    if any(repaired.values()):
        _log(f"cache repair: {repaired}")

    stats = {"filled": 0, "auto_submitted": 0, "manual": 0, "captcha": 0,
             "failed": 0, "skipped_cap": 0, "indeed_deferred": 0,
             "skipped_closed": 0, "tailored": 0, "tailor_skipped": 0,
             "needs_attention": 0,
             "halted": None}

    statuses = ("queued", "ready") if pipeline else ("ready",)

    def _pending() -> list:
        """Live view of the queue in the user's pinned apply order — re-read
        every iteration so pause→reorder/clear/skip in the tracker takes
        effect immediately, not on the next cycle."""
        rows = get_queue(statuses)
        if not pipeline:
            rows = [r for r in rows if r.get("resume_filename")]
        mode = get_state(SORT_STATE_KEY, DEFAULT_SORT) or DEFAULT_SORT
        return sort_queue(rows, mode)

    sort_mode = get_state(SORT_STATE_KEY, DEFAULT_SORT) or DEFAULT_SORT
    candidates = _pending()
    _log(f"{len(candidates)} application(s) to process"
         + (" (pipeline)" if pipeline else "")
         + f" — queue order: {sort_mode}")

    if _check_paused("before job loop"):
        stats["halted"] = "paused"
        return stats

    attempted: set[int] = set()
    while True:
        if _check_paused("job loop"):
            stats["halted"] = "paused"
            break

        pending = [r for r in _pending() if r["app_id"] not in attempted]
        if not pending:
            break
        mode_now = get_state(SORT_STATE_KEY, DEFAULT_SORT) or DEFAULT_SORT
        if mode_now != sort_mode:
            _log(f"queue order changed: {sort_mode} -> {mode_now}")
            sort_mode = mode_now

        if count_fills_today() >= DAILY_APPLY_CAP:
            stats["skipped_cap"] = len(pending)
            _log(f"daily cap {DAILY_APPLY_CAP} reached — stopping.")
            break

        app = pending[0]
        aid = app["app_id"]
        attempted.add(aid)

        if pipeline and not app.get("resume_filename"):
            if _check_paused("before tailor"):
                stats["halted"] = "paused"
                break
            _log(f"#{aid} tailoring resume…")
            set_application_status(aid, "tailoring")
            try:
                from tailor import tailor_for
                # Library reuse first (0 tokens); API rewrite when library misses.
                tr = tailor_for(aid, interactive=False)
                if tr.get("status") == "needs_rewrite":
                    _log(f"#{aid} library miss — interactive rewrite…")
                    tr = tailor_for(aid, interactive=True)
            except Exception as e:
                err = str(e)
                if "credit balance" in err.lower() or "invalid_request_error" in err.lower():
                    set_application_status(aid, "needs_rewrite",
                                           error=f"API credits exhausted: {err[:200]}")
                    _log(f"#{aid} parked needs_rewrite (API credits)")
                    _push("Anthropic API credits exhausted — resume tailoring "
                          "parked. Top up billing or attach a custom resume.",
                          title="JobRadar — API credits", priority="urgent")
                else:
                    mark_fill_failed(aid, f"tailor error: {err[:300]}")
                stats["tailor_skipped"] += 1
                continue
            if _check_paused("after tailor"):
                set_application_status(aid, "queued")
                stats["halted"] = "paused"
                break
            if tr.get("status") != "ready":
                _log(f"#{aid} tailor -> {tr.get('status')} ({tr.get('path', '')})")
                stats["tailor_skipped"] += 1
                continue
            stats["tailored"] += 1
            app = get_application(aid) or app

        if not app.get("resume_filename"):
            continue

        is_linkedin = ats_platform_for(app.get("url")) == "linkedin"
        if is_linkedin:
            apply_url, platform = "", "other"
            ok = True
        else:
            apply_url, platform, ok = _resolve_app(app, {})
        if not ok:
            if platform == "linkedin_closed":
                stats["skipped_closed"] += 1
            continue

        _log(f"#{aid} {app.get('company')} / {app.get('title')} -> {platform}"
             + (" (cached)" if app.get("apply_url") else ""))

        if not _fill_one(app, apply_url, platform, stats):
            stats["halted"] = "paused"
            break

    summary = (f"Autofill: {stats['filled']} filled for review, "
               f"{stats.get('needs_attention', 0)} needs attention, "
               f"{stats['auto_submitted']} auto-submitted, "
               f"{stats['manual']} manual, {stats['captcha']} captcha-parked, "
               f"{stats['failed']} failed"
               + (f", {stats['tailored']} tailored" if stats['tailored'] else "")
               + (f", {stats['tailor_skipped']} tailor skipped"
                  if stats.get('tailor_skipped') else "")
               + (f", {stats['indeed_deferred']} Indeed deferred"
                  if stats['indeed_deferred'] else "")
               + (f", {stats['skipped_cap']} over daily cap"
                  if stats['skipped_cap'] else "")
               + (f", {stats['skipped_closed']} closed skipped"
                  if stats['skipped_closed'] else "")
               + (", PAUSED" if stats.get("halted") == "paused" else ""))
    _log(summary)
    if any(v for k, v in stats.items() if v and k != "halted"):
        _push(summary)
    return stats


def main():
    args = sys.argv[1:]
    if args and args[0] == "submit":
        if len(args) < 2 or not args[1].isdigit():
            print("usage: python -m autofill.run submit <app_id>")
            sys.exit(2)
        if AUTOFILL_KILL_SWITCH:
            print("KILL SWITCH is on — refusing to submit.")
            sys.exit(1)
        aid = int(args[1])
        try:
            from database import set_submit_started
            set_submit_started(aid)
        except Exception:
            pass
        res = ats.submit(aid)
        print(("OK: " if res["ok"] else "FAILED: ") + res["detail"])
        sys.exit(0 if res["ok"] else 1)
    elif args and args[0] == "backfill":
        print(f"backfilled {backfill_ats_platform()} rows")
    else:
        register_current_process()
        try:
            if args and args[0] == "pipeline":
                run_fill_cycle(pipeline=True)
            else:
                run_fill_cycle()
        finally:
            clear_process_registration()


if __name__ == "__main__":
    main()
