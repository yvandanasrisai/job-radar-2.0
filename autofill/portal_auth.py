"""Auth agent — sign in / create account / complete email verification.

Consolidates the portal-login logic and adds the piece that was missing and
broke every Workday job: after an account is created the portal emails a
verification code, and this now fetches it from Gmail and enters it, instead
of parking. Flow (user rule): try sign-in first → create account if none →
fall back to sign-in on "account exists" → complete email verification.

authenticate(page, platform, app) -> AuthResult(status, detail)
  status ∈ {ok, created, verify_pending, blocked, failed, skipped}
"""
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from autofill import account

_DEBUG = os.getenv("AUTOFILL_DEBUG", "").strip().lower() in (
    "1", "true", "yes", "on")


def _dbg(msg: str):
    if _DEBUG:
        try:
            print(f"[auth] {msg}", flush=True)
        except Exception:
            pass


@dataclass
class AuthResult:
    status: str          # ok | created | verify_pending | blocked | failed | skipped
    detail: str = ""

    @property
    def past(self) -> bool:
        return self.status in ("ok", "created", "skipped")


_VERIFY_MARKERS = ("verify your email", "verification code", "check your email",
                   "enter the code", "we sent", "confirm your email",
                   "one-time passcode", "security code")


def _has_verification_wall(page) -> bool:
    try:
        body = (page.inner_text("body", timeout=3000) or "").lower()
        if any(m in body for m in _VERIFY_MARKERS):
            # a code input or resend button distinguishes a real wall from
            # informational text
            has_input = page.locator(
                "input[autocomplete='one-time-code'], input[name*='code'], "
                "input[name*='verification'], input[maxlength='1'], "
                "input[placeholder*='code' i]").count() > 0
            has_resend = page.locator(
                "button:has-text('Resend'), a:has-text('Resend')").count() > 0
            return has_input or has_resend
    except Exception:
        pass
    return False


def complete_email_verification(page, timeout_sec: int = 120) -> bool:
    """Fetch the emailed code from Gmail and enter it. Returns True on success."""
    from autofill.gmail_otp import fetch_verification_code
    from autofill.ats import _fill_otp_code, _click_submit_or_verify
    since = datetime.now(timezone.utc)
    _dbg("verification wall — polling Gmail for code")
    code = fetch_verification_code(since=since, timeout_sec=timeout_sec,
                                   poll_sec=5)
    if not code:
        _dbg("no code arrived within timeout")
        return False
    if not _fill_otp_code(page, code):
        _dbg(f"could not place code {code!r} on page")
        return False
    page.wait_for_timeout(1000)
    _click_submit_or_verify(page)
    page.wait_for_timeout(3000)
    still = _has_verification_wall(page)
    _dbg(f"entered code {code!r}; wall_still_present={still}")
    return not still


# ── generic / portal-account (Amazon-style, JBoard, Infinite Talent) ─────────
def _generic_auth(page, email: str, pw: str) -> AuthResult:
    # try sign-in first
    if account._try_sign_in(page, email, pw):
        page.wait_for_timeout(1500)
        if _has_verification_wall(page):
            return (AuthResult("ok", "signed in + verified")
                    if complete_email_verification(page)
                    else AuthResult("verify_pending", "email verification needed"))
        if not account._page_needs_auth(page):
            return AuthResult("ok", "signed in")
    # create account
    _dbg("sign-in did not pass — creating account")
    created = account._try_create_account(page, email, pw)
    page.wait_for_timeout(1500)
    if _has_verification_wall(page):
        return (AuthResult("created", "created + verified")
                if complete_email_verification(page)
                else AuthResult("verify_pending", "email verification needed"))
    if created and not account._page_needs_auth(page):
        return AuthResult("created", "account created")
    # "account already exists" → sign in again
    _dbg("create fell through — retrying sign-in")
    if account._try_sign_in(page, email, pw):
        page.wait_for_timeout(1500)
        if _has_verification_wall(page):
            return (AuthResult("ok", "signed in + verified")
                    if complete_email_verification(page)
                    else AuthResult("verify_pending", "email verification needed"))
        if not account._page_needs_auth(page):
            return AuthResult("ok", "signed in on retry")
    return AuthResult("failed", "sign-in and create both failed")


# ── Workday (per-tenant account, Create Account is the common path) ──────────
_CREATE_LINK_JS = """() => {
    const nodes = [...document.querySelectorAll('a,button,span,div')];
    for (const n of nodes) {
        if (n.offsetParent === null) continue;
        const t = (n.innerText || '').trim().toLowerCase();
        if (t === 'create account' || t === 'create an account' ||
            t.startsWith('create account')) { n.click(); return true; }
    }
    return false;
}"""


def _auth_scope(page):
    """The open auth dialog when one overlays the page, else the page itself.
    Workday shows Sign-In/Create as a MODAL over the wizard — filling the
    covered background fields times out, so all auth I/O must be scoped."""
    for sel in ("[role=dialog]", "[data-automation-id='popUpDialog']",
                "[data-automation-id='authViewContentContainer']"):
        try:
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                return loc.first
        except Exception:
            continue
    return page


def _scope_text(scope) -> str:
    try:
        return (scope.inner_text(timeout=2500)
                if hasattr(scope, "inner_text") and not hasattr(scope, "goto")
                else scope.inner_text("body", timeout=2500)) or ""
    except Exception:
        return ""


# Workday embeds a hidden honeypot (data-automation-id='beecatcher',
# name='website') — filling it flags us as a bot and the submit silently
# fails. Target ONLY the known real fields by automation-id; never blanket-fill.
_WD_HONEYPOT_AIDS = ("beecatcher",)


def _wd_fill_credentials(page_or_scope, email: str, pw: str) -> tuple[bool, int]:
    """Fill Workday auth fields by automation-id (honeypot-safe).
    email → 'email'; pw → 'password' + 'verifyPassword'. (email_ok, n_pw)."""
    scope = page_or_scope
    email_ok, n_pw = False, 0

    def _fill(aid: str, value: str) -> bool:
        for sel in (f"[data-automation-id='{aid}'] input",
                    f"input[data-automation-id='{aid}']",
                    f"[data-automation-id='{aid}']"):
            try:
                loc = scope.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.fill(value)
                    return True
            except Exception:
                continue
        return False

    if _fill("email", email):
        email_ok = True
    if _fill("password", pw):
        n_pw += 1
    if _fill("verifyPassword", pw):
        n_pw += 1

    # consent checkbox if present (never a honeypot)
    try:
        cb = scope.locator("[data-automation-id='createAccountCheckbox'] input,"
                           " input[type=checkbox]:visible").first
        if cb.count() and cb.is_visible() and not cb.is_checked():
            cb.check()
    except Exception:
        pass

    # NEVER touch honeypots — even a fill('') interaction flags a bot.
    return email_ok, n_pw


def _click_scope_button(scope, texts: tuple[str, ...]) -> bool:
    """Click the SUBMIT control. Workday overlays the real <button> (which is
    aria-hidden) with a transparent <div data-automation-id='click_filter'
    aria-label='…'> that intercepts pointer events — so a normal click on the
    button times out. Click the click_filter overlay first, then fall back to
    a JS click on the automation-id button, then plain buttons."""
    page = getattr(scope, "page", None)
    page = page() if callable(page) else scope
    for t in texts:
        # 1) Workday click_filter overlay by aria-label
        try:
            ov = scope.locator(
                f"[data-automation-id='click_filter'][aria-label='{t}']").first
            if ov.count() and ov.is_visible():
                ov.click()
                return True
        except Exception:
            pass
    # 2) JS click on the real submit button (bypasses pointer interception)
    for aid in ("createAccountSubmitButton", "signInSubmitButton"):
        try:
            b = scope.locator(f"[data-automation-id='{aid}']").first
            if b.count():
                b.evaluate("el => el.click()")
                return True
        except Exception:
            continue
    # 3) plain / role buttons by exact text
    for t in texts:
        for sel in (f"button:text-is('{t}')",
                    f"[role=button]:text-is('{t}')",
                    f"button:has-text('{t}')"):
            try:
                btn = scope.locator(sel).first
                if btn.count() and btn.is_visible():
                    btn.evaluate("el => el.click()")
                    return True
            except Exception:
                continue
    return False


def _wd_has_verify_field(page) -> bool:
    try:
        loc = page.locator("[data-automation-id='verifyPassword']").first
        return bool(loc.count() and loc.is_visible())
    except Exception:
        return False


def _wd_switch_view(page, to: str) -> None:
    """Toggle Sign In ↔ Create Account via the in-page link BUTTON."""
    from autofill import workday as wd
    aid = "createAccountLink" if to == "create" else "signInLink"
    if wd._click_if(page, aid, 1200):
        page.wait_for_timeout(1000)
        return
    label = "Create Account" if to == "create" else "Sign In"
    try:
        lnk = page.locator(
            f"button:has-text('{label}'), a:has-text('{label}')").last
        if lnk.count() and lnk.is_visible():
            lnk.click()
            page.wait_for_timeout(1000)
    except Exception:
        pass


def _wd_submit_result(page, kind: str) -> AuthResult:
    """After clicking a submit, resolve the outcome (shared by create+signin).
    Patient (~24s): the sign-in→wizard redirect can be slow. Success =
    auth_past OR having advanced to a wizard step that is NOT the auth step."""
    from autofill import workday as wd
    page.wait_for_timeout(3000)
    for _ in range(11):
        if _has_verification_wall(page):
            return (AuthResult(kind, "workday verified")
                    if complete_email_verification(page)
                    else AuthResult("verify_pending",
                                    "workday email verification needed"))
        if wd._auth_past(page):
            return AuthResult(kind, f"workday {kind}")
        mk = wd._page_marker(page)
        if mk and "create account" not in mk and "sign in" not in mk:
            return AuthResult(kind, f"workday {kind} (reached {mk})")
        banner = wd._error_banner_text(page)
        if banner and ("already" in banner.lower() or "exist" in banner.lower()):
            return AuthResult("exists", "account already exists")
        if banner and any(w in banner.lower() for w in (
                "incorrect", "invalid", "not match", "wrong")):
            return AuthResult("failed", f"workday {kind}: {banner[:60]}")
        page.wait_for_timeout(2000)
    banner = wd._error_banner_text(page)
    return AuthResult("failed", f"workday {kind}: gate still present"
                      + (f" ({banner[:60]})" if banner else ""))


def _wd_wait_field(page, aid: str, ms: int = 6000) -> None:
    try:
        page.locator(f"[data-automation-id='{aid}']").first.wait_for(
            state="visible", timeout=ms)
    except Exception:
        pass


def _wd_do_create(page, email: str, pw: str) -> AuthResult:
    """Fill + submit the Create Account view (the clean full-page default)."""
    try:
        page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:
        pass
    _wd_wait_field(page, "email", 12000)
    ok, n_pw = _wd_fill_credentials(page, email, pw)
    _dbg(f"create fill: email={ok} pw_fields={n_pw}")
    if not ok or n_pw < 1:
        return AuthResult("failed", "workday create: fields not found")
    _click_scope_button(page, ("Create Account", "Create account", "Register"))
    return _wd_submit_result(page, "created")


def _wd_do_signin(page, email: str, pw: str) -> AuthResult:
    """Fill + submit whatever Sign-In form is shown. Waits for the lazily-
    loaded form; handles email-first (email → Continue → password) tenants."""
    _wd_wait_field(page, "email", 12000)
    # fill email
    email_ok = False
    for sel in ("[data-automation-id='email'] input",
                "input[data-automation-id='email']",
                "[data-automation-id='email']",
                "input[type=email]:visible"):
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.fill(email)
                email_ok = True
                break
        except Exception:
            continue
    _dbg(f"signin fill: email={email_ok}")
    if not email_ok:
        return AuthResult("failed", "workday sign-in: email field not found")
    # password may render only after clicking Continue (email-first tenants)
    if not page.locator("[data-automation-id='password'],"
                        " input[type=password]").count():
        _click_scope_button(page, ("Sign In", "Sign in", "Continue", "Next"))
        _wd_wait_field(page, "password", 8000)
        try:
            page.locator("input[type=password]").first.wait_for(
                state="visible", timeout=6000)
        except Exception:
            pass
    # fill password
    for sel in ("[data-automation-id='password'] input",
                "input[data-automation-id='password']",
                "input[type=password]:visible"):
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.fill(pw)
                break
        except Exception:
            continue
    _click_scope_button(page, ("Sign In", "Sign in", "Log In"))
    return _wd_submit_result(page, "ok")


def _workday_auth(page, email: str, pw: str) -> AuthResult:
    """Create-first (the default view is a clean full-page form where fields
    fill reliably). If the account already exists, Workday redirects to a
    full-page login → sign in there. Submit uses the click_filter overlay."""
    from autofill import workday as wd
    if wd._auth_past(page):
        return AuthResult("ok", "already authenticated")

    # Create view is the default; try it first (no modal/view-switch churn).
    res = _wd_do_create(page, email, pw)
    if res.status in ("created", "verify_pending"):
        return res
    if wd._auth_past(page):
        return AuthResult("ok", "workday authenticated")

    # Account exists / redirected to a login page → sign in there.
    _dbg("create did not pass — signing in (account likely exists)")
    if not _wd_has_verify_field(page) and not page.locator(
            "[data-automation-id='email']").count():
        _wd_switch_view(page, "signin")
    res2 = _wd_do_signin(page, email, pw)
    if res2.status in ("ok", "verify_pending"):
        return res2
    if wd._auth_past(page):
        return AuthResult("ok", "workday authenticated")
    return AuthResult("failed", res2.detail or res.detail
                      or "workday sign-in/create failed")


def _needs_auth(page, platform: str) -> bool:
    if platform == "workday":
        from autofill import workday as wd
        try:
            return not wd._auth_past(page)
        except Exception:
            return True
    return account._page_needs_auth(page)


def authenticate(page, platform: str, app: dict | None = None) -> AuthResult:
    """Sign in / create account / verify email as required by the portal."""
    # clear account-type / cookie walls first (JobsInMass "Choose Account Type")
    try:
        from autofill.agent import dismiss_overlays, _click_job_seeker_account
        dismiss_overlays(page)
        if _click_job_seeker_account(page):
            page.wait_for_timeout(1500)
    except Exception:
        pass

    if not _needs_auth(page, platform):
        return AuthResult("skipped", "no auth wall")

    email, pw = account.credentials()
    if not email or not pw:
        return AuthResult("failed", "APPLY_EMAIL/APPLY_PASSWORD missing in .env")

    _dbg(f"authenticating platform={platform} as {email}")
    if platform == "workday":
        res = _workday_auth(page, email, pw)
    else:
        res = _generic_auth(page, email, pw)
    _dbg(f"result: {res.status} — {res.detail}")
    return res
