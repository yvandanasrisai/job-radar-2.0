"""
Suggested send cadence (#5).

Cold email lands better sent in small daily waves during business hours than all at
once — it protects deliverability and lets you react to early replies. When a batch is
presented for approval, `recommend()` prints a staggered schedule instead of "send all
now". Deterministic, no API.
"""
import os
import sys
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from outreach.followups import add_business_days

DEFAULT_PER_DAY = 8          # keep daily cold-send volume modest
SEND_WINDOW = "9:30-11:30am recipient time (Tue-Thu land best)"


def schedule(n: int, per_day: int = DEFAULT_PER_DAY,
             start: datetime | None = None) -> list[dict]:
    """Split n messages into per_day waves across consecutive business days."""
    if n <= 0:
        return []
    start = start or add_business_days(datetime.now(timezone.utc), 1)
    plan = []
    remaining, day = n, start
    # roll start to a weekday
    while day.weekday() >= 5:
        day += timedelta(days=1)
    while remaining > 0:
        take = min(per_day, remaining)
        plan.append({"date": day.date().isoformat(),
                     "weekday": day.strftime("%a"), "count": take})
        remaining -= take
        day = add_business_days(day, 1)
    return plan


def recommend(n: int, per_day: int = DEFAULT_PER_DAY) -> str:
    plan = schedule(n, per_day)
    if not plan:
        return "  (nothing to schedule)"
    lines = [f"  Suggested cadence - {n} email(s), ~{per_day}/day, {SEND_WINDOW}:"]
    for row in plan:
        lines.append(f"    {row['weekday']} {row['date']}:  {row['count']}")
    lines.append("  Send in these waves rather than all at once; pause if replies start "
                 "coming in so follow-ups stay warm.")
    return "\n".join(lines)


if __name__ == "__main__":
    print(recommend(19))
