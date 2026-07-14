"""Question harvester — the autofill training loop.

Crawls real application forms (from scored_jobs, headless, read-only: nothing
is filled or submitted), extracts every field label, runs each through
answers.answer_for, and writes a coverage report. Labels the answer bank
can't handle land in autofill/unknown_questions.json — extend the rules in
answers.py (or profile.json) until coverage is high, rerun, repeat.

    python -m autofill.harvest            → crawl up to 12 forms per platform
    python -m autofill.harvest 5          → cap forms per platform at 5
"""
import json
import re
import sys
from collections import Counter

import autofill.browser_bootstrap  # noqa: F401
from playwright.sync_api import sync_playwright

from autofill import answers as ans
from autofill.ats import _hop_into_embed, _launch
from autofill.router import resolve_apply_url

REPORT_PATH = r"C:\JobRadar\autofill\unknown_questions.json"

# labels that are noise, not questions
_SKIP_RE = re.compile(
    r"^(search|attach|dropbox|google drive|or$|drag|select one|resume|"
    r"cover letter|upload|choose file|start typing|pick date|"
    r"additional information)", re.I)

_HARVEST_JS = """() => {
    const out = [];
    const seen = new Set();
    const labelFor = (e) => {
        let t = '';
        if (e.id) {
            const l = document.querySelector(`label[for="${CSS.escape(e.id)}"]`);
            if (l) t = l.innerText;
        }
        if (!t) t = e.getAttribute('aria-label') || '';
        if (!t) {
            const ids = e.getAttribute('aria-labelledby');
            if (ids) t = ids.split(' ').map(i => document.getElementById(i))
                .filter(Boolean).map(n => n.innerText).join(' ');
        }
        if (!t) { const w = e.closest('label'); if (w) t = w.innerText; }
        if (!t && e.placeholder) t = e.placeholder;
        if (!t) {
            const c = e.closest('div,fieldset,li');
            if (c) { const l2 = c.querySelector('label,legend'); if (l2) t = l2.innerText; }
        }
        return (t || '').trim().replace(/\\s+/g, ' ').slice(0, 220);
    };
    const push = (label, kind, required, options) => {
        if (!label || seen.has(label)) return;
        seen.add(label);
        out.push({label, kind, required, options: options || null});
    };
    document.querySelectorAll(
        'input[type=text],input[type=email],input[type=tel],input[type=url],' +
        'input[type=number],input:not([type]),textarea').forEach(e => {
        if (e.offsetParent === null) return;
        push(labelFor(e), e.tagName === 'TEXTAREA' ? 'textarea' : 'text',
             e.required || e.getAttribute('aria-required') === 'true' ||
             labelFor(e).includes('*'));
    });
    document.querySelectorAll('select').forEach(e => {
        if (e.offsetParent === null) return;
        const opts = [...e.options].map(o => o.text.trim())
            .filter(t => t && !/select/i.test(t)).slice(0, 12);
        push(labelFor(e), 'select',
             e.required || labelFor(e).includes('*'), opts);
    });
    document.querySelectorAll(
        'input[role=combobox],button[aria-haspopup=listbox]').forEach(e => {
        if (e.offsetParent === null) return;
        push(labelFor(e), 'combobox', labelFor(e).includes('*'));
    });
    const radioNames = new Set();
    document.querySelectorAll('input[type=radio]').forEach(r => {
        if (r.offsetParent === null || !r.name || radioNames.has(r.name)) return;
        radioNames.add(r.name);
        const fs = r.closest('fieldset');
        let g = '';
        if (fs) { const lg = fs.querySelector('legend'); if (lg) g = lg.innerText; }
        if (!g) g = labelFor(r);
        const opts = [...document.querySelectorAll(
            `input[type=radio][name="${CSS.escape(r.name)}"]`)].map(x => {
            const l = x.id && document.querySelector(`label[for="${CSS.escape(x.id)}"]`);
            return (l ? l.innerText : x.value || '').trim();
        }).filter(Boolean).slice(0, 8);
        push((g || '').trim().replace(/\\s+/g, ' ').slice(0, 220),
             'radio', true, opts);
    });
    return out;
}"""


def _sample_urls(per_platform: int) -> dict:
    import sqlite3
    from config import DB_PATH
    with sqlite3.connect(DB_PATH) as con:
        rows = con.execute(
            """SELECT ats_platform, url FROM scored_jobs
               WHERE ats_platform IN ('greenhouse','lever','ashby','workday')
                 AND url IS NOT NULL
               ORDER BY scored_at DESC""").fetchall()
    by_platform: dict[str, list] = {}
    for platform, url in rows:
        by_platform.setdefault(platform, [])
        if len(by_platform[platform]) < per_platform:
            by_platform[platform].append(url)
    return by_platform


def harvest(per_platform: int = 12) -> None:
    import os
    os.environ.setdefault("AUTOFILL_HEADLESS", "true")
    samples = _sample_urls(per_platform)
    total = sum(len(v) for v in samples.values())
    print(f"crawling {total} forms: "
          + ", ".join(f"{k}={len(v)}" for k, v in samples.items()))

    answered: Counter = Counter()
    unknown: dict[str, dict] = {}
    crawled = failures = 0

    with sync_playwright() as p:
        ctx = _launch(p)
        page = ctx.new_page()
        for platform, urls in samples.items():
            for url in urls:
                try:
                    final_url, _ = resolve_apply_url(url)
                    page.goto(final_url, timeout=40_000,
                              wait_until="domcontentloaded")
                    page.wait_for_timeout(2500)
                    _hop_into_embed(page)
                    # lever postings need the Apply click to reach the form
                    if platform == "lever":
                        try:
                            b = page.locator(
                                "a:has-text('Apply for this job')").first
                            if b.count():
                                b.click()
                                page.wait_for_timeout(2000)
                        except Exception:
                            pass
                    fields = page.evaluate(_HARVEST_JS)
                    crawled += 1
                except Exception as e:
                    failures += 1
                    print(f"  ! {url[:70]} ({str(e)[:60]})")
                    continue
                for f in fields:
                    label = f["label"]
                    if not label or _SKIP_RE.search(label):
                        continue
                    val = ans.answer_for(label, options=f.get("options"))
                    if val is None and f["kind"] == "radio" and f.get("options"):
                        val = ans.infer_from_options(f["options"])
                    if val is not None:
                        answered[label] += 1
                    elif f["kind"] == "textarea" and len(label) > 25:
                        answered["<free-text: " + label[:60] + ">"] += 1
                    else:
                        u = unknown.setdefault(label, {
                            "count": 0, "kind": f["kind"],
                            "required": bool(f.get("required")),
                            "options": f.get("options"),
                            "platforms": []})
                        u["count"] += 1
                        if platform not in u["platforms"]:
                            u["platforms"].append(platform)
        ctx.close()

    n_ans = sum(answered.values())
    n_unk = sum(u["count"] for u in unknown.values())
    cov = n_ans / max(1, n_ans + n_unk)
    print(f"\nforms crawled: {crawled} (failed: {failures})")
    print(f"fields answered: {n_ans} | unknown: {n_unk} "
          f"| coverage: {cov:.0%}")
    req = {k: v for k, v in unknown.items() if v["required"]}
    print(f"unknown REQUIRED questions: {len(req)}")
    for label, meta in sorted(unknown.items(),
                              key=lambda kv: -kv[1]["count"])[:25]:
        star = "*" if meta["required"] else " "
        print(f"  {star} x{meta['count']:<3} [{meta['kind']}] {label[:90]}")
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(unknown, f, indent=2, ensure_ascii=False)
    print(f"\nfull report -> {REPORT_PATH}")


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 12
    harvest(n)
