"""One-time manual login helper.

Opens the persistent autofill browser profile HEADED at a portal so the user
can log in / create an account / solve a captcha ONCE. Cookies persist in the
profile, so subsequent automated fills reuse the session and skip the wall.

Usage:
    python -m autofill.login_helper <url>       open a specific portal URL
    python -m autofill.login_helper <app_id>    open that application's apply URL
    python -m autofill.login_helper             open a blank page (navigate manually)

The browser stays open until you close its window. Takes the browser lock, so
run it while the pipeline is idle/paused.
"""
import sys

import autofill.browser_bootstrap  # noqa: F401
from playwright.sync_api import sync_playwright


def open_for_login(target: str = "") -> None:
    from autofill.ats import _launch, _NAV_TIMEOUT_MS
    from autofill.browser_lock import acquire_browser

    url = target
    if target.isdigit():
        from database import get_application
        app = get_application(int(target)) or {}
        url = app.get("apply_url") or app.get("url") or ""
        if not url:
            print(f"app #{target} has no URL")
            return
        print(f"#{target} {app.get('company')} → {url[:90]}")

    import os
    os.environ["AUTOFILL_HEADLESS"] = "0"  # force headed regardless of .env

    with acquire_browser():
        with sync_playwright() as p:
            ctx = _launch(p)
            try:
                page = ctx.new_page()
                if url:
                    try:
                        page.goto(url, timeout=_NAV_TIMEOUT_MS,
                                  wait_until="domcontentloaded")
                    except Exception as e:
                        print(f"navigation issue (browser still open): {e}")
                print("\n>>> Log in / create the account / solve the captcha "
                      "in the browser window.")
                print(">>> When done, CLOSE the browser window — cookies are "
                      "saved automatically. Then requeue the job in the tracker.\n")
                # block until the user closes the window
                try:
                    page.wait_for_event("close", timeout=0)
                except Exception:
                    pass
                # wait until every page is gone (user closed the window)
                try:
                    while ctx.pages:
                        ctx.pages[0].wait_for_event("close", timeout=0)
                except Exception:
                    pass
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
    print("Session saved. Requeue the job for autofill.")


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else ""
    open_for_login(target)


if __name__ == "__main__":
    main()
