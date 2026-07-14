"""JobRadar v2 — live application tracker (spec §W3, mobile-first).

Five tabs:
  🔥 Queue    — the control surface: one card per queued job, priority-ordered,
                auto-refreshing, with one-press Skip / Keep and a JD preview.
  📥 Paste    — manual intake (URL or JD text) → front of the queue.
  ✅ Applied  — ready/submitted apps + resume links + outcome buttons.
  📊 Stats    — conversion by base resume / source / coverage band (>=30 outcomes).
  🗂 History  — all scored jobs incl. flagged. "History, not a to-do list."

Serve on 0.0.0.0:8501 (run_tracker.bat) → reachable over Tailscale from the phone.
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from database import (
    init_db, get_queue, get_queue_card_detail, get_all_scored_jobs,
    get_applied_applications,
    get_outcomes_for_stats, skip_application, set_application_status, set_outcome,
    get_state, set_state, update_application_tailoring, update_autofill_answers,
    clear_queue, set_manual_order, set_submit_started,
    mark_filled_review_after_attention, queue_position, reset_stuck_autofill_jobs,
    get_active_job, get_recent_checkpoints, status_counts,
)
import intake as intake_mod
from intake import clean_jd, extract_qualifications
from queue_order import DEFAULT_SORT, SORT_MODES, SORT_STATE_KEY, sort_queue
from autofill.control import (get_autofill_pid, is_autofill_running, is_paused,
                              resume_autofill, start_autofill_pipeline,
                              stop_autofill)

st.set_page_config(page_title="JobRadar Tracker", layout="wide", page_icon="🎯")
init_db()

SKIP_REASONS = ["wrong role", "too senior", "bad company", "other"]
OUTCOMES = ["Callback", "Interview", "Rejected", "No answer"]
SHOTS_DIR = r"C:\JobRadar\applications\shots"
JOB_RADAR_ROOT = r"C:\JobRadar"
_ATTACH_RESUME_STATUSES = frozenset({
    # pre-fill: attach your own resume before autofill runs (skips tailoring)
    "queued", "ready", "needs_rewrite", "low_honest_fit",
    # post-fill: swap the resume and requeue after a failed/parked attempt
    "filled_review", "needs_attention", "fill_failed",
    "captcha_parked", "manual_apply",
})


@st.cache_data(show_spinner=False, ttl=300)
def _read_pdf_bytes(path: str, mtime: float) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _autofill_status() -> tuple[bool, bool, int | None]:
    """Cached PID check — avoids tasklist on every fragment tick."""
    now = time.time()
    cache = st.session_state.get("_autofill_status_cache")
    if cache and now - cache["ts"] < 15:
        return cache["running"], cache["paused"], cache["pid"]
    paused = is_paused()
    running = is_autofill_running() if not paused else False
    pid = get_autofill_pid() if running else None
    st.session_state["_autofill_status_cache"] = {
        "ts": now, "running": running, "paused": paused, "pid": pid,
    }
    return running, paused, pid


def _maybe_reset_stuck():
    last = st.session_state.get("_last_stuck_reset", 0.0)
    if time.time() - last >= 300:
        reset_stuck_autofill_jobs()
        st.session_state["_last_stuck_reset"] = time.time()


def _spawn_submit(aid: int):
    """Fire-and-forget submit worker — UI stays responsive; queue auto-refreshes."""
    try:
        set_submit_started(aid)
    except Exception:
        pass
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
    subprocess.Popen(
        [sys.executable, "-m", "autofill.run", "submit", str(aid)],
        cwd=JOB_RADAR_ROOT,
        creationflags=flags,
        close_fds=True,
    )
    st.toast(f"Submit started for #{aid} — check browser window")
    st.rerun(scope="fragment")


def _spawn_login_helper(aid: int):
    """Open the persistent profile HEADED at this job's portal so the user can
    log in / solve the captcha once (at the laptop). Cookies persist."""
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
    subprocess.Popen(
        [sys.executable, "-m", "autofill.login_helper", str(aid)],
        cwd=JOB_RADAR_ROOT,
        creationflags=flags,
        close_fds=True,
    )
    st.toast(f"Browser opening on the laptop for #{aid} — log in there, "
             "close it, then Requeue")


def _pipeline_now_panel():
    """▶ NOW panel + status summary + activity feed — never lose track of jobs."""
    active = get_active_job()
    if active:
        ck = active.get("checkpoint") or {}
        ck_txt = (f" — {ck.get('state')}: {ck.get('detail','')[:60]}"
                  if ck else "")
        st.info(f"▶ **NOW {active['status'].upper()}**: "
                f"#{active['app_id']} **{active.get('company') or '—'}** · "
                f"{(active.get('title') or '')[:60]}{ck_txt}")
    counts = status_counts()
    parts = []
    for key, label in (("queued", "⏳ queued"), ("tailoring", "✍️ tailoring"),
                       ("ready", "✅ ready"), ("filling", "🖊 filling"),
                       ("filled_review", "🔍 review"),
                       ("needs_attention", "🚨 attention"),
                       ("captcha_parked", "🧩 captcha"),
                       ("submitting", "📤 submitting"),
                       ("submitted_today", "🎉 submitted today")):
        n = counts.get(key, 0)
        if n:
            parts.append(f"**{n}** {label}")
    if parts:
        st.caption(" · ".join(parts))
    with st.expander("📜 Activity (latest pipeline events)"):
        events = get_recent_checkpoints(30)
        if not events:
            st.caption("No pipeline activity yet.")
        for e in events:
            t = (e.get("ts") or "")[11:19]
            st.caption(
                f"`{t}` #{e['app_id']} {(e.get('company') or '')[:16]} — "
                f"**{e['state']}** {e['status']} · {(e.get('detail') or '')[:70]}")


def _safe_shot_path(path) -> str | None:
    """Only real filesystem image paths — never ints/flags from a misaligned row."""
    if not path or not isinstance(path, str):
        return None
    if not path.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
        return None
    if not os.path.isfile(path):
        return None
    try:
        if os.path.getsize(path) < 200:
            return None
    except OSError:
        return None
    return path


@st.cache_data(show_spinner=False, ttl=600)
def _preview_image_bytes(path: str, mtime: float, max_w: int = 900) -> bytes | None:
    """Downscale tall full-page PNGs so Streamlit doesn't choke / freeze."""
    try:
        from PIL import Image
        import io
        with Image.open(path) as im:
            im = im.convert("RGB")
            w, h = im.size
            if w > max_w:
                im = im.resize((max_w, max(1, int(h * max_w / w))), Image.Resampling.LANCZOS)
            # Cap extreme full-page height (Ashby/Greenhouse can be 8k+ px)
            if im.size[1] > 2400:
                im = im.crop((0, 0, im.size[0], 2400))
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=72, optimize=True)
            return buf.getvalue()
    except Exception:
        return None


def _render_shot(path: str | None, caption: str = ""):
    path = _safe_shot_path(path)
    if not path:
        return
    try:
        data = _preview_image_bytes(path, os.path.getmtime(path))
        if data:
            if caption:
                st.caption(caption)
            st.image(data, use_column_width=True)
        else:
            st.caption(f"Preview unavailable: {os.path.basename(path)}")
    except Exception as e:
        st.caption(f"Could not load screenshot ({e})")


def _show_screenshots(aid: int, review_path: str | None = None, *,
                      expanded: bool = False, label: str = "Application screenshots"):
    """Review fill shot + optional submit evidence — never crash the queue."""
    review = _safe_shot_path(review_path)
    if not review:
        # Prefer DB path; fall back to conventional shots/{id}.png
        review = _safe_shot_path(os.path.join(SHOTS_DIR, f"{aid}.png"))
    submit = _safe_shot_path(os.path.join(SHOTS_DIR, f"{aid}_submit.png"))
    if not review and not submit:
        return
    with st.expander(f"📸 {label}", expanded=expanded):
        try:
            if review and submit:
                c1, c2 = st.columns(2)
                with c1:
                    _render_shot(review, "Review (fill)")
                with c2:
                    _render_shot(submit, "Submit evidence")
            elif review:
                _render_shot(review, "Review (fill)")
            else:
                _render_shot(submit, "Submit evidence")
        except Exception as e:
            st.warning(f"Screenshot preview failed: {e}")


def _age(posted_at: str | None, queued_at: str | None) -> str:
    """Human freshness label from posted_at (preferred) or queued_at."""
    for ts in (posted_at, queued_at):
        if not ts:
            continue
        clean = (ts or "").replace(" (scraped)", "").replace("Z", "+00:00").strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(clean, fmt).replace(tzinfo=timezone.utc)
                break
            except ValueError:
                dt = None
        if dt is None:
            try:
                dt = datetime.fromisoformat(clean)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except Exception:
                continue
        mins = (datetime.now(timezone.utc) - dt).total_seconds() / 60
        if mins < 60:
            return f"{int(mins)} min ago"
        if mins < 1440:
            return f"{int(mins // 60)} h ago"
        return f"{int(mins // 1440)} d ago"
    return "—"


def _resume_button(col, row, aid):
    """Download button for the tailored PDF (cached read — not re-loaded every 45s)."""
    path = row.get("resume_filename")
    if not path:
        return
    if not os.path.exists(path):
        col.caption(f"📄 Resume missing: {os.path.basename(path)}")
        return
    try:
        data = _read_pdf_bytes(path, os.path.getmtime(path))
    except OSError:
        col.caption("📄 Resume unreadable")
        return
    col.download_button("📄 Resume", data,
                        file_name=os.path.basename(path),
                        mime="application/pdf", key=f"dl_{aid}")


st.title("🎯 JobRadar Tracker")
tab_queue, tab_paste, tab_applied, tab_stats, tab_history = st.tabs(
    ["🔥 Queue", "📥 Paste a Job", "✅ Applied", "📊 Stats", "🗂 History"]
)


# ── 🔥 QUEUE (live control surface) ───────────────────────────────────────────
QUEUE_STATUSES = ("queued", "needs_rewrite", "tailoring", "ready",
                  "filled_review", "needs_attention", "manual_apply",
                  "captcha_parked", "submitting",
                  "fill_failed")


def _editable_answers_ui(row, aid: int):
    """Show and edit stored autofill answers — loads JSON only when opened."""
    if not row.get("has_answers") and not row.get("autofill_answers"):
        return
    with st.expander("📝 Application fields (editable)", expanded=False):
        if not st.session_state.get(f"ans_loaded_{aid}"):
            if st.button("Load saved fields", key=f"loadans_{aid}",
                         use_container_width=True):
                st.session_state[f"ans_loaded_{aid}"] = True
                st.rerun(scope="fragment")
            return
        raw = row.get("autofill_answers")
        if not raw:
            raw = (get_queue_card_detail(aid) or {}).get("autofill_answers")
        if not raw:
            st.caption("No saved answers for this job.")
            return
        try:
            data = json.loads(raw)
            unanswered = data.pop("_unanswered", [])
            parked = data.pop("_parked", [])
            sources = data.pop("_sources", None)
            data.pop("_validation", None)
        except Exception:
            st.code(raw)
            return
        edited = {}
        for field, val in data.items():
            if str(field).startswith("_"):
                continue
            edited[field] = st.text_input(field, value=str(val),
                                          key=f"ans_{aid}_{field}")
        if unanswered:
            st.warning("Left blank: " + "; ".join(
                u if isinstance(u, str) else str(u) for u in unanswered))
        if parked:
            st.warning("Parked: " + "; ".join(
                (p.get("label") if isinstance(p, dict) else str(p))
                for p in parked))
        if st.button("💾 Save field edits", key=f"saveans_{aid}"):
            payload = dict(edited)
            if sources:
                payload["_sources"] = sources
            if unanswered:
                payload["_unanswered"] = unanswered
            if parked:
                payload["_parked"] = parked
            update_autofill_answers(aid, json.dumps(payload, ensure_ascii=False))
            st.toast("Answers saved")
            st.rerun(scope="fragment")


def _needs_attention_ui(row, aid: int):
    """Validation failures + editable parked questions → back to filled_review."""
    detail = get_queue_card_detail(aid)
    raw = detail.get("autofill_answers") or row.get("autofill_answers") or "{}"
    try:
        data = json.loads(raw)
    except Exception:
        st.code(raw)
        return
    parked = list(data.pop("_parked", []) or [])
    unanswered = data.pop("_unanswered", []) or []
    sources = data.pop("_sources", None)
    data.pop("_validation", None)

    _show_screenshots(aid, row.get("screenshot_path"), expanded=True,
                      label="Form state (validation failed)")

    verr = row.get("validation_errors")
    if verr:
        try:
            errs = json.loads(verr) if isinstance(verr, str) else verr
            st.error("Validation issues — fix parked fields below, then save:")
            for e in errs[:15]:
                if isinstance(e, dict):
                    st.markdown(
                        f"- **{e.get('field', '?')}** "
                        f"({e.get('kind', '')}): {e.get('message', '')}")
                else:
                    st.markdown(f"- {e}")
        except Exception:
            st.warning(str(verr))

    parked_labels = []
    for i, p in enumerate(parked):
        label = (p.get("label") if isinstance(p, dict) else str(p)) or f"Field {i}"
        parked_labels.append(label)
        hint = p.get("reason", "") if isinstance(p, dict) else ""
        st.text_input(label, value="", key=f"park_{aid}_{i}",
                      help=hint or None, placeholder="Your answer")

    with st.expander("Other filled fields", expanded=bool(not parked)):
        edited = {}
        for field, val in data.items():
            if str(field).startswith("_"):
                continue
            edited[field] = st.text_input(field, value=str(val),
                                          key=f"na_{aid}_{field}")

    if unanswered:
        st.warning("Left blank: " + "; ".join(
            u if isinstance(u, str) else str(u) for u in unanswered))

    bc1, bc2 = st.columns(2)
    if bc1.button("✅ Save & back to review", key=f"save_na_{aid}",
                  type="primary", use_container_width=True):
        payload = dict(edited)
        for i, label in enumerate(parked_labels):
            val = (st.session_state.get(f"park_{aid}_{i}") or "").strip()
            if val:
                payload[label] = val
        still_parked = []
        for i, p in enumerate(parked):
            label = parked_labels[i]
            if not (st.session_state.get(f"park_{aid}_{i}") or "").strip():
                still_parked.append(p)
        if still_parked:
            payload["_parked"] = still_parked
        if unanswered:
            payload["_unanswered"] = unanswered
        if sources:
            payload["_sources"] = sources
        mark_filled_review_after_attention(
            aid, json.dumps(payload, ensure_ascii=False))
        st.toast("Saved — ready for Approve & Submit")
        st.rerun(scope="fragment")
    if bc2.button("🔁 Requeue for full re-fill", key=f"rqna_{aid}",
                  use_container_width=True):
        set_application_status(aid, "ready")
        st.toast("Requeued — autofill will retry")
        st.rerun(scope="fragment")
    # auth/login failures need a human login once — offer the headed browser
    err_txt = (row.get("autofill_error") or "") + " " + str(row.get(
        "validation_errors") or "")
    if any(k in err_txt.lower() for k in ("auth", "login", "sign-in", "sign in",
                                          "captcha", "verification")):
        if st.button("🔓 Open browser to log in (one time)", key=f"lgnna_{aid}",
                     use_container_width=True):
            _spawn_login_helper(aid)


def _attach_resume_ui(row, aid: int):
    """Per-job custom resume: upload a PDF the user prefers for this application.
    Sets resume_filename + status ready so autofill uses it as-is."""
    with st.expander("📎 Attach a custom resume for this job"):
        up = st.file_uploader("PDF resume", type=["pdf"], key=f"up_{aid}",
                              label_visibility="collapsed")
        if up is not None and st.button("Use this resume", key=f"useup_{aid}"):
            apps_dir = r"C:\JobRadar\applications"
            os.makedirs(apps_dir, exist_ok=True)
            import re as _re
            safe = _re.sub(r"[^A-Za-z0-9]+", "", row.get("company") or "job")
            path = os.path.join(apps_dir, f"Custom_{safe}_{aid}.pdf")
            with open(path, "wb") as f:
                f.write(up.getbuffer())
            update_application_tailoring(
                aid, status="ready", resume_filename=path,
                resume_link="file:///" + path.replace("\\", "/"),
                base_resume="custom",
            )
            st.toast("Custom resume attached — marked ready ✅")
            st.rerun(scope="fragment")


def _jd_panel(aid: int, row: dict):
    """Lazy-load JD text — avoids shipping 6KB descriptions for every card."""
    has_jd = row.get("has_description") or row.get("description")
    if not has_jd:
        if row.get("url"):
            st.caption("No JD stored — paste JD text via 📥 Paste a Job if needed.")
        return
    with st.expander("JD — qualifications & requirements"):
        if not st.session_state.get(f"jd_loaded_{aid}"):
            if st.button("Load JD preview", key=f"loadjd_{aid}",
                         use_container_width=True):
                st.session_state[f"jd_loaded_{aid}"] = True
                st.rerun(scope="fragment")
            return
        desc = row.get("description")
        if not desc:
            desc = (get_queue_card_detail(aid) or {}).get("description") or ""
        if not desc:
            st.caption("JD not available.")
            return
        quals = extract_qualifications(desc)
        if quals:
            st.write(quals)
            if st.toggle("Show full JD", key=f"fulljd_{aid}"):
                st.write(clean_jd(desc))
        else:
            st.caption("No qualifications section detected — showing the full JD.")
            st.write(clean_jd(desc))


@st.fragment(run_every=90)
def _queue_fragment():
    _maybe_reset_stuck()
    running, paused, pid = _autofill_status()
    _pipeline_now_panel()

    pc1, pc2, pc3 = st.columns([1, 1, 4])
    if running:
        if pc1.button("⏸ Pause", use_container_width=True, key="pause_autofill"):
            st.session_state.pop("_autofill_status_cache", None)
            stop_autofill()
            st.toast("Paused — autofill stopped immediately ⏸")
            st.rerun(scope="fragment")
        if pc2.button("⏹ Stop Autofilling", use_container_width=True,
                      key="stop_autofill"):
            st.session_state.pop("_autofill_status_cache", None)
            stop_autofill()
            st.toast("Autofill stopped ⏹")
            st.rerun(scope="fragment")
        pc3.warning(f"**Autofill running** (PID {pid}). **Pause** or **Stop** "
                      "halts the worker immediately (including mid-resume).")
    elif paused:
        if pc1.button("▶ Play", type="primary", use_container_width=True):
            st.session_state.pop("_autofill_status_cache", None)
            proc = resume_autofill()
            if proc:
                st.toast(f"Resumed — pipeline started (PID {proc.pid}) ▶")
            else:
                st.toast("Could not start — check if already running")
            st.rerun(scope="fragment")
        pc2.caption("")
        pc3.warning("⏸ **Paused** — queue frozen. Review jobs below, then press "
                    "**Play** to continue where you left off.")
    else:
        pc1.caption("Idle")
        pc2.caption("")
        pc3.caption("Queue idle — press **Start Autofilling** to run the pipeline.")

    # ── sorting: one dropdown controls both display AND autofill apply order ──
    apply_order = get_state(SORT_STATE_KEY, DEFAULT_SORT) or DEFAULT_SORT
    sort_mode = st.selectbox(
        "Apply order (top = next to autofill)",
        SORT_MODES,
        index=SORT_MODES.index(apply_order) if apply_order in SORT_MODES else 0,
        key="queue_sort",
        help="Jobs are autofilled from #1 downward. Change this before pressing "
             "Start Autofilling. Drag-reorder below pins 'My order'.",
    )
    if sort_mode != apply_order:
        set_state(SORT_STATE_KEY, sort_mode)
        apply_order = sort_mode

    ac1, ac2, ac3 = st.columns([1, 1, 4])
    if ac1.button("🚀 Start Autofilling", type="primary",
                    use_container_width=True, key="start_autofill",
                    disabled=running or paused):
        set_state(SORT_STATE_KEY, sort_mode)
        set_state("autofill_paused", "0")
        st.session_state.pop("_autofill_status_cache", None)
        from autofill.browser_bootstrap import chromium_installed
        if not chromium_installed():
            ac3.error("Chromium missing — run `setup_autofill.bat` then retry.")
        else:
            proc = start_autofill_pipeline()
            if proc:
                st.toast(f"Pipeline started (PID {proc.pid}) — order: {sort_mode}")
                ac3.success(f"Running in **{sort_mode}** order: tailor → fill → review")
                st.rerun(scope="fragment")
            else:
                ac3.error("Could not start — pause is on, Chromium missing, "
                          "or a worker is already running. Check autofill/pipeline.log")
    if not running and not paused:
        ac2.caption("")

    # ── FULL AUTO MODE: fill → validate → review-agent → SUBMIT, no approval ──
    fa_on = get_state("full_auto_submit", "0") == "1"
    fa_new = st.toggle(
        "🤖 FULL AUTO — submit without my approval",
        value=fa_on, key="full_auto_toggle",
        help="When ON, jobs whose automated review report is completely clean "
             "are SUBMITTED immediately after filling — no Approve step. "
             "Anything questionable still parks for your review. "
             "You get a push notification for every submission.")
    if fa_new != fa_on:
        set_state("full_auto_submit", "1" if fa_new else "0")
        st.toast("FULL AUTO " + ("ENABLED — clean fills will auto-submit 🤖"
                                 if fa_new else "off — review gate restored"))
    if fa_new:
        st.warning("🤖 **FULL AUTO is ON** — clean fills submit without approval.")

    top_only = st.checkbox("⭐ Priority employers only", key="queue_prio_only")

    rows = get_queue(QUEUE_STATUSES, light=True)
    if top_only:
        rows = [r for r in rows if r.get("priority_employer")]
    rows = sort_queue(rows, sort_mode)
    st.caption(
        f"**{len(rows)} jobs** · applying in **{apply_order}** order · "
        f"refreshes every 90s · {datetime.now().strftime('%H:%M:%S')}"
    )

    # ── manual reorder (drag & drop) + clear queue ──────────────────────────
    mc1, mc2 = st.columns([1, 1])
    reorder_on = mc1.toggle(
        "✋ Reorder queue", key="queue_reorder",
        disabled=running,
        help="Pause first, then drag jobs into the order you want them "
             "applied. Saving pins the apply order to 'My order'.")
    if mc2.button("🗑 Clear queue", key="clear_queue_btn",
                  use_container_width=True):
        st.session_state["confirm_clear"] = True
    if st.session_state.get("confirm_clear"):
        st.warning(f"Move all **{len(rows)}** waiting jobs to *skipped*? "
                   "They stay recoverable from the History tab.")
        cc1, cc2 = st.columns([1, 1])
        if cc1.button("Yes, clear the queue", type="primary",
                      key="clear_queue_yes", use_container_width=True):
            n = clear_queue()
            st.session_state.pop("confirm_clear", None)
            st.toast(f"Cleared {n} jobs (recoverable in History)")
            st.rerun(scope="fragment")
        if cc2.button("Cancel", key="clear_queue_no", use_container_width=True):
            st.session_state.pop("confirm_clear", None)
            st.rerun(scope="fragment")

    if reorder_on and rows:
        try:
            from streamlit_sortables import sort_items
        except ImportError:
            st.error("Drag-reorder needs the `streamlit-sortables` package: "
                     "`pip install streamlit-sortables`")
        else:
            labels = [f"#{r['app_id']} · {r.get('company') or '—'} — "
                      f"{(r.get('title') or '—')[:60]} · score {r.get('score')}"
                      for r in rows]
            st.caption("Drag jobs into your order (top = applied first), "
                       "then save.")
            new_order = sort_items(labels, key="queue_sortable")
            if st.button("💾 Save order & pin 'My order'", type="primary",
                         key="save_manual_order"):
                ids = [int(lbl.split("·")[0].strip().lstrip("#"))
                       for lbl in new_order]
                set_manual_order(ids)
                set_state(SORT_STATE_KEY, "My order")
                st.toast("Order saved — autofill now follows your order ✋")
                st.rerun(scope="fragment")

    if not rows:
        st.success("Queue is clear — nothing waiting to apply to right now. 🎉")
        return

    show_n = min(st.session_state.get("queue_show_n", 10), 30)
    if len(rows) > show_n:
        st.info(f"Showing **#{1}–#{show_n}** of **{len(rows)}** (top of apply order). "
                "Fewer cards = faster page.")
    visible = rows[:show_n]

    for pos, r in enumerate(visible, start=1):
        aid = r["app_id"]
        badges = []
        if r.get("tier"):
            badges.append(f"**{r['tier']}**")
        if r.get("priority_employer"):
            badges.append("⭐ priority")
        if (r.get("ghost_score") or 0) >= 40:
            badges.append(f"👻 ghost {r['ghost_score']}")
        if "sponsor" in (r.get("sponsorship") or "").lower():
            badges.append("🛂 sponsor")
        status_chip = {"queued": "⏳ queued", "needs_rewrite": "✍️ rewriting",
                       "tailoring": "✍️ tailoring", "ready": "✅ ready",
                       "filled_review": "🔍 review & submit",
                       "needs_attention": "🚨 needs attention",
                       "submitting": "📤 submitting…",
                       "manual_apply": "🖐 apply manually",
                       "captcha_parked": "🧩 captcha — needs you",
                       "fill_failed": "⚠️ fill failed"}.get(
                           r.get("status"), r.get("status", ""))

        with st.container(border=True):
            top = st.columns([6, 1, 1])
            top[0].markdown(
                f"### #{pos} · {r.get('title') or '—'}\n"
                f"**{r.get('company') or '—'}** · {r.get('location') or ''}  \n"
                f"match score **{r.get('score')}** · {' · '.join(badges)}  \n"
                f"🕒 posted {_age(r.get('posted_at'), r.get('queued_at'))} · "
                f"{r.get('source','')} · {status_chip} · id **{aid}**"
            )
            if r.get("url"):
                top[0].markdown(f"[Open posting →]({r['url']})")
            _resume_button(top[0], r, aid)
            if r.get("status") in _ATTACH_RESUME_STATUSES:
                _attach_resume_ui(r, aid)
            if (r.get("status") in ("filled_review", "fill_failed",
                                     "captcha_parked", "manual_apply")
                    and (r.get("has_answers") or r.get("autofill_answers"))):
                _editable_answers_ui(r, aid)

            keep = top[1].button("✅ Keep", key=f"keep_{aid}",
                                 use_container_width=True)
            skip = top[2].button("⏭ Skip", key=f"skip_{aid}",
                                 use_container_width=True)

            _jd_panel(aid, r)

            # ── autofill review gate: screenshot + Approve & Submit ──────
            if r.get("status") == "filled_review":
                _show_screenshots(aid, r.get("screenshot_path"), expanded=False,
                                  label="Filled application (review)")
                if st.button("✅ Approve & Submit", key=f"appr_{aid}",
                             type="primary", use_container_width=True):
                    _spawn_submit(aid)
            elif r.get("status") == "submitting":
                st.info("📤 **Submit in progress** — a browser window may be open. "
                        "This card refreshes every 90s; stuck >20 min auto-resets.")
                _show_screenshots(aid, r.get("screenshot_path"))
                if r.get("autofill_error"):
                    st.caption(r["autofill_error"])
            elif r.get("status") == "needs_attention":
                _needs_attention_ui(r, aid)
            elif r.get("status") == "captcha_parked":
                _show_screenshots(aid, r.get("screenshot_path"),
                                  label="Where it got stuck")
                st.caption("Captcha / login wall. Open a browser on the laptop, "
                           "log in / solve it ONCE — the session is saved — "
                           "then requeue.")
                lc1, lc2 = st.columns([1, 1])
                if lc1.button("🔓 Open browser to log in", key=f"lgn_{aid}",
                              use_container_width=True):
                    _spawn_login_helper(aid)
                if lc2.button("🔁 Requeue for autofill", key=f"rqc_{aid}",
                              use_container_width=True):
                    set_application_status(aid, "ready")
                    st.toast("Requeued")
                    st.rerun(scope="fragment")
            elif r.get("status") == "manual_apply":
                if r.get("apply_url"):
                    st.caption(f"Resolved apply URL saved — requeue to retry "
                               f"autofill. Platform: {r.get('apply_platform') or 'unknown'}")
                else:
                    st.caption("Could not resolve apply URL — apply by hand or requeue.")
                if st.button("🔁 Requeue for autofill", key=f"rqm_{aid}",
                             use_container_width=True):
                    set_application_status(aid, "ready")
                    st.toast("Requeued")
                    st.rerun(scope="fragment")
            elif r.get("status") == "fill_failed":
                _show_screenshots(aid, r.get("screenshot_path"))
                if r.get("autofill_error"):
                    st.warning(r["autofill_error"])
                else:
                    st.warning("Autofill couldn't finish this one. Retry it on the "
                               "next cycle or apply by hand.")
                if st.button("🔁 Requeue for autofill", key=f"rq_{aid}",
                             use_container_width=True):
                    set_application_status(aid, "ready")
                    st.toast("Requeued")
                    st.rerun(scope="fragment")

            if skip:
                st.session_state[f"skipping_{aid}"] = True
            if keep:
                st.toast(f"Kept: {r.get('title')}")

            if st.session_state.get(f"skipping_{aid}"):
                st.write("**Skip reason:**")
                chips = st.columns(len(SKIP_REASONS))
                for i, reason in enumerate(SKIP_REASONS):
                    if reason == "other":
                        continue
                    if chips[i].button(reason, key=f"skip_{aid}_{i}",
                                       use_container_width=True):
                        skip_application(aid, reason)
                        st.session_state.pop(f"skipping_{aid}", None)
                        st.toast(f"Skipped ({reason})")
                        st.rerun(scope="fragment")
                # free-text reason — these get stored and become the signal
                # for teaching the scorer what to stop queueing
                oc1, oc2 = st.columns([4, 1])
                custom = oc1.text_input(
                    "Other reason", key=f"skipwhy_{aid}",
                    placeholder="why? e.g. requires clearance, onsite only…",
                    label_visibility="collapsed")
                if oc2.button("Skip", key=f"skip_{aid}_other",
                              use_container_width=True):
                    skip_application(aid, (custom or "").strip() or "other")
                    st.session_state.pop(f"skipping_{aid}", None)
                    st.toast("Skipped" + (f" ({custom})" if custom else ""))
                    st.rerun(scope="fragment")

    if len(rows) > show_n:
        if st.button(f"Show more ({min(show_n + 10, 30, len(rows))} of {len(rows)})",
                     key="queue_more"):
            st.session_state["queue_show_n"] = min(show_n + 10, 30)
            st.rerun(scope="fragment")


with tab_queue:
    _queue_fragment()


# ── 📥 PASTE A JOB ────────────────────────────────────────────────────────────
with tab_paste:
    st.subheader("Paste a job → front of the queue")
    st.caption("A URL, raw JD text, or both. Company/title optional.")
    with st.form("intake_form", clear_on_submit=True):
        url = st.text_input("Job URL", placeholder="https://boards.greenhouse.io/...")
        jd_text = st.text_area("…or paste the JD text", height=160)
        c1, c2, c3 = st.columns(3)
        company = c1.text_input("Company (optional)")
        title = c2.text_input("Title (optional)")
        location = c3.text_input("Location (optional)")
        submitted = st.form_submit_button("➕ Queue it", use_container_width=True)
    if submitted:
        with st.spinner("Fetching + queuing…"):
            res = intake_mod.intake(url=url, jd_text=jd_text,
                                    company=company, title=title,
                                    location=location)
        status = res.get("status")
        if status == "queued":
            pos, total = queue_position(res["app_id"], QUEUE_STATUSES)
            st.success(f"Queued: **{res.get('title')}** (priority {res['priority']})")
            if pos:
                st.info(f"Queue position **#{pos}** of {total} — open **🔥 Queue** "
                        "to watch progress.")
            if res.get("ats_platform"):
                st.caption(f"Detected ATS: **{res['ats_platform']}**")
        elif status in ("duplicate", "already_queued"):
            st.info("Already in the system — not re-queued.")
        else:
            st.error(res.get("error", "Could not queue that."))


# ── ✅ APPLIED ────────────────────────────────────────────────────────────────
with tab_applied:
    st.subheader("Ready / submitted applications")
    apps = get_applied_applications()
    if not apps:
        st.info("Nothing tailored or submitted yet. Ready resumes land here.")
    for a in apps:
        aid = a["app_id"]
        with st.container(border=True):
            head = st.columns([5, 2])
            cov = a.get("ats_coverage_score")
            head[0].markdown(
                f"**{a.get('title')}** · {a.get('company')}  \n"
                f"{a.get('base_resume') or ''} · "
                f"coverage {cov:.0%}" if cov is not None else
                f"**{a.get('title')}** · {a.get('company')}"
            )
            if a.get("url"):
                head[0].markdown(f"[Posting →]({a['url']})")
            _resume_button(head[0], a, f"ap_{aid}")
            cur = a.get("outcome") or a.get("status")
            head[1].markdown(f"**{cur}**")

            if a.get("status") == "ready":
                if head[1].button("Mark submitted", key=f"sub_{aid}",
                                  use_container_width=True):
                    set_application_status(aid, "submitted")
                    st.rerun()

            oc = st.columns(len(OUTCOMES))
            for i, outcome in enumerate(OUTCOMES):
                if oc[i].button(outcome, key=f"oc_{aid}_{i}",
                                use_container_width=True):
                    set_outcome(aid, outcome, source="manual")
                    st.toast(f"Recorded: {outcome}")
                    st.rerun()


# ── 📊 STATS ──────────────────────────────────────────────────────────────────
with tab_stats:
    st.subheader("Conversion signals")
    data = get_outcomes_for_stats()
    outcomes = [d for d in data if d.get("outcome")]
    if len(outcomes) < 30:
        st.info(f"Stats unlock at 30 recorded outcomes — {len(outcomes)} so far. "
                "Keep applying; the learning data is accumulating.")
        skips = [d for d in data if d.get("skip_reason")]
        if skips:
            sk = pd.DataFrame(skips)["skip_reason"].value_counts()
            st.write("**Skip reasons so far:**")
            st.bar_chart(sk)
    else:
        df = pd.DataFrame(outcomes)
        df["callback"] = df["outcome"].isin(["Callback", "Interview"]).astype(int)
        st.write("**Callback rate by base resume**")
        st.bar_chart(df.groupby("base_resume")["callback"].mean())
        st.write("**Callback rate by source**")
        st.bar_chart(df.groupby("source")["callback"].mean())
        df["cov_band"] = pd.cut(df["ats_coverage_score"].fillna(0),
                                [0, .8, .9, .95, 1.01],
                                labels=["<80%", "80-90%", "90-95%", "95%+"])
        st.write("**Callback rate by coverage band**")
        st.bar_chart(df.groupby("cov_band")["callback"].mean())


# ── 🗂 HISTORY ────────────────────────────────────────────────────────────────
_HISTORY_SORTS = {"Newest found": "newest_found", "Score": "score",
                  "Posted date": "posted"}
_HISTORY_STATUSES = ["", "queued", "ready", "needs_rewrite", "filled_review",
                     "manual_apply", "captcha_parked", "fill_failed",
                     "skipped", "submitted"]

with tab_history:
    st.subheader("All scored jobs — history, not a to-do list")
    st.caption("Everything ever scored, including flagged and skipped jobs. "
               "Requeue skipped ones from here.")
    if not st.session_state.get("history_open"):
        if st.button("Load history", type="primary", key="history_load_btn"):
            st.session_state["history_open"] = True
            st.rerun()
        st.info("History is deferred until you click **Load history** — "
                "this keeps the Queue tab fast.")
    else:
        with st.sidebar:
            st.header("History filters")
            h_search = st.text_input("Search title/company", key="hist_search")
            h_sort = st.selectbox("Sort by", list(_HISTORY_SORTS),
                                  key="hist_sort")
            h_status = st.selectbox(
                "Status", _HISTORY_STATUSES, key="hist_status",
                format_func=lambda x: x or "All")
            h_tier = st.selectbox("Tier", ["", "A", "B"],
                                  format_func=lambda x: x or "All")
            h_flag = st.selectbox(
                "Flag", ["", "none", "no_sponsor", "senior", "low_fit"],
                format_func=lambda x: {"": "All", "none": "Unflagged"}.get(x, x))
            h_prio = st.checkbox("Priority employers only")
        rows = get_all_scored_jobs(tier=h_tier or None, flag=h_flag or None,
                                   priority_only=h_prio,
                                   status=h_status or None,
                                   search=h_search or None,
                                   order_by=_HISTORY_SORTS[h_sort],
                                   limit=300)
        st.caption(f"{len(rows)} rows (max 300) · sorted by {h_sort.lower()}")
        if rows:
            df = pd.DataFrame(rows)
            df["★"] = df["priority_employer"].map({1: "⭐", 0: ""})
            df["found"] = df["scored_at"].astype(str).str.slice(0, 16).str.replace("T", " ")
            cols = ["score", "tier", "flag", "★", "title", "company", "location",
                    "sponsorship", "status", "skip_reason", "source", "posted_at",
                    "found", "url"]
            for c in cols:
                if c not in df.columns:
                    df[c] = None

            showing_skipped = h_status == "skipped"
            if showing_skipped:
                df.insert(0, "requeue", False)
                edited = st.data_editor(
                    df[["requeue"] + cols + ["app_id"]], use_container_width=True,
                    hide_index=True, key="hist_editor",
                    disabled=cols + ["app_id"],
                    column_config={
                        "requeue": st.column_config.CheckboxColumn("🔁"),
                        "app_id": None,
                        "url": st.column_config.LinkColumn("Job",
                                                           display_text="Apply →"),
                        "title": st.column_config.TextColumn("Title", width="large"),
                    })
                picked = edited[edited["requeue"] & edited["app_id"].notna()]
                if len(picked) and st.button(
                        f"🔁 Requeue {len(picked)} selected", type="primary",
                        key="hist_requeue"):
                    by_id = {r["app_id"]: r for r in rows if r.get("app_id")}
                    n = 0
                    for app_id in picked["app_id"]:
                        match = by_id.get(int(app_id))
                        if match:
                            new_status = ("ready" if match.get("resume_filename")
                                          else "queued")
                            set_application_status(match["app_id"], new_status)
                            n += 1
                    st.toast(f"Requeued {n} job(s)")
                    st.rerun()
            else:
                st.dataframe(
                    df[cols], use_container_width=True, hide_index=True,
                    column_config={
                        "url": st.column_config.LinkColumn("Job",
                                                           display_text="Apply →"),
                        "title": st.column_config.TextColumn("Title", width="large"),
                    },
                )
