"""Shared queue ordering — one sort, two consumers.

The tracker's "Sort queue" dropdown is VIEW-ONLY. The order the autofill
engine works through is a separate, explicit choice: the "Set as apply order"
button persists a mode to the app_state table (key ``queue_sort_mode``) and
the engine re-reads it every iteration. "My order" follows the user's manual
drag-and-drop ranking (applications.manual_rank).
"""
from datetime import datetime, timezone

SORT_STATE_KEY = "queue_sort_mode"
SORT_MODES = ["Priority", "Newest posted", "Relevance (score)",
              "Top priority employers", "My order"]
DEFAULT_SORT = "Newest posted"

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_BIG_RANK = 10 ** 9  # unranked rows sort after every manually ranked one


def parse_ts(ts: str | None) -> datetime | None:
    if not ts:
        return None
    clean = (ts or "").replace(" (scraped)", "").replace("Z", "+00:00").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(clean, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    try:
        dt = datetime.fromisoformat(clean)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _ts(value: str | None) -> float:
    dt = parse_ts(value)
    if dt is None or dt < _EPOCH:
        return 0.0  # unknown/ancient dates sort last in newest-first modes
    return dt.timestamp()


def sort_queue(rows: list, mode: str) -> list:
    """Order queue rows (dicts from database.get_queue) by the given mode.

    No mode hides rows — filtering is the UI's business, and the engine must
    never stall on an empty subset.
    """
    if mode == "Newest posted":
        # posted_at is day-granular for most sources, so ties within the same
        # day break on when JobRadar actually found/queued the job (precise).
        return sorted(rows, key=lambda r: (-_ts(r.get("posted_at")),
                                           -_ts(r.get("queued_at")),
                                           -(r.get("priority") or 0)))
    if mode == "Relevance (score)":
        return sorted(rows, key=lambda r: (-(r.get("score") or 0),
                                           -(r.get("priority") or 0)))
    if mode == "Top priority employers":
        return sorted(rows,
                      key=lambda r: (0 if r.get("priority_employer") else 1,
                                     -(r.get("priority") or 0),
                                     -(r.get("score") or 0)))
    if mode == "My order":
        return sorted(rows,
                      key=lambda r: (r.get("manual_rank") or _BIG_RANK,
                                     -(r.get("priority") or 0),
                                     -(r.get("score") or 0)))
    # default: Priority (queue order)
    return sorted(rows, key=lambda r: (-(r.get("priority") or 0),
                                       -(r.get("score") or 0)))
