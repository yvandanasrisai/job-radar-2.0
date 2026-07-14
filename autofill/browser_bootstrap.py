"""Ensure Playwright Chromium is installed before autofill runs.

CRITICAL: this module sets PLAYWRIGHT_BROWSERS_PATH on import. It must be
imported before `playwright` anywhere in the process (see run.py, ats.py).
"""
import glob
import os
import subprocess
import sys

BROWSERS_PATH = r"C:\JobRadar\autofill\playwright-browsers"

# Set immediately so Playwright driver picks the right browser directory.
os.environ["PLAYWRIGHT_BROWSERS_PATH"] = BROWSERS_PATH


def _chromium_glob() -> str | None:
    patterns = (
        os.path.join(BROWSERS_PATH, "chromium-*", "chrome-win64", "chrome.exe"),
        os.path.join(BROWSERS_PATH, "chromium-*", "chrome-linux", "chrome"),
        os.path.join(BROWSERS_PATH, "chromium-*", "chrome-mac", "Chromium.app",
                     "Contents", "MacOS", "Chromium"),
    )
    for pat in patterns:
        for path in sorted(glob.glob(pat), reverse=True):
            if os.path.isfile(path):
                return path
    return None


def chromium_binary_path() -> str | None:
    """Filesystem check; does not import playwright."""
    return _chromium_glob()


def chromium_installed() -> bool:
    return chromium_binary_path() is not None


def ensure_chromium_installed() -> bool:
    """Install Playwright Chromium if the binary is missing."""
    if chromium_installed():
        return True
    os.makedirs(BROWSERS_PATH, exist_ok=True)
    env = {**os.environ, "PLAYWRIGHT_BROWSERS_PATH": BROWSERS_PATH}
    try:
        r = subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            check=False,
            timeout=600,
            capture_output=True,
            text=True,
            env=env,
        )
        if r.returncode != 0:
            msg = (r.stderr or r.stdout or "")[:500]
            print(f"[browser_bootstrap] playwright install failed (rc={r.returncode}): "
                  f"{msg}", flush=True)
    except Exception as e:
        print(f"[browser_bootstrap] install error: {e}", flush=True)
    return chromium_installed()


def launch_error_hint(err: str) -> str:
    low = (err or "").lower()
    if "executable doesn't exist" in low or "please run the following" in low:
        return (f"Playwright Chromium missing under {BROWSERS_PATH}. "
                "Run setup_autofill.bat or: python -m autofill.doctor --fix")
    if "existing browser session" in low or "profile is already in use" in low:
        return ("Autofill browser profile is locked. Press Stop in the tracker, "
                "close any autofill Chrome window, then retry.")
    return err[:500] if err else "browser launch failed"


def autofill_env() -> dict:
    return {**os.environ, "PLAYWRIGHT_BROWSERS_PATH": BROWSERS_PATH}
