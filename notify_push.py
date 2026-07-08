"""JobRadar v2 — ntfy push helper (spec §W6).

Tiny phone-notification shim. Set NTFY_TOPIC in .env, install the ntfy app on the
phone and subscribe to the same topic. Every call is best-effort and silent on
failure — a missed push must never break a pipeline run.

Uses: Tier A queued, tailor-ready batch, cycle crash.
"""
import os

from dotenv import load_dotenv

load_dotenv(dotenv_path=r"C:\JobRadar\.env")

_TOPIC = os.getenv("NTFY_TOPIC", "").strip()


def push(message: str, title: str = "JobRadar", priority: str = "default",
         tags: str = "") -> bool:
    """POST a notification to ntfy.sh/<NTFY_TOPIC>. Returns True on success."""
    if not _TOPIC:
        return False
    try:
        import httpx
        headers = {"Title": title, "Priority": priority}
        if tags:
            headers["Tags"] = tags
        r = httpx.post(f"https://ntfy.sh/{_TOPIC}",
                       data=message.encode("utf-8"), headers=headers, timeout=10)
        return r.status_code < 300
    except Exception:
        return False


if __name__ == "__main__":
    ok = push("Test push from JobRadar", tags="white_check_mark")
    print("sent" if ok else "not sent (NTFY_TOPIC empty or network error)")
