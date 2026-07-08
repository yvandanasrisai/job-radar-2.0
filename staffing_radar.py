"""
staffing_radar.py — Staffing Agency Job Radar orchestrator.

Run directly:  python staffing_radar.py
Called by:     run_staffing.bat  (via Windows Task Scheduler, Mon–Fri 9:30 AM + PM)

Pipeline:
  1. Run all 8 agency fetchers
  2. Dedup via staffing_jobs DB table
  3. If new jobs found → send condensed HTML email + save latest_staffing_alert.html
  4. Mark all sent jobs as notified
"""

import smtplib
import sys
from collections import defaultdict
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from config import ALERT_EMAIL_ADDRESS, ALERT_EMAIL_PASSWORD, MY_EMAIL, ERROR_LOG
from database import (
    init_db, is_seen_staffing, save_staffing_job,
    get_unnotified_staffing_jobs, mark_staffing_notified,
)
from staffing_fetchers import ALL_FETCHERS

_HTML_PATH = r"C:\JobRadar\latest_staffing_alert.html"


# ── Badge helpers ─────────────────────────────────────────────────────────────
def _type_badge(job_type: str) -> str:
    if not job_type:
        return ""
    colors = {
        "Contract-to-Hire": ("#1d4ed8", "#dbeafe"),   # blue
        "Contract":          ("#c2410c", "#ffedd5"),   # orange
        "Full-time":         ("#166534", "#dcfce7"),   # green
    }
    fg, bg = colors.get(job_type, ("#374151", "#f3f4f6"))
    return (
        f'<span style="background:{bg};color:{fg};padding:2px 8px;'
        f'border-radius:10px;font-size:11px;font-weight:700;">{job_type}</span>'
    )


def _texas_badge(location: str) -> str:
    loc = location.lower()
    if any(c in loc for c in ["dallas", "plano", "fort worth", "irving", "frisco"]):
        return ' <span style="background:#fef9c3;color:#854d0e;padding:1px 6px;border-radius:8px;font-size:11px;">⭐ DFW</span>'
    if "austin" in loc:
        return ' <span style="background:#fef9c3;color:#854d0e;padding:1px 6px;border-radius:8px;font-size:11px;">⭐ Austin</span>'
    if "houston" in loc:
        return ' <span style="background:#fef9c3;color:#854d0e;padding:1px 6px;border-radius:8px;font-size:11px;">⭐ Houston</span>'
    if "texas" in loc:
        return ' <span style="background:#fef9c3;color:#854d0e;padding:1px 6px;border-radius:8px;font-size:11px;">⭐ Texas</span>'
    return ""


def _format_ago(posted_at: str | None) -> str:
    if not posted_at:
        return '<span style="color:#9ca3af;">—</span>'
    try:
        dt = datetime.strptime(posted_at, "%Y-%m-%d %H:%M")
        now = datetime.utcnow()
        diff = now - dt
        hrs = int(diff.total_seconds() / 3600)
        if hrs < 1:
            return '<span style="color:#16a34a;font-weight:700;">Just now</span>'
        if hrs < 24:
            return f'<span style="color:#166534;font-weight:700;">{hrs}h ago</span>'
        days = diff.days
        return f'<span style="color:#6b7280;">{days}d ago</span>'
    except Exception:
        return f'<span style="color:#6b7280;">{posted_at[:10] if posted_at else "—"}</span>'


def _agency_color(agency: str) -> tuple[str, str]:
    """Returns (fg, bg) colors for agency header badge."""
    palette = {
        "Robert Half":    ("#7c2d12", "#fef3c7"),
        "Kforce":         ("#1e3a8a", "#dbeafe"),
        "Collabera":      ("#4c1d95", "#ede9fe"),
        "Inovasolutions": ("#065f46", "#d1fae5"),
        "Michael Page":   ("#7f1d1d", "#fee2e2"),
        "ManpowerGroup":  ("#1e40af", "#eff6ff"),
        "Insight Global": ("#0f766e", "#ccfbf1"),
        "Randstad":       ("#9a3412", "#fff7ed"),
    }
    return palette.get(agency, ("#374151", "#f3f4f6"))


# ── Email builder ─────────────────────────────────────────────────────────────
def _build_agency_section(agency: str, jobs: list[dict]) -> str:
    fg, bg = _agency_color(agency)
    rows = ""
    for j in jobs:
        title   = j["title"]
        loc     = j.get("location") or "Remote / USA"
        url     = j.get("url", "#")
        jtype   = j.get("job_type") or ""
        t_badge = _type_badge(jtype)
        tx_badge = _texas_badge(loc)
        ago     = _format_ago(j.get("posted_at"))

        rows += f"""
        <tr>
          <td style="padding:10px 16px;border-bottom:1px solid #f3f4f6;">
            <div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-bottom:3px;">
              <a href="{url}" style="color:#1d4ed8;font-weight:600;font-size:13px;
                                     text-decoration:none;">{title}</a>
              {t_badge}
            </div>
            <div style="font-size:12px;color:#6b7280;display:flex;flex-wrap:wrap;
                        align-items:center;gap:8px;">
              <span>📍 {loc}{tx_badge}</span>
              <span>·</span>
              <span>🕐 {ago}</span>
              <span style="margin-left:auto;">
                <a href="{url}"
                   style="background:#1d4ed8;color:#fff;padding:4px 12px;
                          border-radius:6px;text-decoration:none;font-size:11px;
                          font-weight:700;display:inline-block;">Apply →</a>
              </span>
            </div>
          </td>
        </tr>"""

    return f"""
    <div style="margin:0 0 16px;">
      <!-- Agency header -->
      <div style="background:{bg};color:{fg};padding:10px 16px;border-radius:10px 10px 0 0;
                  font-weight:700;font-size:13px;display:flex;justify-content:space-between;
                  align-items:center;">
        <span>{agency}</span>
        <span style="background:rgba(0,0,0,0.08);padding:2px 10px;border-radius:12px;
                     font-size:11px;">{len(jobs)} job{"s" if len(jobs)!=1 else ""}</span>
      </div>
      <!-- Job rows -->
      <table width="100%" cellspacing="0" cellpadding="0"
             style="background:#fff;border-radius:0 0 10px 10px;
                    border:1px solid #e5e7eb;border-top:none;">
        <tbody>{rows}
        </tbody>
      </table>
    </div>"""


def _build_html(jobs: list[dict]) -> str:
    now_cst = datetime.now(timezone.utc).strftime("%b %d, %Y · %I:%M %p UTC")
    total   = len(jobs)

    # Group by agency, preserving original order
    by_agency: dict[str, list] = defaultdict(list)
    for j in jobs:
        by_agency[j["agency"]].append(j)

    sections = "".join(
        _build_agency_section(agency, agency_jobs)
        for agency, agency_jobs in by_agency.items()
    )

    legend_items = " &nbsp;·&nbsp; ".join([
        '<span style="background:#ffedd5;color:#c2410c;padding:1px 8px;'
        'border-radius:8px;font-size:11px;font-weight:700;">Contract</span>',
        '<span style="background:#dbeafe;color:#1d4ed8;padding:1px 8px;'
        'border-radius:8px;font-size:11px;font-weight:700;">C2H</span> Contract-to-Hire',
        '<span style="background:#dcfce7;color:#166534;padding:1px 8px;'
        'border-radius:8px;font-size:11px;font-weight:700;">Full-time</span>',
        "⭐ Texas priority",
    ])

    return f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
</head>
<body style="font-family:'Segoe UI',Arial,sans-serif;background:#f3f4f6;margin:0;padding:20px;">
<div style="max-width:700px;margin:0 auto;">

  <!-- Header -->
  <div style="background:linear-gradient(135deg,#1e3a5f,#0f766e);
              border-radius:14px 14px 0 0;padding:22px 26px;">
    <h1 style="color:#fff;margin:0;font-size:19px;">🏢 Staffing Radar — New Jobs</h1>
    <p style="color:#a7f3d0;margin:5px 0 0;font-size:13px;">
      <strong style="color:#fff;">{total} new job{"s" if total != 1 else ""}</strong>
      &nbsp;·&nbsp; USA &amp; Remote only &nbsp;·&nbsp; {now_cst}
    </p>
  </div>

  <!-- Legend -->
  <div style="background:#fff;padding:8px 18px;border:1px solid #e5e7eb;
              border-top:none;font-size:12px;color:#6b7280;">
    {legend_items}
  </div>

  <!-- Agency sections -->
  <div style="padding:16px 0;">
    {sections}
  </div>

  <!-- Footer -->
  <div style="text-align:center;padding:14px;color:#9ca3af;font-size:11px;">
    Staffing Radar · Auto-generated · {ALERT_EMAIL_ADDRESS or "vandana.jobradar@gmail.com"}
    &nbsp;·&nbsp; Clearance &amp; no-visa posts excluded
  </div>

</div>
</body>
</html>"""


def _send_email(jobs: list[dict]):
    if not jobs:
        return

    html = _build_html(jobs)

    # Always save locally (opens in browser if email fails)
    with open(_HTML_PATH, "w", encoding="utf-8") as f:
        f.write(html)

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"🏢 Staffing Radar — {len(jobs)} New Job{'s' if len(jobs) != 1 else ''}"
    msg["From"]    = ALERT_EMAIL_ADDRESS
    msg["To"]      = MY_EMAIL

    msg.attach(MIMEText(html, "html", "utf-8"))

    pw = ALERT_EMAIL_PASSWORD.replace(" ", "")
    try:
        with smtplib.SMTP("smtp.gmail.com", 587) as server:
            server.ehlo()
            server.starttls()
            server.login(ALERT_EMAIL_ADDRESS, pw)
            server.sendmail(ALERT_EMAIL_ADDRESS, MY_EMAIL, msg.as_string())
        print(f"[staffing_radar] Email sent → {MY_EMAIL} ({len(jobs)} jobs)")
    except Exception as e:
        ts = datetime.now(timezone.utc).isoformat()
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] staffing_radar SMTP failed: {e}\n")
        print(f"[staffing_radar] Email failed ({e}). HTML saved → {_HTML_PATH}")


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    print(f"\n[staffing_radar] Starting — {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    init_db()

    total_fetched = 0
    total_new = 0

    for agency_name, fetch_fn in ALL_FETCHERS:
        print(f"  Fetching {agency_name}...")
        try:
            jobs = fetch_fn()
        except Exception as e:
            jobs = []
            ts = datetime.now(timezone.utc).isoformat()
            with open(ERROR_LOG, "a", encoding="utf-8") as ef:
                ef.write(f"[{ts}] staffing_radar: {agency_name} fetcher crashed: {e}\n")
            print(f"  [{agency_name}] ERROR: {e}")

        total_fetched += len(jobs)
        for j in jobs:
            if not is_seen_staffing(j["job_id"]):
                save_staffing_job(j)
                total_new += 1

    print(f"[staffing_radar] Fetched {total_fetched} total, {total_new} new")

    pending = get_unnotified_staffing_jobs()
    if pending:
        print(f"[staffing_radar] Sending email for {len(pending)} jobs...")
        _send_email(pending)
        mark_staffing_notified([j["job_id"] for j in pending])
    else:
        print("[staffing_radar] No new jobs to notify.")

    print("[staffing_radar] Done.\n")


if __name__ == "__main__":
    main()
