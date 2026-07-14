"""Autofill agent - page prep, apply navigation, human-verify walls, retries.

JobsRight-style flow: dismiss blockers, reach the form, fill required fields
first, LLM second pass for gaps, learn answers into profile.json.
"""
import re
import time

from autofill import answers as ans


def _park_label(item) -> str:
    """Label text from a parked-question dict or a bare string."""
    if isinstance(item, dict):
        return str(item.get("label") or "")
    return str(item)

_APPLY_SELECTORS = (
    "a:has-text('Apply Now')",
    "button:has-text('Apply Now')",
    "a:has-text('Apply for this job')",
    "button:has-text('Apply for this job')",
    "a:has-text('Start application')",
    "button:has-text('Start application')",
    "button:has-text('Submit application')",
    "a:has-text('Apply')",
    "button:has-text('Apply')",
    "button:has-text('Continue to application')",
    "[data-testid*='apply']",
    "[data-automation-id='applyButton']",
    "[data-automation-id='adventureButton']",
)

_INTEREST_SELECTORS = (
    "button:has-text(\"I'm interested\")",
    "button:has-text('I\\'m interested')",
    "button:has-text('Im interested')",
    "a:has-text(\"I'm interested\")",
    "button:has-text('Express interest')",
    "a:has-text('Express interest')",
    "button:has-text('Show interest')",
)

_COOKIE_SELECTORS = (
    "button:has-text('Accept All Cookies')",
    "button:has-text('Accept all cookies')",
    "button:has-text('Accept All')",
    "button:has-text('Accept all')",
    "button:has-text('Accept Cookies')",
    "button:has-text('I Accept')",
    "button:has-text('Agree')",
    "button:has-text('Got it')",
    "button:has-text('OK')",
    "#onetrust-accept-btn-handler",
    "[data-testid='cookie-accept']",
    "button[id*=accept-cookie]",
)

_HUMAN_VERIFY_MARKERS = (
    "verify you are human", "security check", "complete the captcha",
    "prove you're not a robot", "unusual activity", "checkpoint",
    "additional verification", "human verification",
)


def _push(msg: str, title: str = "JobRadar autofill", priority: str = "high"):
    try:
        from notify_push import push
        push(msg, title=title, priority=priority, tags="warning")
    except Exception:
        pass


def dismiss_overlays(page) -> int:
    """Close cookie banners and generic modals. Returns count dismissed."""
    dismissed = 0
    for sel in _COOKIE_SELECTORS:
        try:
            btn = page.locator(sel).first
            if btn.count() and btn.is_visible(timeout=800):
                btn.click()
                page.wait_for_timeout(1200)
                dismissed += 1
                break
        except Exception:
            continue
    for sel in ("button[aria-label*='Close']:visible",
                "button[aria-label*='Dismiss']:visible",
                "[data-dismiss=modal]:visible"):
        try:
            btn = page.locator(sel).first
            if btn.count() and btn.is_visible(timeout=500):
                btn.click()
                page.wait_for_timeout(600)
                dismissed += 1
        except Exception:
            continue
    return dismissed


def _click_first_visible(page, selectors: tuple[str, ...]) -> bool:
    for sel in selectors:
        try:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 5)):
                btn = loc.nth(i)
                if btn.is_visible() and btn.is_enabled():
                    btn.scroll_into_view_if_needed()
                    btn.click()
                    return True
        except Exception:
            continue
    return False


def click_apply_cta(page, ctx=None) -> bool:
    """Click Apply / Apply Now on a job posting page. Returns True if clicked."""
    dismiss_overlays(page)
    if _click_first_visible(page, _APPLY_SELECTORS):
        page.wait_for_timeout(2500)
        return True
    return False


def click_interest_cta(page, ctx=None):
    """Fallback when no Apply button - I'm interested may open external ATS.

    Returns (new_page_or_none, navigated: bool).
    """
    dismiss_overlays(page)
    new_page = None
    for sel in _INTEREST_SELECTORS:
        try:
            btn = page.locator(sel).first
            if not (btn.count() and btn.is_visible()):
                continue
            btn.scroll_into_view_if_needed()
            if ctx is not None:
                try:
                    with ctx.expect_page(timeout=12_000) as pinfo:
                        btn.click()
                    new_page = pinfo.value
                    new_page.wait_for_load_state("domcontentloaded", timeout=30_000)
                    return new_page, True
                except Exception:
                    btn.click()
                    page.wait_for_timeout(3000)
                    return None, True
            btn.click()
            page.wait_for_timeout(3000)
            return None, True
        except Exception:
            continue
    return None, False


def _click_application_tab(page) -> bool:
    """Ashby/Deepgram: Overview vs Application tabs - must open Application."""
    # Prefer exact tab role match (Deepgram shows Overview | Application)
    try:
        tabs = page.locator("[role=tab]:visible")
        for i in range(min(tabs.count(), 8)):
            t = tabs.nth(i)
            txt = (t.inner_text() or "").strip().lower()
            if txt == "application" or txt == "apply":
                t.click()
                page.wait_for_timeout(2000)
                return True
    except Exception:
        pass
    for sel in (
        "[role=tab]:text-is('Application')",
        "button:text-is('Application')",
        "a:text-is('Application')",
        "button:has-text('Application'):visible",
        "a:has-text('Application'):visible",
        "[role=tab]:has-text('Application'):visible",
        "button:has-text('Apply'):visible",
        "a:has-text('Apply for this job'):visible",
    ):
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                txt = (loc.inner_text() or "").strip().lower()
                # Avoid nav "Applications" history links
                if txt in ("application", "apply", "apply for this job") or \
                        (txt.startswith("application") and "applications" not in txt):
                    loc.click()
                    page.wait_for_timeout(2000)
                    return True
        except Exception:
            continue
    # JS fallback: click any clickable whose text is exactly Application
    try:
        clicked = page.evaluate("""() => {
            const nodes = [...document.querySelectorAll(
                'button, a, [role=tab], div[role=button], span')];
            for (const n of nodes) {
                if (n.offsetParent === null) continue;
                const t = (n.innerText || n.textContent || '').trim();
                if (t === 'Application' || t === 'Apply') {
                    n.click();
                    return true;
                }
            }
            return false;
        }""")
        if clicked:
            page.wait_for_timeout(3000)  # Ashby form mounts after tab switch
            return True
    except Exception:
        pass
    return False


def ensure_application_tab(page, attempts: int = 2) -> bool:
    """Click the Application tab, retrying — Ashby mounts the form lazily."""
    for i in range(max(1, attempts)):
        if _click_application_tab(page):
            page.wait_for_timeout(1500)
            # form present now?
            if page.locator("input[type=file], input[type=text]:visible, "
                            "textarea:visible").count() >= 1:
                return True
        else:
            dismiss_overlays(page)
            page.wait_for_timeout(1200)
    return False


def _click_job_seeker_account(page) -> bool:
    """JobsInMass / JBoard: choose the Job Seeker path on a 'Choose Account
    Type' page. Prefer an existing-account 'Sign in' link (user rule: sign in
    first); else click the Job Seeker card (via a JS clickable-ancestor walk,
    since the card is often a <div>, not a button)."""
    body = ""
    try:
        body = (page.inner_text("body", timeout=3000) or "").lower()
    except Exception:
        pass
    if "choose your account type" not in body and "account type" not in body \
            and "job seeker" not in body:
        return False
    for sel in (
        "a:has-text('Job Seeker'):visible",
        "button:has-text('Job Seeker'):visible",
        "a:has-text(\"I'm looking for a job\"):visible",
    ):
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click()
                page.wait_for_timeout(2000)
                return True
        except Exception:
            continue
    # JS fallback: click the clickable ancestor of the Job Seeker card text,
    # avoiding the Employer card.
    try:
        clicked = page.evaluate("""() => {
            const nodes = [...document.querySelectorAll('a,button,div,li,section,span')];
            for (const n of nodes) {
                if (n.offsetParent === null) continue;
                const t = (n.innerText || '').trim().toLowerCase();
                if (!t || t.length > 80) continue;
                if (t.includes('employer') || t.includes('looking to hire')) continue;
                if (t.includes('job seeker') || t.includes('looking for a job')) {
                    let el = n;
                    for (let i = 0; i < 5 && el; i++) {
                        const tag = el.tagName.toLowerCase();
                        if (tag === 'a' || tag === 'button' ||
                            el.getAttribute('role') === 'button' ||
                            el.onclick || el.className.toLowerCase().includes('card')) {
                            el.click();
                            return true;
                        }
                        el = el.parentElement;
                    }
                    n.click();
                    return true;
                }
            }
            return false;
        }""")
        if clicked:
            page.wait_for_timeout(2500)
            return True
    except Exception:
        pass
    return False


def navigate_to_application_form(page, ctx=None) -> bool:
    """From a job posting or landing page, reach the actual application form."""
    dismiss_overlays(page)
    _click_job_seeker_account(page)
    _click_application_tab(page)
    host = (page.url or "").lower()
    if "greenhouse.io" in host and page.locator("#application-form, form#application").count():
        return True
    if page.locator("input[type=file]").count() and page.locator(
            "input[type=text]:visible, textarea:visible, select:visible"
    ).count() >= 2:
        return True

    if click_apply_cta(page, ctx):
        dismiss_overlays(page)
        page.wait_for_timeout(2000)
        _click_application_tab(page)
        if page.locator("input[type=file], #application-form, form").count():
            return True

    # Some portals embed ATS in iframe after Apply
    try:
        for f in page.locator("iframe").all():
            src = (f.get_attribute("src") or "")
            if any(h in src for h in ("greenhouse", "lever", "ashby", "workday",
                                      "oraclecloud", "icims", "apply")):
                page.goto(src, wait_until="domcontentloaded", timeout=45_000)
                page.wait_for_timeout(2000)
                _click_application_tab(page)
                return True
    except Exception:
        pass
    return page.locator(
        "input[type=text]:visible, textarea:visible, select:visible, "
        "input[type=email]:visible"
    ).count() >= 2


def is_human_verification(page) -> bool:
    try:
        # Ashby Overview tab is NOT a captcha � open Application first
        body = (page.inner_text("body", timeout=3000) or "").lower()
        if "overview" in body and "application" in body and \
                page.locator("input[type=file]").count() == 0:
            return False
        if any(m in body for m in _HUMAN_VERIFY_MARKERS):
            return True
        url = (page.url or "").lower()
        return any(k in url for k in ("captcha", "challenge", "checkpoint"))
    except Exception:
        return False


def notify_human_verification(app: dict, reason: str = ""):
    company = app.get("company") or "Unknown"
    title = app.get("title") or ""
    detail = f" ({reason})" if reason else ""
    _push(f"Human verification needed for {company} - {title}{detail}. "
          f"Open the autofill browser to complete it, then requeue.",
          title="JobRadar - action required", priority="urgent")


def is_field_required(label: str, el=None) -> bool:
    """True when a field looks mandatory (asterisk, required attr, etc.)."""
    norm = (label or "").lower()
    if "*" in norm or "required" in norm:
        return True
    if el is not None:
        try:
            if el.get_attribute("required") or el.get_attribute("aria-required") == "true":
                return True
        except Exception:
            pass
    return False


def fill_middle_name_if_needed(page, filled: dict, unanswered: list):
    """Skip middle name when optional; N/A when required."""
    p = ans.PROFILE.get("personal", {})
    middle = p.get("middle_name")
    val = middle if middle else "N/A"
    for sel in ("input[name*=middle]:visible", "input[id*=middle]:visible",
                "input[aria-label*='Middle']:visible"):
        try:
            el = page.locator(sel).first
            if not (el.count() and el.is_visible()):
                continue
            if el.input_value():
                return
            label = "Middle name"
            if is_field_required(label, el) or "*" in (el.get_attribute("aria-label") or ""):
                el.fill(val)
                filled[label] = val
            return
        except Exception:
            continue


def retry_unanswered_with_llm(page, app: dict, filled: dict, unanswered: list,
                              max_retries: int = 8):
    """Second pass: LLM answers for remaining required-looking fields."""
    company = app.get("company") or ""
    jd = app.get("description") or ""
    still = []
    for item in list(unanswered):
        label = _park_label(item) if isinstance(item, dict) else str(item)
        if not label or len(label) < 8:
            still.append(item)
            continue
        if not is_field_required(label) and not any(
                k in label.lower() for k in ("?", "why", "explain", "describe",
                                             "compel", "interest", "salary")):
            still.append(label)
            continue
        val = ans.answer_for(label, company=company)
        if val is None and len(label) > 20:
            val = ans.free_text_answer(label, jd=jd, company=company,
                                       allow_llm=True)
        if val is None:
            still.append(item)
            continue
        if _try_set_answer_on_page(page, label, val):
            filled[label] = val
            try:
                from autofill.learn import record_answer
                record_answer(label, val, company=company, source="llm")
            except Exception:
                pass
        else:
            still.append(item)
        if len(filled) >= max_retries:
            break
    unanswered[:] = still


def _label_for_element(page, el) -> str:
    try:
        return el.evaluate(
            """e => {
                if (e.id) {
                    const l = document.querySelector(`label[for="${e.id}"]`);
                    if (l) return l.innerText;
                }
                const aria = e.getAttribute('aria-label');
                if (aria) return aria;
                const wrap = e.closest('label');
                if (wrap) return wrap.innerText;
                return '';
            }"""
        ).strip()[:400]
    except Exception:
        return ""


def _try_set_answer_on_page(page, label: str, value: str) -> bool:
    """Best-effort: find a control by label text and set value."""
    try:
        loc = page.get_by_label(re.compile(re.escape(label[:80]), re.I)).first
        if loc.count() and loc.is_visible():
            tag = loc.evaluate("e => e.tagName.toLowerCase()")
            if tag == "select":
                loc.select_option(label=value)
            else:
                loc.fill(str(value))
            return True
    except Exception:
        pass
    try:
        for sel in ("textarea:visible", "input[type=text]:visible",
                    "input[role=combobox]:visible"):
            els = page.locator(sel)
            for i in range(min(els.count(), 40)):
                el = els.nth(i)
                if el.input_value():
                    continue
                lbl = _label_for_element(page, el)
                if lbl and label[:40] in lbl:
                    el.fill(str(value))
                    return True
    except Exception:
        pass
    return False


_PAGE_SNAPSHOT_JS = """() => {
    const vis = (e) => e.offsetParent !== null;
    const txt = (e) => (e.innerText || e.textContent || '').trim().slice(0, 60);
    const labelFor = (e) => {
        if (e.id) { const l = document.querySelector(`label[for="${CSS.escape(e.id)}"]`);
                    if (l) return l.innerText.trim().slice(0,60); }
        const a = e.getAttribute('aria-label'); if (a) return a.trim().slice(0,60);
        const w = e.closest('label'); if (w) return w.innerText.trim().slice(0,60);
        return (e.placeholder || e.name || '').slice(0,60);
    };
    const buttons = [];
    document.querySelectorAll('button,a,[role=button],[role=tab]').forEach(e => {
        if (!vis(e)) return; const t = txt(e); if (t) buttons.push(t);
    });
    const fields = [];
    document.querySelectorAll('input,textarea,select').forEach(e => {
        if (!vis(e)) return;
        const ty = (e.type||e.tagName).toLowerCase();
        if (['hidden','submit','button'].includes(ty)) return;
        fields.push({label: labelFor(e), type: ty,
                     empty: !(e.value||'').trim()});
    });
    return {buttons: [...new Set(buttons)].slice(0,25),
            fields: fields.slice(0,25),
            title: document.title.slice(0,80)};
}"""

_LLM_ACTION_SYSTEM = (
    "You drive a job-application web form via a browser. Given a compact page "
    "snapshot and a goal, output ONE next action as strict JSON: "
    '{\"action\":\"click\"|\"fill\"|\"done\"|\"stuck\",\"target\":\"<button text or field label>\",\"value\":\"<for fill>\"}. '
    "Prefer clicking Apply/Continue/Next to reach or advance the form. Use "
    "'done' when the application form is fully visible and ready to fill; "
    "'stuck' if no action would help (login wall, captcha).")


def llm_next_action(page, goal: str) -> dict | None:
    """Ask the LLM for the next action on an unknown page. Returns the parsed
    action dict, or None on failure. Cost-bounded by the caller."""
    import json
    try:
        snap = page.evaluate(_PAGE_SNAPSHOT_JS)
    except Exception:
        return None
    try:
        import llm
        user = (f"Goal: {goal}\nPage title: {snap.get('title','')}\n"
                f"Buttons: {snap.get('buttons')}\n"
                f"Fields: {snap.get('fields')}\n"
                "Respond with only the JSON action.")
        out = llm.call(_LLM_ACTION_SYSTEM, user, max_tokens=150,
                       purpose="autofill_llm_action").strip()
        m = re.search(r"\{.*\}", out, re.S)
        return json.loads(m.group(0)) if m else None
    except Exception:
        return None


def apply_llm_action(page, action: dict) -> bool:
    """Execute an action dict from llm_next_action. Returns True if it acted."""
    if not action:
        return False
    kind = (action.get("action") or "").lower()
    target = (action.get("target") or "").strip()
    if kind == "click" and target:
        for sel in (f"button:has-text({target!r}):visible",
                    f"a:has-text({target!r}):visible",
                    f"[role=button]:has-text({target!r}):visible",
                    f"[role=tab]:has-text({target!r}):visible"):
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.scroll_into_view_if_needed()
                    loc.click()
                    page.wait_for_timeout(2500)
                    return True
            except Exception:
                continue
        return False
    if kind == "fill" and target:
        return _try_set_answer_on_page(page, target, action.get("value") or "")
    return False


def prepare_page_for_fill(page, app: dict, ctx=None) -> bool:
    """Agent entry: dismiss blockers, navigate to form, handle verify walls."""
    if is_human_verification(page):
        notify_human_verification(app, "pre-fill check")
        return False
    dismiss_overlays(page)
    if not navigate_to_application_form(page, ctx):
        return False
    fill_middle_name_if_needed(page, {}, [])
    return True
