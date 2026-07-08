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
import secrets
import time

from playwright.sync_api import sync_playwright

from autofill import answers as ans
from autofill.ats import (FillResult, _answer_custom_fields, _has_captcha,
                          _hop_into_embed, _launch, _shot, _label_for,
                          _NAV_TIMEOUT_MS)

_ENV_PATH = r"C:\JobRadar\.env"


def _credentials() -> tuple[str, str]:
    """Workday account creds. Password is generated once and kept in .env."""
    email = os.getenv("WORKDAY_EMAIL") or ans.PROFILE["personal"]["email"]
    pw = os.getenv("WORKDAY_PASSWORD", "")
    if not pw:
        pw = "Jr!" + secrets.token_urlsafe(12)
        with open(_ENV_PATH, "a", encoding="utf-8") as f:
            f.write(f"\n# generated for Workday tenant accounts\n"
                    f"WORKDAY_PASSWORD={pw}\n")
        os.environ["WORKDAY_PASSWORD"] = pw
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
    """Progress-bar step name, lowercased ('' when not in the wizard)."""
    for sel in ("[data-automation-id='progressBarActiveStep']",
                "h2[data-automation-id='pageHeaderTitleText']", "h2"):
        try:
            el = page.locator(sel).first
            if el.count() and el.is_visible():
                return (el.inner_text() or "").strip().lower()
        except Exception:
            continue
    return ""


def _sign_in_or_create(page, email: str, pw: str) -> str:
    """Returns 'ok', 'verify' (email verification wall) or 'failed'."""
    body = ""
    try:
        body = (page.inner_text("body", timeout=4000) or "").lower()
    except Exception:
        pass
    if "sign in" not in body and "create account" not in body:
        return "ok"  # already signed in on this tenant profile

    # try sign-in first (account may exist from an earlier application)
    _click_if(page, "signInLink")
    signed = (_fill_aid(page, "email", email, {}, "email")
              and _fill_aid(page, "password", pw, {}, "password")
              and _click_if(page, "signInSubmitButton", 3000))
    if signed:
        try:
            err = page.locator("[data-automation-id='errorMessage']").first
            if not (err.count() and err.is_visible()):
                return "ok"
        except Exception:
            return "ok"

    # create the account
    _click_if(page, "createAccountLink")
    ok = (_fill_aid(page, "email", email, {}, "email")
          and _fill_aid(page, "password", pw, {}, "password")
          and _fill_aid(page, "verifyPassword", pw, {}, "verifyPassword"))
    if not ok:
        return "failed"
    try:  # some tenants require the account-creation consent checkbox
        cb = page.locator("[data-automation-id='createAccountCheckbox'] input,"
                          "input[type=checkbox]").first
        if cb.count() and cb.is_visible() and not cb.is_checked():
            cb.check()
    except Exception:
        pass
    _click_if(page, "createAccountSubmitButton", 4000)
    try:
        body = (page.inner_text("body", timeout=4000) or "").lower()
    except Exception:
        body = ""
    if "verify" in body and "email" in body:
        return "verify"
    if "sign in" in body and "password" in body and \
            "create account" in body:
        return "failed"
    return "ok"


def _workday_dropdowns(page, company: str, filled: dict, unanswered: list):
    """Workday selects are <button aria-haspopup=listbox> → [role=option]."""
    try:
        btns = page.locator("button[aria-haspopup='listbox']:visible")
        for i in range(min(btns.count(), 30)):
            el = btns.nth(i)
            try:
                current = (el.inner_text() or "").strip().lower()
                if current and current not in ("select one", "select", ""):
                    continue
                label = _label_for(page, el)
                if not label:
                    continue
                el.click()
                page.wait_for_timeout(500)
                opts = page.locator("[role=option]:visible")
                options = [t.strip() for t in opts.all_inner_texts() if t.strip()]
                val = ans.answer_for(label, options=options or None,
                                     company=company)
                if val and options and val in options:
                    opts.filter(has_text=re.compile(
                        f"^{re.escape(val)}$")).first.click()
                    filled[label] = val
                else:
                    page.keyboard.press("Escape")
                    if label:
                        unanswered.append(label)
            except Exception:
                try:
                    page.keyboard.press("Escape")
                except Exception:
                    pass
                continue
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


_MAX_STEPS = 8


_CONFIRM_MARKERS = ("thank", "application submitted", "successfully submitted",
                    "we have received", "we've received")


def fill(app: dict, do_submit: bool = False) -> FillResult:
    """Fill a Workday application up to the final submit.

    do_submit=True (review-gate approved only): clicks Submit on the Review
    step and verifies the confirmation. Returns status 'submitted' then."""
    if not app.get("resume_filename") or not os.path.exists(
            app["resume_filename"]):
        return FillResult("error", error="tailored resume PDF missing")
    email, pw = _credentials()
    company = app.get("company") or ""
    filled: dict = {}
    unanswered: list = []

    with sync_playwright() as p:
        ctx = None
        try:
            ctx = _launch(p)
            page = ctx.new_page()
            page.goto(app["url"], timeout=_NAV_TIMEOUT_MS,
                      wait_until="domcontentloaded")
            page.wait_for_timeout(3000)

            # Apply → prefer the resume-autofill flow
            _click_if(page, "adventureButton", 2000)  # "Apply"
            if not _click_if(page, "autofillWithResume", 2500):
                _click_if(page, "applyManually", 2500)

            auth = _sign_in_or_create(page, email, pw)
            if auth == "verify":
                return FillResult("captcha", answers=filled,
                                  screenshot=_shot(page, app["app_id"]),
                                  error="workday email verification required")
            if auth == "failed":
                return FillResult("error", answers=filled,
                                  error="workday sign-in/create failed")
            page.wait_for_timeout(3000)

            uploaded = False
            for _ in range(_MAX_STEPS):
                if _has_captcha(page):
                    return FillResult("captcha", answers=filled,
                                      screenshot=_shot(page, app["app_id"]))
                marker = _page_marker(page)
                if "review" in marker:
                    if not do_submit:
                        # the safety stop: screenshot review, never submit
                        return FillResult(
                            "filled", answers=filled,
                            screenshot=_shot(page, app["app_id"]),
                            unanswered=sorted(set(unanswered)))
                    _shot(page, app["app_id"])
                    if not (_click_if(page, "bottom-navigation-next-button",
                                      5000)
                            or _click_if(page, "pageFooterNextButton", 5000)):
                        return FillResult("error", answers=filled,
                                          error="submit button not found")
                    try:
                        body = (page.inner_text("body", timeout=6000)
                                or "").lower()
                    except Exception:
                        body = ""
                    _shot(page, app["app_id"])  # post-submit evidence
                    if any(m in body for m in _CONFIRM_MARKERS):
                        return FillResult("submitted", answers=filled)
                    return FillResult(
                        "error", answers=filled,
                        error="submit clicked, confirmation not detected")
                if not uploaded:
                    _upload_resume_wd(page, app["resume_filename"], filled)
                    uploaded = "resume" in filled
                # generic passes: known ids first, then label-driven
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
                _workday_dropdowns(page, company, filled, unanswered)
                _answer_custom_fields(page, app, filled, unanswered)

                before = page.url + "|" + marker
                if not (_click_if(page, "bottom-navigation-next-button", 3500)
                        or _click_if(page, "pageFooterNextButton", 3500)):
                    break
                page.wait_for_timeout(2500)
                # error banner means required fields block progress
                try:
                    banner = page.locator(
                        "[data-automation-id='errorBanner']").first
                    if banner.count() and banner.is_visible() and \
                            page.url + "|" + _page_marker(page) == before:
                        return FillResult(
                            "error", answers=filled,
                            screenshot=_shot(page, app["app_id"]),
                            error="required fields unanswered: "
                                  + "; ".join(sorted(set(unanswered))[:8]),
                            unanswered=sorted(set(unanswered)))
                except Exception:
                    pass

            # didn't reach an explicit Review step — park what we have
            return FillResult("filled", answers=filled,
                              screenshot=_shot(page, app["app_id"]),
                              unanswered=sorted(set(unanswered)))
        except Exception as e:
            return FillResult("error", answers=filled, error=str(e)[:300])
        finally:
            if ctx is not None:
                ctx.close()
