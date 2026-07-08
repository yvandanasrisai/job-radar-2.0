"""Tier-1 Playwright ATS filler: Greenhouse, Lever, Ashby.

Safety contract:
- fill() NEVER clicks submit. It fills, uploads the tailored PDF, screenshots
  the review state, and returns the answers for the tracker's approval card.
- submit() is only called from the review gate (tracker Approve button) or by
  the orchestrator when a platform's AUTO_SUBMIT flag + review-batch gate pass.
- Captcha/OTP → park + push. Never auto-solve.
"""
import json
import os
import re
import time

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

from config import SHOTS_DIR
from autofill import answers as ans

BROWSER_PROFILE_DIR = r"C:\JobRadar\autofill\browser_profile"
_NAV_TIMEOUT_MS = 45_000
_STEP_TIMEOUT_MS = 8_000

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


class FillResult:
    def __init__(self, status: str, answers: dict | None = None,
                 screenshot: str | None = None, error: str = "",
                 unanswered: list | None = None):
        self.status = status            # filled | captcha | error
        self.answers = answers or {}
        self.screenshot = screenshot
        self.error = error
        self.unanswered = unanswered or []


def _launch(p):
    os.makedirs(BROWSER_PROFILE_DIR, exist_ok=True)
    headless = os.getenv("AUTOFILL_HEADLESS", "").strip().lower() in (
        "1", "true", "yes", "on")
    kwargs = dict(viewport={"width": 1280, "height": 1600},
                  args=["--disable-blink-features=AutomationControlled"])
    try:
        ctx = p.chromium.launch_persistent_context(
            BROWSER_PROFILE_DIR, headless=headless, **kwargs)
    except Exception as e:
        if headless or "spawn" not in str(e).lower():
            raise
        # headed spawn can fail under restricted parents (MSIX/scheduler
        # session) — fall back to headless rather than dying
        ctx = p.chromium.launch_persistent_context(
            BROWSER_PROFILE_DIR, headless=True, **kwargs)
    ctx.set_default_timeout(_STEP_TIMEOUT_MS)
    return ctx


def _shot(page, app_id: int) -> str:
    os.makedirs(SHOTS_DIR, exist_ok=True)
    path = os.path.join(SHOTS_DIR, f"{app_id}.png")
    try:
        page.screenshot(path=path, full_page=True)
    except Exception:
        page.screenshot(path=path)  # some pages break full_page capture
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


def _try_fill(page, selector: str, value: str, filled: dict, label: str) -> bool:
    try:
        loc = page.locator(selector).first
        if loc.count() and loc.is_visible():
            loc.fill(value)
            filled[label] = value
            return True
    except Exception:
        pass
    return False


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


def _fill_combobox(page, el, label: str, company: str,
                   filled: dict, unanswered: list):
    """React combobox (Greenhouse/Ashby style): open, pick a [role=option]."""
    try:
        el.click()
        page.wait_for_timeout(400)
        # hidden listboxes (e.g. phone dial codes) stay mounted in the DOM —
        # only the visible options belong to THIS combobox
        vis = page.locator("[role=option]:visible")
        options = [t.strip() for t in vis.all_inner_texts() if t.strip()]
        val = ans.answer_for(label, options=options or None, company=company)
        if val is None and options:
            val = ans.infer_from_options(options)  # unlabeled EEO combobox
        if val is None:
            page.keyboard.press("Escape")
            unanswered.append(label)
            return
        if options and val in options:
            vis.filter(has_text=re.compile(
                f"^{re.escape(val)}$")).first.click()
            filled[label] = val
            return
        # async/filtered list (e.g. location search): type, then take the match
        el.fill(val)
        page.wait_for_timeout(1200)
        opts = page.locator("[role=option]:visible")
        if opts.count():
            first = opts.first
            filled[label] = (first.inner_text() or val).strip()
            first.click()
        else:
            page.keyboard.press("Enter")
            filled[label] = val
    except Exception:
        unanswered.append(label)
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass


def _answer_custom_fields(page, app: dict, filled: dict, unanswered: list):
    """Generic pass over remaining empty inputs/selects/textareas by label."""
    company = app.get("company") or ""
    jd = app.get("description") or ""

    # React comboboxes first (modern Greenhouse/Ashby render these, no <select>)
    try:
        combos = page.locator("input[role=combobox]:visible")
        for i in range(min(combos.count(), 30)):
            el = combos.nth(i)
            try:
                if el.input_value():
                    continue
                label = _label_for(page, el)
                if not label or label.strip().lower() == "search":
                    continue
                _fill_combobox(page, el, label, company, filled, unanswered)
            except Exception:
                continue
    except Exception:
        pass

    # text inputs + textareas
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
                    if el.input_value():
                        continue  # already filled
                    label = _label_for(page, el)
                    if not label:
                        continue
                    val = ans.answer_for(label, company=company)
                    if val is None and el.evaluate(
                            "e => e.tagName") == "TEXTAREA" and len(label) > 25:
                        # essay-style question → humanized Haiku answer,
                        # sized to the field's declared maxlength
                        ml = el.get_attribute("maxlength")
                        val = ans.free_text_answer(
                            label, jd=jd, company=company,
                            max_chars=int(ml) if ml and ml.isdigit() else None)
                    if val is not None:
                        el.fill(str(val))
                        filled[label] = str(val)
                    else:
                        unanswered.append(label)
                except Exception:
                    continue
        except Exception:
            continue

    # radio groups (Yes/No screeners live here on most ATSs)
    _answer_radio_groups(page, company, filled, unanswered)
    _check_consent_boxes(page, filled)

    # native selects
    try:
        sels = page.locator("select:visible")
        for i in range(min(sels.count(), 30)):
            el = sels.nth(i)
            try:
                if el.input_value():
                    continue
                label = _label_for(page, el)
                options = [o.strip() for o in el.locator("option").all_inner_texts()
                           if o.strip() and "select" not in o.strip().lower()]
                val = ans.answer_for(label or "", options=options,
                                     company=company)
                if val is None and options:
                    val = ans.infer_from_options(options)  # unlabeled EEO select
                if val:
                    el.select_option(label=val)
                    filled[label] = val
                elif label:
                    unanswered.append(label)
            except Exception:
                continue
    except Exception:
        pass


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
        .filter(r => r.name === args.name);
    const r = radios[args.index];
    if (!r) return false;
    r.click();
    return r.checked;
}"""


def _answer_radio_groups(page, company: str, filled: dict, unanswered: list):
    try:
        groups = page.evaluate(_RADIO_GROUPS_JS)
    except Exception:
        return
    for g in groups:
        if g["checked"] or not g["options"]:
            continue
        # a "group label" that is really just the first option means the
        # legend was missing — recognize the question from its options
        label_is_option = g["group"] in g["options"] or not g["group"]
        if label_is_option:
            val = ans.infer_from_options(g["options"])
        else:
            val = ans.answer_for(g["group"], options=g["options"],
                                 company=company) \
                or ans.infer_from_options(g["options"])
        if val is None:
            unanswered.append(g["group"] or " / ".join(g["options"][:4]))
            continue
        key = g["group"] if not label_is_option else \
            f"({' / '.join(g['options'][:3])}…)"
        try:
            idx = g["options"].index(val)
            if page.evaluate(_RADIO_CLICK_JS, {"name": g["name"], "index": idx}):
                filled[key] = val
            else:
                unanswered.append(key)
        except Exception:
            unanswered.append(key)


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
def _fill_greenhouse(page, app: dict, filled: dict, unanswered: list):
    p = ans.PROFILE["personal"]
    _try_fill(page, "#first_name", p["first_name"], filled, "First name")
    _try_fill(page, "#last_name", p["last_name"], filled, "Last name")
    _try_fill(page, "#email", p["email"], filled, "Email")
    _try_fill(page, "#phone", p["phone"], filled, "Phone")
    _upload_resume(page, app["resume_filename"], filled)
    _answer_custom_fields(page, app, filled, unanswered)


def _fill_lever(page, app: dict, filled: dict, unanswered: list):
    p = ans.PROFILE["personal"]
    # Lever posting pages have an "Apply" button before the form
    try:
        btn = page.locator("a:has-text('Apply for this job')").first
        if btn.count() and btn.is_visible():
            btn.click()
            page.wait_for_load_state("domcontentloaded")
    except Exception:
        pass
    _try_fill(page, "input[name=name]", p["full_name"], filled, "Full name")
    _try_fill(page, "input[name=email]", p["email"], filled, "Email")
    _try_fill(page, "input[name=phone]", p["phone"], filled, "Phone")
    _try_fill(page, "input[name='urls[LinkedIn]']", p["linkedin"], filled,
              "LinkedIn")
    _try_fill(page, "input[name=location]",
              f"{p['address']['city']}, {p['address']['state']}", filled,
              "Location")
    _upload_resume(page, app["resume_filename"], filled)
    _answer_custom_fields(page, app, filled, unanswered)


def _fill_ashby(page, app: dict, filled: dict, unanswered: list):
    # React SPA: click through to the application tab, then label-driven fill
    try:
        btn = page.get_by_role("link", name=re.compile("apply", re.I)).first
        if btn.count() and btn.is_visible():
            btn.click()
            page.wait_for_load_state("domcontentloaded")
    except Exception:
        pass
    p = ans.PROFILE["personal"]
    for label_pat, value in [("name", p["full_name"]), ("email", p["email"]),
                             ("phone", p["phone"]),
                             ("linkedin", p["linkedin"])]:
        try:
            loc = page.get_by_label(re.compile(label_pat, re.I)).first
            if loc.count() and loc.is_visible() and not loc.input_value():
                loc.fill(value)
                filled[label_pat] = value
        except Exception:
            continue
    _upload_resume(page, app["resume_filename"], filled)
    _answer_custom_fields(page, app, filled, unanswered)


_FILLERS = {
    "greenhouse": _fill_greenhouse,
    "lever": _fill_lever,
    "ashby": _fill_ashby,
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


def fill(app: dict, apply_url: str, platform: str) -> FillResult:
    """Fill one application. Stops before submit; screenshots the review state."""
    if platform not in _FILLERS:
        return FillResult("error", error=f"no filler for platform {platform}")
    if not app.get("resume_filename") or not os.path.exists(app["resume_filename"]):
        return FillResult("error", error="tailored resume PDF missing")

    filled: dict = {}
    unanswered: list = []
    with sync_playwright() as p:
        ctx = None
        try:
            ctx = _launch(p)
            page = ctx.new_page()
            page.goto(apply_url, timeout=_NAV_TIMEOUT_MS,
                      wait_until="domcontentloaded")
            page.wait_for_timeout(2500)  # let dynamic forms hydrate
            _hop_into_embed(page)
            if _has_captcha(page):
                return FillResult("captcha", screenshot=_shot(page, app["app_id"]))
            _FILLERS[platform](page, app, filled, unanswered)
            if _has_captcha(page):
                return FillResult("captcha", answers=filled,
                                  screenshot=_shot(page, app["app_id"]))
            shot = _shot(page, app["app_id"])
            return FillResult("filled", answers=filled, screenshot=shot,
                              unanswered=unanswered)
        except PWTimeout:
            return FillResult("error", error="page load timed out")
        except Exception as e:
            return FillResult("error", error=str(e)[:300])
        finally:
            if ctx is not None:
                ctx.close()


def submit(app_id: int) -> dict:
    """Review-gate approved: re-open, re-fill deterministically, click submit.

    Returns {'ok': bool, 'detail': str}. Called by the tracker Approve button
    or by run.py when a platform has earned auto-submit.
    """
    from database import get_application, mark_submitted, mark_fill_failed, \
        mark_captcha_parked
    from autofill.router import resolve_apply_url

    app = get_application(app_id)
    if not app:
        return {"ok": False, "detail": f"application {app_id} not found"}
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

    if platform not in _FILLERS:
        return {"ok": False, "detail": f"platform {platform} not submittable"}

    result = fill(app, apply_url, platform)
    if result.status == "captcha":
        mark_captcha_parked(app_id, result.screenshot)
        _push_captcha(app)
        return {"ok": False, "detail": "captcha — parked for manual solve"}
    if result.status == "error":
        mark_fill_failed(app_id, result.error)
        return {"ok": False, "detail": f"re-fill failed: {result.error}"}

    # re-fill succeeded in the same session — now actually submit
    with sync_playwright() as p:
        ctx = _launch(p)
        try:
            page = ctx.new_page()
            page.goto(apply_url, timeout=_NAV_TIMEOUT_MS,
                      wait_until="domcontentloaded")
            page.wait_for_timeout(2500)
            _hop_into_embed(page)
            filled: dict = {}
            _FILLERS[platform](page, app, filled, [])
            if _has_captcha(page):
                shot = _shot(page, app_id)
                mark_captcha_parked(app_id, shot)
                _push_captcha(app)
                return {"ok": False, "detail": "captcha at submit — parked"}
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
                mark_fill_failed(app_id, "submit button not found")
                return {"ok": False, "detail": "submit button not found"}
            page.wait_for_timeout(5000)
            body = ""
            try:
                body = (page.inner_text("body", timeout=5000) or "").lower()
            except Exception:
                pass
            confirmed = any(m in body for m in _CONFIRMATION_MARKERS) \
                or "confirmation" in page.url.lower()
            _shot(page, app_id)  # keep post-submit evidence
            if confirmed:
                mark_submitted(app_id)
                return {"ok": True, "detail": "submitted + confirmation seen"}
            # submit clicked but no confirmation text — flag, don't lie
            mark_fill_failed(app_id, "submit clicked, confirmation not detected")
            return {"ok": False,
                    "detail": "submit clicked but confirmation not detected — "
                              "check the screenshot"}
        finally:
            ctx.close()


def _push_captcha(app: dict):
    try:
        from notify_push import push
        push(f"Captcha/OTP on {app.get('company')} — {app.get('title')}. "
             f"Open the queue to solve it.",
             title="JobRadar autofill parked", priority="high", tags="warning")
    except Exception:
        pass


def store_fill(app_id: int, result: FillResult):
    """Persist a successful fill() as filled_review (used by run.py)."""
    from database import set_fill_result
    payload = dict(result.answers)
    if result.unanswered:
        payload["_unanswered"] = result.unanswered
    set_fill_result(app_id, result.screenshot or "",
                    json.dumps(payload, ensure_ascii=False))
