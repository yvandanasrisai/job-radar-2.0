"""Post-fill validation - catch false positives like #155 (errors on page but
0 unanswered in DB). Used in _finalize_fill and submit() before clicking."""
from autofill import answers as ans

_IDENTITY_LABELS = (
    "first name", "last name", "email", "phone", "full name", "given name",
)

_SUBMIT_SELECTORS = [
    "button[type=submit]",
    "input[type=submit]",
    "button:has-text('Submit application')",
    "button:has-text('Submit Application')",
    "button:has-text('Submit')",
    "[data-automation-id='bottom-navigation-next-button']",
]

_PLATFORM_ERROR_SELECTORS: dict[str, list[str]] = {
    "greenhouse": [
        ".field-error",
        "[aria-invalid='true']",
        ".error-message",
        ".errors",
    ],
    "lever": [
        ".application-question .error",
        ".application-field .error",
        "[class*='error']",
    ],
    "ashby": [
        "[class*='errorText']",
        "[class*='ErrorText']",
        "[data-invalid='true']",
    ],
    "workday": [
        "[data-automation-id='errorBanner']",
        "[data-automation-id='errorMessage']",
        "[role=alert]:visible",
    ],
    "other": [
        "[role=alert]:visible",
        "[data-automation-id='errorBanner']",
        ".error-banner",
        ".field-error",
    ],
}

_BODY_ERROR_MARKERS = (
    "please correct the errors",
    "please fix the errors",
    "not all fields are filled",
    "required fields are missing",
    "please complete all required",
)

_REQUIRED_SCAN_JS = """() => {
    const skip = /search|cookie|newsletter|job alert|^\\s*if (yes|so|applicable|you)/i;
    const out = [];
    const seen = new Set();
    function labelFor(el) {
        if (el.id) {
            const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
            if (l) return l.innerText.trim();
        }
        const aria = el.getAttribute('aria-label');
        if (aria) return aria.trim();
        const wrap = el.closest('label');
        if (wrap) return wrap.innerText.trim();
        const c = el.closest('div,fieldset,li,section');
        if (c) {
            const l2 = c.querySelector('label,legend,.label,.application-label');
            if (l2) return l2.innerText.trim();
        }
        return '';
    }
    function isEmpty(el) {
        const tag = el.tagName.toLowerCase();
        if (tag === 'select') return !el.value || /select/i.test(el.value);
        if (el.type === 'checkbox' || el.type === 'radio') return !el.checked;
        if (el.type === 'file') {
            // Playwright set_input_files populates .files; value may stay empty
            try { if (el.files && el.files.length > 0) return false; } catch (e) {}
            return true;
        }
        // react-select: the committed choice lives in a sibling
        // select__single-value node, NOT in the input's value
        const ctl = el.closest("[class*='select__control'],[class*='select-shell']");
        if (ctl) {
            const sv = ctl.querySelector(
                "[class*='select__single-value'],[class*='singleValue']");
            return !(sv && (sv.innerText || '').trim());
        }
        if (el.getAttribute('role') === 'combobox') {
            const v = (el.value || el.innerText || '').trim();
            return !v || /^select/i.test(v);
        }
        return !(el.value || '').trim();
    }
    function required(el, label) {
        if (el.required || el.getAttribute('aria-required') === 'true') return true;
        const l = (label || '').toLowerCase();
        return l.includes('*') || l.includes('required');
    }
    document.querySelectorAll(
        'input:not([type=hidden]):not([type=submit]):not([type=button]),'
        + 'textarea, select'
    ).forEach(el => {
        if (el.offsetParent === null) return;
        const label = labelFor(el).slice(0, 250);
        if (!label || skip.test(label)) return;
        if (!required(el, label)) return;
        if (!isEmpty(el)) return;
        const key = label.slice(0, 120);
        if (seen.has(key)) return;
        seen.add(key);
        out.push({field: label, kind: 'required_empty', message: 'required field is empty'});
    });
    return out;
}"""


def _norm_label(label: str) -> str:
    return ans._norm(label or "")


def _has_identity_fill(filled: dict) -> bool:
    for k in filled:
        if not filled.get(k):
            continue
        nk = _norm_label(str(k))
        if any(idn in nk for idn in _IDENTITY_LABELS):
            return True
        if k.lower() in ("first name", "last name", "email", "phone", "full name"):
            return True
    return False


def _submit_button_ok(page) -> tuple[bool, str]:
    """Dry check: a submit/apply button exists and is enabled (never clicked)."""
    for sel in _SUBMIT_SELECTORS:
        try:
            btn = page.locator(sel).first
            if btn.count() and btn.is_visible():
                if btn.is_enabled():
                    return True, sel
                return False, f"submit control disabled ({sel})"
        except Exception:
            continue
    return False, "no submit button found"


def is_ats_page(page) -> bool:
    """True when the page looks like a fillable application form."""
    try:
        from autofill.ats import _is_linkedin_page, _page_host, _ATS_HOST_MARKERS
        if _is_linkedin_page(page):
            return False
        host = _page_host(page)
        if any(m in host for m in _ATS_HOST_MARKERS):
            return True
        has_file = page.locator("input[type=file]").count() > 0
        labeled = page.locator(
            "input[type=text]:visible, textarea:visible, select:visible, "
            "input[type=email]:visible, input[role=combobox]:visible"
        ).count()
        submit_ok, _ = _submit_button_ok(page)
        if has_file:
            return True
        return labeled >= 3 and submit_ok
    except Exception:
        return False


def fill_quality_ok(page, filled: dict) -> bool:
    """Don't mark filled_review for empty, resume-only, or non-form pages."""
    from autofill.ats import _SKIP_FIELD_LABELS
    if not is_ats_page(page):
        return False
    real = [k for k, v in filled.items()
            if v and not str(k).startswith("_")
            and not any(s in str(k).lower() for s in _SKIP_FIELD_LABELS)]
    if not _has_identity_fill(filled):
        return False
    if filled.get("resume") and len(real) >= 3:
        return True
    if filled.get("resume"):
        return False
    return len(real) >= 2


def _platform_errors(page, platform: str) -> list[dict]:
    errors: list[dict] = []
    selectors = _PLATFORM_ERROR_SELECTORS.get(platform) or \
        _PLATFORM_ERROR_SELECTORS["other"]
    if platform in ("other", "generic"):
        selectors = list(dict.fromkeys(
            selectors + _PLATFORM_ERROR_SELECTORS["greenhouse"]))
    for sel in selectors:
        try:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 20)):
                el = loc.nth(i)
                if not el.is_visible():
                    continue
                text = (el.inner_text() or el.get_attribute("aria-label") or "").strip()
                if not text or len(text) < 2:
                    continue
                errors.append({
                    "field": text[:120],
                    "kind": "platform_error",
                    "message": text[:300],
                })
        except Exception:
            continue
    try:
        body = (page.inner_text("body", timeout=4000) or "").lower()
        for marker in _BODY_ERROR_MARKERS:
            if marker in body:
                errors.append({
                    "field": "*",
                    "kind": "body_error",
                    "message": marker,
                })
                break
    except Exception:
        pass
    seen: set[str] = set()
    out: list[dict] = []
    for e in errors:
        key = (e.get("kind"), e.get("message", "")[:80])
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    return out


def _required_empty(page) -> list[dict]:
    try:
        raw = page.evaluate(_REQUIRED_SCAN_JS)
        return raw if isinstance(raw, list) else []
    except Exception:
        return []


def validate_page(page, platform: str, filled: dict | None = None
                  ) -> tuple[bool, list[dict]]:
    """Per-page gate for the orchestrator: (ok, issues). ok=True means the page
    is complete/valid enough to advance (click Next / submit)."""
    issues = validate_fill(page, platform, filled)
    # a missing submit/next button is not a per-page blocker on multi-step
    # wizards (Workday) — those advance with a Next button validate handles.
    blocking = [e for e in issues if e.get("kind") != "no_submit"]
    return (len(blocking) == 0), issues


def remediate(page, issues: list[dict], ctx=None, company: str = "",
              app: dict | None = None) -> tuple[list[str], list[dict]]:
    """Try to fill each still-empty required field named in `issues`.

    Returns (fixed_labels, still_blocking_issues). Fields that cannot be filled
    are returned as still-blocking so the caller parks them with specifics
    (never advances a page silently missing a required answer)."""
    from autofill import answers as ans
    from autofill import agent
    fixed: list[str] = []
    still: list[dict] = []
    for e in issues:
        if e.get("kind") not in ("required_empty",):
            if e.get("kind") != "no_submit":
                still.append(e)
            continue
        label = (e.get("field") or "").strip()
        if not label:
            still.append(e)
            continue
        val = None
        try:
            if ctx is not None:
                from autofill.ats import resolve_answer, _looks_like_essay
                val = resolve_answer(ctx, label, essay=_looks_like_essay(label))
            else:
                val = ans.answer_for(label, company=company)
                if val is None and len(label) > 20:
                    val = ans.free_text_answer(
                        label, jd=(app or {}).get("description", ""),
                        company=company, allow_llm=True)
        except Exception:
            val = None
        if val is not None and agent._try_set_answer_on_page(page, label, str(val)):
            fixed.append(label)
        else:
            still.append(e)
    return fixed, still


def validate_fill(page, platform: str, filled: dict | None = None) -> list[dict]:
    """Return validation issues; empty list means safe to park at filled_review."""
    errors: list[dict] = []
    plat = (platform or "other").lower()
    if plat == "generic":
        plat = "other"

    errors.extend(_platform_errors(page, plat))
    errors.extend(_required_empty(page))

    # Drop false "Resume empty" when upload already recorded in filled answers
    if filled and filled.get("resume"):
        errors = [
            e for e in errors
            if not (
                e.get("kind") == "required_empty"
                and "resume" in _norm_label(e.get("field") or "")
            )
        ]
        # Also trust file input with files attached
        try:
            for i in range(min(page.locator("input[type=file]").count(), 5)):
                el = page.locator("input[type=file]").nth(i)
                n = el.evaluate("e => (e.files && e.files.length) || 0")
                if n:
                    errors = [
                        e for e in errors
                        if not (
                            e.get("kind") == "required_empty"
                            and "resume" in _norm_label(e.get("field") or "")
                        )
                    ]
                    break
        except Exception:
            pass

    ok, detail = _submit_button_ok(page)
    if not ok:
        errors.append({
            "field": "submit",
            "kind": "no_submit",
            "message": detail,
        })

    seen: set[tuple] = set()
    out: list[dict] = []
    for e in errors:
        key = (e.get("kind"), e.get("field", "")[:80], e.get("message", "")[:80])
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    return out
