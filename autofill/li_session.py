"""Logged-in LinkedIn browser session helpers.

LinkedIn stopped exposing companyApplyUrl/applyUrl in the guest posting HTML
(it now sits behind a contextual sign-in modal), so the external apply URL can
only be read by a signed-in member. These helpers reuse the same persistent
Chromium profile as the ATS filler, so a login survives between runs and any
MFA/checkpoint wall is a one-time human event (pushed to the phone).
"""
import random
import re
import time
from urllib.parse import parse_qs, unquote, urlparse

from playwright.sync_api import sync_playwright

from config import LINKEDIN_EMAIL, LINKEDIN_PASSWORD

_NAV_TIMEOUT_MS = 45_000


def _push(msg: str, title: str = "JobRadar LinkedIn", priority: str = "high"):
    try:
        from notify_push import push
        push(msg, title=title, priority=priority)
    except Exception:
        pass


def _is_logged_in(page) -> bool:
    """Signed-in when we sit on a member page with no auth form in sight.

    (The 2026 UI randomizes ids/classes — #global-nav is gone — so detect by
    URL + absence of a password field instead of specific nav markup.)"""
    try:
        url = page.url.lower()
        if any(k in url for k in ("/login", "authwall", "checkpoint",
                                  "challenge", "signup")):
            return False
        return page.locator("input[type=password]:visible").count() == 0
    except Exception:
        return False


def _human_type(loc, text: str):
    loc.click()
    loc.type(text, delay=random.uniform(60, 140))


def ensure_login(page) -> bool:
    """Sign the persistent profile into LinkedIn if it isn't already.

    Returns True when a member session is active. A security checkpoint /
    MFA wall pushes a phone notification and returns False (human loop).
    """
    page.goto("https://www.linkedin.com/feed/", timeout=_NAV_TIMEOUT_MS,
              wait_until="domcontentloaded")
    time.sleep(2)
    if _is_logged_in(page):
        return True
    if not (LINKEDIN_EMAIL and LINKEDIN_PASSWORD):
        _push("LinkedIn session expired and no credentials in .env — "
              "log in once in the autofill browser.")
        return False

    page.goto("https://www.linkedin.com/login", timeout=_NAV_TIMEOUT_MS,
              wait_until="domcontentloaded")
    try:
        # ids are randomized on the 2026 login page and a hidden duplicate
        # form precedes the real one — select visible inputs by type
        email_loc = page.locator(
            "input[type=email]:visible, "
            "input[autocomplete*='username']:visible").first
        pass_loc = page.locator("input[type=password]:visible").first
        _human_type(email_loc, LINKEDIN_EMAIL)
        time.sleep(random.uniform(0.5, 1.2))
        _human_type(pass_loc, LINKEDIN_PASSWORD)
        time.sleep(random.uniform(0.4, 1.0))
        page.locator("button[type=submit]:visible, "
                     "button:has-text('Sign in'):visible").last.click()
    except Exception as e:
        _push(f"LinkedIn login form interaction failed: {type(e).__name__}")
        return False

    # the post-login redirect can take a while; poll instead of a fixed wait
    for _ in range(20):
        time.sleep(3)
        url = page.url.lower()
        if "checkpoint" in url or "challenge" in url or "captcha" in url:
            _push("LinkedIn security check hit during login — open the "
                  "autofill browser once to clear it.")
            return False
        if "/login" not in url and _is_logged_in(page):
            return True
    if _is_logged_in(page):
        return True
    _push("LinkedIn login did not complete (wrong password or new wall) — "
          "check the autofill browser.")
    return False


def _unwrap_redirect(url: str) -> str:
    """LinkedIn interstitials wrap the target in ?url= / ?redirect= params."""
    try:
        q = parse_qs(urlparse(url).query)
        for key in ("url", "redirect", "redirectUrl", "destination"):
            if key in q and q[key]:
                cand = unquote(q[key][0])
                if cand.startswith("http"):
                    return cand
    except Exception:
        pass
    return url


# Visible apply CTAs on a job page. Excludes look-alikes: "Saved"/"Save",
# "Set alert", "Applied", and the company-interest "I'm interested" toggle.
_CTA_JS = """() => {
  const out = [];
  for (const el of document.querySelectorAll('a, button')) {
    if (!(el.offsetWidth || el.offsetHeight)) continue;
    const text = (((el.innerText || '') + ' ' +
                   (el.getAttribute('aria-label') || ''))
                  .toLowerCase().replace(/\\s+/g, ' ').trim());
    if (!/\\bapply\\b/.test(text)) continue;
    if (/\\b(applied|save|alert|premium)\\b/.test(text)) continue;
    out.push({tag: el.tagName, text: text.slice(0, 100), href: el.href || ''});
  }
  return out;
}"""


def _find_apply_button(page):
    """(locator, is_easy_apply) for a clickable apply CTA, or (None, False)."""
    for sel in ("button.jobs-apply-button",
                ".jobs-apply-button--top-card button",
                "button[data-live-test-job-apply-button]",
                "a[aria-label*='Apply on company website']",
                "button:has-text('Easy Apply')",
                "a:text-is('Apply')", "button:text-is('Apply')"):
        loc = page.locator(sel)
        for i in range(min(loc.count(), 4)):
            btn = loc.nth(i)
            try:
                if btn.is_visible():
                    text = ((btn.inner_text() or "") + " " +
                            (btn.get_attribute("aria-label") or "")).lower()
                    return btn, "easy apply" in text
            except Exception:
                continue
    return None, False


def resolve_external_apply(job_url: str, ctx=None) -> tuple[str | None, bool]:
    """Open a LinkedIn posting signed-in and pull the external apply URL.

    Returns (external_url | None, is_easy_apply). Easy Apply postings return
    (None, True); login/checkpoint failures and unknowns return (None, False).
    Pass an existing persistent context via `ctx` to batch several postings
    in one browser session.
    """
    if ctx is not None:
        return _resolve_in_ctx(ctx, job_url)
    from autofill.ats import _launch
    with sync_playwright() as p:
        browser = _launch(p)
        try:
            return _resolve_in_ctx(browser, job_url)
        finally:
            browser.close()


def _resolve_in_ctx(ctx, job_url: str) -> tuple[str | None, bool]:
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    if not ensure_login(page):
        return None, False

    page.goto(job_url, timeout=_NAV_TIMEOUT_MS, wait_until="domcontentloaded")
    time.sleep(random.uniform(2.5, 4.5))
    try:
        page.evaluate("window.scrollTo(0, 0)")
    except Exception:
        pass

    # Fast path: the offsite Apply CTA is an <a> whose href wraps the real
    # ATS URL in a linkedin.com/safety/go?url=... redirect — read it, no click.
    try:
        ctas = page.evaluate(_CTA_JS)
    except Exception:
        ctas = []
    for c in ctas:
        if c.get("href"):
            final = _unwrap_redirect(c["href"])
            if (final.startswith("http")
                    and "linkedin.com" not in urlparse(final).netloc):
                return final, False
    if any("easy apply" in c["text"] for c in ctas):
        return None, True

    # Click fallback (CTA rendered as a JS button with no href)
    btn, easy = _find_apply_button(page)
    if btn is None:
        return None, False
    if easy:
        return None, True

    # Offsite apply: the click opens the company site in a new tab (sometimes
    # after a "job search safety reminder" interstitial in the same tab).
    # Easy Apply with an ambiguous label ("I'm interested") opens a modal
    # wizard instead — no new page.
    new_page = None
    try:
        with ctx.expect_page(timeout=15_000) as pinfo:
            btn.click()
        new_page = pinfo.value
    except Exception:
        # no new tab — Easy Apply modal? safety-reminder interstitial?
        try:
            modal = page.locator("div[role=dialog]:visible").first
            if modal.is_visible(timeout=3000):
                mtext = (modal.inner_text() or "").lower()
                cont = modal.locator(
                    "button:has-text('Continue applying'), "
                    "button:has-text('Continue')").first
                if cont.count() and cont.is_visible():
                    try:
                        with ctx.expect_page(timeout=10_000) as pinfo:
                            cont.click()
                        new_page = pinfo.value
                    except Exception:
                        new_page = None
                elif ("submit" in mtext or "next" in mtext or
                        "contact info" in mtext or "resume" in mtext):
                    # Easy Apply wizard — close without saving and report
                    try:
                        modal.locator(
                            "button[aria-label*='Dismiss'], "
                            "button[aria-label*='dismiss']").first.click()
                        page.locator(
                            "button:has-text('Discard')").first.click(timeout=3000)
                    except Exception:
                        pass
                    return None, True
        except Exception:
            pass

    target = new_page if new_page is not None else page
    try:
        target.wait_for_load_state("domcontentloaded", timeout=_NAV_TIMEOUT_MS)
    except Exception:
        pass
    # let client-side redirect chains (trackers → ATS) settle
    final = target.url
    for _ in range(10):
        time.sleep(1.5)
        if target.url == final and not target.url.startswith("about:"):
            break
        final = target.url
    final = _unwrap_redirect(target.url)
    if new_page is not None:
        try:
            new_page.close()
        except Exception:
            pass
    if final.startswith("http") and "linkedin.com" not in urlparse(final).netloc:
        return final, False
    return None, False


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("usage: python -m autofill.li_session <linkedin job url>")
        sys.exit(2)
    url, easy = resolve_external_apply(sys.argv[1])
    print(f"easy_apply={easy} external={url}")
