"""Workday (myworkdayjobs.com) filler — multi-step wizard, account required.

Strategy per job:
1. Open posting → Apply → "Autofill with Resume" (uploads the tailored PDF and
   lets Workday parse it) or "Apply Manually" as fallback.
2. Sign in with WORKDAY_EMAIL/WORKDAY_PASSWORD (.env). No account on this
   tenant → create one with those credentials. Email-verification wall →
   park + push (status captcha_parked; the user verifies once per tenant).
3. Walk the wizard: fill every labeled field via answers.answer_for, Workday
   dropdowns (button[aria-haspopup=listbox]) included, then Next. Repeat.
4. STOP on the Review step → screenshot → filled_review. Same gate as Tier 1.

Workday uses stable data-automation-id attributes — selectors below are the
documented ones; anything unrecognized degrades to the generic label pass.
"""
import os
import re
import time

import autofill.browser_bootstrap  # noqa: F401
from playwright.sync_api import sync_playwright

from autofill import answers as ans
from autofill.ats import (FillResult, _answer_custom_fields, _has_captcha,
                          _hop_into_embed, _launch, _shot, _label_for,
                          _append_park, _normalize_parked, _NAV_TIMEOUT_MS)

_ENV_PATH = r"C:\JobRadar\.env"


def _credentials() -> tuple[str, str]:
    """Portal account: APPLY_EMAIL + APPLY_PASSWORD / WORKDAY_PASSWORD from .env.

    Never auto-generate — the user sets a real password in .env once.
    """
    email = (
        os.getenv("APPLY_EMAIL")
        or ans.PROFILE["personal"]["email"]
        or ""
    ).strip()
    pw = (
        os.getenv("APPLY_PASSWORD")
        or os.getenv("WORKDAY_PASSWORD")
        or ""
    ).strip()
    return email, pw


def _aid(page, automation_id: str):
    return page.locator(f"[data-automation-id='{automation_id}']").first


def _click_if(page, automation_id: str, wait_ms: int = 1500) -> bool:
    try:
        el = _aid(page, automation_id)
        if el.count() and el.is_visible():
            el.click()
            page.wait_for_timeout(wait_ms)
            return True
    except Exception:
        pass
    return False


def _fill_aid(page, automation_id: str, value: str, filled: dict,
              label: str) -> bool:
    try:
        el = _aid(page, automation_id)
        if el.count() and el.is_visible():
            el.fill(value)
            filled[label] = value
            return True
    except Exception:
        pass
    return False


def _page_marker(page) -> str:
    """Current wizard step name, lowercased ('' when not in the wizard)."""
    for sel in ("[data-automation-id='progressBarActiveStep']",
                "[aria-current='step']",
                "[data-automation-id*='ProgressBar'] [aria-current]",
                "h2[data-automation-id='pageHeaderTitleText']",
                "[data-automation-id='pageHeader']", "h1", "h2"):
        try:
            el = page.locator(sel).first
            if el.count() and el.is_visible():
                t = (el.inner_text() or "").strip().lower()
                # strip a leading "current step N of M" prefix if present
                m = re.search(r"step\s+\d+\s+of\s+\d+\s+(.+)", t)
                t = (m.group(1) if m else t).strip()
                if t and t not in ("select one",):
                    return t[:60]
        except Exception:
            continue
    # body-text fallback: "current step N of M <Name>"
    try:
        body = page.inner_text("body", timeout=2000) or ""
        m = re.search(r"current step\s+\d+\s+of\s+\d+\s+([A-Za-z][A-Za-z ]{2,40})",
                      body, re.I)
        if m:
            return m.group(1).strip().lower()[:60]
    except Exception:
        pass
    return ""


def _fill_password_field(page, pw: str, filled: dict) -> bool:
    """Workday tenants use several automation-ids for the password input."""
    for aid in ("password", "signInPassword", "createPassword",
                "verifyPassword"):
        if _fill_aid(page, aid, pw, filled, "password"):
            return True
    # Fallback: any visible password input
    try:
        el = page.locator("input[type=password]:visible").first
        if el.count() and el.is_visible():
            el.fill(pw)
            filled["password"] = pw
            return True
    except Exception:
        pass
    return False


def _auth_past(page) -> bool:
    """True when we are past the Workday auth gate. The auth step itself is
    'step 1 of N' in the progress bar, so NEVER infer 'past' from step numbers
    — only from the absence of an auth form + presence of real wizard content."""
    try:
        # an actual auth form present → NOT past (each checked separately;
        # a mixed ':visible' comma-selector parses unreliably)
        if page.locator("[data-automation-id='email']").count():
            return False
        if page.locator("[data-automation-id='verifyPassword']").count():
            return False
        if page.locator("input[type=password]").count():
            return False
        body = (page.inner_text("body", timeout=2500) or "").lower()
        if "verify your email" in body or "check your email" in body:
            return False
        # real wizard content (My Information onward) or the apply nav
        if page.locator(
                "[data-automation-id='bottom-navigation-next-button'],"
                "[data-automation-id='pageFooterNextButton'],"
                "[data-automation-id='file-upload-input-ref'],"
                "[data-automation-id='fileUploadButton'],"
                "[data-automation-id*='legalNameSection']"
        ).count():
            return True
        # logged-in candidate session (persistent profile already signed in)
        if any(m in body for m in ("candidate home", "sign out", "signout",
                                   "manage account")):
            return True
        return False
    except Exception:
        return False


def _fill_all_password_inputs(page, pw: str) -> int:
    """Fill every visible password input (password + verify/retype)."""
    n = 0
    try:
        locs = page.locator("input[type=password]:visible")
        for i in range(min(locs.count(), 4)):
            el = locs.nth(i)
            try:
                el.fill(pw)
                n += 1
            except Exception:
                continue
    except Exception:
        pass
    if n == 0:
        n += 1 if _fill_password_field(page, pw, {}) else 0
        _fill_aid(page, "verifyPassword", pw, {}, "verifyPassword")
    return n


def _sign_in_or_create(page, email: str, pw: str) -> str:
    """Sign in first; on failure create account (email + password + retype).

    Returns 'ok', 'verify' (email verification wall) or 'failed'.
    """
    if not email or not pw:
        return "failed"
    body = ""
    try:
        body = (page.inner_text("body", timeout=4000) or "").lower()
    except Exception:
        pass
    if _auth_past(page) and "create account" not in body:
        return "ok"

    # ── 1) try Sign In ──────────────────────────────────────────────────
    _click_if(page, "signInLink")
    page.wait_for_timeout(800)
    if page.locator("input[type=password]:visible").count() or \
            page.locator("[data-automation-id='email']").count():
        _fill_aid(page, "email", email, {}, "email")
        if not page.locator("[data-automation-id='email']").count():
            try:
                page.locator("input[type=email]:visible").first.fill(email)
            except Exception:
                pass
        _fill_all_password_inputs(page, pw)
        (_click_if(page, "signInSubmitButton", 3500)
         or _click_if(page, "clickWorkdayButton", 3500)
         or _click_first_text(page, ("Sign In", "Sign in", "Log In", "Continue")))
        page.wait_for_timeout(2500)
        if _auth_past(page):
            return "ok"
        try:
            body = (page.inner_text("body", timeout=2500) or "").lower()
            if "verify" in body and "email" in body:
                return "verify"
        except Exception:
            pass

    # ── 2) Create Account (typical Workday path) ────────────────────────
    _click_if(page, "createAccountLink")
    if not page.locator("input[type=password]:visible").count():
        for sel in ("a:has-text('Create Account'):visible",
                    "button:has-text('Create Account'):visible",
                    "a:has-text('Create account'):visible",
                    "text=Create Account"):
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.click()
                    page.wait_for_timeout(1200)
                    break
            except Exception:
                continue

    # email
    if not _fill_aid(page, "email", email, {}, "email"):
        try:
            page.locator("input[type=email]:visible").first.fill(email)
        except Exception:
            return "failed"

    # password + verify/retype (fill ALL password fields with same pw)
    if _fill_all_password_inputs(page, pw) < 1:
        return "failed"
    _fill_aid(page, "verifyPassword", pw, {}, "verifyPassword")
    _fill_aid(page, "createPassword", pw, {}, "createPassword")

    try:  # consent checkbox
        for sel in ("[data-automation-id='createAccountCheckbox'] input",
                    "input[type=checkbox]:visible"):
            cb = page.locator(sel).first
            if cb.count() and cb.is_visible() and not cb.is_checked():
                cb.check()
                break
    except Exception:
        pass

    (_click_if(page, "createAccountSubmitButton", 4000)
     or _click_first_text(page, ("Create Account", "Create account",
                                 "Submit", "Continue", "Register")))
    page.wait_for_timeout(3500)
    try:
        body = (page.inner_text("body", timeout=4000) or "").lower()
    except Exception:
        body = ""
    if "verify" in body and "email" in body:
        return "verify"
    if _auth_past(page):
        return "ok"
    # Account may already exist — retry sign-in once
    _click_if(page, "signInLink")
    page.wait_for_timeout(800)
    _fill_aid(page, "email", email, {}, "email")
    _fill_all_password_inputs(page, pw)
    (_click_if(page, "signInSubmitButton", 3500)
     or _click_first_text(page, ("Sign In", "Sign in", "Log In")))
    page.wait_for_timeout(2500)
    if _auth_past(page):
        return "ok"
    if "verify" in ((page.inner_text("body", timeout=2000) or "").lower()) \
            and "email" in ((page.inner_text("body", timeout=2000) or "").lower()):
        return "verify"
    return "failed"


def _click_first_text(page, labels: tuple[str, ...]) -> bool:
    for text in labels:
        for sel in (f"button:has-text('{text}'):visible",
                    f"a:has-text('{text}'):visible",
                    f"[data-automation-id]:has-text('{text}'):visible"):
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible() and loc.is_enabled():
                    loc.click()
                    page.wait_for_timeout(1500)
                    return True
            except Exception:
                continue
    return False


_WD_DD_LABEL_JS = """(btn) => {
    let el = btn;
    for (let i = 0; i < 5 && el; i++) {
        const lbl = el.querySelector('label');
        if (lbl && (lbl.innerText || '').trim()) return lbl.innerText.trim();
        el = el.parentElement;
    }
    const lb = btn.getAttribute('aria-labelledby');
    if (lb) { const n = document.getElementById(lb.split(' ')[0]);
              if (n) return (n.innerText || '').trim(); }
    return btn.getAttribute('aria-label') || '';
}"""


def _workday_dropdowns(page, company: str, filled: dict, unanswered: list):
    """Workday selects are <button aria-haspopup=listbox> → [role=option].
    Robust: JS label extraction, scroll-into-view, fuzzy option match."""
    try:
        count = page.locator("button[aria-haspopup='listbox']:visible").count()
    except Exception:
        return
    for i in range(min(count, 30)):
        try:
            el = page.locator("button[aria-haspopup='listbox']:visible").nth(i)
            current = (el.inner_text() or "").strip().lower()
            if current and current not in ("select one", "select", ""):
                continue
            try:
                label = (el.evaluate(_WD_DD_LABEL_JS) or "").strip()
            except Exception:
                label = _label_for(page, el)
            label = re.sub(r"\s+", " ", label.replace("*", "")).strip()
            if not label or label in filled:
                continue
            try:
                el.scroll_into_view_if_needed(timeout=2000)
            except Exception:
                pass
            el.click()
            page.wait_for_timeout(600)
            opts = page.locator("[role=option]:visible")
            options = [t.strip() for t in opts.all_inner_texts() if t.strip()]
            val = ans.answer_for(label, options=options or None, company=company)
            picked = None
            if val and options:
                picked = (ans._pick_option(options, [val])
                          or (val if val in options else None))
            if picked:
                opts.filter(has_text=re.compile(
                    re.escape(picked))).first.click()
                filled[label] = picked
                page.wait_for_timeout(300)
            else:
                page.keyboard.press("Escape")
                _append_park(unanswered, label, options)
        except Exception:
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass


def _upload_resume_wd(page, resume_path: str, filled: dict):
    for sel in ("[data-automation-id='file-upload-input-ref']",
                "input[type=file]"):
        try:
            el = page.locator(sel).first
            if el.count():
                el.set_input_files(resume_path)
                filled["resume"] = os.path.basename(resume_path)
                page.wait_for_timeout(4000)  # parsing takes a moment
                return
        except Exception:
            continue


_MAX_WIZARD_STEPS = 15  # infinite-loop guard only


def _error_banner_text(page) -> str:
    for sel in ("[data-automation-id='errorBanner']",
                "[data-automation-id='errorMessage']",
                "[role=alert]"):
        try:
            el = page.locator(sel).first
            if el.count() and el.is_visible():
                t = (el.inner_text() or "").strip()
                if t:
                    return t[:400]
        except Exception:
            continue
    return ""


def _fill_nth_aid(page, automation_id: str, n: int, value: str,
                  filled: dict, label: str) -> bool:
    """Fill the nth control carrying an automation-id (the input may be nested)."""
    if not value:
        return False
    for sel in (f"[data-automation-id='{automation_id}'] input",
                f"[data-automation-id='{automation_id}'] textarea",
                f"[data-automation-id='{automation_id}']"):
        try:
            loc = page.locator(sel)
            cnt = loc.count()
            if not cnt:
                continue
            el = loc.nth(n) if n < cnt else None
            if el is None or not el.is_visible():
                # fall back to the first visible empty one
                el = None
                for i in range(cnt):
                    cand = loc.nth(i)
                    if cand.is_visible() and not (cand.input_value() or "").strip():
                        el = cand
                        break
            if el is not None and el.is_visible():
                el.fill(str(value))
                filled[label] = str(value)
                return True
        except Exception:
            continue
    return False


_MONTHS = ["", "01", "02", "03", "04", "05", "06", "07", "08", "09", "10",
           "11", "12"]


def _type_wd_spin(el, value: str) -> bool:
    """Workday date spinbuttons need focus + type + BLUR to commit — a typed
    value that isn't blurred shows visually but fails required-validation."""
    try:
        if not (el.count() and el.is_visible()):
            return False
        el.click()
        el.fill("")
        el.type(str(value), delay=50)
        el.press("Tab")  # commit — fires the change event Workday validates on
        return True
    except Exception:
        try:
            el.fill(str(value))
            el.press("Tab")
            return True
        except Exception:
            return False


def _fill_wd_dates(page, n: int, exp: dict):
    """From/To month+year for the nth experience block. Workday month/year are
    spinbutton inputs (dateSectionMonth-input / dateSectionYear-input)."""
    def _mmyyyy(v):
        try:
            dt = time.strptime(v, "%Y-%m")
            return _MONTHS[dt.tm_mon], str(dt.tm_year)
        except Exception:
            return "", ""
    start_m, start_y = _mmyyyy(exp.get("start") or "")
    end_m, end_y = _mmyyyy(exp.get("end") or "")
    try:
        months = page.locator("[data-automation-id='dateSectionMonth-input'],"
                              " input[aria-label*='Month' i]")
        years = page.locator("[data-automation-id='dateSectionYear-input'],"
                             " input[aria-label*='Year' i]")
        base = n * 2  # From then To → two month + two year inputs per block
        for off, (m, y) in enumerate(((start_m, start_y), (end_m, end_y))):
            mi = base + off
            if m and mi < months.count():
                _type_wd_spin(months.nth(mi), m)
            if y and mi < years.count():
                _type_wd_spin(years.nth(mi), y)
    except Exception:
        pass


def _fill_experience_wd(page, filled: dict) -> bool:
    """Enter Work Experience from profile.experience[] (factual employer/title/
    dates — never the target role title). Used on Apply-Manually Workday flows."""
    exps = ans.PROFILE.get("experience", []) or []
    if not exps:
        return False

    def _n_blocks() -> int:
        try:
            return page.locator("[data-automation-id='jobTitle'],"
                                " [data-automation-id='title']").count()
        except Exception:
            return 0

    # Idempotent: create exactly as many blocks as we have roles (capped 2),
    # only clicking Add when a block is genuinely missing. Never add on a
    # re-entry (remediation) — that proliferates empty required blocks.
    want = min(len(exps), 2)
    guard = 0
    while _n_blocks() < want and guard < want:
        guard += 1
        if not (_click_if(page, "Add", 1500)
                or _click_first_text(page, ("Add Work Experience",
                                            "Add Another", "Add"))):
            break
        page.wait_for_timeout(1200)
    done = 0
    for idx, exp in enumerate(exps[:want]):
        title = exp.get("title") or ""
        company = exp.get("company") or ""
        desc = " ".join((exp.get("bullets") or [])[:2])[:900]
        got = False
        if (_fill_nth_aid(page, "jobTitle", idx, title, filled,
                          f"Experience {idx + 1} — title")
                or _fill_nth_aid(page, "title", idx, title, filled,
                                 f"Experience {idx + 1} — title")
                or _fill_wd_by_label(page, r"job\s*title|^title", title,
                                     filled, f"Experience {idx + 1} — title")):
            got = True
        if (_fill_nth_aid(page, "companyName", idx, company, filled,
                          f"Experience {idx + 1} — company")
                or _fill_nth_aid(page, "company", idx, company, filled,
                                 f"Experience {idx + 1} — company")
                or _fill_wd_by_label(page, r"company|employer|organization",
                                     company, filled,
                                     f"Experience {idx + 1} — company")):
            got = True
        (_fill_nth_aid(page, "roleDescription", idx, desc, filled,
                       f"Experience {idx + 1} — description")
         or _fill_wd_by_label(page, r"role\s*description|description|"
                              r"responsibilit", desc, filled,
                              f"Experience {idx + 1} — description"))
        _fill_wd_dates(page, idx, exp)
        if got:
            done += 1
    return done > 0


def _fill_wd_by_label(page, pattern: str, value: str, filled: dict,
                      label: str) -> bool:
    """Label-based fill fallback for Workday experience fields whose
    automation-ids vary by tenant."""
    if not value:
        return False
    try:
        loc = page.get_by_label(re.compile(pattern, re.I)).first
        if loc.count() and loc.is_visible():
            loc.fill(str(value))
            filled[label] = str(value)
            return True
    except Exception:
        pass
    return False


def _fill_current_step(page, app: dict, company: str, filled: dict,
                       unanswered: list, uploaded: bool) -> bool:
    """Fill fields on the current wizard step. Returns True if resume uploaded."""
    if not uploaded:
        _upload_resume_wd(page, app["resume_filename"], filled)
        uploaded = "resume" in filled
    pers = ans.PROFILE["personal"]
    _fill_aid(page, "legalNameSection_firstName",
              pers["first_name"], filled, "First name")
    _fill_aid(page, "legalNameSection_lastName",
              pers["last_name"], filled, "Last name")
    _fill_aid(page, "addressSection_addressLine1",
              pers["address"]["street"], filled, "Address")
    _fill_aid(page, "addressSection_city",
              pers["address"]["city"], filled, "City")
    _fill_aid(page, "addressSection_postalCode",
              pers["address"]["zip"], filled, "Zip")
    _fill_aid(page, "phone-number", pers["phone"], filled, "Phone")
    # Work-experience step (Apply Manually): enter factual history. Do this
    # FIRST, then dropdowns; SKIP the generic text pass here so it can't
    # clobber Job Title/Company with unrelated rule answers (N/A, No).
    marker = _page_marker(page)
    is_experience = any(k in marker for k in
                        ("experience", "work history", "my experience"))
    if is_experience:
        _fill_experience_wd(page, filled)
    _workday_dropdowns(page, company, filled, unanswered)
    if not is_experience:
        _answer_custom_fields(page, app, filled, unanswered)
    return uploaded


def _needs_attention_result(page, app: dict, filled: dict, unanswered: list,
                            errors: list[dict], error: str = "") -> FillResult:
    return FillResult(
        "needs_attention",
        answers=filled,
        screenshot=_shot(page, app["app_id"]),
        unanswered=_normalize_parked(unanswered),
        validation_errors=errors,
        error=error or "workday wizard stalled",
    )


_CONFIRM_MARKERS = ("thank", "application submitted", "successfully submitted",
                    "we have received", "we've received")


def fill_on_page(page, app: dict, do_submit: bool = False) -> FillResult:
    """Walk Workday wizard on an already-open page (LinkedIn hop or direct)."""
    email, pw = _credentials()
    company = app.get("company") or ""
    filled: dict = {}
    unanswered: list = []

    # Cookie banners block Sign In / Apply on many Workday tenants
    for sel in ("button:has-text('Accept Cookies'):visible",
                "button:has-text('Accept'):visible",
                "button:has-text('I Agree'):visible",
                "[data-automation-id='cookieAcceptButton']:visible"):
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click()
                page.wait_for_timeout(800)
                break
        except Exception:
            continue

    # Apply → prefer Apply Manually (user pref: enter experience/title from
    # the tailored resume). Autofill-with-Resume is only a fallback.
    for _ in range(3):
        _click_if(page, "adventureButton", 2000)  # "Apply"
        if _click_if(page, "applyManually", 2500):
            break
        if _click_if(page, "autofillWithResume", 2500):
            break
        # Careers home / job page without an apply control: text CTA, else
        # re-navigate to the direct job URL and retry.
        if _click_first_text(page, ("Apply", "Apply Now", "Start")):
            page.wait_for_timeout(1500)
            continue
        url = app.get("apply_url") or app.get("url") or ""
        if url and not _page_marker(page):
            try:
                page.goto(url, timeout=_NAV_TIMEOUT_MS,
                          wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
                _hop_into_embed(page)
            except Exception:
                pass
        _click_first_text(page, ("Sign In",))
        page.wait_for_timeout(1000)

    if not email or not pw:
        return FillResult(
            "error", answers=filled,
            screenshot=_shot(page, app["app_id"]),
            error="APPLY_EMAIL/APPLY_PASSWORD missing in .env",
        )

    # Auth via the shared agent: sign-in-first → create account → complete
    # email verification from Gmail (the piece that was missing).
    from autofill import portal_auth
    from autofill import checkpoints as ck
    auth = portal_auth.authenticate(page, "workday", app)
    ck.log(app["app_id"], ck.AUTH,
           ck.OK if auth.past else ck.BLOCKED, "workday", auth.detail,
           _shot(page, app["app_id"]))
    if auth.status == "verify_pending":
        return FillResult("captcha", answers=filled,
                          screenshot=_shot(page, app["app_id"]),
                          error="workday email verification required — "
                                "complete it once in the autofill browser")
    if auth.status == "failed":
        return FillResult(
            "needs_attention", answers=filled,
            screenshot=_shot(page, app["app_id"]),
            validation_errors=[{"field": "workday login",
                                "kind": "auth_failed", "message": auth.detail}],
            error=f"workday auth failed: {auth.detail}",
        )
    page.wait_for_timeout(3000)

    uploaded = False
    prev_marker = ""
    same_marker_count = 0

    for step in range(_MAX_WIZARD_STEPS):
        if _has_captcha(page):
            return FillResult("captcha", answers=filled,
                              screenshot=_shot(page, app["app_id"]))

        marker = _page_marker(page)
        if "review" in marker or "submit" in marker:
            from autofill.validate import validate_fill
            if not do_submit:
                v_errs = validate_fill(page, "workday", filled)
                if v_errs:
                    return _needs_attention_result(
                        page, app, filled, unanswered, v_errs,
                        error="review step validation failed")
                return FillResult(
                    "filled", answers=filled,
                    screenshot=_shot(page, app["app_id"]),
                    unanswered=_normalize_parked(unanswered))
            _shot(page, app["app_id"])
            if not (_click_if(page, "bottom-navigation-next-button", 5000)
                    or _click_if(page, "pageFooterNextButton", 5000)):
                return FillResult("error", answers=filled,
                                  error="submit button not found")
            try:
                body = (page.inner_text("body", timeout=6000) or "").lower()
            except Exception:
                body = ""
            _shot(page, app["app_id"], "submit")
            if any(m in body for m in _CONFIRM_MARKERS):
                return FillResult("submitted", answers=filled)
            return FillResult(
                "error", answers=filled,
                error="submit clicked, confirmation not detected")

        uploaded = _fill_current_step(
            page, app, company, filled, unanswered, uploaded)

        # per-page validation checkpoint: fix what's missing before advancing.
        # On the experience step the generic remediate stuffs Job Title/Company
        # with unrelated rule answers (N/A/No) — re-run the experience filler
        # + dropdowns instead.
        from autofill.validate import validate_page, remediate
        from autofill.ats import FillCtx
        from autofill import checkpoints as ck
        ok, issues = validate_page(page, "workday", filled)
        if not ok:
            if any(k in marker for k in ("experience", "work history")):
                _fill_experience_wd(page, filled)
                _workday_dropdowns(page, company, filled, unanswered)
            else:
                remediate(page, issues, ctx=FillCtx(app=app, allow_llm=True),
                          company=company, app=app)
            ok, issues = validate_page(page, "workday", filled)
        ck.log(app["app_id"], ck.VALIDATE, ck.OK if ok else ck.BLOCKED,
               "workday", f"step={marker!r} remaining_issues={len(issues)}")

        if marker and marker == prev_marker:
            same_marker_count += 1
        else:
            same_marker_count = 0
        prev_marker = marker

        if not (_click_if(page, "bottom-navigation-next-button", 3500)
                or _click_if(page, "pageFooterNextButton", 3500)
                or _click_first_text(page, ("Save and Continue",
                                            "Save and continue"))):
            banner = _error_banner_text(page)
            if banner or unanswered:
                errs = [{"field": banner[:120] if banner else marker,
                         "kind": "wizard_stalled",
                         "message": banner or "Next blocked"}]
                return _needs_attention_result(
                    page, app, filled, unanswered, errs,
                    error=banner or "Next button blocked")
            break

        page.wait_for_timeout(2500)
        new_marker = _page_marker(page)

        if new_marker == marker and marker:
            # Next was blocked by a validation error → remediate once, then
            # retry. On the experience step re-run the experience filler
            # (never the generic pass, which stuffs Job Title/Company with N/A).
            if any(k in marker for k in ("experience", "work history")):
                _fill_experience_wd(page, filled)
            else:
                _answer_custom_fields(page, app, filled, unanswered)
            _workday_dropdowns(page, company, filled, unanswered)
            page.wait_for_timeout(800)
            if (_click_if(page, "bottom-navigation-next-button", 3500)
                    or _click_if(page, "pageFooterNextButton", 3500)
                    or _click_first_text(page, ("Save and Continue",
                                                "Save and continue", "Next"))):
                page.wait_for_timeout(2500)
                retry_marker = _page_marker(page)
                if retry_marker != marker:
                    prev_marker = marker
                    continue  # advanced after remediation
            banner = _error_banner_text(page)
            errs = [{
                "field": banner[:120] if banner else marker,
                "kind": "wizard_stalled",
                "message": banner or (
                    "step did not advance — required field missing"),
            }]
            if unanswered:
                for u in _normalize_parked(unanswered)[:5]:
                    errs.append({
                        "field": str(u.get("label", ""))[:120],
                        "kind": "required_empty",
                        "message": "unanswered on stalled step",
                    })
            return _needs_attention_result(
                page, app, filled, unanswered, errs,
                error=banner or f"stalled on step: {marker}")

        if same_marker_count >= 1 and new_marker == marker and marker:
            banner = _error_banner_text(page)
            return _needs_attention_result(
                page, app, filled, unanswered,
                [{"field": marker, "kind": "wizard_stalled",
                  "message": banner or "same step twice"}],
                error=f"stalled on: {marker}")

    return _needs_attention_result(
        page, app, filled, unanswered,
        [{"field": "wizard", "kind": "step_cap",
          "message": f"did not reach Review within {_MAX_WIZARD_STEPS} steps"}],
        error=f"workday wizard cap ({_MAX_WIZARD_STEPS}) reached")


def fill(app: dict, do_submit: bool = False) -> FillResult:
    """Fill a Workday application up to the final submit.

    do_submit=True (review-gate approved only): clicks Submit on the Review
    step and verifies the confirmation. Returns status 'submitted' then."""
    if not app.get("resume_filename") or not os.path.exists(
            app["resume_filename"]):
        return FillResult("error", error="tailored resume PDF missing")

    from autofill.browser_lock import acquire_browser

    with acquire_browser():
        with sync_playwright() as p:
            ctx = None
            try:
                ctx = _launch(p)
                page = ctx.new_page()
                url = app.get("apply_url") or app.get("url") or ""
                page.goto(url, timeout=_NAV_TIMEOUT_MS,
                          wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                _hop_into_embed(page)
                return fill_on_page(page, app, do_submit=do_submit)
            except Exception as e:
                return FillResult("error", error=str(e)[:300])
            finally:
                if ctx is not None:
                    ctx.close()
