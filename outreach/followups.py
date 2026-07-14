"""
Follow-up timing (#6, timing half).

A drafted/sent email with no reply after N business days (default 5) becomes
`follow_up_due`. `find_due` reports them; `mark_and_workorder` flips their status and
emits a work_order.json the agent uses to draft short, warm follow-ups (same pipeline).
Business-day math only counts Mon–Fri (holidays ignored — good enough for cadence).
"""
import json
import os
import sys
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from outreach.outreach_db import followup_scan_rows, set_followup_due
from outreach.verify import WORK_ORDER_PATH

FOLLOWUP_BUSINESS_DAYS = 5


def business_days_between(start: datetime, end: datetime) -> int:
    """Whole Mon–Fri days from start to end (both naive/aware ok, compared by date)."""
    if end < start:
        return 0
    d = start.date()
    end_d = end.date()
    count = 0
    while d < end_d:
        d += timedelta(days=1)
        if d.weekday() < 5:      # 0=Mon .. 4=Fri
            count += 1
    return count


def add_business_days(start: datetime, n: int) -> datetime:
    d = start
    added = 0
    while added < n:
        d += timedelta(days=1)
        if d.weekday() < 5:
            added += 1
    return d


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _reference_time(row: dict) -> datetime | None:
    """When the outreach effectively went out: sent_at if present, else date_drafted."""
    return _parse(row.get("sent_at")) or _parse(row.get("date_drafted"))


def find_due(business_days: int = FOLLOWUP_BUSINESS_DAYS) -> list[dict]:
    now = datetime.now(timezone.utc)
    due = []
    for row in followup_scan_rows():
        ref = _reference_time(row)
        if ref is None:
            continue
        if business_days_between(ref, now) >= business_days:
            due.append(row)
    return due


def mark_and_workorder(business_days: int = FOLLOWUP_BUSINESS_DAYS,
                       write: bool = True) -> dict:
    """Mark due rows follow_up_due and emit a work order of follow-up contacts."""
    due = find_due(business_days)
    contacts = []
    for row in due:
        set_followup_due(row["id"])
        contacts.append({
            "contact_id": row["contact_id"], "full_name": row["full_name"],
            "first_name": row["first_name"], "title": row["title"],
            "company": row["company"], "role": row["role"],
            "email": row["email"], "linkedin_url": row["linkedin_url"],
            "is_utd_alum": row["is_utd_alum"], "layer": row["layer"],
            "channel": row["channel"], "source": "followup",
            "followup_of": {"subject": row["subject"],
                            "personalization_detail": row["personalization_detail"]},
        })
    order = {"company": "(follow-ups)", "role": "(various)", "contacts": contacts,
             "mode": "followup"}
    if write and contacts:
        with open(WORK_ORDER_PATH, "w", encoding="utf-8") as f:
            json.dump(order, f, indent=2)
    return {"n_due": len(contacts), "work_order": order}


if __name__ == "__main__":
    d = find_due()
    print(f"{len(d)} follow-up(s) due after {FOLLOWUP_BUSINESS_DAYS} business days")
    for r in d:
        print(f"  - {r['full_name']} ({r['company']}) — {r['layer']}")
