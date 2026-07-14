"""
Reply detection (#6, detection half).

IMAP-scan the outreach inbox for messages whose sender matches a contact we drafted or
sent to, and mark those rows `replied`. This feeds the reply-feedback loop (stats.py) and
stops follow-ups from firing at people who already answered. Best-effort: never raises,
just reports what it could match.
"""
import imaplib
import email
import os
import sys
from email.utils import parseaddr
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import OUTREACH_EMAIL, OUTREACH_EMAIL_PASSWORD, ERROR_LOG
from outreach.outreach_db import open_email_rows, set_replied


def _log_err(msg: str):
    try:
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now(timezone.utc).isoformat()}] outreach replies: {msg}\n")
    except Exception:
        pass


def scan_replies(since_days: int = 45) -> dict:
    """Match inbox senders against tracked contacts; mark matches replied.
    Returns {"checked": int, "matched": int, "matches": [(name, email)]}."""
    rows = open_email_rows()
    if not rows:
        return {"checked": 0, "matched": 0, "matches": []}
    if not OUTREACH_EMAIL or not OUTREACH_EMAIL_PASSWORD:
        return {"checked": 0, "matched": 0, "matches": [],
                "error": "OUTREACH_EMAIL / OUTREACH_EMAIL_PASSWORD not set"}

    by_email: dict[str, dict] = {}
    for r in rows:
        addr = (r.get("email") or "").strip().lower()
        if addr:
            by_email.setdefault(addr, r)   # first row per address

    pw = OUTREACH_EMAIL_PASSWORD.replace(" ", "")
    since = (datetime.now(timezone.utc) - timedelta(days=since_days)).strftime("%d-%b-%Y")
    matched = []
    try:
        mail = imaplib.IMAP4_SSL("imap.gmail.com")
        mail.login(OUTREACH_EMAIL, pw)
        try:
            mail.select("INBOX")
            status, data = mail.search(None, f'(SINCE "{since}")')
            if status != "OK" or not data or not data[0]:
                return {"checked": len(by_email), "matched": 0, "matches": []}
            for num in data[0].split():
                st, msg_data = mail.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM)])")
                if st != "OK" or not msg_data or not msg_data[0]:
                    continue
                raw = msg_data[0][1]
                hdr = email.message_from_bytes(raw)
                sender = parseaddr(hdr.get("From", ""))[1].strip().lower()
                if sender in by_email:
                    row = by_email.pop(sender)   # only mark once
                    set_replied(row["id"])
                    matched.append((row["full_name"], sender))
        finally:
            try:
                mail.logout()
            except Exception:
                pass
    except Exception as e:
        _log_err(f"scan failed: {e}")
        return {"checked": len(rows), "matched": len(matched), "matches": matched,
                "error": str(e)}
    return {"checked": len(rows), "matched": len(matched), "matches": matched}


if __name__ == "__main__":
    res = scan_replies()
    print(f"checked {res['checked']} tracked address(es), matched {res['matched']} reply(ies)")
    for name, addr in res.get("matches", []):
        print(f"  replied: {name} <{addr}>")
    if res.get("error"):
        print("  note:", res["error"])
