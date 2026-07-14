"""
Create a Gmail DRAFT (not a send) via IMAP APPEND to [Gmail]/Drafts.

Zero cost, no API key — uses the SAME app password the radar already uses for
IMAP (see fetchers.py). The draft lands in vandanasrisaiyedla@gmail.com Drafts;
you open Gmail, review, and hit Send yourself.

HARD RULE: plain text, NO attachment. There is no attachment parameter here, so
an attachment is impossible by construction.

CRLF RULE: messages are serialized with the SMTP policy (`_rfc822_bytes`) so every
line ends in CRLF. Gmail's IMAP APPEND parser expects RFC-822 CRLF; a message built
with Python's default `msg.as_bytes()` uses bare LF, which Gmail mis-parses and
CLIPS mid-message — that was the "draft truncated mid-sentence" bug. Do not switch
back to a bare `msg.as_bytes()` here.

Setup (one-time): IMAP must be ON for the account
  Gmail → Settings → Forwarding and POP/IMAP → Enable IMAP.
"""
import imaplib
import time
from email import policy as email_policy
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate
from datetime import datetime, timezone

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import OUTREACH_EMAIL, OUTREACH_EMAIL_PASSWORD, MY_NAME, ERROR_LOG

DRAFTS_FOLDER = "[Gmail]/Drafts"


def _rfc822_bytes(msg) -> bytes:
    """Serialize a message with CRLF line endings (RFC 822 / IMAP-safe).

    Python's default `msg.as_bytes()` uses bare LF; Gmail's IMAP APPEND then
    mis-parses the base64 body and truncates the draft. The SMTP policy forces
    CRLF everywhere, which Gmail parses correctly. Plain-text unwrapped
    paragraphs are preserved — the body text is never re-wrapped."""
    return msg.as_bytes(policy=email_policy.SMTP)


def _log_err(msg: str):
    try:
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now(timezone.utc).isoformat()}] gmail_draft: {msg}\n")
    except Exception:
        pass


def create_draft(to_addr: str, subject: str, body: str) -> tuple[bool, str]:
    """Append a plain-text draft to Gmail Drafts. Returns (ok, detail). Never raises."""
    if not OUTREACH_EMAIL or not OUTREACH_EMAIL_PASSWORD:
        return False, "OUTREACH_EMAIL / OUTREACH_EMAIL_PASSWORD not set in .env"
    if not to_addr:
        return False, "no recipient address"

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"]    = formataddr((MY_NAME, OUTREACH_EMAIL))
    msg["To"]      = to_addr
    msg["Date"]    = formatdate(localtime=True)

    pw = OUTREACH_EMAIL_PASSWORD.replace(" ", "")
    try:
        mail = imaplib.IMAP4_SSL("imap.gmail.com")
        mail.login(OUTREACH_EMAIL, pw)
        try:
            status, _ = mail.append(
                DRAFTS_FOLDER, "\\Draft",
                imaplib.Time2Internaldate(time.time()),
                _rfc822_bytes(msg),
            )
        finally:
            try:
                mail.logout()
            except Exception:
                pass
        if status == "OK":
            return True, "draft created"
        return False, f"APPEND returned {status}"
    except imaplib.IMAP4.error as e:
        _log_err(f"IMAP auth/append failed -> {to_addr}: {e}")
        return False, f"IMAP error: {e} (is IMAP enabled for {OUTREACH_EMAIL}?)"
    except Exception as e:
        _log_err(f"failed -> {to_addr}: {e}")
        return False, str(e)


def create_drafts(items: list) -> list:
    """Append many drafts over ONE IMAP connection (much faster than create_draft
    per message — avoids a fresh login/logout each time).

    items: list of dicts {to, subject, body}. Returns a parallel list of
    (ok, detail) tuples. Never raises.
    """
    if not OUTREACH_EMAIL or not OUTREACH_EMAIL_PASSWORD:
        return [(False, "OUTREACH_EMAIL / OUTREACH_EMAIL_PASSWORD not set in .env")] * len(items)

    pw = OUTREACH_EMAIL_PASSWORD.replace(" ", "")
    results = []
    try:
        mail = imaplib.IMAP4_SSL("imap.gmail.com")
        mail.login(OUTREACH_EMAIL, pw)
    except Exception as e:
        _log_err(f"batch login failed: {e}")
        return [(False, f"IMAP login error: {e}")] * len(items)

    try:
        for it in items:
            to_addr = it.get("to", "")
            if not to_addr:
                results.append((False, "no recipient address"))
                continue
            msg = MIMEText(it.get("body", ""), "plain", "utf-8")
            msg["Subject"] = it.get("subject", "")
            msg["From"]    = formataddr((MY_NAME, OUTREACH_EMAIL))
            msg["To"]      = to_addr
            msg["Date"]    = formatdate(localtime=True)
            try:
                status, _ = mail.append(
                    DRAFTS_FOLDER, "\\Draft",
                    imaplib.Time2Internaldate(time.time()),
                    _rfc822_bytes(msg),
                )
                results.append((True, "draft created") if status == "OK"
                               else (False, f"APPEND returned {status}"))
            except Exception as e:
                _log_err(f"batch append failed -> {to_addr}: {e}")
                results.append((False, str(e)))
    finally:
        try:
            mail.logout()
        except Exception:
            pass
    return results


if __name__ == "__main__":
    # Self-test: drop a draft addressed to yourself.
    ok, detail = create_draft(
        OUTREACH_EMAIL,
        "[SELF-TEST] Outreach draft system",
        "This is a self-test draft.\n\nIf you can see this in your Gmail Drafts, "
        "the zero-cost draft system works.\n\nBest regards,\n" + MY_NAME,
    )
    print("OK" if ok else "FAILED", "-", detail)
