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
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from database import (
    init_db, get_queue, get_all_scored_jobs, get_applied_applications,
    get_outcomes_for_stats, skip_application, set_application_status, set_outcome,
    get_state, set_state, update_application_tailoring,
)
import intake as intake_mod
from intake import clean_jd

st.set_page_config(page_title="JobRadar Tracker", layout="wide", page_icon="🎯")
init_db()

SKIP_REASONS = ["wrong role", "too senior", "bad company", "other"]
OUTCOMES = ["Callback", "Interview", "Rejected", "No answer"]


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


def _resume_button(col, row, aid: int):
    """Download button for the tailored PDF (file:/// links are blocked by browsers)."""
    path = row.get("resume_filename")
    if path and os.path.exists(path):
        with open(path, "rb") as f:
            col.download_button("📄 Resume", f.read(),
                                file_name=os.path.basename(path),
                                mime="application/pdf", key=f"dl_{aid}")
    elif path:
        col.caption(f"📄 Resume file missing: {os.path.basename(path)}")


st.title("🎯 JobRadar Tracker")
tab_queue, tab_paste, tab_applied, tab_stats, tab_history = st.tabs(
    ["🔥 Queue", "📥 Paste a Job", "✅ Applied", "📊 Stats", "🗂 History"]
)


# ── 🔥 QUEUE (live control surface) ───────────────────────────────────────────
QUEUE_STATUSES = ("queued", "needs_rewrite", "tailoring", "ready",
                  "filled_review", "manual_apply", "captcha_parked",
                  "fill_failed")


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


@st.fragment(run_every=30)
def _queue_fragment():
    paused = get_state("autofill_paused", "0") == "1"
    pc1, pc2 = st.columns([1, 5])
    if paused:
        if pc1.button("▶ Play", type="primary", use_container_width=True):
            set_state("autofill_paused", "0")
            st.toast("Resumed — autofill will run on the next cycle ▶")
            st.rerun(scope="fragment")
        pc2.warning("⏸ **Paused** — autofill won't touch the queue. Review the "
                    "cards below: skip what you don't want, attach a custom "
                    "resume where you want one, then press Play.")
    else:
        if pc1.button("⏸ Pause", use_container_width=True):
            set_state("autofill_paused", "1")
            st.toast("Paused — autofill halted ⏸")
            st.rerun(scope="fragment")
        pc2.caption("Autofill is live. Pause to review/curate the queue "
                    "before anything else gets filled.")

    rows = get_queue(QUEUE_STATUSES)
    st.caption(f"{len(rows)} in queue · auto-refreshes every 30s · "
               f"updated {datetime.now().strftime('%H:%M:%S')}")
    if not rows:
        st.success("Queue is clear — nothing waiting to apply to right now. 🎉")
        return

    for r in rows:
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
                       "manual_apply": "🖐 apply manually",
                       "captcha_parked": "🧩 captcha — needs you",
                       "fill_failed": "⚠️ fill failed"}.get(
                           r.get("status"), r.get("status", ""))

        with st.container(border=True):
            top = st.columns([6, 1, 1])
            top[0].markdown(
                f"### {r.get('title') or '—'}\n"
                f"**{r.get('company') or '—'}** · {r.get('location') or ''}  \n"
                f"score **{r.get('score')}** · {' · '.join(badges)}  \n"
                f"🕒 {_age(r.get('posted_at'), r.get('queued_at'))} · "
                f"{r.get('source','')} · {status_chip} · prio {r.get('priority')}"
            )
            if r.get("url"):
                top[0].markdown(f"[Open posting →]({r['url']})")
            _resume_button(top[0], r, aid)
            _attach_resume_ui(r, aid)

            keep = top[1].button("✅ Keep", key=f"keep_{aid}",
                                 use_container_width=True)
            skip = top[2].button("⏭ Skip", key=f"skip_{aid}",
                                 use_container_width=True)

            if r.get("description"):
                with st.expander("JD preview"):
                    st.write(clean_jd(r["description"])[:800])
            elif r.get("url"):
                st.caption("No JD stored (LinkedIn blocks un-authenticated fetch). "
                           "Use 📥 Paste a Job with the JD text from your browser.")

            # ── autofill review gate: screenshot + Approve & Submit ──────
            if r.get("status") == "filled_review":
                shot = r.get("screenshot_path")
                if shot and os.path.exists(shot):
                    with st.expander("📸 Filled application (review)",
                                     expanded=False):
                        st.image(shot)
                if r.get("autofill_answers"):
                    with st.expander("📝 Answers used"):
                        try:
                            data = json.loads(r["autofill_answers"])
                            un = data.pop("_unanswered", [])
                            st.table(pd.DataFrame(
                                data.items(), columns=["Field", "Answer"]))
                            if un:
                                st.warning("Left blank (no safe answer): "
                                           + "; ".join(un))
                        except Exception:
                            st.code(r["autofill_answers"])
                if st.button("✅ Approve & Submit", key=f"appr_{aid}",
                             type="primary", use_container_width=True):
                    with st.spinner("Submitting… (a browser window will open)"):
                        proc = subprocess.run(
                            [sys.executable, "-m", "autofill.run",
                             "submit", str(aid)],
                            cwd=r"C:\JobRadar", capture_output=True, text=True,
                            timeout=300)
                    out = (proc.stdout or "") + (proc.stderr or "")
                    if proc.returncode == 0:
                        st.toast("Submitted ✅")
                        st.rerun(scope="fragment")
                    else:
                        st.error(f"Submit failed: {out.strip()[-400:]}")
            elif r.get("status") == "captcha_parked":
                shot = r.get("screenshot_path")
                if shot and os.path.exists(shot):
                    with st.expander("🧩 Where it got stuck"):
                        st.image(shot)
                st.caption("Open the posting, solve the captcha/code, and either "
                           "finish by hand or requeue for autofill.")
                if st.button("🔁 Requeue for autofill", key=f"rqc_{aid}",
                             use_container_width=True):
                    set_application_status(aid, "ready")
                    st.toast("Requeued")
                    st.rerun(scope="fragment")
            elif r.get("status") == "manual_apply":
                st.caption("LinkedIn-only posting — apply by hand with the "
                           "tailored resume above (never automated, by design).")
            elif r.get("status") == "fill_failed":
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
                    if chips[i].button(reason, key=f"skip_{aid}_{i}",
                                       use_container_width=True):
                        skip_application(aid, reason)
                        st.session_state.pop(f"skipping_{aid}", None)
                        st.toast(f"Skipped ({reason})")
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
        c1, c2 = st.columns(2)
        company = c1.text_input("Company (optional)")
        title = c2.text_input("Title (optional)")
        submitted = st.form_submit_button("➕ Queue it", use_container_width=True)
    if submitted:
        with st.spinner("Fetching + queuing…"):
            res = intake_mod.intake(url=url, jd_text=jd_text,
                                    company=company, title=title)
        status = res.get("status")
        if status == "queued":
            st.success(f"Queued at priority {res['priority']}: {res.get('title')}")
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
with tab_history:
    st.subheader("All scored jobs — history, not a to-do list")
    st.caption("Everything ever scored, including flagged jobs. Shrinks as the "
               "30-day pruning of never-queued low-score rows kicks in.")
    with st.sidebar:
        st.header("History filters")
        h_tier = st.selectbox("Tier", ["", "A", "B"], format_func=lambda x: x or "All")
        h_flag = st.selectbox(
            "Flag", ["", "none", "no_sponsor", "senior", "low_fit"],
            format_func=lambda x: {"": "All", "none": "Unflagged"}.get(x, x))
        h_prio = st.checkbox("Priority employers only")
    rows = get_all_scored_jobs(tier=h_tier or None, flag=h_flag or None,
                               priority_only=h_prio)
    st.caption(f"{len(rows)} rows")
    if rows:
        df = pd.DataFrame(rows)
        df["★"] = df["priority_employer"].map({1: "⭐", 0: ""})
        cols = ["score", "tier", "flag", "★", "title", "company", "location",
                "sponsorship", "status", "source", "posted_at", "url"]
        for c in cols:
            if c not in df.columns:
                df[c] = None
        st.dataframe(
            df[cols], use_container_width=True, hide_index=True,
            column_config={
                "url": st.column_config.LinkColumn("Job", display_text="Apply →"),
                "title": st.column_config.TextColumn("Title", width="large"),
            },
        )
