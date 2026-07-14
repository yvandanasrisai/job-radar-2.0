"""Shared Anthropic API helper for JobRadar v2 with per-call spend logging.

Budget-first design (spec §11 + user's subscription-first request):
- The API is used ONLY for small stateless calls (classify, keyword micro-diffs).
- Full resume rewrites run inside scheduled Claude Code sessions (subscription).
- Every call logs tokens + cost to the `spend` table in jobs.db.

Models per the v2 spec: Haiku 4.5 for cheap calls, Sonnet 4.6 for escalation.
"""
import json
import os
import sqlite3
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

HAIKU = "claude-haiku-4-5"
SONNET = "claude-sonnet-5"

# $ per 1M tokens (input, output). Sonnet 5 intro pricing through 2026-08-31
# is $2/$10; we log the intro rate while it applies (today < that cutoff).
_PRICING = {
    HAIKU:  (1.00, 5.00),
    SONNET: (2.00, 10.00),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-sonnet-5": (2.00, 10.00),
}

_client = None


def _get_client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic()   # reads ANTHROPIC_API_KEY from env
    return _client


def _ensure_spend_table(con: sqlite3.Connection):
    con.execute("""
        CREATE TABLE IF NOT EXISTS spend (
            ts         TEXT,
            model      TEXT,
            purpose    TEXT,
            in_tokens  INTEGER,
            out_tokens INTEGER,
            cost       REAL
        )
    """)


def log_spend(model: str, purpose: str, in_tokens: int, out_tokens: int) -> float:
    """Public entry point for callers that make their own client.messages.create()
    calls (e.g. resume_optimizer/rewriter.py) but still want spend tracked in the
    shared `spend` table. Returns the computed cost in USD."""
    return _log_spend(model, purpose, in_tokens, out_tokens)


def _log_spend(model: str, purpose: str, in_tokens: int, out_tokens: int):
    in_rate, out_rate = _PRICING.get(model, (3.00, 15.00))
    cost = in_tokens / 1e6 * in_rate + out_tokens / 1e6 * out_rate
    try:
        from config import DB_PATH
        con = sqlite3.connect(DB_PATH)
        try:
            _ensure_spend_table(con)
            con.execute(
                "INSERT INTO spend (ts, model, purpose, in_tokens, out_tokens, cost) "
                "VALUES (?,?,?,?,?,?)",
                (datetime.now(timezone.utc).isoformat(), model, purpose,
                 in_tokens, out_tokens, round(cost, 6)),
            )
            con.commit()
        finally:
            con.close()
    except Exception:
        pass    # spend logging must never break the pipeline
    return cost


def call(system: str, user: str, model: str = HAIKU, max_tokens: int = 1024,
         purpose: str = "") -> str:
    """One stateless call: system + user in, text out. Logs spend."""
    client = _get_client()
    response = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=[{"type": "text", "text": system,
                 "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user}],
    )
    _log_spend(model, purpose,
               response.usage.input_tokens, response.usage.output_tokens)
    return "".join(b.text for b in response.content if b.type == "text")


def call_json(system: str, user: str, model: str = HAIKU,
              max_tokens: int = 2048, purpose: str = "") -> dict:
    """Like call() but parses the reply as JSON (strips code fences if present)."""
    text = call(system, user, model=model, max_tokens=max_tokens, purpose=purpose)
    clean = text.strip()
    if clean.startswith("```"):
        clean = clean.split("```")[1]
        if clean.startswith("json"):
            clean = clean[4:]
    return json.loads(clean)


def month_spend() -> float:
    """Total API spend this calendar month (USD)."""
    from config import DB_PATH
    con = sqlite3.connect(DB_PATH)
    try:
        _ensure_spend_table(con)
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        row = con.execute(
            "SELECT COALESCE(SUM(cost), 0) FROM spend WHERE ts LIKE ?",
            (month + "%",),
        ).fetchone()
        return row[0]
    finally:
        con.close()


if __name__ == "__main__":
    # Smoke test: one tiny Haiku call
    reply = call(
        system="You classify job titles. Reply with exactly one word: the role family.",
        user="Title: Junior Data Scientist",
        purpose="smoke_test",
        max_tokens=16,
    )
    print(f"Haiku reply: {reply!r}")
    print(f"Month spend so far: ${month_spend():.4f}")
