"""
Outreach storage — adds two tables to the existing Job Radar SQLite DB (jobs.db).

  contacts      one row per person we've discovered (dedup by contact_id)
  outreach_log  one row per (person, company, role, channel) message

Dedup rules:
  - contact_id = sha1(lower(full_name) + '|' + lower(company))  → same person at
    same company is stored once.
  - outreach_log has UNIQUE(contact_id, company, role, channel) so we never
    queue/send the same person twice for the same role on the same channel.
"""
import hashlib
import sqlite3
from datetime import datetime, timezone

# Reuse the same database file the rest of Job Radar uses.
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import DB_PATH


def _conn():
    return sqlite3.connect(DB_PATH)


def _now():
    return datetime.now(timezone.utc).isoformat()


def make_contact_id(full_name: str, company: str) -> str:
    key = f"{(full_name or '').strip().lower()}|{(company or '').strip().lower()}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def init_outreach_db():
    with _conn() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS contacts (
                contact_id   TEXT PRIMARY KEY,
                full_name    TEXT,
                first_name   TEXT,
                title        TEXT,
                company      TEXT,
                kind         TEXT,        -- 'recruiter' | 'alum' | 'local'
                email        TEXT,        -- '' if LinkedIn-only
                linkedin_url TEXT,
                is_utd_alum  INTEGER DEFAULT 0,
                office_city  TEXT,
                source       TEXT,        -- 'apollo' | 'linkedin' | 'mock'
                school       TEXT,        -- shared school for L3 alumni notes
                created_at   TIMESTAMP
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS outreach_log (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                contact_id  TEXT,
                company     TEXT,
                role        TEXT,
                channel     TEXT,         -- 'email' | 'linkedin'
                subject     TEXT,
                message     TEXT,
                status      TEXT,         -- see STATUSES below
                created_at  TIMESTAMP,
                sent_at     TIMESTAMP,
                -- v2 pipeline columns (added by _migrate on existing DBs):
                layer                   TEXT,      -- 'L1'|'L2'|'L3'
                personalization_detail  TEXT,      -- the verifiable hook used
                personalization_type    TEXT,      -- recent_post|company_news|product|funding|shared_background
                research_source_url     TEXT,      -- where the detail came from
                note                    TEXT,      -- e.g. manual-review reason
                date_drafted            TIMESTAMP,
                follow_up_due_at         TIMESTAMP,
                replied_at              TIMESTAMP,
                UNIQUE(contact_id, company, role, channel)
            )
        """)
        _migrate(con)
        con.commit()


# ── additive migration for DBs created before the v2 pipeline ────────────────
_V2_COLUMNS = {
    "layer": "TEXT",
    "personalization_detail": "TEXT",
    "personalization_type": "TEXT",
    "research_source_url": "TEXT",
    "note": "TEXT",
    "date_drafted": "TIMESTAMP",
    "follow_up_due_at": "TIMESTAMP",
    "replied_at": "TIMESTAMP",
}
_CONTACT_V2_COLUMNS = {
    "school": "TEXT",
}

# Canonical statuses used by the v2 pipeline (legacy values still tolerated):
#   needs_manual_review  research failed (left company / no verifiable detail)
#   drafted              Gmail draft created, awaiting your review/send
#   sent                 email sent
#   replied              contact replied
#   follow_up_due        5 business days of silence — ready for a follow-up
#   skipped              you skipped it
STATUSES = ("needs_manual_review", "drafted", "sent", "replied",
            "follow_up_due", "skipped")


def _existing_columns(con, table: str) -> set:
    return {row[1] for row in con.execute(f"PRAGMA table_info({table})").fetchall()}


def _migrate(con):
    """Add any missing v2 columns. Safe to run every init (idempotent)."""
    have = _existing_columns(con, "outreach_log")
    for col, typ in _V2_COLUMNS.items():
        if col not in have:
            con.execute(f"ALTER TABLE outreach_log ADD COLUMN {col} {typ}")
    have_c = _existing_columns(con, "contacts")
    for col, typ in _CONTACT_V2_COLUMNS.items():
        if col not in have_c:
            con.execute(f"ALTER TABLE contacts ADD COLUMN {col} {typ}")


def upsert_contact(c: dict) -> str:
    """Insert/refresh a contact. Returns its contact_id."""
    cid = c.get("contact_id") or make_contact_id(c.get("full_name", ""), c.get("company", ""))
    with _conn() as con:
        con.execute(
            """INSERT INTO contacts
               (contact_id, full_name, first_name, title, company, kind, email,
                linkedin_url, is_utd_alum, office_city, source, school, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(contact_id) DO UPDATE SET
                 title=excluded.title, kind=excluded.kind,
                 email=CASE WHEN excluded.email != '' THEN excluded.email ELSE contacts.email END,
                 linkedin_url=CASE WHEN excluded.linkedin_url != '' THEN excluded.linkedin_url ELSE contacts.linkedin_url END,
                 is_utd_alum=excluded.is_utd_alum, office_city=excluded.office_city,
                 source=excluded.source,
                 school=CASE WHEN excluded.school != '' THEN excluded.school ELSE contacts.school END""",
            (cid, c.get("full_name", ""), c.get("first_name", ""), c.get("title", ""),
             c.get("company", ""), c.get("kind", ""), c.get("email", ""),
             c.get("linkedin_url", ""), int(c.get("is_utd_alum", 0)),
             c.get("office_city", ""), c.get("source", ""), c.get("school", "") or "", _now()),
        )
        con.commit()
    return cid


def already_contacted(contact_id: str, company: str, role: str, channel: str) -> bool:
    """True if we've previously queued/sent this person for this role+channel
    in any non-skipped state."""
    with _conn() as con:
        row = con.execute(
            """SELECT status FROM outreach_log
               WHERE contact_id=? AND company=? AND role=? AND channel=?""",
            (contact_id, company, role, channel),
        ).fetchone()
    return row is not None and row[0] not in ("skipped",)


def add_draft(contact_id: str, company: str, role: str, channel: str,
              subject: str, message: str, status: str = "draft") -> bool:
    """Queue a row with the given status. Returns False if a non-skipped row
    already exists (dedup). status: 'draft' | 'draft_created' | 'li_pending'."""
    if already_contacted(contact_id, company, role, channel):
        return False
    sent = _now() if status in ("draft_created", "sent") else None
    with _conn() as con:
        con.execute(
            """INSERT OR REPLACE INTO outreach_log
               (contact_id, company, role, channel, subject, message, status, created_at, sent_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (contact_id, company, role, channel, subject, message, status, _now(), sent),
        )
        con.commit()
    return True


def set_status(log_id: int, status: str):
    sent = _now() if status == "sent" else None
    with _conn() as con:
        con.execute(
            "UPDATE outreach_log SET status=?, sent_at=COALESCE(?, sent_at) WHERE id=?",
            (status, sent, log_id),
        )
        con.commit()


def get_drafts(company: str | None = None, role: str | None = None,
               status: str = "draft") -> list[dict]:
    """Join outreach_log with contacts for the review queue / sender."""
    q = """SELECT l.id, l.contact_id, l.company, l.role, l.channel, l.subject,
                  l.message, l.status, c.full_name, c.first_name, c.title,
                  c.kind, c.email, c.linkedin_url, c.is_utd_alum, c.office_city
           FROM outreach_log l JOIN contacts c ON l.contact_id = c.contact_id
           WHERE l.status = ?"""
    args: list = [status]
    if company:
        q += " AND l.company = ?"; args.append(company)
    if role:
        q += " AND l.role = ?"; args.append(role)
    q += " ORDER BY l.channel, c.kind DESC"
    with _conn() as con:
        rows = con.execute(q, args).fetchall()
    cols = ["id", "contact_id", "company", "role", "channel", "subject", "message",
            "status", "full_name", "first_name", "title", "kind", "email",
            "linkedin_url", "is_utd_alum", "office_city"]
    return [dict(zip(cols, r)) for r in rows]


def get_log_row(log_id: int) -> dict | None:
    """Fetch one outreach_log row joined with its contact (for sending)."""
    with _conn() as con:
        row = con.execute(
            """SELECT l.id, l.contact_id, l.company, l.role, l.channel, l.subject,
                      l.message, l.status, c.full_name, c.first_name, c.title,
                      c.kind, c.email, c.linkedin_url
               FROM outreach_log l JOIN contacts c ON l.contact_id = c.contact_id
               WHERE l.id=?""", (log_id,)).fetchone()
    if not row:
        return None
    cols = ["id", "contact_id", "company", "role", "channel", "subject", "message",
            "status", "full_name", "first_name", "title", "kind", "email", "linkedin_url"]
    return dict(zip(cols, row))


def update_message(log_id: int, subject: str, message: str):
    with _conn() as con:
        con.execute("UPDATE outreach_log SET subject=?, message=? WHERE id=?",
                    (subject, message, log_id))
        con.commit()


_ROW_COLS = ["id", "contact_id", "company", "role", "channel", "subject", "message",
             "status", "sent_at", "full_name", "first_name", "title", "kind",
             "email", "linkedin_url", "is_utd_alum", "layer", "personalization_detail",
             "personalization_type", "research_source_url", "note", "date_drafted",
             "follow_up_due_at", "replied_at"]
_ROW_SELECT = """SELECT l.id, l.contact_id, l.company, l.role, l.channel, l.subject,
                        l.message, l.status, l.sent_at, c.full_name, c.first_name,
                        c.title, c.kind, c.email, c.linkedin_url, c.is_utd_alum,
                        l.layer, l.personalization_detail, l.personalization_type,
                        l.research_source_url, l.note, l.date_drafted,
                        l.follow_up_due_at, l.replied_at
                 FROM outreach_log l JOIN contacts c ON l.contact_id = c.contact_id"""


def _rows_by_status(statuses: tuple[str, ...]) -> list[dict]:
    placeholders = ",".join("?" * len(statuses))
    with _conn() as con:
        rows = con.execute(
            f"""{_ROW_SELECT}
                WHERE l.status IN ({placeholders})
                ORDER BY l.company, l.channel, c.kind DESC""",
            statuses,
        ).fetchall()
    return [dict(zip(_ROW_COLS, r)) for r in rows]


def get_pending() -> list[dict]:
    """Rows awaiting your action: v2 drafted + follow-ups due + manual review,
    plus legacy plain drafts / LinkedIn-to-send."""
    return _rows_by_status(("drafted", "follow_up_due", "needs_manual_review",
                            "draft", "li_pending"))


def get_all_sent() -> list[dict]:
    """History: sent / replied / skipped, plus legacy draft_created / approved."""
    return _rows_by_status(("sent", "replied", "skipped",
                            "draft_created", "approved"))


# ── v2 pipeline write/read helpers ───────────────────────────────────────────
def record_pipeline_row(contact_id: str, company: str, role: str, layer: str,
                        subject: str, message: str, status: str,
                        personalization_detail: str = "", personalization_type: str = "",
                        research_source_url: str = "", note: str = "",
                        channel: str = "email") -> int:
    """Insert/replace a v2 outreach_log row. Sets date_drafted when a Gmail draft
    was created. Returns the row id. Dedup key stays (contact_id, company, role,
    channel)."""
    drafted_at = _now() if status == "drafted" else None
    with _conn() as con:
        con.execute(
            """INSERT INTO outreach_log
                 (contact_id, company, role, channel, subject, message, status,
                  layer, personalization_detail, personalization_type,
                  research_source_url, note, created_at, date_drafted)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(contact_id, company, role, channel) DO UPDATE SET
                 subject=excluded.subject, message=excluded.message,
                 status=excluded.status, layer=excluded.layer,
                 personalization_detail=excluded.personalization_detail,
                 personalization_type=excluded.personalization_type,
                 research_source_url=excluded.research_source_url,
                 note=excluded.note,
                 date_drafted=COALESCE(excluded.date_drafted, outreach_log.date_drafted)""",
            (contact_id, company, role, channel, subject, message, status, layer,
             personalization_detail, personalization_type, research_source_url,
             note, _now(), drafted_at),
        )
        row = con.execute(
            "SELECT id FROM outreach_log WHERE contact_id=? AND company=? AND role=? AND channel=?",
            (contact_id, company, role, channel)).fetchone()
        con.commit()
    return row[0] if row else -1


def set_replied(log_id: int, when: str | None = None):
    with _conn() as con:
        con.execute("UPDATE outreach_log SET status='replied', replied_at=? WHERE id=?",
                    (when or _now(), log_id))
        con.commit()


def set_followup_due(log_id: int, due_at: str | None = None):
    with _conn() as con:
        con.execute(
            "UPDATE outreach_log SET status='follow_up_due', follow_up_due_at=? WHERE id=?",
            (due_at or _now(), log_id))
        con.commit()


def followup_scan_rows() -> list[dict]:
    """Rows eligible for a follow-up check: drafted or sent, not yet replied,
    not already marked follow_up_due."""
    with _conn() as con:
        rows = con.execute(
            f"""{_ROW_SELECT}
                WHERE l.status IN ('drafted','sent')
                  AND l.replied_at IS NULL""",
        ).fetchall()
    return [dict(zip(_ROW_COLS, r)) for r in rows]


def reply_feedback_rows() -> list[dict]:
    """Every v2 row that reached at least 'drafted', for reply-correlation stats."""
    with _conn() as con:
        rows = con.execute(
            f"""{_ROW_SELECT}
                WHERE l.layer IS NOT NULL
                  AND l.status IN ('drafted','sent','replied','follow_up_due','skipped')""",
        ).fetchall()
    return [dict(zip(_ROW_COLS, r)) for r in rows]


def open_email_rows() -> list[dict]:
    """Sent/drafted email rows with an address, for reply matching by sender."""
    with _conn() as con:
        rows = con.execute(
            f"""{_ROW_SELECT}
                WHERE l.channel='email' AND c.email != ''
                  AND l.status IN ('drafted','sent') AND l.replied_at IS NULL""",
        ).fetchall()
    return [dict(zip(_ROW_COLS, r)) for r in rows]


def linkedin_sent_for_company(company: str) -> int:
    """Count LinkedIn messages sent (approved or sent status) for this company."""
    with _conn() as con:
        row = con.execute(
            """SELECT COUNT(*) FROM outreach_log
               WHERE channel='linkedin' AND status IN ('sent','approved')
                 AND company=?""",
            (company,),
        ).fetchone()
    return row[0] if row else 0


if __name__ == "__main__":
    init_outreach_db()
    print("Outreach tables ready in", DB_PATH)
