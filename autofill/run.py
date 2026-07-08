"""Autofill orchestrator.

    python -m autofill.run                → fill cycle (ready → filled_review)
    python -m autofill.run submit <id>    → review-gate approved submit
    python -m autofill.run backfill       → one-time ats_platform backfill

Guardrails (always on): AUTOFILL_KILL_SWITCH, DAILY_APPLY_CAP, review-batch
gate (auto-submit needs AUTO_SUBMIT_<platform> AND >= REVIEW_BATCH_MIN clean
approvals). LinkedIn/Workday/other → manual_apply. Indeed → left for the
Tier-2 Claude-in-Chrome session (scheduled_prompts/apply_submit_cycle.md).
"""
import sys

from config import (AUTO_SUBMIT, AUTOFILL_KILL_SWITCH, DAILY_APPLY_CAP,
                    REVIEW_BATCH_MIN)
from database import (count_clean_approvals, count_fills_today, get_queue,
                      get_state, mark_captcha_parked, mark_fill_failed,
                      set_application_status)
from autofill import ats
from autofill.router import backfill_ats_platform, resolve_apply_url

_TIER1 = ("greenhouse", "lever", "ashby")


def _log(msg: str):
    # Windows consoles default to cp1252 — never let logging crash the cycle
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


def run_fill_cycle() -> dict:
    if AUTOFILL_KILL_SWITCH:
        _log("KILL SWITCH is on — doing nothing.")
        return {"halted": "kill_switch"}

    if get_state("autofill_paused", "0") == "1":
        _log("PAUSED from the tracker app — doing nothing until Play.")
        return {"halted": "paused"}

    stats = {"filled": 0, "auto_submitted": 0, "manual": 0, "captcha": 0,
             "failed": 0, "skipped_cap": 0, "indeed_deferred": 0}

    ready = [r for r in get_queue(("ready",)) if r.get("resume_filename")]
    _log(f"{len(ready)} ready application(s) in queue")

    for app in ready:
        done_today = count_fills_today()
        if done_today >= DAILY_APPLY_CAP:
            stats["skipped_cap"] = len(ready) - sum(
                v for k, v in stats.items() if k != "skipped_cap")
            _log(f"daily cap {DAILY_APPLY_CAP} reached — stopping.")
            break

        aid = app["app_id"]
        apply_url, platform = resolve_apply_url(app.get("url"))
        _log(f"#{aid} {app.get('company')} / {app.get('title')} -> {platform}")

        if platform == "indeed":
            stats["indeed_deferred"] += 1  # Tier-2 Claude-in-Chrome handles it
            continue
        if platform not in _TIER1 + ("workday",):
            set_application_status(aid, "manual_apply")
            stats["manual"] += 1
            continue

        set_application_status(aid, "filling")
        if platform == "workday":
            from autofill import workday
            result = workday.fill(app)
        else:
            result = ats.fill(app, apply_url, platform)

        if result.status == "captcha":
            mark_captcha_parked(aid, result.screenshot)
            ats._push_captcha(app)
            stats["captcha"] += 1
            continue
        if result.status == "error":
            mark_fill_failed(aid, result.error)
            _log(f"#{aid} fill failed: {result.error}")
            stats["failed"] += 1
            continue

        ats.store_fill(aid, result)
        stats["filled"] += 1
        _log(f"#{aid} filled_review ({len(result.answers)} answers, "
             f"{len(result.unanswered)} unanswered)")

        # hands-free path: flag on AND validation batch earned
        if AUTO_SUBMIT.get(platform) and \
                count_clean_approvals(platform) >= REVIEW_BATCH_MIN:
            set_application_status(aid, "submitting")
            res = ats.submit(aid)
            if res["ok"]:
                stats["auto_submitted"] += 1
                _log(f"#{aid} auto-submitted: {res['detail']}")
            else:
                _log(f"#{aid} auto-submit fell back to review: {res['detail']}")

    summary = (f"Autofill: {stats['filled']} filled for review, "
               f"{stats['auto_submitted']} auto-submitted, "
               f"{stats['manual']} manual, {stats['captcha']} captcha-parked, "
               f"{stats['failed']} failed"
               + (f", {stats['indeed_deferred']} left for Indeed pass"
                  if stats['indeed_deferred'] else "")
               + (f", {stats['skipped_cap']} over daily cap"
                  if stats['skipped_cap'] else ""))
    _log(summary)
    if any(stats.values()):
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
        res = ats.submit(int(args[1]))
        print(("OK: " if res["ok"] else "FAILED: ") + res["detail"])
        sys.exit(0 if res["ok"] else 1)
    elif args and args[0] == "backfill":
        print(f"backfilled {backfill_ats_platform()} rows")
    else:
        run_fill_cycle()


if __name__ == "__main__":
    main()
