"""
Reply feedback loop (#6, feedback half).

Summarize what's correlating with replies so the strategy can adapt: reply rate **by
layer** (L1/L2/L3) and **by personalization type** (recent_post / company_news / product
/ funding / shared_background). Deterministic read over the tracking DB — no API.
"""
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from outreach.outreach_db import reply_feedback_rows


def _replied(row: dict) -> bool:
    return row.get("status") == "replied" or bool(row.get("replied_at"))


def _rate(bucket: dict) -> str:
    total = bucket["total"]
    rep = bucket["replied"]
    pct = (rep / total * 100) if total else 0.0
    return f"{rep}/{total}  ({pct:4.1f}%)"


def summarize() -> str:
    rows = reply_feedback_rows()
    if not rows:
        return "No drafted/sent outreach yet - nothing to correlate."

    by_layer = defaultdict(lambda: {"total": 0, "replied": 0})
    by_type = defaultdict(lambda: {"total": 0, "replied": 0})
    for r in rows:
        layer = r.get("layer") or "?"
        ptype = r.get("personalization_type") or "(none)"
        rep = _replied(r)
        by_layer[layer]["total"] += 1
        by_layer[layer]["replied"] += int(rep)
        by_type[ptype]["total"] += 1
        by_type[ptype]["replied"] += int(rep)

    overall_total = len(rows)
    overall_rep = sum(1 for r in rows if _replied(r))
    out = [f"Outreach reply feedback  ({overall_rep}/{overall_total} replied overall)", ""]

    out.append("By layer:")
    for layer in sorted(by_layer):
        out.append(f"  {layer:3}  {_rate(by_layer[layer])}")
    out.append("")
    out.append("By personalization type:")
    for ptype, b in sorted(by_type.items(), key=lambda kv: (-kv[1]["replied"], kv[0])):
        out.append(f"  {ptype:18} {_rate(b)}")

    # A light "what's working" nudge
    best_layer = max(by_layer.items(), key=lambda kv: kv[1]["replied"] / max(kv[1]["total"], 1),
                     default=(None, None))
    best_type = max(by_type.items(), key=lambda kv: kv[1]["replied"] / max(kv[1]["total"], 1),
                    default=(None, None))
    if overall_rep:
        out += ["", "Correlating with replies so far:"]
        if best_layer[0]:
            out.append(f"  strongest layer: {best_layer[0]} ({_rate(best_layer[1])})")
        if best_type[0] and best_type[0] != "(none)":
            out.append(f"  strongest detail type: {best_type[0]} ({_rate(best_type[1])})")
    else:
        out += ["", "No replies logged yet - run `outreach.py replies` to scan the inbox first."]
    return "\n".join(out)


if __name__ == "__main__":
    print(summarize())
