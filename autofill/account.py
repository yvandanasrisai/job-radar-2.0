"""Generic employer-portal sign-in / account creation.

Used before ATS fill when a posting requires an account (Amazon, Workday
tenants, etc.). Tries sign-in first; creates an account if needed.
"""
import os
import re
import time


_SIGN_IN_MARKERS = ("sign in", "log in", "sign-in", "log-in")
_CREATE_MARKERS = ("create account", "create an account", "register",
                   "sign up", "new user")
_AUTH_MARKERS = _SIGN_IN_MARKERS + _CREATE_MARKERS

_EMAIL_SELECTORS = (
    "input[type=email]:visible",
    "input[name=email]:visible",
    "input[name=username]:visible",
    "input[id*=email]:visible",
    "input[id*=Email]:visible",
    "input[autocomplete=username]:visible",
    "#ap_email",
    "#email",
    "[data-automation-id='email']",
    "[data-automation-id='email'] input",
)
_PASSWORD_SELECTORS = (
    "input[type=password]:visible",
    "input[name=password]:visible",
    "input[id*=password]:visible",
    "input[id*=Password]:visible",
    "#ap_password",
    "#password",
    "[data-automation-id='password']",
    "[data-automation-id='password'] input",
    "[data-automation-id='signInPassword']",
    "[data-automation-id='signInPassword'] input",
)
_SUBMIT_SELECTORS = (
    "button[type=submit]:visible",
    "input[type=submit]:visible",
    "button:has-text('Sign in'):visible",
    "button:has-text('Sign In'):visible",
    "button:has-text('Log in'):visible",
    "button:has-text('Log In'):visible",
    "button:has-text('Continue'):visible",
    "button:has-text('Create account'):visible",
    "button:has-text('Create Account'):visible",
    "button:has-text('Register'):visible",
)


def credentials() -> tuple[str, str]:
    """Runtime credential resolve - never freeze APPLY_PASSWORD at import time."""
    from config import APPLY_EMAIL, MY_EMAIL
    email = (os.getenv("APPLY_EMAIL") or APPLY_EMAIL or MY_EMAIL or "").strip()
    pw = (
        os.getenv("APPLY_PASSWORD")
        or os.getenv("WORKDAY_PASSWORD")
        or os.getenv("LINKEDIN_PASSWORD")
        or ""
    ).strip()
    return email, pw


def _page_needs_auth(page) -> bool:
    try:
        if page.locator("input[type=password]:visible").count():
            return True
        body = (page.inner_text("body", timeout=4000) or "").lower()
        return any(m in body for m in _AUTH_MARKERS)
    except Exception:
        return False


def _fill_first(page, selectors: tuple[str, ...], value: str) -> bool:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click()
                loc.fill("")
                loc.fill(value)
                return True
        except Exception:
            continue
    return False


def _fill_by_label(page, pattern: str, value: str) -> bool:
    """Fallback: fill a field by its visible label (portals with custom ids)."""
    try:
        loc = page.get_by_label(re.compile(pattern, re.I)).first
        if loc.count() and loc.is_visible():
            loc.fill("")
            loc.fill(value)
            return True
    except Exception:
        pass
    return False


def _click_first(page, selectors: tuple[str, ...]) -> bool:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible() and loc.is_enabled():
                loc.click()
                return True
        except Exception:
            continue
    return False


def _wait_password(page, timeout_ms: int = 12000) -> bool:
    """Poll until a password field appears (Amazon/Workday multi-step login)."""
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        try:
            if page.locator("input[type=password]:visible").count():
                return True
            for sel in _PASSWORD_SELECTORS:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    return True
        except Exception:
            pass
        page.wait_for_timeout(400)
    return False


def _try_sign_in(page, email: str, pw: str) -> bool:
    if not (_fill_first(page, _EMAIL_SELECTORS, email)
            or _fill_by_label(page, r"email|user\s*name|username", email)):
        return False
    # Amazon-style: email then Continue, then password
    if not page.locator("input[type=password]:visible").count():
        _click_first(page, ("button:has-text('Continue'):visible",
                            "button:has-text('Next'):visible",
                            "input[type=submit]:visible",
                            "button[type=submit]:visible",
                            "#continue"))
        if not _wait_password(page, 12000):
            return False
    if not (_fill_first(page, _PASSWORD_SELECTORS, pw)
            or _fill_by_label(page, r"password", pw)):
        return False
    if not _click_first(page, _SUBMIT_SELECTORS):
        return False
    page.wait_for_timeout(2500)
    body = ""
    try:
        body = (page.inner_text("body", timeout=3000) or "").lower()
        if any(b in body for b in ("incorrect", "invalid password",
                                   "does not match", "unable to sign",
                                   "wrong password")):
            return False
    except Exception:
        pass
    # Still on password field = login did not advance
    try:
        if page.locator("input[type=password]:visible").count():
            return False
    except Exception:
        pass
    return True


def _fill_all_passwords(page, pw: str) -> int:
    """Fill every visible password field (password + confirm/retype)."""
    n = 0
    try:
        locs = page.locator("input[type=password]:visible")
        for i in range(min(locs.count(), 4)):
            try:
                locs.nth(i).fill(pw)
                n += 1
            except Exception:
                continue
    except Exception:
        pass
    if n == 0 and _fill_first(page, _PASSWORD_SELECTORS, pw):
        n = 1
    return n


def _try_create_account(page, email: str, pw: str) -> bool:
    for sel in ("a:has-text('Create account')", "a:has-text('Create Account')",
                "button:has-text('Create account')",
                "button:has-text('Create Account')",
                "a:has-text('Register')", "a:has-text('Sign up')",
                "text=Create Account", "text=Create account"):
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click()
                page.wait_for_timeout(1500)
                break
        except Exception:
            continue
    if not _fill_first(page, _EMAIL_SELECTORS, email):
        return False
    if _fill_all_passwords(page, pw) < 1:
        return False
    try:
        for sel in ("input[name*=confirm]:visible",
                    "input[name*=verify]:visible",
                    "input[id*=confirm]:visible",
                    "input[id*=verify]:visible"):
            confirm = page.locator(sel).first
            if confirm.count() and confirm.is_visible():
                confirm.fill(pw)
    except Exception:
        pass
    try:
        for sel in ("input[type=checkbox]:visible",):
            cb = page.locator(sel).first
            if cb.count() and cb.is_visible() and not cb.is_checked():
                label = ""
                try:
                    label = (cb.evaluate(
                        "e => (e.closest('label')||{}).innerText||''") or "").lower()
                except Exception:
                    pass
                if any(k in label for k in ("agree", "terms", "privacy", "consent")) \
                        or not label:
                    cb.check()
    except Exception:
        pass
    if not _click_first(page, _SUBMIT_SELECTORS + (
            "button:has-text('Create'):visible",
            "button:has-text('Register'):visible",
    )):
        return False
    page.wait_for_timeout(3000)
    return not page.locator("input[type=password]:visible").count()


def ensure_portal_login(page) -> bool:
    """Sign in or create an account when the page shows an auth gate."""
    # Portals like JobsInMass / Best Buy gate the login form behind a
    # "Choose Account Type" step or a cookie wall — clear those first, else
    # there is no email field yet and sign-in falsely "fails".
    try:
        from autofill.agent import dismiss_overlays, _click_job_seeker_account
        dismiss_overlays(page)
        if _click_job_seeker_account(page):
            page.wait_for_timeout(1500)
    except Exception:
        pass
    if not _page_needs_auth(page):
        return True
    email, pw = credentials()
    if not email or not pw:
        try:
            from notify_push import push
            push("Portal login needed but APPLY_PASSWORD is empty in .env. "
                 "Set APPLY_PASSWORD (or WORKDAY_PASSWORD) and requeue.",
                 title="JobRadar - login credentials missing", priority="high")
        except Exception:
            pass
        return False
    if _try_sign_in(page, email, pw):
        return True
    created = _try_create_account(page, email, pw)
    if not created:
        try:
            from notify_push import push
            push(f"Portal login failed for {page.url[:80]}. "
                 f"Check APPLY_EMAIL/APPLY_PASSWORD in .env.",
                 title="JobRadar - login failed", priority="high")
        except Exception:
            pass
    return created
