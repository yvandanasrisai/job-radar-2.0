"""Test autofill for one application id."""
import sys
import autofill.browser_bootstrap  # noqa: F401

from database import get_application, set_application_status
from autofill import ats


def main():
    app_id = int(sys.argv[1]) if len(sys.argv) > 1 else 156
    app = get_application(app_id)
    if not app:
        print(f"app #{app_id} not found")
        sys.exit(2)
    if not app.get("resume_filename"):
        print(f"app #{app_id} has no resume - tailor first")
        sys.exit(2)
    print(f"Filling #{app_id} {app.get('company')} / {app.get('title')}")
    set_application_status(app_id, "filling")
    from autofill import orchestrator
    result = orchestrator.apply(app)
    print(f"status={result.status}")
    print(f"error={result.error}")
    print(f"answers={len(result.answers)} unanswered={len(result.unanswered)}")
    if result.status in ("filled", "needs_attention"):
        ats.store_fill(app_id, result)
        print(f"stored as {'filled_review' if result.status=='filled' else 'needs_attention'}")
    elif result.status == "captcha":
        from database import mark_captcha_parked
        mark_captcha_parked(app_id, result.screenshot)
        print("captcha_parked")
    else:
        from database import mark_fill_failed
        from autofill.browser_bootstrap import launch_error_hint
        mark_fill_failed(app_id, launch_error_hint(result.error or "unknown"))
        set_application_status(app_id, "fill_failed")
        print("fill_failed")
    # print the checkpoint trail for diagnosis
    try:
        from database import get_checkpoints
        print("--- checkpoints ---")
        for c in get_checkpoints(app_id):
            print(f"  {c['state']:<9} {c['status']:<8} {c['platform']:<10} {c['detail']}")
    except Exception:
        pass
    sys.exit(0 if result.status == "filled" else 1)


if __name__ == "__main__":
    main()
