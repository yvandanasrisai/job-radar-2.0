"""
Pre-draft verification (#3).

Cheap, deterministic checks that run BEFORE the agent spends any research effort on
a contact:
  - email syntax valid (+ best-effort MX lookup, never a hard reject on DNS failure)
  - not a duplicate (already contacted for this company+role+channel, non-skipped)
  - title maps to a layer, and if the input carries a `layer` hint it must not conflict

Passers become the `work_order.json` the agent reads; rejects go to
`manual_review.json` with a reason. No LLM/API here.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from outreach.outreach_db import (init_outreach_db, upsert_contact,
                                  make_contact_id, already_contacted)
from outreach.classify import assign_layer

HANDOFF_DIR = os.path.dirname(os.path.abspath(__file__))
WORK_ORDER_PATH = os.path.join(HANDOFF_DIR, "work_order.json")
MANUAL_REVIEW_PATH = os.path.join(HANDOFF_DIR, "manual_review.json")

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _first_name(full_name: str) -> str:
    return (full_name or "").strip().split(" ")[0] if full_name else ""


def valid_email_syntax(email: str) -> bool:
    return bool(_EMAIL_RE.match((email or "").strip()))


def mx_ok(email: str) -> bool | None:
    """Best-effort MX check. Returns True/False if we can resolve, None if we
    can't check (no dnspython / no network) — callers must treat None as 'unknown',
    never as a reject."""
    domain = (email or "").split("@")[-1].strip().lower()
    if not domain:
        return False
    try:
        import dns.resolver  # type: ignore
    except Exception:
        return None
    try:
        return len(dns.resolver.resolve(domain, "MX")) > 0
    except Exception:
        try:
            return len(dns.resolver.resolve(domain, "A")) > 0
        except Exception:
            return False


def verify_contact(p: dict, company: str, role: str) -> dict:
    """Return a normalized contact dict plus a verdict.
    verdict: {"ok": bool, "reason": str, "layer": str|None, "channel": str}."""
    full_name = p.get("full_name", "")
    email = (p.get("email", "") or "").strip()
    linkedin = (p.get("linkedin_url", "") or "").strip()
    title = p.get("title", "")
    is_alum = int(p.get("is_utd_alum", 0) or 0)

    contact = {
        "full_name": full_name,
        "first_name": p.get("first_name") or _first_name(full_name),
        "title": title,
        "company": company,
        "email": email,
        "linkedin_url": linkedin,
        "is_utd_alum": is_alum,
        "office_city": p.get("office_city", "") or "",
        "school": p.get("school", "") or ("The University of Texas at Dallas" if is_alum else ""),
        "source": p.get("source", "unknown"),
    }
    contact["contact_id"] = make_contact_id(full_name, company)
    channel = "email" if email else "linkedin"

    # 1. email validity (only when we intend to email)
    if channel == "email" and not valid_email_syntax(email):
        return {**contact, "ok": False, "reason": "invalid_email", "layer": None,
                "channel": channel}
    if channel == "email" and mx_ok(email) is False:
        return {**contact, "ok": False, "reason": "email_domain_unreachable",
                "layer": None, "channel": channel}

    # 2. layer routing + hint conflict
    layer, why = assign_layer(title, bool(is_alum))
    hint = (p.get("layer") or "").upper().strip()
    if layer is None:
        return {**contact, "ok": False, "reason": "no_matching_layer",
                "layer": None, "channel": channel}
    if hint and hint != layer:
        return {**contact, "ok": False, "reason": f"layer_mismatch(title→{layer}, wanted {hint})",
                "layer": layer, "channel": channel}

    # 3. dedupe
    if already_contacted(contact["contact_id"], company, role, channel):
        return {**contact, "ok": False, "reason": "duplicate", "layer": layer,
                "channel": channel}

    return {**contact, "ok": True, "reason": why, "layer": layer, "channel": channel}


def build_work_order(people: list[dict], company: str, role: str,
                     write: bool = True) -> dict:
    """Verify a batch. Persists passing contacts to the DB (so school/layer are
    known) and writes work_order.json + manual_review.json."""
    init_outreach_db()
    work: list[dict] = []
    rejects: list[dict] = []

    for p in people:
        v = verify_contact(p, company, role)
        if v["ok"]:
            # persist the contact record (kind set from layer for legacy joins)
            kind = {"L1": "recruiter", "L2": "local", "L3": "alum"}[v["layer"]]
            upsert_contact({**v, "kind": kind})
            work.append({
                "contact_id": v["contact_id"], "full_name": v["full_name"],
                "first_name": v["first_name"], "title": v["title"],
                "company": company, "role": role, "email": v["email"],
                "linkedin_url": v["linkedin_url"], "is_utd_alum": v["is_utd_alum"],
                "school": v["school"], "layer": v["layer"], "channel": v["channel"],
                "source": v["source"],
            })
        else:
            rejects.append({
                "contact_id": v["contact_id"], "full_name": v["full_name"],
                "title": v["title"], "company": company, "role": role,
                "reason": v["reason"], "layer": v["layer"], "channel": v["channel"],
            })

    order = {"company": company, "role": role, "contacts": work}
    review = {"company": company, "role": role, "rejects": rejects}
    if write:
        with open(WORK_ORDER_PATH, "w", encoding="utf-8") as f:
            json.dump(order, f, indent=2)
        with open(MANUAL_REVIEW_PATH, "w", encoding="utf-8") as f:
            json.dump(review, f, indent=2)
    return {"work_order": order, "rejects": review,
            "n_ok": len(work), "n_rejected": len(rejects)}


if __name__ == "__main__":
    sample = [
        {"full_name": "Jordan Mills", "title": "Senior Technical Recruiter",
         "email": "jordan@acme.com"},
        {"full_name": "Priya Nair", "title": "Data Scientist", "is_utd_alum": 1,
         "linkedin_url": "https://linkedin.com/in/priyanair"},
        {"full_name": "Bad Email", "title": "Engineering Manager", "email": "not-an-email"},
        {"full_name": "Random IC", "title": "Software Engineer", "email": "ic@acme.com"},
    ]
    info = build_work_order(sample, "Acme Corp", "Data Scientist", write=False)
    print(f"ok={info['n_ok']} rejected={info['n_rejected']}")
    for c in info["work_order"]["contacts"]:
        print(f"  [ok] {c['full_name']:14} {c['layer']}  ({c['title']})")
    for r in info["rejects"]["rejects"]:
        print(f"  [x]  {r['full_name']:14} {r['reason']}")
