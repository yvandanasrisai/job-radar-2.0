"""JobRadar v2 — Gmail signal scanners (spec §W4 email fallback + §W7 outcomes).

Two 0-token IMAP passes over the jobradar Gmail, run from the quick cycle:

  scan_apply_emails()   — subject "APPLY: <url>" (sent from anywhere, incl. the
                          phone) → intake.intake(url) → front of the queue.
  scan_outcome_emails() — recruiter/ATS rejections + interview invites →
                          matched to an open application by company name.

Both reuse the ALERT_EMAIL IMAP credentials and never raise into the pipeline.
"""
import email as email_lib
import imaplib
import re
from datetime import datetime, timezone, timedelta

from config import ALERT_EMAIL_ADDRESS, ALERT_EMAIL_PASSWORD, ERROR_LOG
import intake as intake_mod
from database import match_outcome_by_company

_URL_RE = re.compile(r"https?://[^\s<>\"')]+")

# Company name from a typical ATS subject/body line.
_COMPANY_RE = re.compile(
    r"(?:application|applying|your interest)\s+(?:to|with|for|at)\s+"
    r"([A-Z][A-Za-z0-9&.\- ]{2,40})",
)

_REJECT_PAT = re.compile(
    r"unfortunately|not moving forward|other candidates|will not be moving|"
    r"decided (?:not )?to (?:move|proceed)|no longer under consideration|"
    r"pursue other|not (?:be )?selected|position has been filled",
    re.IGNORECASE,
)
_INTERVIEW_PAT = re.compile(
    r"schedule (?:an |a )?(?:call|interview|chat)|invite you to interview|"
    r"next (?:round|step|steps)|would like to (?:speak|meet|talk)|"
    r"phone screen|technical interview|set up (?:a )?time",
    re.IGNORECASE,
)


def _log(where: str, msg: str):
    try:
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now(timezone.utc).isoformat()}] gmail_signals.{where}: {msg}\n")
    except Exception:
        pass


def _connect():
    mail = imaplib.IMAP4_SSL("imap.gmail.com")
    mail.login(ALERT_EMAIL_ADDRESS, ALERT_EMAIL_PASSWORD.replace(" ", ""))
    mail.select("inbox")
    return mail


def _body_of(msg) -> str:
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() in ("text/plain", "text/html"):
                try:
                    body += part.get_payload(decode=True).decode(errors="replace")
                except Exception:
                    pass
    else:
        try:
            body = msg.get_payload(decode=True).decode(errors="replace")
        except Exception:
            pass
    return body


def scan_apply_emails(days: int = 1) -> int:
    """Find `APPLY:` emails and queue the first URL in each. Returns count queued."""
    if not ALERT_EMAIL_ADDRESS or not ALERT_EMAIL_PASSWORD:
        return 0
    queued = 0
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%d-%b-%Y")
    try:
        mail = _connect()
        status, ids = mail.search(None, f'(SUBJECT "APPLY:" SINCE {since})')
        if status == "OK":
            for mid in ids[0].split():
                try:
                    _, data = mail.fetch(mid, "(RFC822)")
                    msg = email_lib.message_from_bytes(data[0][1])
                    subject = msg.get("Subject", "") or ""
                    url = None
                    m = _URL_RE.search(subject)
                    if m:
                        url = m.group(0)
                    else:
                        m = _URL_RE.search(_body_of(msg))
                        url = m.group(0) if m else None
                    if url:
                        res = intake_mod.intake(url=url)
                        if res.get("status") == "queued":
                            queued += 1
                except Exception as e:
                    _log("apply.msg", str(e))
        mail.logout()
    except imaplib.IMAP4.error as e:
        _log("apply.auth", str(e))
    except Exception as e:
        _log("apply", str(e))
    return queued


def scan_outcome_emails(days: int = 3) -> int:
    """Detect rejections / interview invites and attach to an open application.

    Returns the number of outcomes recorded. Best-effort: only matches when a
    company name is extractable and an open submitted app for it exists.
    """
    if not ALERT_EMAIL_ADDRESS or not ALERT_EMAIL_PASSWORD:
        return 0
    recorded = 0
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%d-%b-%Y")
    try:
        mail = _connect()
        # Scan everything recent — ATS senders vary too much to enumerate.
        status, ids = mail.search(None, f'(SINCE {since})')
        if status == "OK":
            for mid in ids[0].split()[-300:]:      # cap work per run
                try:
                    _, data = mail.fetch(mid, "(RFC822)")
                    msg = email_lib.message_from_bytes(data[0][1])
                    subject = msg.get("Subject", "") or ""
                    text = subject + "\n" + _body_of(msg)[:4000]

                    if _INTERVIEW_PAT.search(text):
                        outcome = "Interview"
                    elif _REJECT_PAT.search(text):
                        outcome = "Rejected"
                    else:
                        continue

                    cm = _COMPANY_RE.search(text)
                    if not cm:
                        continue
                    company = cm.group(1).strip().rstrip(".!,")
                    recorded += match_outcome_by_company(company, outcome, source="gmail")
                except Exception as e:
                    _log("outcome.msg", str(e))
        mail.logout()
    except imaplib.IMAP4.error as e:
        _log("outcome.auth", str(e))
    except Exception as e:
        _log("outcome", str(e))
    return recorded


if __name__ == "__main__":
    print("APPLY: queued  =", scan_apply_emails())
    print("outcomes found =", scan_outcome_emails())
