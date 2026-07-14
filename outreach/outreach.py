"""
Outreach orchestrator / CLI (v2 — agent + deterministic Python).

The heavy judgment work (research a verifiable detail, confirm the contact still works
there, write + self-critique the message) is done by a Claude Code agent following
outreach/DRAFTING_PLAYBOOK.md — on the subscription, NO metered API. This CLI does the
deterministic scaffolding around it: verification, dedup, the critic gate, Gmail-draft
push, tracking, follow-ups, reply stats. The two halves hand off via JSON files.

Typical loop (batch):
    python outreach/outreach.py plan "Acme" "Data Scientist" --people people.json
    #   -> writes work_order.json  (verified, alumni-first, capped)
    #   -> agent reads it, follows DRAFTING_PLAYBOOK.md, writes drafts_out.json
    python outreach/outreach.py ingest outreach/drafts_out.json
    #   -> critic gate -> Gmail drafts + tracking + review sheet + send cadence

Other commands:
    contact  "<name>" "<company>" [--title --email --linkedin --role --alum --school]
    followups        # mark 5-business-day silences due + work order for the agent
    replies          # scan inbox, mark replies
    stats            # reply correlation by layer + personalization type
    qa <personas.json>   # 5 sample drafts for grading, NO real contacts
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:                       # keep unicode output safe on Windows cp1252 consoles
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from config import LARGE_COMPANIES, LARGE_COMPANY_MAX, OUTREACH_EMAIL
from outreach.classify import assign_layer, seniority_rank
from outreach.verify import (build_work_order, WORK_ORDER_PATH, MANUAL_REVIEW_PATH,
                            verify_contact, HANDOFF_DIR)
from outreach.critic import score_batch
from outreach.review import write_review, XLSX_PATH
from outreach import cadence, followups as followups_mod, replies as replies_mod, stats as stats_mod
from outreach.outreach_db import init_outreach_db, upsert_contact, record_pipeline_row

DRAFTS_OUT_PATH = os.path.join(HANDOFF_DIR, "drafts_out.json")
QA_REVIEW_XLSX = os.path.join(os.path.dirname(XLSX_PATH), "outreach_qa_review.xlsx")

# Target contacts per company (alumni-first). Bigger nets for huge orgs.
TARGET_PER_COMPANY = 15
_LAYER_ORDER = {"L3": 0, "L2": 1, "L1": 2, None: 3}   # alumni-first


def _is_large(company: str) -> bool:
    c = (company or "").lower()
    return any(big in c for big in LARGE_COMPANIES)


def _cap_for(company: str) -> int:
    return max(LARGE_COMPANY_MAX, TARGET_PER_COMPANY) if _is_large(company) else TARGET_PER_COMPANY


def _prioritise(people: list[dict], cap: int) -> list[dict]:
    """Alumni first, then hiring/senior managers, then recruiters; seniority desc
    within a layer. Contacts that map to no layer sink to the bottom."""
    def key(p):
        layer, _ = assign_layer(p.get("title", ""), bool(p.get("is_utd_alum", 0)))
        return (_LAYER_ORDER.get(layer, 3), -seniority_rank(p.get("title", "")))
    return sorted(people, key=key)[:cap]


# ── commands ─────────────────────────────────────────────────────────────────
def cmd_plan(args):
    with open(args.people, encoding="utf-8") as f:
        people = json.load(f)
    cap = _cap_for(args.company)
    picked = _prioritise(people, cap)
    info = build_work_order(picked, args.company, args.role, write=True)

    tag = "LARGE company (wider net)" if _is_large(args.company) else "standard"
    print(f"\n[{args.company} — {args.role}]  {tag} · cap {cap}")
    print(f"  Considered {len(people)} → picked {len(picked)} (alumni-first)")
    print(f"  Verified into work order: {info['n_ok']}")
    print(f"  Rejected (see manual_review.json): {info['n_rejected']}")
    for r in info["rejects"]["rejects"]:
        print(f"     - {r['full_name']:20} {r['reason']}")
    print(f"\n  Work order → {WORK_ORDER_PATH}")
    print("  NEXT: the agent reads it, follows outreach/DRAFTING_PLAYBOOK.md, and writes")
    print(f"        drafts_out.json. Then:  python outreach/outreach.py ingest {DRAFTS_OUT_PATH}")


def cmd_contact(args):
    """Single-contact mode (#1): same pipeline, one row. Title/email optional —
    if the layer can't be routed yet, it's left for the agent to classify."""
    person = {
        "full_name": args.name, "title": args.title or "", "email": args.email or "",
        "linkedin_url": args.linkedin or "", "is_utd_alum": 1 if args.alum else 0,
        "school": args.school or "", "layer": args.layer or "", "source": "single",
    }
    init_outreach_db()
    v = verify_contact(person, args.company, args.role)

    # If a title was given but routed nowhere, and no explicit layer, flag it.
    if not v["ok"] and v["reason"] == "no_matching_layer" and not args.title:
        # No title to route on — let the agent research + classify. Include it.
        v = {**v, "ok": True, "layer": None, "reason": "agent_to_classify"}

    if not v["ok"]:
        print(f"  [x] {args.name}: {v['reason']}")
        # still record a manual-review row so it's tracked / deduped
        record_pipeline_row(v["contact_id"], args.company, args.role, v["layer"] or "L2",
                            "", "", "needs_manual_review", note=v["reason"],
                            channel=v["channel"])
        return

    kind = {"L1": "recruiter", "L2": "local", "L3": "alum"}.get(v["layer"] or "", "local")
    upsert_contact({**v, "kind": kind})
    order = {"company": args.company, "role": args.role, "mode": "single",
             "contacts": [{
                 "contact_id": v["contact_id"], "full_name": v["full_name"],
                 "first_name": v["first_name"], "title": v["title"],
                 "company": args.company, "role": args.role, "email": v["email"],
                 "linkedin_url": v["linkedin_url"], "is_utd_alum": v["is_utd_alum"],
                 "school": v["school"], "layer": v["layer"], "channel": v["channel"],
                 "source": "single"}]}
    with open(WORK_ORDER_PATH, "w", encoding="utf-8") as f:
        json.dump(order, f, indent=2)
    print(f"  [ok] {args.name} @ {args.company} → work order (layer={v['layer'] or 'agent-to-classify'})")
    print(f"  NEXT: agent drafts per DRAFTING_PLAYBOOK.md → drafts_out.json, then:")
    print(f"        python outreach/outreach.py ingest {DRAFTS_OUT_PATH}")


def _load_work_order() -> dict:
    if not os.path.exists(WORK_ORDER_PATH):
        return {"contacts": [], "mode": ""}
    with open(WORK_ORDER_PATH, encoding="utf-8") as f:
        return json.load(f)


def cmd_ingest(args):
    with open(args.drafts, encoding="utf-8") as f:
        payload = json.load(f)
    drafts = payload.get("drafts", [])
    manual = payload.get("manual_review", [])
    wo = _load_work_order()
    by_id = {c["contact_id"]: c for c in wo.get("contacts", [])}
    is_qa = wo.get("mode") == "qa"

    # 1. critic gate (deterministic re-check + batch duplicate-opening check)
    results = score_batch(drafts)
    passed, failed = [], []
    for d in drafts:
        cid = d.get("contact_id", "")
        res = results.get(cid)
        (passed if (res and res.passed) else failed).append((d, res))

    if is_qa:
        return _ingest_qa(passed, failed, by_id)

    init_outreach_db()

    # 2. create Gmail drafts for the email passers (one IMAP login)
    from outreach.gmail_draft import create_drafts
    email_items, email_meta = [], []
    li_rows = []
    for d, _res in passed:
        cid = d["contact_id"]
        meta = by_id.get(cid, {})
        company = meta.get("company", wo.get("company", ""))
        role = meta.get("role", wo.get("role", ""))
        channel = meta.get("channel", "email")
        if channel == "email" and meta.get("email"):
            email_items.append({"to": meta["email"], "subject": d.get("subject", ""),
                                "body": d.get("body", "")})
            email_meta.append((d, meta, company, role))
        else:
            li_rows.append((d, meta, company, role))

    made = failnum = 0
    if email_items:
        outcomes = create_drafts(email_items)
        for (d, meta, company, role), (ok, detail) in zip(email_meta, outcomes):
            status = "drafted" if ok else "needs_manual_review"
            note = "" if ok else f"gmail draft failed: {detail}"
            record_pipeline_row(
                d["contact_id"], company, role, d.get("layer") or meta.get("layer") or "L1",
                d.get("subject", ""), d.get("body", ""), status,
                personalization_detail=d.get("personalization_detail", ""),
                personalization_type=d.get("personalization_type", ""),
                research_source_url=d.get("research_source_url", ""), note=note,
                channel="email")
            if ok:
                made += 1
            else:
                failnum += 1
                print(f"  [x] gmail draft FAILED for {meta.get('full_name', d['contact_id'])}: {detail}")

    # LinkedIn-channel passers: store the message for manual send (no Gmail draft)
    for d, meta, company, role in li_rows:
        record_pipeline_row(
            d["contact_id"], company, role, d.get("layer") or meta.get("layer") or "L3",
            d.get("subject", ""), d.get("body", ""), "drafted",
            personalization_detail=d.get("personalization_detail", ""),
            personalization_type=d.get("personalization_type", ""),
            research_source_url=d.get("research_source_url", ""),
            note="linkedin — send manually", channel="linkedin")

    # 3. flagged-in-drafts manual reviews
    for m in manual:
        cid = m.get("contact_id", "")
        meta = by_id.get(cid, {})
        record_pipeline_row(cid, meta.get("company", wo.get("company", "")),
                            meta.get("role", wo.get("role", "")),
                            meta.get("layer") or "L2", "", "", "needs_manual_review",
                            note=m.get("reason", "") + (f": {m.get('note','')}" if m.get("note") else ""),
                            channel=meta.get("channel", "email"))

    # 4. failed critic → regen queue (not written to Gmail/DB as drafts)
    if failed:
        print(f"\n  {len(failed)} draft(s) FAILED the critic gate — regenerate these:")
        for d, res in failed:
            who = by_id.get(d.get("contact_id", ""), {}).get("full_name", d.get("contact_id", "?"))
            print(f"     - {who} ({d.get('layer','?')}): " + "; ".join(res.reasons if res else ["unscored"]))

    # 5. refresh review surface + cadence
    write_review()
    print(f"\n  Gmail drafts created: {made}   (failed: {failnum})")
    print(f"  LinkedIn messages stored for manual send: {len(li_rows)}")
    print(f"  Flagged for manual review: {len(manual)}")
    print(f"  Review before sending → {XLSX_PATH}")
    print("\n" + cadence.recommend(made + len(li_rows)))


def _ingest_qa(passed, failed, by_id):
    """QA gate (#7): render sample drafts for grading — NO Gmail, NO DB writes."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "QA samples"
    cols = ["Persona", "Layer", "Subject", "Body", "Personalization", "Critic", "Reasons"]
    for c, h in enumerate(cols, 1):
        cell = ws.cell(row=1, column=c, value=h)
        cell.font = Font(bold=True, color="FFFFFF"); cell.fill = PatternFill("solid", fgColor="1F4E79")
    r = 2
    for d, res in passed + failed:
        who = by_id.get(d.get("contact_id", ""), {}).get("full_name", d.get("contact_id", "?"))
        verdict = "PASS" if (res and res.passed) else "FAIL"
        reasons = "; ".join(res.reasons) if (res and res.reasons) else ""
        vals = [who, d.get("layer", ""), d.get("subject", ""), d.get("body", ""),
                d.get("personalization_detail", ""), verdict, reasons]
        for c, v in enumerate(vals, 1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.alignment = Alignment(vertical="top", wrap_text=(c in (4, 5, 7)))
        r += 1
    for i, w in enumerate([20, 7, 30, 70, 34, 8, 40], 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    try:
        wb.save(QA_REVIEW_XLSX)
        print(f"\n  QA samples: {len(passed)} pass / {len(failed)} fail")
        print(f"  Grade them here (NO real contacts touched): {QA_REVIEW_XLSX}")
    except PermissionError:
        print(f"  ! {QA_REVIEW_XLSX} is open — close it and re-run ingest.")


def cmd_followups(args):
    res = followups_mod.mark_and_workorder()
    print(f"  {res['n_due']} follow-up(s) due (5 business days of silence).")
    if res["n_due"]:
        for c in res["work_order"]["contacts"]:
            print(f"     - {c['full_name']} ({c['company']}) — {c['layer']}")
        print(f"\n  Work order → {WORK_ORDER_PATH}")
        print(f"  NEXT: agent drafts short warm follow-ups → drafts_out.json, then ingest.")
    write_review()


def cmd_replies(args):
    res = replies_mod.scan_replies()
    print(f"  Checked {res['checked']} tracked address(es); matched {res['matched']} reply(ies).")
    for name, addr in res.get("matches", []):
        print(f"     replied: {name} <{addr}>")
    if res.get("error"):
        print("  note:", res["error"])
    write_review()


def cmd_stats(args):
    print(stats_mod.summarize())


def cmd_qa(args):
    with open(args.personas, encoding="utf-8") as f:
        personas = json.load(f)
    contacts = []
    for i, p in enumerate(personas):
        contacts.append({
            "contact_id": f"qa{i:02d}", "full_name": p.get("full_name", f"Persona {i}"),
            "first_name": (p.get("full_name", "there").split(" ")[0]),
            "title": p.get("title", ""), "company": p.get("company", ""),
            "role": p.get("role", ""), "email": p.get("email", "qa@example.com"),
            "linkedin_url": p.get("linkedin_url", ""), "is_utd_alum": p.get("is_utd_alum", 0),
            "school": p.get("school", ""), "layer": p.get("layer", ""),
            "channel": "email", "source": "qa",
            "given_detail": p.get("detail", ""),   # optional seed detail for the sample
        })
    order = {"company": "(QA)", "role": "(samples)", "mode": "qa", "contacts": contacts}
    with open(WORK_ORDER_PATH, "w", encoding="utf-8") as f:
        json.dump(order, f, indent=2)
    print(f"  Wrote {len(contacts)} QA persona(s) → {WORK_ORDER_PATH}  (mode=qa)")
    print("  NEXT: agent drafts each per DRAFTING_PLAYBOOK.md → drafts_out.json, then:")
    print(f"        python outreach/outreach.py ingest {DRAFTS_OUT_PATH}")
    print("  (QA ingest is critic-only — it writes a grading sheet, no Gmail, no DB.)")


# ── CLI ──────────────────────────────────────────────────────────────────────
def build_parser():
    p = argparse.ArgumentParser(prog="outreach.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("plan", help="verify a batch → work_order.json")
    sp.add_argument("company"); sp.add_argument("role")
    sp.add_argument("--people", required=True)
    sp.set_defaults(func=cmd_plan)

    sc = sub.add_parser("contact", help="single-contact mode (#1)")
    sc.add_argument("name"); sc.add_argument("company")
    sc.add_argument("--role", default="")
    sc.add_argument("--title", default=""); sc.add_argument("--email", default="")
    sc.add_argument("--linkedin", default=""); sc.add_argument("--school", default="")
    sc.add_argument("--layer", default=""); sc.add_argument("--alum", action="store_true")
    sc.set_defaults(func=cmd_contact)

    si = sub.add_parser("ingest", help="critic gate → Gmail drafts + tracking")
    si.add_argument("drafts", nargs="?", default=DRAFTS_OUT_PATH)
    si.set_defaults(func=cmd_ingest)

    sub.add_parser("followups", help="mark 5-day silences due + work order").set_defaults(func=cmd_followups)
    sub.add_parser("replies", help="scan inbox, mark replies").set_defaults(func=cmd_replies)
    sub.add_parser("stats", help="reply correlation by layer + detail type").set_defaults(func=cmd_stats)

    sq = sub.add_parser("qa", help="5 sample drafts for grading, no real contacts (#7)")
    sq.add_argument("personas"); sq.set_defaults(func=cmd_qa)
    return p


def main(argv):
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main(sys.argv[1:])
