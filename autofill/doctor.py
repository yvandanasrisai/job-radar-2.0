"""Autofill health check and one-time setup.

    python -m autofill.doctor          ? report
    python -m autofill.doctor --fix    ? install Chromium if missing + report
    python -m autofill.doctor --test   ? launch browser smoke test
"""
import argparse
import os
import sys

import autofill.browser_bootstrap as bb


def _check_python():
    return {"ok": True, "detail": sys.executable}


def _check_browsers_path():
    path = bb.BROWSERS_PATH
    exists = os.path.isdir(path)
    return {"ok": exists, "detail": path}


def _check_chromium_binary():
    exe = bb.chromium_binary_path()
    return {"ok": bool(exe), "detail": exe or "not found"}


def _check_playwright_import():
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
        return {"ok": True, "detail": "playwright import OK"}
    except Exception as e:
        return {"ok": False, "detail": str(e)}


def _check_browser_launch():
    try:
        from playwright.sync_api import sync_playwright
        from autofill.ats import _launch, BROWSER_PROFILE_DIR
        with sync_playwright() as p:
            ctx = _launch(p)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("about:blank", timeout=15_000)
            ctx.close()
        return {"ok": True, "detail": f"launch OK (profile={BROWSER_PROFILE_DIR})"}
    except Exception as e:
        return {"ok": False, "detail": str(e)[:400]}


def run_checks(*, do_fix: bool = False, do_test: bool = False) -> int:
    if do_fix:
        ok = bb.ensure_chromium_installed()
        print(f"[fix] ensure_chromium_installed -> {ok}")

    checks = [
        ("Python", _check_python()),
        ("PLAYWRIGHT_BROWSERS_PATH", _check_browsers_path()),
        ("Chromium binary", _check_chromium_binary()),
        ("Playwright import", _check_playwright_import()),
    ]
    if do_test:
        checks.append(("Browser launch", _check_browser_launch()))

    failed = 0
    print(f"PLAYWRIGHT_BROWSERS_PATH={os.environ.get('PLAYWRIGHT_BROWSERS_PATH')}")
    for name, result in checks:
        mark = "OK" if result["ok"] else "FAIL"
        if not result["ok"]:
            failed += 1
        print(f"  [{mark}] {name}: {result['detail']}")

    if failed:
        print("\nRun: python -m autofill.doctor --fix --test")
        return 1
    print("\nAutofill browser stack is ready.")
    return 0


def main():
    ap = argparse.ArgumentParser(description="JobRadar autofill doctor")
    ap.add_argument("--fix", action="store_true", help="install Chromium if missing")
    ap.add_argument("--test", action="store_true", help="smoke-test browser launch")
    args = ap.parse_args()
    sys.exit(run_checks(do_fix=args.fix, do_test=args.test or args.fix))


if __name__ == "__main__":
    main()
