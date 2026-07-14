"""Tier-1 Playwright ATS filler: Greenhouse, Lever, Ashby.

Safety contract:
- fill() NEVER clicks submit. It fills, uploads the tailored PDF, screenshots
  the review state, and returns the answers for the tracker's approval card.
- submit() is only called from the review gate (tracker Approve button) or by
  the orchestrator when a platform's AUTO_SUBMIT flag + review-batch gate pass.
- submit() re-fills from stored autofill_answers (deterministic replay, no LLM).
- Captcha → park + push. Email OTP at submit → auto-fetch from Gmail when creds set.
"""
import autofill.browser_bootstrap  # noqa: F401 - PLAYWRIGHT_BROWSERS_PATH first

import json
import os
import re
import time
from dataclasses import dataclass, field

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
from rapidfuzz import fuzz

from config import OTP_POLL_INTERVAL_SEC, OTP_POLL_TIMEOUT_SEC, SHOTS_DIR
from autofill import answers as ans
from autofill.browser_lock import acquire_browser

BROWSER_PROFILE_DIR = r"C:\JobRadar\autofill\browser_profile"
_NAV_TIMEOUT_MS = 45_000
_STEP_TIMEOUT_MS = 8_000

# Keys stored inside autofill_answers that are not field values
_ANSWER_META_KEYS = ("_unanswered", "_parked", "_sources", "_validation")
_OVERRIDE_MATCH = 95
_ESSAY_HINTS = ("why ", "describe", "explain", "tell us", "cover letter",
                "research pitch", "additional information", "anything else",
                "compel", "interest in", "motivation")


_DEBUG = os.getenv("AUTOFILL_DEBUG", "").strip().lower() in (
    "1", "true", "yes", "on")


def _dbg(msg: str):
    if _DEBUG:
        try:
            print(f"[fill] {msg}", flush=True)
        except Exception:
            pass


def _park_entry(label: str, options: list | None = None,
                required: bool = True) -> dict:
    return {"label": label, "options": options or [], "required": required}


def _park_label(item) -> str:
    if isinstance(item, dict):
        return str(item.get("label") or "")
    return str(item)


def _normalize_parked(unanswered: list) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for item in unanswered:
        if isinstance(item, dict):
            label = str(item.get("label") or "")
            if not label or label in seen:
                continue
            seen.add(label)
            out.append({
                "label": label,
                "options": item.get("options") or [],
                "required": item.get("required", True),
            })
        elif item and str(item) not in seen:
            seen.add(str(item))
            out.append(_park_entry(str(item)))
    return out


def _append_park(unanswered: list, label: str,
                 options: list | None = None, required: bool = True):
    if not label:
        return
    unanswered.append(_park_entry(label, options, required))

_CAPTCHA_HOSTS = ("recaptcha", "hcaptcha", "turnstile", "challenges.cloudflare",
                  "arkoselabs", "funcaptcha")
_OTP_MARKERS = ("verification code", "verify your email", "one-time passcode",
                "enter the code", "security code")

_SUBMIT_SELECTORS = [
    "button[type=submit]",
    "input[type=submit]",
    "button:has-text('Submit application')",
    "button:has-text('Submit Application')",
    "button:has-text('Submit')",
]
_CONFIRMATION_MARKERS = ("thank", "application submitted", "we've received",
                         "we have received", "application received",
                         "successfully submitted", "confirmation")

_ATS_HOST_MARKERS = ("greenhouse.io", "lever.co", "ashbyhq.com",
                     "myworkdayjobs.com", "myworkdaysite.com",
                     "smartrecruiters.com", "icims.com", "taleo.net",
                     "oraclecloud.com", "amazon.jobs", "amazon.com",
                     "successfactors.com", "successfactors.eu")
_LINKEDIN_UI_MARKERS = ("i'm looking for", "easy apply", "sign in to apply",
                        "apply on company website", "how can we help")
_SKIP_FIELD_LABELS = ("i'm looking for", "search", "start a post", "message",
                      "email or phone", "type to search",
                      # anti-bot honeypots (Workday beecatcher etc.) — NEVER fill;
                      # any interaction flags us as a bot and blocks submit
                      "for robots", "robots only", "this input is for",
                      "leave this field", "leave this blank",
                      # optional secondary fields that fuzzy-match a primary rule
                      # and get wrongly stuffed (street→line2, phone→extension)
                      "address line 2", "phone extension", "extension")


class FillResult:
    def __init__(self, status: str, answers: dict | None = None,
                 screenshot: str | None = None, error: str = "",
                 unanswered: list | None = None,
                 sources: dict | None = None,
                 validation_errors: list | None = None):
        self.status = status            # filled | needs_attention | captcha | error
        self.answers = answers or {}
        self.screenshot = screenshot
        self.error = error
        self.unanswered = unanswered or []
        self.sources = sources or {}
        self.validation_errors = validation_errors or []


@dataclass
class FillCtx:
    """Fill session context: review fill (LLM ok) vs submit replay (no LLM)."""
    app: dict
    overrides: dict | None = None
    allow_llm: bool = True
    sources: dict = field(default_factory=dict)
    missed: list = field(default_factory=list)  # override/essay placement failures
    force_overrides: bool = False  # True during submit replay


def _field_overrides(raw: dict | None) -> dict:
    """Strip meta keys from stored autofill_answers."""
    if not raw:
        return {}
    return {k: v for k, v in raw.items()
            if k not in _ANSWER_META_KEYS and v is not None
            and not (isinstance(v, (list, dict)) and k.startswith("_"))}


def _override_for(label: str, overrides: dict) -> str | None:
    """Best stored answer for a label (exact / normalized / fuzzy ≥95)."""
    if not label or not overrides:
        return None
    if label in overrides and overrides[label] not in (None, ""):
        return str(overrides[label])
    norm = ans._norm(label)
    best, best_score = None, 0
    for k, v in overrides.items():
        if v in (None, "") or k.startswith("_"):
            continue
        kn = ans._norm(str(k))
        if kn == norm:
            return str(v)
        score = fuzz.token_set_ratio(norm, kn)
        if score > best_score:
            best, best_score = str(v), score
    return best if best_score >= _OVERRIDE_MATCH else None


def _looks_like_essay(label: str) -> bool:
    low = (label or "").lower()
    return any(h in low for h in _ESSAY_HINTS) or len(low) > 60


def resolve_answer(ctx: FillCtx, label: str,
                   options: list[str] | None = None,
                   *, essay: bool = False) -> str | None:
    """overrides → profile/learned → LLM (only if allow_llm)."""
    company = ctx.app.get("company") or ""
    ov = _override_for(label, _field_overrides(ctx.overrides))
    if ov is not None:
        if options:
            picked = ans._pick_option([str(o) for o in options], [ov])
            if picked:
                ctx.sources[label] = "override"
                return picked
            # literal override may still match an option exactly
            for o in options:
                if str(o).strip().lower() == ov.strip().lower():
                    ctx.sources[label] = "override"
                    return str(o)
            if ctx.force_overrides:
                ctx.missed.append(label)
                return None
        else:
            ctx.sources[label] = "override"
            return ov

    val = ans.answer_for(label, options=options, company=company)
    if val is not None:
        ctx.sources[label] = "profile"
        return val

    if essay:
        if not ctx.allow_llm:
            if ctx.force_overrides:
                ctx.missed.append(label)
            return None
        jd = ctx.app.get("description") or ""
        try:
            text = ans.free_text_answer(label, jd=jd, company=company,
                                        allow_llm=ctx.allow_llm)
        except Exception:
            text = None
        if text:
            ctx.sources[label] = "llm"
            return text
        if ctx.force_overrides or _looks_like_essay(label):
            ctx.missed.append(label)
    return None


def _page_host(page) -> str:
    from urllib.parse import urlparse
    try:
        return (urlparse(page.url).netloc or "").lower()
    except Exception:
        return ""


def _is_linkedin_page(page) -> bool:
    if "linkedin.com" in _page_host(page):
        return True
    try:
        body = (page.inner_text("body", timeout=2500) or "").lower()
        return any(m in body for m in _LINKEDIN_UI_MARKERS)
    except Exception:
        return False


def _is_ats_page(page) -> bool:
    from autofill.validate import is_ats_page
    return is_ats_page(page)


def _fill_quality_ok(filled: dict, page=None) -> bool:
    from autofill.validate import fill_quality_ok, is_ats_page
    if page is not None:
        return fill_quality_ok(page, filled)
    # fallback when page unavailable (legacy callers)
    real = [k for k, v in filled.items()
            if v and not str(k).startswith("_")
            and not any(s in str(k).lower() for s in _SKIP_FIELD_LABELS)]
    identity = any(
        any(idn in str(k).lower() for idn in
            ("first name", "last name", "email", "phone"))
        for k in filled if filled.get(k))
    if not identity:
        return False
    if filled.get("resume") and len(real) >= 3:
        return True
    if filled.get("resume"):
        return False
    return len(real) >= 2


def _skip_field_label(label: str) -> bool:
    low = (label or "").strip().lower()
    return not low or low == "search" or any(s in low for s in _SKIP_FIELD_LABELS)


_HONEYPOT_ATTR_RE = re.compile(r"beecatcher|honeypot|\bwebsite\b|for.?robots",
                               re.I)


def _is_honeypot(el) -> bool:
    """True for anti-bot trap inputs (Workday beecatcher, name=website, etc.).
    Filling them silently blocks the submit — always skip."""
    try:
        attrs = " ".join(filter(None, (
            el.get_attribute("name"), el.get_attribute("data-automation-id"),
            el.get_attribute("aria-label"), el.get_attribute("id"))))
        if _HONEYPOT_ATTR_RE.search(attrs or ""):
            return True
        # hidden/offscreen inputs that still count as visible are classic traps
        return el.evaluate(
            "e => e.getAttribute('tabindex') === '-1' && "
            "(e.getAttribute('aria-hidden') === 'true')")
    except Exception:
        return False


def _has_otp_wall(page) -> bool:
    """Email verification step (post-submit), distinct from captcha iframes."""
    try:
        body = (page.inner_text("body", timeout=3000) or "").lower()
        return any(m in body for m in _OTP_MARKERS)
    except Exception:
        return False


def _fill_otp_code(page, code: str) -> bool:
    """Type a verification code into single-field or per-digit inputs."""
    code = (code or "").strip().upper()
    if not code:
        return False
    for sel in ('input[autocomplete="one-time-code"]',
                'input[name*="verification"]',
                'input[name*="code"]',
                'input[placeholder*="code"]',
                'input[type="tel"]'):
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.fill(code)
                return True
        except Exception:
            continue
    try:
        boxes = page.locator("input[maxlength='1']:visible")
        n = min(boxes.count(), len(code))
        if n >= 6:
            for i in range(n):
                boxes.nth(i).fill(code[i])
            return True
    except Exception:
        pass
    return False


def _click_submit_or_verify(page) -> bool:
    for sel in _SUBMIT_SELECTORS + [
            "button:has-text('Verify')",
            "button:has-text('Confirm')",
            "button:has-text('Continue')"]:
        try:
            btn = page.locator(sel).first
            if btn.count() and btn.is_visible() and btn.is_enabled():
                btn.click()
                return True
        except Exception:
            continue
    return False


def _try_gmail_otp(page, since_ts: float) -> bool:
    """Poll Gmail for a code and submit it on the current page."""
    from datetime import datetime, timezone
    from autofill.gmail_otp import fetch_verification_code
    since = datetime.fromtimestamp(since_ts - 15, tz=timezone.utc)
    code = fetch_verification_code(
        since=since,
        timeout_sec=OTP_POLL_TIMEOUT_SEC,
        poll_sec=OTP_POLL_INTERVAL_SEC,
    )
    if not code or not _fill_otp_code(page, code):
        return False
    page.wait_for_timeout(1500)
    return _click_submit_or_verify(page)


def _launch(p):
    """Launch the persistent browser context.

    Priority: (1) CDP attach to a user-launched real Chrome when
    AUTOFILL_CDP_URL is set (hCaptcha-heavy portals); (2) branded Chrome
    channel (real-browser fingerprint, same persistent-context API);
    (3) bundled Chromium fallback."""
    from autofill.browser_bootstrap import (BROWSERS_PATH, chromium_binary_path,
                                            ensure_chromium_installed)
    # (1) CDP escape hatch — chrome.exe --remote-debugging-port=9222
    cdp = os.getenv("AUTOFILL_CDP_URL", "").strip()
    if cdp:
        try:
            browser = p.chromium.connect_over_cdp(cdp)
            ctx = browser.contexts[0] if browser.contexts else \
                browser.new_context(viewport={"width": 1280, "height": 1600})
            ctx.set_default_timeout(_STEP_TIMEOUT_MS)
            return ctx
        except Exception as e:
            print(f"[fill] CDP attach failed ({e}) — falling back to launch",
                  flush=True)

    headless = os.getenv("AUTOFILL_HEADLESS", "").strip().lower() in (
        "1", "true", "yes", "on")
    kwargs = dict(viewport={"width": 1280, "height": 1600},
                  args=["--disable-blink-features=AutomationControlled"])
    last_err = None
    # (2) real Chrome first (own profile dir — Chrome can refuse a profile
    #     written by a newer Chromium), (3) bundled Chromium fallback.
    force_chromium = os.getenv("AUTOFILL_FORCE_CHROMIUM", "").strip().lower() \
        in ("1", "true", "yes", "on")
    attempts = ([{}] if force_chromium
                else [{"channel": "chrome"}, {}])
    for extra in attempts:
        profile_dir = (BROWSER_PROFILE_DIR + "_chrome"
                       if extra.get("channel") == "chrome"
                       else BROWSER_PROFILE_DIR)
        os.makedirs(profile_dir, exist_ok=True)
        for retry in range(2):
            try:
                ctx = p.chromium.launch_persistent_context(
                    profile_dir, headless=headless, **kwargs, **extra)
                ctx.set_default_timeout(_STEP_TIMEOUT_MS)
                return ctx
            except Exception as e:
                last_err = e
                msg = str(e).lower()
                if extra.get("channel") == "chrome":
                    break  # branded Chrome unusable → bundled Chromium
                if retry == 0 and "executable doesn't exist" in msg:
                    ensure_chromium_installed()
                    continue
                if not headless and "spawn" in msg:
                    headless = True
                    continue
                break
    hint = chromium_binary_path() or "missing"
    raise RuntimeError(
        f"Browser launch failed (binary={hint}): {last_err}") from last_err


def _shot(page, app_id: int, suffix: str = "") -> str:
    """Screenshot path: `{app_id}.png` (review) or `{app_id}_{suffix}.png`.

    Prefer viewport shot first (fast, small). Fall back to full_page only if
    viewport fails — tall full-page PNGs were freezing the Streamlit tracker.
    """
    os.makedirs(SHOTS_DIR, exist_ok=True)
    name = f"{app_id}_{suffix}.png" if suffix else f"{app_id}.png"
    path = os.path.join(SHOTS_DIR, name)
    try:
        page.screenshot(path=path, full_page=False, timeout=8000)
    except Exception:
        try:
            page.screenshot(path=path, full_page=True, timeout=12000)
        except Exception:
            try:
                page.screenshot(path=path, timeout=5000)
            except Exception:
                pass
    return path


_CHALLENGE_MARKERS = ("verify you are human", "just a moment",
                      "checking your browser", "please complete the security check")


def _has_captcha(page) -> bool:
    """True only for a *visible* challenge. ATS forms (e.g. Greenhouse) embed an
    invisible reCAPTCHA badge on every page — that must NOT park the job."""
    try:
        body = (page.inner_text("body", timeout=3000) or "").lower()
        if any(m in body for m in _OTP_MARKERS + _CHALLENGE_MARKERS):
            return True
        # a challenge iframe the user would actually have to solve is big;
        # the passive badge is ~60px and anchored to the corner
        sel = ", ".join(f"iframe[src*='{h}']" for h in _CAPTCHA_HOSTS)
        frames = page.locator(sel)
        for i in range(min(frames.count(), 10)):
            el = frames.nth(i)
            try:
                if not el.is_visible():
                    continue
                box = el.bounding_box()
                if box and box["height"] > 120 and box["width"] > 200:
                    return True
            except Exception:
                continue
        return False
    except Exception:
        return False


_IDENTITY_KEYS = ("first name", "last name", "email", "phone", "full name",
                  "given name", "legal first", "legal last")


def _is_identity_label(label: str) -> bool:
    n = ans._norm(label)
    return any(k in n for k in _IDENTITY_KEYS)


def _try_fill(page, selector: str, value: str, filled: dict, label: str,
              ctx: FillCtx | None = None) -> bool:
    """Fill a selector. Overwrites wrong prefilled identity fields."""
    try:
        loc = page.locator(selector).first
        if loc.count() and loc.is_visible():
            existing = (loc.input_value() or "").strip()
            want = str(value).strip()
            force = bool(ctx and ctx.force_overrides and value)
            identity_fix = (
                existing and want and existing != want
                and _is_identity_label(label)
            )
            if existing and not force and not identity_fix:
                filled[label] = existing
                if ctx is not None:
                    ctx.sources[label] = "existing"
                return True
            if existing and (force or identity_fix) and existing == want:
                filled[label] = existing
                if ctx is not None:
                    ctx.sources[label] = "override" if force else "profile"
                return True
            loc.fill(want)
            filled[label] = want
            if ctx is not None:
                if force:
                    ctx.sources[label] = "override"
                elif identity_fix:
                    ctx.sources[label] = "profile"
                else:
                    ctx.sources[label] = "profile"
            return True
    except Exception:
        pass
    return False


def _click_combobox_option(page, options: list[str], val: str) -> str | None:
    """Click a visible [role=option] matching val at >=85 fuzzy. Returns picked text."""
    if not options or not val:
        return None
    picked = ans._pick_option(options, [str(val)])
    if not picked:
        return None
    try:
        vis = page.locator("[role=option]:visible")
        vis.filter(has_text=re.compile(
            re.escape(picked), re.I)).first.click()
        return picked
    except Exception:
        return None


def _upload_resume(page, resume_path: str, filled: dict) -> bool:
    """Attach the tailored PDF to the first visible/attached file input."""
    try:
        inputs = page.locator("input[type=file]")
        for i in range(inputs.count()):
            el = inputs.nth(i)
            name = (el.get_attribute("name") or "") + (el.get_attribute("id") or "")
            # prefer inputs that look resume-ish; fall back to the first one
            if i == 0 or re.search(r"resume|cv", name, re.I):
                el.set_input_files(resume_path)
                filled["resume"] = os.path.basename(resume_path)
                time.sleep(2)  # let async upload/parse settle
                return True
    except Exception:
        pass
    return False


def _combobox_value_readback(page, el, expect: str = "") -> str:
    """The value a React select ACTUALLY shows after our pick.

    Precise: react-select renders the committed choice in a
    select__single-value node inside select__control (verified live on
    Greenhouse). Falls back to the input's own value for plain comboboxes.
    Returns '' when nothing is committed (placeholder still showing)."""
    try:
        v = el.evaluate(
            """e => {
                const c = e.closest("[class*='select__control'],"
                                    + "[class*='select-shell']");
                if (c) {
                    const sv = c.querySelector(
                        "[class*='select__single-value'],"
                        + "[class*='singleValue']");
                    return sv ? (sv.innerText || '').trim() : '';
                }
                return '';
            }""").strip()
        if v:
            return v
    except Exception:
        pass
    try:
        v = (el.input_value() or "").strip()
        if v and not v.lower().startswith("select"):
            return v
    except Exception:
        pass
    return ""


def _readback_matches(got: str, expect: str) -> bool:
    """Did the committed value match what we picked? Compound widgets render
    the choice differently than the option text (country picker shows
    '+1'/flag for 'United States +1') — fuzzy-compare, don't string-compare."""
    if not got:
        return False
    if not expect:
        return True
    g, e = got.strip().lower(), expect.strip().lower()
    if g == e or g.startswith(e) or e.startswith(g) or g in e or e in g:
        return True
    from rapidfuzz import fuzz as _fz, utils as _fu
    return _fz.partial_ratio(g, e, processor=_fu.default_process) >= 80


def _click_option_and_verify(page, el, vis, picked: str) -> bool:
    """Commit an option on a react-select and VERIFY it took.

    Order (all verified live on Greenhouse): option click → readback;
    else keyboard type+Enter → readback. Never report success without
    the committed value actually showing."""
    try:
        vis.filter(has_text=re.compile(re.escape(picked), re.I)).first.click()
        page.wait_for_timeout(500)
    except Exception:
        pass
    if _readback_matches(_combobox_value_readback(page, el), picked):
        return True
    # keyboard path: click to (re)open, type the pick, Enter commits the
    # highlighted match — canonical react-select interaction
    try:
        el.click()
        page.wait_for_timeout(300)
        el.type(picked[:40], delay=40)
        page.wait_for_timeout(700)
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
    except Exception:
        return False
    return _readback_matches(_combobox_value_readback(page, el), picked)


def _fill_combobox(page, el, label: str, company: str,
                   filled: dict, unanswered: list, ctx: FillCtx | None = None):
    """React combobox: option-set-first; critical fields never take-first-option.
    A pick counts as filled ONLY after readback confirms the select took it."""
    app = ctx.app if ctx else {}
    critical = ans.is_critical_combobox(label)
    try:
        el.click()
        page.wait_for_timeout(400)
        vis = page.locator("[role=option]:visible")
        options = [t.strip() for t in vis.all_inner_texts() if t.strip()]

        if ctx is not None:
            val = resolve_answer(ctx, label, options=options or None)
        else:
            val = ans.answer_for(label, options=options or None, company=company)

        if val is None and options and not critical and (ctx is None or ctx.allow_llm):
            val = ans.infer_from_options(options)
        _dbg(f"combobox: {label!r} critical={critical} opts={options} -> {val!r}")

        cands = ans.combobox_candidates(label, app, val)
        if options and cands:
            picked = ans._pick_option(options, cands)
            if picked:
                if _click_option_and_verify(page, el, vis, picked):
                    filled[label] = picked
                    if ctx is not None:
                        ctx.sources[label] = ctx.sources.get(label, "profile")
                else:
                    _dbg(f"combobox readback FAILED for {label!r} -> park")
                    _append_park(unanswered, label, options)
                return

        if val is None:
            page.keyboard.press("Escape")
            _append_park(unanswered, label, options)
            return

        if options:
            picked = ans._pick_option(options, [str(val)])
            if picked and _click_option_and_verify(page, el, vis, picked):
                filled[label] = picked
                return
            if critical or picked:
                page.keyboard.press("Escape")
                _append_park(unanswered, label, options)
                return

        # Async/filtered list: type filter text, pick only if option matches >=85
        el.fill(str(val))
        page.wait_for_timeout(1200)
        opts = page.locator("[role=option]:visible")
        async_options = [t.strip() for t in opts.all_inner_texts() if t.strip()]
        if async_options:
            picked = ans._pick_option(async_options, cands or [str(val)])
            if picked:
                if _click_option_and_verify(page, el, opts, picked):
                    filled[label] = picked
                    return
        page.keyboard.press("Escape")
        _append_park(unanswered, label, async_options or options)
    except Exception:
        _append_park(unanswered, label)
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass


def _scroll_form(page):
    try:
        page.evaluate(
            "window.scrollTo(0, Math.max("
            "document.body.scrollHeight, document.documentElement.scrollHeight))")
        page.wait_for_timeout(900)
    except Exception:
        pass


# Dependent fields ("If yes, …", "If you selected …") must stay EMPTY unless
# their parent was answered affirmatively — filling them with parent=No was a
# real observed bug (#341 NYT: relative's name filled while relatives=No).
_CONDITIONAL_LABEL_RE = re.compile(
    r"^\s*(if\s+(yes|so|applicable|you('ve)?\s+(selected|chose|answered)|"
    r"you\s+are|you\s+have|you\s+do)|when\s+applicable)\b", re.I)


def _is_conditional_label(label: str) -> bool:
    return bool(_CONDITIONAL_LABEL_RE.match(label or ""))


def _conditional_should_fill(ctx: "FillCtx | None", label: str) -> bool:
    """Conservative policy for 'If yes…' dependents: fill ONLY when the user's
    reviewed answers (overrides) explicitly provide a value for this label —
    otherwise leave it empty (skip silently, never park). We answer parents
    No almost everywhere, so a blank dependent is correct by default."""
    if ctx is None or not ctx.overrides:
        return False
    return _override_for(label, _field_overrides(ctx.overrides)) is not None


# React selects (Greenhouse new UI) render as text inputs inside a
# select__control container — they must be driven as comboboxes, never typed.
_REACT_SELECT_INPUTS = ("input[role=combobox]:visible, "
                        "[class*='select__control'] input:visible, "
                        "input[class*='select__input']:visible")

_INSIDE_SELECT_JS = ("e => !!e.closest(\"[class*='select__control'],"
                     "[class*='select-shell'],[role=combobox]\")")


def _pass_custom_fields(page, app: dict, filled: dict, unanswered: list,
                        ctx: FillCtx):
    """One scan pass over comboboxes, text, radios, selects."""
    company = app.get("company") or ""

    try:
        combos = page.locator(_REACT_SELECT_INPUTS)
        seen_handles: set = set()
        for i in range(min(combos.count(), 40)):
            el = combos.nth(i)
            try:
                if _combobox_value_readback(page, el) and not ctx.force_overrides:
                    continue
                label = _label_for(page, el)
                if _skip_field_label(label):
                    continue
                if not label or label.strip().lower() == "search":
                    continue
                if label in filled or label in seen_handles:
                    continue
                seen_handles.add(label)
                if _is_conditional_label(label) and \
                        not _conditional_should_fill(ctx, label):
                    continue  # dependent field, no explicit answer → leave empty
                _fill_combobox(page, el, label, company, filled, unanswered, ctx)
            except Exception:
                continue
    except Exception:
        pass

    for sel in ("input[type=text]:not([role=combobox]):visible",
                "input:not([type]):not([role=combobox]):visible",
                "textarea:visible", "input[type=tel]:visible",
                "input[type=email]:visible", "input[type=url]:visible",
                "input[type=number]:visible"):
        try:
            els = page.locator(sel)
            for i in range(min(els.count(), 40)):
                el = els.nth(i)
                try:
                    # React-select inner inputs are handled above — never type
                    if el.evaluate(_INSIDE_SELECT_JS):
                        continue
                    if _is_honeypot(el):
                        continue
                    existing = (el.input_value() or "").strip()
                    if existing and not ctx.force_overrides:
                        continue
                    label = _label_for(page, el)
                    if _skip_field_label(label):
                        continue
                    if not label:
                        continue
                    if _is_conditional_label(label) and \
                            not _conditional_should_fill(ctx, label):
                        continue  # skip silently — dependent on a No/blank parent
                    is_ta = el.evaluate("e => e.tagName") == "TEXTAREA"
                    val = resolve_answer(ctx, label, essay=is_ta)
                    if val is not None:
                        if existing and existing == str(val).strip():
                            filled[label] = existing
                            continue
                        el.fill(str(val))
                        filled[label] = str(val)
                    else:
                        _append_park(unanswered, label)
                except Exception:
                    continue
        except Exception:
            continue

    _answer_radio_groups(page, company, filled, unanswered, ctx)
    _answer_yes_no_buttons(page, company, filled, unanswered, ctx)
    _check_consent_boxes(page, filled)

    try:
        sels = page.locator("select:visible")
        for i in range(min(sels.count(), 30)):
            el = sels.nth(i)
            try:
                if el.input_value() and not ctx.force_overrides:
                    continue
                label = _label_for(page, el)
                options = [o.strip() for o in el.locator("option").all_inner_texts()
                           if o.strip() and "select" not in o.strip().lower()]
                val = resolve_answer(ctx, label or "", options=options)
                if val is None and options and ctx.allow_llm:
                    val = ans.infer_from_options(options)
                if val:
                    el.select_option(label=val)
                    filled[label] = val
                elif label:
                    _append_park(unanswered, label, options)
            except Exception:
                continue
    except Exception:
        pass


def _answer_custom_fields(page, app: dict, filled: dict, unanswered: list,
                          ctx: FillCtx | None = None):
    """Generic pass over remaining empty inputs; scroll + second pass for below-fold."""
    if ctx is None:
        ctx = FillCtx(app=app, allow_llm=True)
    _pass_custom_fields(page, app, filled, unanswered, ctx)
    _scroll_form(page)
    _pass_custom_fields(page, app, filled, unanswered, ctx)


_RADIO_GROUPS_JS = """() => {
    const byName = new Map();
    document.querySelectorAll('input[type=radio]').forEach(r => {
        if (!r.name || r.offsetParent === null) return;
        if (!byName.has(r.name)) byName.set(r.name, []);
        byName.get(r.name).push(r);
    });
    const out = [];
    for (const [name, radios] of byName) {
        const opts = radios.map(r => {
            let t = '';
            if (r.id) {
                const l = document.querySelector(`label[for="${CSS.escape(r.id)}"]`);
                if (l) t = l.innerText;
            }
            if (!t) { const w = r.closest('label'); if (w) t = w.innerText; }
            return (t || r.value || '').trim();
        });
        let g = '';
        const fs = radios[0].closest('fieldset');
        if (fs) { const lg = fs.querySelector('legend'); if (lg) g = lg.innerText; }
        if (!g) {
            let node = radios[0].parentElement;
            const last = radios[radios.length - 1];
            while (node && !node.contains(last)) node = node.parentElement;
            if (node) {
                const l2 = node.querySelector('label, legend, .label, p');
                if (l2) g = l2.innerText;
            }
        }
        out.push({name, group: (g || '').trim().slice(0, 250), options: opts,
                  checked: radios.some(r => r.checked)});
    }
    return out;
}"""

_RADIO_CLICK_JS = """(args) => {
    const radios = [...document.querySelectorAll('input[type=radio]')]
        .filter(r => r.name === args.name && r.offsetParent !== null);
    if (args.label) {
        const want = (args.label || '').trim().toLowerCase();
        for (const r of radios) {
            let t = '';
            if (r.id) {
                const l = document.querySelector(`label[for="${CSS.escape(r.id)}"]`);
                if (l) t = l.innerText;
            }
            if (!t) { const w = r.closest('label'); if (w) t = w.innerText; }
            t = (t || r.value || '').trim().toLowerCase();
            if (t === want || t.startsWith(want) || want.startsWith(t)) {
                r.click();
                return r.checked;
            }
        }
        return false;
    }
    const r = radios[args.index];
    if (!r) return false;
    r.click();
    return r.checked;
}"""


def _answer_radio_groups(page, company: str, filled: dict, unanswered: list,
                         ctx: FillCtx | None = None):
    try:
        groups = page.evaluate(_RADIO_GROUPS_JS)
    except Exception:
        return
    for g in groups:
        if (g["checked"] and not (ctx and ctx.force_overrides)) or not g["options"]:
            continue
        # a "group label" that is really just the first option means the
        # legend was missing — recognize the question from its options
        label_is_option = g["group"] in g["options"] or not g["group"]
        key = g["group"] if not label_is_option else \
            f"({' / '.join(g['options'][:3])}…)"
        if label_is_option:
            val = ans.infer_from_options(g["options"])
            if ctx is not None and val is not None:
                ctx.sources[key] = "profile"
        elif ctx is not None:
            val = resolve_answer(ctx, g["group"], options=g["options"])
            if val is None and ctx.allow_llm:
                val = ans.infer_from_options(g["options"])
        else:
            val = ans.answer_for(g["group"], options=g["options"],
                                 company=company) \
                or ans.infer_from_options(g["options"])
        if val is None:
            _append_park(unanswered, g["group"] or " / ".join(g["options"][:4]),
                         g["options"])
            continue
        try:
            clicked = page.evaluate(
                _RADIO_CLICK_JS, {"name": g["name"], "label": val})
            if not clicked:
                idx = g["options"].index(val)
                clicked = page.evaluate(
                    _RADIO_CLICK_JS, {"name": g["name"], "index": idx})
            if clicked:
                filled[key] = val
            else:
                _append_park(unanswered, key, g["options"])
                if ctx and ctx.force_overrides:
                    ctx.missed.append(key)
        except Exception:
            _append_park(unanswered, key, g.get("options"))
            if ctx and ctx.force_overrides:
                ctx.missed.append(key)


# Ashby / modern ATS: Yes/No as <button> pairs (not native radios)
_YES_NO_BUTTON_GROUPS_JS = """() => {
    const out = [];
    const seen = new Set();
    const buttons = [...document.querySelectorAll('button, [role=radio], [role=option]')]
        .filter(b => b.offsetParent !== null);
    const yn = (t) => {
        const s = (t || '').trim().toLowerCase();
        return s === 'yes' || s === 'no';
    };
    for (let i = 0; i < buttons.length; i++) {
        const t = (buttons[i].innerText || buttons[i].textContent || '').trim();
        if (!yn(t)) continue;
        // find sibling Yes/No in same parent
        let parent = buttons[i].parentElement;
        for (let up = 0; up < 4 && parent; up++) {
            const kids = [...parent.querySelectorAll('button, [role=radio], [role=option]')]
                .filter(b => b.offsetParent !== null && yn((b.innerText||'').trim()));
            const labels = kids.map(b => (b.innerText||'').trim());
            const hasYes = labels.some(l => l.toLowerCase() === 'yes');
            const hasNo = labels.some(l => l.toLowerCase() === 'no');
            if (hasYes && hasNo && kids.length >= 2 && kids.length <= 6) {
                const key = parent.outerHTML.slice(0, 120);
                if (seen.has(key)) break;
                seen.add(key);
                // question text: preceding heading/label/p
                let q = '';
                let node = parent;
                for (let j = 0; j < 6 && node; j++) {
                    const prev = node.previousElementSibling;
                    if (prev) {
                        const txt = (prev.innerText || '').trim();
                        if (txt && txt.length > 8 && !yn(txt)) { q = txt; break; }
                    }
                    node = node.parentElement;
                }
                if (!q) {
                    const h = parent.closest('div,fieldset,section');
                    if (h) {
                        const lab = h.querySelector('label, legend, h3, h4, p, span');
                        if (lab) q = (lab.innerText || '').trim();
                    }
                }
                const selected = kids.some(b =>
                    b.getAttribute('aria-checked') === 'true' ||
                    b.getAttribute('aria-pressed') === 'true' ||
                    (b.className || '').toLowerCase().includes('selected') ||
                    (b.className || '').toLowerCase().includes('checked'));
                out.push({
                    question: (q || '').slice(0, 250),
                    options: labels,
                    selected,
                    // indexes into document.querySelectorAll for click
                });
                break;
            }
            parent = parent.parentElement;
        }
    }
    return out;
}"""

_YES_NO_CLICK_JS = """(args) => {
    const want = (args.label || '').trim().toLowerCase();
    const q = (args.question || '').trim().toLowerCase();
    const buttons = [...document.querySelectorAll('button, [role=radio], [role=option]')]
        .filter(b => b.offsetParent !== null);
    const yn = (t) => {
        const s = (t || '').trim().toLowerCase();
        return s === 'yes' || s === 'no';
    };
    // Prefer buttons near the question text
    let candidates = buttons.filter(b => yn(b.innerText || ''));
    if (q) {
        const near = [];
        for (const b of candidates) {
            let node = b.parentElement;
            let blob = '';
            for (let i = 0; i < 5 && node; i++) {
                blob = (node.innerText || '').toLowerCase();
                if (blob.includes(q.slice(0, 40))) { near.push(b); break; }
                node = node.parentElement;
            }
        }
        if (near.length) candidates = near;
    }
    for (const b of candidates) {
        const t = (b.innerText || '').trim().toLowerCase();
        if (t === want) {
            b.click();
            return true;
        }
    }
    return false;
}"""


def _answer_yes_no_buttons(page, company: str, filled: dict, unanswered: list,
                           ctx: FillCtx | None = None):
    """Fill Ashby-style Yes/No button pairs that are not native radio inputs."""
    try:
        groups = page.evaluate(_YES_NO_BUTTON_GROUPS_JS)
    except Exception:
        return
    for g in groups:
        if g.get("selected") and not (ctx and ctx.force_overrides):
            continue
        label = (g.get("question") or "").strip()
        # guard: bad DOM walks can capture the whole page as the "question"
        # (seen on Workday) — a 250+ char blob or page chrome is never a label
        if len(label) > 200 or "skip to main content" in label.lower() \
                or label.count("\n") > 3:
            continue
        options = g.get("options") or ["Yes", "No"]
        # Skip if we already filled a similar label
        if label and any(label[:40].lower() in k.lower() for k in filled):
            continue
        if not label:
            label = f"({' / '.join(options[:2])})"
        if ctx is not None:
            val = resolve_answer(ctx, label, options=options)
        else:
            val = ans.answer_for(label, options=options, company=company)
        # location-presence questions ("based in/around <city>") → Yes even
        # if the extracted question text was noisy for the rule matcher
        if val is None:
            based = ans._based_in_city_answer(label)
            if based is not None:
                val = ans._pick_option([str(o) for o in options], [based]) or based
        _dbg(f"yes/no button: {label!r} opts={options} -> {val!r}")
        if val is None:
            _append_park(unanswered, label, options)
            continue
        try:
            clicked = page.evaluate(
                _YES_NO_CLICK_JS, {"question": label, "label": val})
            _dbg(f"yes/no click {val!r} for {label[:50]!r} -> clicked={clicked}")
            if clicked:
                filled[label] = val
                if ctx is not None:
                    ctx.sources[label] = ctx.sources.get(label) or "profile"
            else:
                _append_park(unanswered, label, options)
        except Exception as e:
            _dbg(f"yes/no click error for {label[:50]!r}: {e}")
            _append_park(unanswered, label, options)


# only tick boxes that are clearly required acknowledgements — never marketing
_CONSENT_RE = re.compile(
    r"i (agree|consent|acknowledge|certify|confirm|authorize|have read)|"
    r"privacy (policy|notice)|terms (of|and)", re.I)
_MARKETING_RE = re.compile(r"newsletter|marketing|job alerts|updates about|"
                           r"future opportunities|talent community", re.I)

_CONSENT_JS = """() => {
    const out = [];
    document.querySelectorAll('input[type=checkbox]').forEach((c, i) => {
        if (c.offsetParent === null || c.checked) return;
        let t = '';
        if (c.id) {
            const l = document.querySelector(`label[for="${CSS.escape(c.id)}"]`);
            if (l) t = l.innerText;
        }
        if (!t) { const w = c.closest('label'); if (w) t = w.innerText; }
        out.push({index: i, label: (t || '').trim().slice(0, 300)});
    });
    return out;
}"""

_CHECKBOX_CLICK_JS = """(i) => {
    const boxes = document.querySelectorAll('input[type=checkbox]');
    if (!boxes[i]) return false;
    boxes[i].click();
    return boxes[i].checked;
}"""


def _check_consent_boxes(page, filled: dict):
    try:
        boxes = page.evaluate(_CONSENT_JS)
    except Exception:
        return
    for b in boxes:
        label = b["label"]
        if label and _CONSENT_RE.search(label) and not _MARKETING_RE.search(label):
            try:
                if page.evaluate(_CHECKBOX_CLICK_JS, b["index"]):
                    filled[label[:80]] = "checked"
            except Exception:
                continue


def _label_for(page, el) -> str:
    """Visible label text for a form control (for/aria/placeholder/ancestor)."""
    try:
        return el.evaluate(
            """e => {
                if (e.id) {
                    const l = document.querySelector(`label[for="${e.id}"]`);
                    if (l) return l.innerText;
                }
                const aria = e.getAttribute('aria-label');
                if (aria) return aria;
                const labelledby = e.getAttribute('aria-labelledby');
                if (labelledby) {
                    const t = labelledby.split(' ')
                        .map(id => document.getElementById(id))
                        .filter(Boolean).map(n => n.innerText).join(' ');
                    if (t) return t;
                }
                const wrap = e.closest('label');
                if (wrap) return wrap.innerText;
                if (e.placeholder) return e.placeholder;
                const container = e.closest('div,fieldset,li');
                if (container) {
                    const l2 = container.querySelector('label,legend,.label,.application-label');
                    if (l2) return l2.innerText;
                }
                return '';
            }"""
        ).strip()[:400]  # keep enough tail for compliance verbs ("...comply")
    except Exception:
        return ""


# ── platform fillers (fill only — no submit) ─────────────────────────────────
def _fill_greenhouse(page, app: dict, filled: dict, unanswered: list,
                     ctx: FillCtx | None = None):
    from autofill import agent
    if ctx is None:
        ctx = FillCtx(app=app, allow_llm=True)
    agent.prepare_page_for_fill(page, app)
    p = ans.PROFILE["personal"]
    _try_fill(page, "#first_name",
              _override_for("First name", _field_overrides(ctx.overrides))
              or p["first_name"], filled, "First name", ctx)
    _try_fill(page, "#last_name",
              _override_for("Last name", _field_overrides(ctx.overrides))
              or p["last_name"], filled, "Last name", ctx)
    _try_fill(page, "#email",
              _override_for("Email", _field_overrides(ctx.overrides))
              or p["email"], filled, "Email", ctx)
    _try_fill(page, "#phone",
              _override_for("Phone", _field_overrides(ctx.overrides))
              or p["phone"], filled, "Phone", ctx)
    _upload_resume(page, app["resume_filename"], filled)
    _answer_custom_fields(page, app, filled, unanswered, ctx)
    agent.fill_middle_name_if_needed(page, filled, unanswered)
    if ctx.allow_llm:
        agent.retry_unanswered_with_llm(page, app, filled, unanswered)


def _fill_lever(page, app: dict, filled: dict, unanswered: list,
                ctx: FillCtx | None = None):
    from autofill import agent
    if ctx is None:
        ctx = FillCtx(app=app, allow_llm=True)
    agent.prepare_page_for_fill(page, app)
    p = ans.PROFILE["personal"]
    ov = _field_overrides(ctx.overrides)
    # Lever posting pages have an "Apply" button before the form
    try:
        btn = page.locator("a:has-text('Apply for this job')").first
        if btn.count() and btn.is_visible():
            btn.click()
            page.wait_for_load_state("domcontentloaded")
    except Exception:
        pass
    _try_fill(page, "input[name=name]",
              _override_for("Full name", ov) or p["full_name"],
              filled, "Full name", ctx)
    _try_fill(page, "input[name=email]",
              _override_for("Email", ov) or p["email"], filled, "Email", ctx)
    _try_fill(page, "input[name=phone]",
              _override_for("Phone", ov) or p["phone"], filled, "Phone", ctx)
    _try_fill(page, "input[name='urls[LinkedIn]']",
              _override_for("LinkedIn", ov) or p["linkedin"], filled,
              "LinkedIn", ctx)
    _try_fill(page, "input[name=location]",
              _override_for("Location", ov)
              or f"{p['address']['city']}, {p['address']['state']}",
              filled, "Location", ctx)
    _upload_resume(page, app["resume_filename"], filled)
    _answer_custom_fields(page, app, filled, unanswered, ctx)
    agent.fill_middle_name_if_needed(page, filled, unanswered)
    if ctx.allow_llm:
        agent.retry_unanswered_with_llm(page, app, filled, unanswered)


def _fill_ashby(page, app: dict, filled: dict, unanswered: list,
                ctx: FillCtx | None = None):
    from autofill import agent
    if ctx is None:
        ctx = FillCtx(app=app, allow_llm=True)
    # Deepgram/Ashby: Overview tab must become Application before any fill
    agent.ensure_application_tab(page)
    agent.prepare_page_for_fill(page, app)
    agent.ensure_application_tab(page)
    p = ans.PROFILE["personal"]
    ov = _field_overrides(ctx.overrides)
    for label_pat, value in [("name", p["full_name"]), ("email", p["email"]),
                             ("phone", p["phone"]),
                             ("linkedin", p["linkedin"])]:
        try:
            loc = page.get_by_label(re.compile(label_pat, re.I)).first
            if loc.count() and loc.is_visible():
                existing = (loc.input_value() or "").strip()
                want = (_override_for(label_pat, ov)
                        or _override_for(label_pat.title(), ov) or value)
                if existing and not ctx.force_overrides:
                    filled[label_pat] = existing
                    continue
                loc.fill(want)
                filled[label_pat] = want
                ctx.sources[label_pat] = "override" if ctx.force_overrides else "profile"
        except Exception:
            continue
    _upload_resume(page, app["resume_filename"], filled)
    _answer_custom_fields(page, app, filled, unanswered, ctx)
    agent.fill_middle_name_if_needed(page, filled, unanswered)
    if ctx.allow_llm:
        agent.retry_unanswered_with_llm(page, app, filled, unanswered)


def _fill_generic(page, app: dict, filled: dict, unanswered: list,
                  ctx: FillCtx | None = None):
    """Company career portals (FedEx, Amazon, Oracle FA, etc.)."""
    from autofill import agent
    from autofill.account import ensure_portal_login, _page_needs_auth
    if ctx is None:
        ctx = FillCtx(app=app, allow_llm=True)
    agent.dismiss_overlays(page)
    ok = ensure_portal_login(page)
    page.wait_for_timeout(1500)
    if not ok and _page_needs_auth(page):
        # Leave filled empty so _finalize_fill / caller parks correctly.
        unanswered.append("portal_login")
        return
    # Still on auth wall after "success" → do not pretend to fill the form
    if _page_needs_auth(page) and page.locator(
            "input[type=password]:visible").count():
        unanswered.append("portal_login")
        return
    agent.navigate_to_application_form(page)
    page.wait_for_timeout(2000)
    _upload_resume(page, app["resume_filename"], filled)
    _answer_custom_fields(page, app, filled, unanswered, ctx)
    agent.fill_middle_name_if_needed(page, filled, unanswered)
    if ctx.allow_llm:
        agent.retry_unanswered_with_llm(page, app, filled, unanswered)
    _check_consent_boxes(page, filled)


_FILLERS = {
    "greenhouse": _fill_greenhouse,
    "lever": _fill_lever,
    "ashby": _fill_ashby,
    "generic": _fill_generic,
}


_EMBED_IFRAME_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com")


def _hop_into_embed(page):
    """Company careers pages often host the real form in an ATS iframe —
    navigate straight to the iframe src so selectors work top-level."""
    try:
        page.wait_for_timeout(1500)
        for f in page.locator("iframe").all():
            src = (f.get_attribute("src") or "")
            if any(h in src for h in _EMBED_IFRAME_HOSTS) and (
                    "job_app" in src or "/apply" in src or "embed" in src):
                page.goto(src, wait_until="domcontentloaded")
                page.wait_for_timeout(2000)
                return
    except Exception:
        pass


def _run_filler(page, app: dict, platform: str,
                filled: dict, unanswered: list,
                ctx: FillCtx | None = None) -> FillResult | None:
    """Run platform filler. Returns a FillResult on hard auth failure, else None."""
    _hop_into_embed(page)
    # Workday must use its wizard filler — never fall through to generic.
    if platform == "workday":
        from autofill import workday
        return workday.fill_on_page(page, app, do_submit=False)
    filler_key = platform if platform in _FILLERS else (
        "generic" if platform == "other" else None)
    if not filler_key:
        raise ValueError(f"no filler for platform {platform}")
    if ctx is None:
        ctx = FillCtx(app=app, allow_llm=True)
    if filler_key == "generic":
        from autofill.account import ensure_portal_login, _page_needs_auth
        ok = ensure_portal_login(page)
        page.wait_for_timeout(1500)
        if not ok and _page_needs_auth(page):
            return FillResult(
                "error",
                screenshot=_shot(page, app["app_id"]),
                error="portal sign-in failed — email/password not completed "
                      "(check APPLY_PASSWORD in .env)",
            )
    _FILLERS[filler_key](page, app, filled, unanswered, ctx)
    return None


def _finalize_fill(page, app: dict, filled: dict,
                   unanswered: list,
                   ctx: FillCtx | None = None,
                   platform: str = "other") -> FillResult:
    from autofill.validate import validate_fill, is_ats_page, fill_quality_ok

    if not is_ats_page(page):
        return FillResult("error",
                          error=f"never reached ATS form (on {_page_host(page)})")
    if not fill_quality_ok(page, filled):
        return FillResult("error",
                          error="no application fields filled — still on wrong page")
    shot = _shot(page, app["app_id"])
    validation_errors = validate_fill(page, platform, filled)
    if validation_errors:
        return FillResult(
            "needs_attention",
            answers=filled,
            screenshot=shot,
            unanswered=unanswered,
            sources=(ctx.sources if ctx else None),
            validation_errors=validation_errors,
            error="validation failed: "
                  + "; ".join(
                      (e.get("field") or "?")[:40]
                      for e in validation_errors[:5]),
        )
    return FillResult("filled", answers=filled, screenshot=shot,
                      unanswered=unanswered,
                      sources=(ctx.sources if ctx else None))


def fill_via_linkedin(app: dict) -> FillResult:
    """One session: LinkedIn login → Apply click → fill on the company ATS."""
    from autofill.li_session import open_ats_from_linkedin
    from autofill.router import ats_platform_for, sniff_platform
    from database import set_resolved_apply

    if not app.get("resume_filename") or not os.path.exists(app["resume_filename"]):
        return FillResult("error", error="tailored resume PDF missing")

    src = app.get("url") or ""
    filled: dict = {}
    unanswered: list = []
    with acquire_browser():
        with sync_playwright() as p:
            ctx = None
            try:
                ctx = _launch(p)
                ats_page, external, easy, hint = open_ats_from_linkedin(ctx, src)
                if hint == "closed":
                    return FillResult("error", error="LinkedIn posting closed")
                if hint == "login_failed":
                    return FillResult("error", error="LinkedIn login required")
                if easy:
                    return FillResult("error", error="Easy Apply — manual only")
                if not ats_page or not external:
                    return FillResult("error",
                                      error="could not reach company apply page from LinkedIn")
                platform = ats_platform_for(external)
                if platform == "other":
                    platform = sniff_platform(external) or "other"
                from autofill import agent
                # Reach the real form BEFORE captcha checks (Ashby Overview
                # looks empty and was falsely parked as captcha).
                agent.dismiss_overlays(ats_page)
                agent._click_job_seeker_account(ats_page)
                agent._click_application_tab(ats_page)
                agent.navigate_to_application_form(ats_page)
                agent._click_application_tab(ats_page)
                if _has_captcha(ats_page):
                    return FillResult("captcha",
                                      screenshot=_shot(ats_page, app["app_id"]))
                if agent.is_human_verification(ats_page):
                    agent.notify_human_verification(app, "ATS gate")
                    return FillResult("captcha",
                                      screenshot=_shot(ats_page, app["app_id"]))
                fill_ctx = FillCtx(app=app, allow_llm=True)
                early = _run_filler(ats_page, app, platform, filled,
                                   unanswered, fill_ctx)
                if early is not None:
                    if early.status == "filled":
                        set_resolved_apply(app["app_id"], external, platform)
                    return early
                if _has_captcha(ats_page):
                    return FillResult("captcha", answers=filled,
                                      screenshot=_shot(ats_page, app["app_id"]))
                result = _finalize_fill(
                    ats_page, app, filled, unanswered, fill_ctx, platform)
                if result.status == "filled":
                    set_resolved_apply(app["app_id"], external, platform)
                return result
            except PWTimeout:
                return FillResult("error", error="page load timed out")
            except Exception as e:
                return FillResult("error", error=str(e)[:300])
            finally:
                if ctx is not None:
                    ctx.close()


def fill(app: dict, apply_url: str, platform: str,
         *, linkedin_url: str | None = None) -> FillResult:
    """Fill one application. Stops before submit; screenshots the review state."""
    if not app.get("resume_filename") or not os.path.exists(app["resume_filename"]):
        return FillResult("error", error="tailored resume PDF missing")

    # LinkedIn-sourced jobs: always hand off through Apply in one session.
    if linkedin_url and "linkedin.com" in (linkedin_url or ""):
        return fill_via_linkedin(app)

    filler_key = platform if platform in _FILLERS else (
        "generic" if platform == "other" else None)
    if not filler_key:
        return FillResult("error", error=f"no filler for platform {platform}")

    filled: dict = {}
    unanswered: list = []
    fill_ctx = FillCtx(app=app, allow_llm=True)
    with acquire_browser():
        with sync_playwright() as p:
            browser_ctx = None
            try:
                browser_ctx = _launch(p)
                page = browser_ctx.new_page()
                page.goto(apply_url, timeout=_NAV_TIMEOUT_MS,
                          wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
                if not _is_ats_page(page):
                    return FillResult("error",
                                      error=f"not on ATS after navigation ({_page_host(page)})")
                if _has_captcha(page):
                    return FillResult("captcha", screenshot=_shot(page, app["app_id"]))
                early = _run_filler(page, app, platform, filled, unanswered,
                                   fill_ctx)
                if early is not None:
                    return early
                if _has_captcha(page):
                    return FillResult("captcha", answers=filled,
                                      screenshot=_shot(page, app["app_id"]))
                return _finalize_fill(page, app, filled, unanswered, fill_ctx,
                                      platform)
            except PWTimeout:
                return FillResult("error", error="page load timed out")
            except Exception as e:
                return FillResult("error", error=str(e)[:300])
            finally:
                if browser_ctx is not None:
                    browser_ctx.close()


def _load_stored_answers(app: dict) -> dict:
    raw = app.get("autofill_answers")
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return {}


def submit(app_id: int) -> dict:
    """Review-gate approved: one locked session, replay stored answers, submit.

    Zero LLM calls. Re-fills strictly from applications.autofill_answers
    (the exact answers the user reviewed/edited). Aborts to needs_attention
    if a stored answer cannot be placed.
    """
    from database import (get_application, mark_submitted, mark_fill_failed,
                          mark_captcha_parked, mark_needs_attention,
                          set_submit_started, clear_submit_started)
    from autofill.router import resolve_apply_url

    app = get_application(app_id)
    if not app:
        return {"ok": False, "detail": f"application {app_id} not found"}

    try:
        set_submit_started(app_id)
    except Exception:
        pass

    cached_url = app.get("apply_url")
    cached_platform = app.get("apply_platform")
    if cached_url and cached_platform:
        apply_url, platform = cached_url, cached_platform
    else:
        apply_url, platform = resolve_apply_url(app.get("url"))

    if platform == "workday":
        from autofill import workday
        res = workday.fill(app, do_submit=True)
        if res.status == "submitted":
            mark_submitted(app_id)
            return {"ok": True, "detail": "submitted + confirmation seen"}
        if res.status == "captcha":
            mark_captcha_parked(app_id, res.screenshot)
            _push_captcha(app)
            return {"ok": False, "detail": "parked: " + (res.error or "captcha")}
        mark_fill_failed(app_id, res.error)
        return {"ok": False, "detail": res.error or "workday submit failed"}

    # Map "other" → generic filler (B14)
    filler_key = platform if platform in _FILLERS else (
        "generic" if platform == "other" else None)
    if not filler_key:
        clear_submit_started(app_id)
        return {"ok": False, "detail": f"platform {platform} not submittable"}

    stored = _load_stored_answers(app)
    overrides = _field_overrides(stored)
    if not overrides:
        mark_needs_attention(
            app_id,
            json.dumps([{"field": "*", "kind": "missing_answers",
                         "message": "no stored autofill_answers to replay"}],
                       ensure_ascii=False),
            error="submit aborted: no stored answers",
        )
        return {"ok": False, "detail": "no stored answers — needs_attention"}

    if not app.get("resume_filename") or not os.path.exists(
            app.get("resume_filename") or ""):
        mark_fill_failed(app_id, "tailored resume PDF missing at submit")
        return {"ok": False, "detail": "resume missing"}

    fill_ctx = FillCtx(
        app=app,
        overrides=overrides,
        allow_llm=False,
        force_overrides=True,
    )
    filled: dict = {}
    unanswered: list = []

    with acquire_browser():
        with sync_playwright() as p:
            browser_ctx = None
            try:
                browser_ctx = _launch(p)
                page = browser_ctx.new_page()
                page.goto(apply_url, timeout=_NAV_TIMEOUT_MS,
                          wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
                if _has_captcha(page):
                    shot = _shot(page, app_id, "submit")
                    mark_captcha_parked(app_id, shot)
                    _push_captcha(app)
                    return {"ok": False, "detail": "captcha at submit — parked"}

                _run_filler(page, app, platform, filled, unanswered, fill_ctx)

                if fill_ctx.missed:
                    shot = _shot(page, app_id, "submit")
                    errs = [{"field": f, "kind": "replay_miss",
                             "message": "stored answer could not be placed"}
                            for f in fill_ctx.missed]
                    mark_needs_attention(
                        app_id, json.dumps(errs, ensure_ascii=False),
                        screenshot=shot,
                        error="replay miss: " + "; ".join(fill_ctx.missed[:5]),
                    )
                    return {"ok": False,
                            "detail": "replay miss — needs_attention: "
                                      + ", ".join(fill_ctx.missed[:5])}

                if _has_captcha(page):
                    shot = _shot(page, app_id, "submit")
                    mark_captcha_parked(app_id, shot)
                    _push_captcha(app)
                    return {"ok": False, "detail": "captcha at submit — parked"}

                from autofill.validate import validate_fill
                pre_submit_errors = validate_fill(page, platform, filled)
                if pre_submit_errors:
                    shot = _shot(page, app_id, "submit")
                    mark_needs_attention(
                        app_id,
                        json.dumps(pre_submit_errors, ensure_ascii=False),
                        screenshot=shot,
                        error="pre-submit validation: "
                              + "; ".join(
                                  (e.get("field") or "?")[:40]
                                  for e in pre_submit_errors[:5]),
                    )
                    return {"ok": False,
                            "detail": "validation failed before submit — "
                                      "needs_attention"}

                clicked = False
                for sel in _SUBMIT_SELECTORS:
                    try:
                        btn = page.locator(sel).first
                        if btn.count() and btn.is_visible() and btn.is_enabled():
                            btn.click()
                            clicked = True
                            break
                    except Exception:
                        continue
                if not clicked:
                    shot = _shot(page, app_id, "submit")
                    mark_needs_attention(
                        app_id,
                        json.dumps([{"field": "submit", "kind": "no_button",
                                     "message": "submit button not found"}],
                                   ensure_ascii=False),
                        screenshot=shot,
                        error="submit button not found",
                    )
                    return {"ok": False, "detail": "submit button not found"}

                submit_ts = time.time()
                page.wait_for_timeout(5000)
                if _has_otp_wall(page):
                    if _try_gmail_otp(page, submit_ts):
                        page.wait_for_timeout(5000)
                    else:
                        shot = _shot(page, app_id, "submit")
                        mark_captcha_parked(app_id, shot)
                        _push_captcha(app)
                        return {"ok": False,
                                "detail": "email OTP required — Gmail fetch "
                                          "failed, parked"}
                body = ""
                try:
                    body = (page.inner_text("body", timeout=5000) or "").lower()
                except Exception:
                    pass
                confirmed = any(m in body for m in _CONFIRMATION_MARKERS) \
                    or "confirmation" in page.url.lower()
                _shot(page, app_id, "submit")  # evidence; keep review shot
                if confirmed:
                    mark_submitted(app_id)
                    return {"ok": True, "detail": "submitted + confirmation seen"}
                mark_fill_failed(
                    app_id, "submit clicked, confirmation not detected")
                return {"ok": False,
                        "detail": "submit clicked but confirmation not "
                                  "detected — check the screenshot"}
            except PWTimeout:
                mark_fill_failed(app_id, "page load timed out at submit")
                return {"ok": False, "detail": "page load timed out"}
            except Exception as e:
                mark_fill_failed(app_id, str(e)[:300])
                return {"ok": False, "detail": str(e)[:300]}
            finally:
                if browser_ctx is not None:
                    browser_ctx.close()
                try:
                    clear_submit_started(app_id)
                except Exception:
                    pass


def _push_captcha(app: dict):
    try:
        from notify_push import push
        push(f"Captcha/OTP on {app.get('company')} — {app.get('title')}. "
             f"Open the queue to solve it.",
             title="JobRadar autofill parked", priority="high", tags="warning")
    except Exception:
        pass


def store_fill(app_id: int, result: FillResult):
    """Persist fill outcome: filled_review or needs_attention."""
    from database import (get_application, set_fill_result,
                          mark_needs_attention, update_autofill_answers)
    app = get_application(app_id) or {}
    payload = dict(result.answers)
    if result.unanswered:
        parked = _normalize_parked(result.unanswered)
        payload["_parked"] = parked
        payload["_unanswered"] = [_park_label(p) for p in parked]
    if result.sources:
        payload["_sources"] = dict(result.sources)
    if result.validation_errors:
        payload["_validation"] = result.validation_errors
    report = getattr(result, "review_report", None)
    if report:
        payload["_review_report"] = report
    answers_json = json.dumps(payload, ensure_ascii=False)
    if result.status == "needs_attention":
        mark_needs_attention(
            app_id,
            json.dumps(result.validation_errors, ensure_ascii=False),
            screenshot=result.screenshot,
            error=(result.error or "validation failed")[:500],
        )
        update_autofill_answers(app_id, answers_json)
        return
    if result.status == "filled":
        try:
            from autofill.learn import record_fill_batch
            record_fill_batch(result.answers, company=app.get("company"),
                              sources=result.sources)
        except Exception:
            pass
    set_fill_result(app_id, result.screenshot or "", answers_json)
