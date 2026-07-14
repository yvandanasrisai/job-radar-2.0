"""Poll Gmail for ATS email verification codes (Greenhouse post-submit OTP).

Uses MY_EMAIL / MY_EMAIL_PASSWORD from config (.env). Best-effort IMAP scan
of recent inbox messages from known ATS senders.
"""
import email as email_lib
import imaplib
import re
import time
from datetime import datetime, timezone, timedelta

from config import ERROR_LOG, MY_EMAIL, MY_EMAIL_PASSWORD

_CODE_PATTERNS = [
    re.compile(r"verification code[^<\n]{0,120}?([A-Z0-9]{6,8})", re.I),
    re.compile(r"(?:enter|use|your)\s+(?:the\s+)?code[^<\n]{0,60}?([A-Z0-9]{6,8})",
               re.I),
    re.compile(r"(?:one-time|security)\s+(?:pass)?code[^<\n]{0,60}?([A-Z0-9]{6,8})",
               re.I),
    re.compile(r"\b([A-Z0-9]{8})\b"),
]

_ATS_SENDERS = (
    "greenhouse.io", "lever.co", "ashbyhq.com", "workday",
    "myworkdayjobs.com", "smartrecruiters.com",
)


def _log(msg: str):
    try:
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now(timezone.utc).isoformat()}] "
                    f"autofill.gmail_otp: {msg}\n")
    except Exception:
        pass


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


def _extract_code(text: str) -> str | None:
    if not text:
        return None
    plain = re.sub(r"<[^>]+>", " ", text)
    for pat in _CODE_PATTERNS:
        m = pat.search(plain)
        if m:
            code = m.group(1).upper()
            if 6 <= len(code) <= 8 and code.isalnum():
                return code
    return None


def _message_date(msg) -> datetime | None:
    try:
        dt = email_lib.utils.parsedate_to_datetime(msg.get("Date"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _scan_inbox(since: datetime) -> str | None:
    if not MY_EMAIL or not MY_EMAIL_PASSWORD:
        _log("MY_EMAIL credentials missing — cannot fetch OTP")
        return None
    mail = imaplib.IMAP4_SSL("imap.gmail.com")
    mail.login(MY_EMAIL, MY_EMAIL_PASSWORD.replace(" ", ""))
    mail.select("inbox")
    since_str = since.strftime("%d-%b-%Y")
    status, ids = mail.search(None, f"(SINCE {since_str})")
    if status != "OK" or not ids[0]:
        mail.logout()
        return None
    # newest first
    for mid in reversed(ids[0].split()):
        try:
            _, data = mail.fetch(mid, "(RFC822)")
            msg = email_lib.message_from_bytes(data[0][1])
            msg_dt = _message_date(msg)
            if msg_dt and msg_dt < since:
                continue
            sender = (msg.get("From") or "").lower()
            subject = (msg.get("Subject") or "").lower()
            if not any(s in sender for s in _ATS_SENDERS):
                if not any(k in subject for k in (
                        "verification", "verify", "code", "confirm")):
                    continue
            code = _extract_code(_body_of(msg) + " " + subject)
            if code:
                mail.logout()
                return code
        except Exception as e:
            _log(f"scan msg {mid}: {e}")
    mail.logout()
    return None


def fetch_verification_code(since: datetime | None = None,
                            timeout_sec: int = 90,
                            poll_sec: int = 5) -> str | None:
    """Poll Gmail until an ATS verification code arrives, or timeout."""
    since = since or (datetime.now(timezone.utc) - timedelta(minutes=5))
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            code = _scan_inbox(since)
            if code:
                _log(f"found verification code ({len(code)} chars)")
                return code
        except imaplib.IMAP4.error as e:
            _log(f"IMAP auth failed: {e}")
            return None
        except Exception as e:
            _log(f"poll error: {e}")
        time.sleep(poll_sec)
    _log(f"no verification code within {timeout_sec}s")
    return None
