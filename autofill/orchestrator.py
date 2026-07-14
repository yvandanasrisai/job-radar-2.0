"""Orchestrator — the conductor. Drives one application through a state machine:

  ANALYZE → NAVIGATE → AUTH → FILL → VALIDATE(per page) → REVIEW

Each state logs a checkpoint (autofill.checkpoints) so a stuck run names the
exact failing stage instead of an opaque error. Deterministic specialists do
the work; a bounded LLM fallback agent handles unknown pages during NAVIGATE.
Never submits — returns a FillResult the tracker reviews (Approve = replay).
"""
import os

import autofill.browser_bootstrap  # noqa: F401
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

from autofill import checkpoints as ck
from autofill import site_analyzer, portal_auth

_LLM_NAV_BUDGET = int(os.getenv("AUTOFILL_LLM_NAV_BUDGET", "4"))
_FILLER_PLATFORMS = ("greenhouse", "lever", "ashby", "workday")


def _open_page(ctx, app):
    """Return (page, external_url, platform_hint, err). Handles the LinkedIn
    hop for linkedin-sourced jobs, else navigates the cached/apply URL."""
    from autofill.router import ats_platform_for, sniff_platform
    from autofill.ats import _NAV_TIMEOUT_MS
    src = app.get("url") or ""
    cached = app.get("apply_url") or ""
    # A cached resolved apply URL always wins — no LinkedIn hop needed
    # (faster, and immune to LinkedIn session loss).
    if cached and "linkedin.com" not in cached.lower():
        page = ctx.new_page()
        page.goto(cached, timeout=_NAV_TIMEOUT_MS, wait_until="domcontentloaded")
        page.wait_for_timeout(2500)
        return page, cached, (app.get("apply_platform")
                              or ats_platform_for(cached)), ""
    if ats_platform_for(src) == "linkedin":
        # try the guest-API resolution first — no LinkedIn login required
        from autofill.router import _linkedin_external_apply_url, _normalize_apply_url
        guest = _linkedin_external_apply_url(src)
        if guest and "linkedin.com" not in guest.lower():
            guest = _normalize_apply_url(guest)
            page = ctx.new_page()
            page.goto(guest, timeout=_NAV_TIMEOUT_MS,
                      wait_until="domcontentloaded")
            page.wait_for_timeout(2500)
            plat = ats_platform_for(guest)
            if plat == "other":
                plat = sniff_platform(guest) or "other"
            return page, guest, plat, ""
        from autofill.li_session import open_ats_from_linkedin
        ats_page, external, easy, hint = open_ats_from_linkedin(ctx, src)
        if hint == "closed":
            return None, "", "", "LinkedIn posting closed"
        if hint == "login_failed":
            return None, "", "", "LinkedIn login required"
        if easy:
            return None, "", "", "Easy Apply — manual only"
        if not ats_page or not external:
            return None, "", "", "could not reach company apply page from LinkedIn"
        plat = ats_platform_for(external)
        if plat == "other":
            plat = sniff_platform(external) or "other"
        return ats_page, external, plat, ""
    # direct apply URL
    url = app.get("apply_url") or src
    if not url:
        return None, "", "", "no apply URL"
    page = ctx.new_page()
    page.goto(url, timeout=_NAV_TIMEOUT_MS, wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    return page, url, ats_platform_for(url), ""


def _handle_identity_gate(page) -> bool:
    """iCIMS / SmartRecruiters 'Enter your email → Continue' pages: an email
    field with NO password is an identity gate, not an auth wall. Fill
    APPLY_EMAIL and Continue to reach the real form. (Blocked iCIMS #347.)"""
    try:
        email_sel = ("input[type=email]:visible, "
                     "input[id*='email' i]:visible, "
                     "input[name*='email' i]:visible")
        if not page.locator(email_sel).count():
            return False
        if page.locator("input[type=password]:visible").count():
            return False  # real auth wall — portal_auth handles it
        body = (page.inner_text("body", timeout=2000) or "").lower()
        if not any(k in body for k in ("enter your", "email", "get started",
                                       "returning", "start your application")):
            return False
        import os
        from config import APPLY_EMAIL
        em = (os.getenv("APPLY_EMAIL") or APPLY_EMAIL or "").strip()
        if not em:
            return False
        page.locator(email_sel).first.fill(em)
        for sel in ("button:has-text('Continue'):visible",
                    "button:has-text('Next'):visible",
                    "button:has-text('Get Started'):visible",
                    "button:has-text('Start'):visible",
                    "button[type=submit]:visible"):
            b = page.locator(sel).first
            if b.count() and b.is_visible() and b.is_enabled():
                b.click()
                page.wait_for_timeout(2800)
                return True
    except Exception:
        pass
    return False


def _navigate_to_form(page, app, platform) -> bool:
    """Reach the application form; LLM fallback for unknown portals."""
    from autofill import agent
    agent.dismiss_overlays(page)
    agent._click_job_seeker_account(page)
    agent.ensure_application_tab(page)
    if site_analyzer.has_application_form(page):
        return True
    agent.navigate_to_application_form(page)
    if site_analyzer.has_application_form(page):
        return True
    # email-first identity gate (iCIMS / SmartRecruiters) — then re-check
    if _handle_identity_gate(page):
        agent.dismiss_overlays(page)
        if site_analyzer.has_application_form(page):
            return True
    # bounded LLM fallback for portals we have no selectors for
    for _ in range(_LLM_NAV_BUDGET):
        action = agent.llm_next_action(
            page, "reach the job application form so it can be filled")
        if not action:
            break
        kind = (action.get("action") or "").lower()
        if kind in ("done", "stuck"):
            break
        if not agent.apply_llm_action(page, action):
            break
        if site_analyzer.has_application_form(page):
            return True
    return site_analyzer.has_application_form(page)


def apply(app: dict, do_submit: bool = False):
    """Run one application through the orchestrated state machine."""
    from autofill.ats import (FillResult, FillCtx, _launch, _run_filler,
                              _finalize_fill, _has_captcha, _shot,
                              acquire_browser)
    from autofill.validate import validate_page, remediate

    aid = app["app_id"]
    if not app.get("resume_filename") or not os.path.exists(
            app.get("resume_filename") or ""):
        return FillResult("error", error="tailored resume PDF missing")

    ck.reset(aid)
    filled: dict = {}
    unanswered: list = []

    with acquire_browser():
        with sync_playwright() as p:
            ctx = None
            try:
                ctx = _launch(p)
                page, external, platform, err = _open_page(ctx, app)
                if err:
                    ck.log(aid, ck.ANALYZE, ck.FAILED, platform, err)
                    return FillResult("error", error=err)

                # ── ANALYZE ────────────────────────────────────────────────
                detected, how = site_analyzer.detect_platform(page)
                platform = detected or platform
                ck.log(aid, ck.ANALYZE, ck.OK, platform, f"via {how}")

                if _has_captcha(page):
                    shot = _shot(page, aid)
                    ck.log(aid, ck.NAVIGATE, ck.BLOCKED, platform, "captcha", shot)
                    return FillResult("captcha", screenshot=shot,
                                      error="captcha at landing")

                # ── NAVIGATE + AUTH ────────────────────────────────────────
                # Workday is apply→auth→wizard: its own filler owns apply +
                # auth (portal_auth) + the per-page wizard. Everything else
                # is navigate-to-form then auth here.
                from autofill import agent
                if platform == "workday":
                    agent.dismiss_overlays(page)
                    ck.log(aid, ck.NAVIGATE, ck.OK, platform,
                           "workday wizard handles apply+auth")
                    ck.log(aid, ck.AUTH, ck.SKIPPED, platform,
                           "handled inside workday wizard")
                else:
                    reached = _navigate_to_form(page, app, platform)
                    detected, how = site_analyzer.detect_platform(page)
                    platform = detected or platform
                    ck.log(aid, ck.NAVIGATE,
                           ck.OK if reached else ck.BLOCKED, platform,
                           "form reached" if reached else "form not reached",
                           _shot(page, aid))

                    auth = portal_auth.authenticate(page, platform, app)
                    if auth.status == "verify_pending":
                        shot = _shot(page, aid)
                        ck.log(aid, ck.AUTH, ck.BLOCKED, platform, auth.detail, shot)
                        return FillResult(
                            "captcha", screenshot=shot,
                            error=f"auth: {auth.detail} — sign in once in the "
                                  "autofill browser, then requeue")
                    if auth.status == "failed":
                        shot = _shot(page, aid)
                        ck.log(aid, ck.AUTH, ck.FAILED, platform, auth.detail, shot)
                        return FillResult(
                            "needs_attention", screenshot=shot,
                            unanswered=[{"label": "portal login", "options": [],
                                         "required": True}],
                            validation_errors=[{"field": "portal login",
                                                "kind": "auth_failed",
                                                "message": auth.detail}],
                            error=f"auth failed: {auth.detail}")
                    ck.log(aid, ck.AUTH, ck.OK if auth.past else ck.SKIPPED,
                           platform, auth.detail)
                    page.wait_for_timeout(1500)

                # ── FILL ───────────────────────────────────────────────────
                if _has_captcha(page):
                    shot = _shot(page, aid)
                    ck.log(aid, ck.FILL, ck.BLOCKED, platform, "captcha", shot)
                    return FillResult("captcha", screenshot=shot)

                ctxf = FillCtx(app=app, allow_llm=True)
                filler_platform = platform if platform in _FILLER_PLATFORMS \
                    else "other"
                early = _run_filler(page, app, filler_platform, filled,
                                   unanswered, ctxf)
                if early is not None:
                    # workday.fill_on_page result, or a generic auth-fail result
                    ck.log(aid, ck.FILL, ck.OK if early.status == "filled"
                           else ck.BLOCKED, platform,
                           early.error or early.status, early.screenshot or "")
                    if early.status == "filled":
                        _cache_resolved(app, external, platform)
                    return _tag_review(early, aid, platform)
                ck.log(aid, ck.FILL, ck.OK, platform,
                       f"{len(filled)} fields")

                # ── VALIDATE (single-page ATS: greenhouse/lever/ashby/generic)
                ok, issues = validate_page(page, filler_platform, filled)
                if not ok:
                    fixed, still = remediate(page, issues, ctx=ctxf,
                                             company=app.get("company") or "",
                                             app=app)
                    ok, issues = validate_page(page, filler_platform, filled)
                    ck.log(aid, ck.VALIDATE,
                           ck.OK if ok else ck.BLOCKED, platform,
                           f"fixed={len(fixed)} remaining={len(issues)}")
                else:
                    ck.log(aid, ck.VALIDATE, ck.OK, platform, "clean")

                # ── REVIEW ─────────────────────────────────────────────────
                result = _finalize_fill(page, app, filled, unanswered, ctxf,
                                        filler_platform)
                # cache the resolved URL on any real form outcome (also
                # needs_attention) so re-runs skip the LinkedIn hop entirely
                if result.status in ("filled", "needs_attention"):
                    _cache_resolved(app, external, platform)
                result = _run_reviewer(result, app, aid, platform)
                ck.log(aid, ck.REVIEW,
                       ck.OK if result.status == "filled" else ck.BLOCKED,
                       platform, result.error or result.status,
                       result.screenshot or "")
                return result

            except PWTimeout:
                ck.log(aid, "ERROR", ck.FAILED, "", "page load timed out")
                return FillResult("error", error="page load timed out")
            except Exception as e:
                ck.log(aid, "ERROR", ck.FAILED, "", str(e)[:200])
                return FillResult("error", error=str(e)[:300])
            finally:
                if ctx is not None:
                    ctx.close()


def _cache_resolved(app, external, platform):
    try:
        from database import set_resolved_apply
        if external and "linkedin.com" not in external:
            set_resolved_apply(app["app_id"], external, platform)
    except Exception:
        pass


def _run_reviewer(result, app, aid, platform):
    """Final coherence pass — a 'filled' result must also pass the reviewer.
    Not clean → demote to needs_attention with the issues named. Flag-only."""
    if result.status != "filled":
        return result
    try:
        from autofill import reviewer
        rep = reviewer.review_answers(result.answers, result.unanswered, app,
                                      result.validation_errors)
    except Exception as e:
        ck.log(aid, ck.REVIEW, ck.FAILED, platform, f"reviewer crashed: {e}")
        return result
    result.review_report = rep
    if not rep["clean"]:
        result.status = "needs_attention"
        result.validation_errors = (result.validation_errors or []) + [
            {"field": i["field"], "kind": f"review_{i['check']}",
             "message": i["message"]} for i in rep["issues"]]
        result.error = ("reviewer: "
                        + "; ".join(i["field"][:30] for i in rep["issues"][:4]))
        ck.log(aid, ck.REVIEW, ck.BLOCKED, platform,
               f"reviewer found {len(rep['issues'])} issue(s)")
    return result


def _tag_review(result, aid, platform):
    result = _run_reviewer(result, aid_app_stub(aid), aid, platform)
    ck.log(aid, ck.REVIEW,
           ck.OK if result.status == "filled" else ck.BLOCKED,
           platform, result.error or result.status)
    return result


def aid_app_stub(aid):
    try:
        from database import get_application
        return get_application(aid) or {"app_id": aid}
    except Exception:
        return {"app_id": aid}
