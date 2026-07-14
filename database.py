import sqlite3
from datetime import datetime, timezone
from config import DB_PATH, EXCEL_PATH


def _conn():
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=10000")
    return con


def _now():
    return datetime.now(timezone.utc).isoformat()


def init_db():
    with _conn() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS seen_jobs (
                job_id     TEXT PRIMARY KEY,
                source     TEXT,
                first_seen TIMESTAMP,
                title      TEXT,
                company    TEXT,
                url        TEXT
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS scored_jobs (
                job_id      TEXT PRIMARY KEY,
                score       INTEGER,
                title       TEXT,
                company     TEXT,
                url         TEXT,
                location    TEXT,
                sponsorship TEXT,
                source      TEXT,
                posted_at   TEXT,
                best_resume TEXT,
                ats_score   INTEGER,
                scored_at   TIMESTAMP,
                notified    INTEGER DEFAULT 0,
                applied     INTEGER DEFAULT 0,
                easy_apply  INTEGER DEFAULT 0
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS applied_jobs (
                job_id     TEXT PRIMARY KEY,
                applied_at TIMESTAMP,
                platform   TEXT,
                notes      TEXT
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS staffing_jobs (
                job_id      TEXT PRIMARY KEY,
                title       TEXT,
                agency      TEXT,
                url         TEXT,
                location    TEXT,
                job_type    TEXT DEFAULT '',
                posted_at   TEXT,
                first_seen  TEXT DEFAULT (datetime('now')),
                notified    INTEGER DEFAULT 0
            )
        """)
        # ── v2 Phase 1: applications table (populated from Phase 2 onward) ──
        con.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                id                 INTEGER PRIMARY KEY,
                job_id             TEXT,
                status             TEXT,
                base_resume        TEXT,
                resume_filename    TEXT,
                resume_link        TEXT,
                ats_coverage_score REAL,
                keyword_gaps       TEXT,
                essay_answers      TEXT,
                applied_at         TEXT,
                captcha_parked_at  TEXT,
                error              TEXT
            )
        """)
        # ── v2: app control state (pause/play etc.) ──
        con.execute("""
            CREATE TABLE IF NOT EXISTS app_state (
                key        TEXT PRIMARY KEY,
                value      TEXT,
                updated_at TEXT
            )
        """)
        # ── v2 Phase 1: priority employers (seeded by priority.py) ──
        con.execute("""
            CREATE TABLE IF NOT EXISTS priority_employers (
                name    TEXT,
                aliases TEXT
            )
        """)
        # ── v2 Phase 2: ghost detection + resume library ──
        con.execute("""
            CREATE TABLE IF NOT EXISTS jd_hashes (
                hash       TEXT PRIMARY KEY,
                company    TEXT,
                title_norm TEXT,
                first_seen TEXT,
                last_seen  TEXT,
                times_seen INTEGER DEFAULT 1
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS resume_library (
                id           INTEGER PRIMARY KEY,
                company_norm TEXT,
                role_family  TEXT,
                base_resume  TEXT,
                resume_json  TEXT,
                pdf_path     TEXT,
                keywords     TEXT,
                coverage     REAL,
                created_at   TEXT,
                use_count    INTEGER DEFAULT 0
            )
        """)
        # ── autofill v4: per-page orchestrator checkpoints (telemetry) ──
        con.execute("""
            CREATE TABLE IF NOT EXISTS autofill_checkpoints (
                id         INTEGER PRIMARY KEY,
                app_id     INTEGER,
                ts         TEXT,
                state      TEXT,
                platform   TEXT,
                status     TEXT,
                detail     TEXT,
                screenshot TEXT
            )
        """)
        # Migrations for existing DBs
        for col, defn in [
            ("easy_apply",       "INTEGER DEFAULT 0"),
            ("source",           "TEXT"),
            ("posted_at",        "TEXT"),
            ("best_resume",      "TEXT"),
            ("ats_score",        "INTEGER"),
            ("yoe_flag",         "TEXT DEFAULT ''"),
            ("reposted",         "INTEGER DEFAULT 0"),
            ("ats_platform",     "TEXT"),
            ("tier",             "TEXT"),
            ("flag",             "TEXT"),
            ("priority_employer","INTEGER DEFAULT 0"),
            ("ghost_score",      "INTEGER DEFAULT 0"),
            ("description",      "TEXT"),   # trimmed JD, queued jobs only
        ]:
            try:
                con.execute(f"ALTER TABLE scored_jobs ADD COLUMN {col} {defn}")
            except sqlite3.OperationalError:
                pass
        # applications table queue columns (Phase 2)
        for col, defn in [
            ("queued_at",      "TEXT"),
            ("priority",       "INTEGER DEFAULT 0"),
            ("skip_reason",    "TEXT"),
            ("outcome",        "TEXT"),
            ("outcome_at",     "TEXT"),
            ("outcome_source", "TEXT"),
            # autofill (auto-apply) columns
            ("screenshot_path",  "TEXT"),
            ("autofill_answers", "TEXT"),
            ("filled_at",        "TEXT"),
            ("submit_at",        "TEXT"),
            ("fill_attempts",    "INTEGER DEFAULT 0"),
            ("autofill_error",   "TEXT"),
            # LinkedIn apply-url cache (resolve once, reuse on later cycles)
            ("apply_url",        "TEXT"),
            ("apply_platform",   "TEXT"),
            ("resolve_attempts", "INTEGER DEFAULT 0"),
            ("resolved_at",      "TEXT"),
            # user drag-and-drop queue position ("My order" sort mode)
            ("manual_rank",      "INTEGER"),
            # autofill v3: validation gate + non-blocking submit watchdog
            ("validation_errors", "TEXT"),
            ("submit_started_at", "TEXT"),
        ]:
            try:
                con.execute(f"ALTER TABLE applications ADD COLUMN {col} {defn}")
            except sqlite3.OperationalError:
                pass
        con.commit()

        # Seed the priority-employer list (idempotent; no-op if already populated)
        try:
            from priority import seed_priority_employers
            seed_priority_employers(con)
        except Exception as e:
            _log_error(f"priority seed skipped: {e}")


def get_state(key: str, default: str = "") -> str:
    """Read a control flag (e.g. autofill_paused). Safe if table is missing."""
    with _conn() as con:
        try:
            row = con.execute(
                "SELECT value FROM app_state WHERE key=?", (key,)).fetchone()
            return row[0] if row and row[0] is not None else default
        except sqlite3.OperationalError:
            return default


def set_state(key: str, value: str):
    with _conn() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS app_state (
                key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)
        """)
        con.execute(
            "INSERT INTO app_state(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (key, value, _now()),
        )
        con.commit()


def record_checkpoint(app_id: int, state: str, status: str,
                      platform: str = "", detail: str = "",
                      screenshot: str = "") -> None:
    """Append one orchestrator state-checkpoint row (telemetry — never raises)."""
    try:
        with _conn() as con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS autofill_checkpoints (
                    id INTEGER PRIMARY KEY, app_id INTEGER, ts TEXT,
                    state TEXT, platform TEXT, status TEXT, detail TEXT,
                    screenshot TEXT)
            """)
            con.execute(
                "INSERT INTO autofill_checkpoints"
                "(app_id, ts, state, platform, status, detail, screenshot) "
                "VALUES(?,?,?,?,?,?,?)",
                (app_id, _now(), state, platform, status,
                 (detail or "")[:500], screenshot or ""))
            con.commit()
    except Exception:
        pass


def get_checkpoints(app_id: int) -> list[dict]:
    """All checkpoints for an application, oldest first (for the tracker)."""
    with _conn() as con:
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute(
                "SELECT * FROM autofill_checkpoints WHERE app_id=? ORDER BY id",
                (app_id,)).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.OperationalError:
            return []


def get_recent_checkpoints(limit: int = 30) -> list[dict]:
    """Latest checkpoints across ALL apps (activity feed), newest first,
    joined with company/title so the tracker can render a readable line."""
    with _conn() as con:
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute("""
                SELECT c.app_id, c.ts, c.state, c.platform, c.status, c.detail,
                       s.company, s.title
                FROM autofill_checkpoints c
                LEFT JOIN applications a ON a.id = c.app_id
                LEFT JOIN scored_jobs s ON s.job_id = a.job_id
                ORDER BY c.id DESC LIMIT ?
            """, (limit,)).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.OperationalError:
            return []


def get_active_job() -> dict | None:
    """The app currently being worked (tailoring/filling/submitting), with its
    latest checkpoint — powers the tracker's NOW panel. None when idle."""
    with _conn() as con:
        con.row_factory = sqlite3.Row
        try:
            row = con.execute("""
                SELECT a.id AS app_id, a.status, s.company, s.title
                FROM applications a JOIN scored_jobs s ON s.job_id = a.job_id
                WHERE a.status IN ('tailoring','filling','submitting')
                ORDER BY a.id DESC LIMIT 1
            """).fetchone()
            if not row:
                return None
            out = dict(row)
            ck = con.execute(
                "SELECT state, status, detail, ts FROM autofill_checkpoints "
                "WHERE app_id=? ORDER BY id DESC LIMIT 1",
                (out["app_id"],)).fetchone()
            out["checkpoint"] = dict(ck) if ck else None
            return out
        except sqlite3.OperationalError:
            return None


def status_counts() -> dict:
    """Counts per application status + submitted-today (summary bar)."""
    with _conn() as con:
        counts: dict = {}
        try:
            for status, n in con.execute(
                    "SELECT status, COUNT(*) FROM applications GROUP BY status"):
                counts[status] = n
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            row = con.execute(
                "SELECT COUNT(*) FROM applications "
                "WHERE status='submitted' AND substr(submit_at,1,10)=?",
                (today,)).fetchone()
            counts["submitted_today"] = row[0] if row else 0
        except sqlite3.OperationalError:
            pass
        return counts


def clear_checkpoints(app_id: int) -> None:
    """Drop prior checkpoints for a fresh run (keeps the table small)."""
    try:
        with _conn() as con:
            con.execute("DELETE FROM autofill_checkpoints WHERE app_id=?",
                        (app_id,))
            con.commit()
    except Exception:
        pass


def reset_stuck_autofill_jobs():
    """Revert jobs left mid-run when autofill was killed (tailoring/filling).

    Also restores `submitting` rows stuck >20 min back to filled_review so a
    killed Approve & Submit child does not leave the queue wedged.
    """
    with _conn() as con:
        con.execute(
            "UPDATE applications SET status='queued' WHERE status='tailoring'")
        con.execute(
            "UPDATE applications SET status='ready' WHERE status='filling'")
        # submitting watchdog: ISO timestamps compare lexicographically
        try:
            from datetime import timedelta
            cutoff = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
            con.execute(
                """UPDATE applications SET status='filled_review',
                       submit_started_at=NULL
                     WHERE status='submitting'
                       AND submit_started_at IS NOT NULL
                       AND submit_started_at < ?""",
                (cutoff,),
            )
        except sqlite3.OperationalError:
            pass
        con.commit()


def is_seen(job_id: str) -> bool:
    with _conn() as con:
        return con.execute(
            "SELECT 1 FROM seen_jobs WHERE job_id=?", (job_id,)
        ).fetchone() is not None


def mark_seen(job_id: str, source: str, title: str, company: str, url: str):
    with _conn() as con:
        con.execute(
            "INSERT OR IGNORE INTO seen_jobs "
            "(job_id, source, first_seen, title, company, url) VALUES (?,?,?,?,?,?)",
            (job_id, source, _now(), title, company, url),
        )
        con.commit()


def get_first_seen(job_id: str) -> str | None:
    with _conn() as con:
        row = con.execute(
            "SELECT first_seen FROM seen_jobs WHERE job_id=?", (job_id,)
        ).fetchone()
    return row[0] if row else None


def save_scored_job(job_id: str, score: int, title: str, company: str, url: str,
                    location: str, sponsorship: str, source: str = "",
                    posted_at: str | None = None, best_resume: str = "",
                    ats_score: int = 0, easy_apply: int = 0, yoe_flag: str = "",
                    reposted: int = 0, tier: str | None = None,
                    flag: str | None = None, priority_employer: int = 0,
                    ats_platform: str | None = None, ghost_score: int = 0,
                    description: str | None = None):
    with _conn() as con:
        # UPSERT: insert with notified=0 for new jobs.
        # ON CONFLICT: update all fields EXCEPT notified — preserves notified=1
        # so already-emailed jobs are never re-sent even if the DB is rebuilt.
        con.execute(
            """INSERT INTO scored_jobs
               (job_id, score, title, company, url, location, sponsorship,
                source, posted_at, best_resume, ats_score,
                scored_at, notified, applied, easy_apply, yoe_flag, reposted,
                tier, flag, priority_employer, ats_platform, ghost_score,
                description)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,0,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(job_id) DO UPDATE SET
                 score=excluded.score, title=excluded.title,
                 company=excluded.company, url=excluded.url,
                 location=excluded.location, sponsorship=excluded.sponsorship,
                 source=excluded.source, posted_at=excluded.posted_at,
                 best_resume=excluded.best_resume, ats_score=excluded.ats_score,
                 scored_at=excluded.scored_at, easy_apply=excluded.easy_apply,
                 yoe_flag=excluded.yoe_flag, reposted=excluded.reposted,
                 tier=excluded.tier, flag=excluded.flag,
                 priority_employer=excluded.priority_employer,
                 ats_platform=excluded.ats_platform,
                 ghost_score=excluded.ghost_score,
                 description=excluded.description""",
            (job_id, score, title, company, url, location, sponsorship,
             source, posted_at, best_resume, ats_score, _now(), easy_apply,
             yoe_flag, reposted, tier, flag, priority_employer, ats_platform,
             ghost_score, description),
        )
        con.commit()


def mark_notified(job_id: str):
    with _conn() as con:
        con.execute("UPDATE scored_jobs SET notified=1 WHERE job_id=?", (job_id,))
        con.commit()


def mark_applied(job_id: str, platform: str, notes: str):
    with _conn() as con:
        con.execute(
            "INSERT OR REPLACE INTO applied_jobs "
            "(job_id, applied_at, platform, notes) VALUES (?,?,?,?)",
            (job_id, _now(), platform, notes),
        )
        con.execute("UPDATE scored_jobs SET applied=1 WHERE job_id=?", (job_id,))
        con.commit()
    _sync_excel()


def get_unnotified_scored_jobs() -> list:
    with _conn() as con:
        # Flagged jobs (no_sponsor/senior/low_fit) are surfaced in the digest's
        # flagged-summary section only — never in the main alert list.
        rows = con.execute(
            """SELECT job_id, score, title, company, url, location, sponsorship,
                      source, posted_at, best_resume, ats_score, easy_apply,
                      yoe_flag, reposted, tier, priority_employer
               FROM scored_jobs
               WHERE notified=0 AND (flag IS NULL OR flag='')
               ORDER BY score DESC"""
        ).fetchall()
    return [
        {
            "job_id": r[0], "score": r[1], "title": r[2], "company": r[3],
            "url": r[4], "location": r[5], "sponsorship": r[6],
            "source": r[7], "posted_at": r[8], "best_resume": r[9],
            "ats_score": r[10], "easy_apply": r[11], "yoe_flag": r[12] or "",
            "reposted": r[13] or 0, "tier": r[14] or "",
            "priority_employer": r[15] or 0,
        }
        for r in rows
    ]


# History-tab sort options → SQL (validated keys; never interpolate user text)
_HISTORY_ORDERS = {
    "newest_found": "sj.scored_at DESC",
    "score": "sj.score DESC",
    "posted": "sj.posted_at DESC, sj.scored_at DESC",
}


def get_all_scored_jobs(status: str | None = None, tier: str | None = None,
                        flag: str | None = None,
                        priority_only: bool = False,
                        search: str | None = None,
                        order_by: str = "score",
                        limit: int | None = None) -> list:
    """All scored jobs joined with their application row (for the tracker UI).

    `status` filters on applications.status; `tier`/`flag` filter scored_jobs.
    A `flag` of "none" selects rows with no flag set. `search` matches
    title/company (case-insensitive substring). `order_by` is one of
    _HISTORY_ORDERS keys ('newest_found' | 'score' | 'posted').
    """
    where, params = [], []
    if tier:
        where.append("sj.tier = ?"); params.append(tier)
    if flag == "none":
        where.append("(sj.flag IS NULL OR sj.flag = '')")
    elif flag:
        where.append("sj.flag = ?"); params.append(flag)
    if priority_only:
        where.append("sj.priority_employer = 1")
    if status:
        where.append("app.status = ?"); params.append(status)
    if search:
        where.append("(sj.title LIKE ? OR sj.company LIKE ?)")
        like = f"%{search.strip()}%"
        params.extend([like, like])
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    order = _HISTORY_ORDERS.get(order_by, _HISTORY_ORDERS["score"])
    lim = f" LIMIT {int(limit)}" if limit else ""
    with _conn() as con:
        rows = con.execute(
            f"""SELECT sj.job_id, sj.title, sj.company, sj.url, sj.score,
                       sj.sponsorship, sj.location, sj.source, sj.posted_at,
                       sj.best_resume, sj.ats_score, sj.tier, sj.flag,
                       sj.priority_employer, sj.ats_platform, sj.applied,
                       sj.notified, sj.scored_at,
                       app.status, app.resume_link, app.ats_coverage_score,
                       app.id AS app_id, app.resume_filename, app.skip_reason
                FROM scored_jobs sj
                LEFT JOIN applications app ON sj.job_id = app.job_id
                {clause}
                ORDER BY {order}{lim}""",
            params,
        ).fetchall()
    cols = ["job_id", "title", "company", "url", "score", "sponsorship",
            "location", "source", "posted_at", "best_resume", "ats_score",
            "tier", "flag", "priority_employer", "ats_platform", "applied",
            "notified", "scored_at", "status", "resume_link",
            "ats_coverage_score", "app_id", "resume_filename", "skip_reason"]
    return [dict(zip(cols, r)) for r in rows]


def get_flagged_jobs(since_hours: int = 24) -> list:
    """Recently flagged jobs (no_sponsor/senior/low_fit) for the digest summary."""
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=since_hours)).isoformat()
    with _conn() as con:
        rows = con.execute(
            """SELECT job_id, title, company, url, flag, location, source, posted_at
               FROM scored_jobs
               WHERE flag IS NOT NULL AND flag != '' AND scored_at >= ?
               ORDER BY flag, company""",
            (cutoff,),
        ).fetchall()
    cols = ["job_id", "title", "company", "url", "flag", "location",
            "source", "posted_at"]
    return [dict(zip(cols, r)) for r in rows]


# ─────────────────────────────────────────────────────────────────────────────
# v2 Phase 2: application queue (spec §1 status machine)
# ─────────────────────────────────────────────────────────────────────────────
def enqueue_application(job_id: str, priority: int = 0) -> int | None:
    """Insert a queued application for job_id. Skips if one already exists.

    Returns the application row id, or None if already queued.
    """
    with _conn() as con:
        existing = con.execute(
            "SELECT id FROM applications WHERE job_id=?", (job_id,)
        ).fetchone()
        if existing:
            return None
        cur = con.execute(
            """INSERT INTO applications (job_id, status, queued_at, priority)
               VALUES (?, 'queued', ?, ?)""",
            (job_id, _now(), priority),
        )
        con.commit()
        return cur.lastrowid


_QUEUE_COLS = [
    "app_id", "job_id", "status", "priority", "queued_at",
    "resume_link", "resume_filename", "ats_coverage_score",
    "base_resume", "skip_reason", "title", "company", "url", "score",
    "tier", "sponsorship", "location", "source", "posted_at",
    "priority_employer", "ghost_score", "description",
    "suggested_resume", "ats_score", "screenshot_path",
    "autofill_answers", "ats_platform", "apply_url", "apply_platform",
    "resolve_attempts", "manual_rank", "validation_errors",
    "autofill_error",
]

_QUEUE_SELECT = """
    SELECT app.id, app.job_id, app.status, app.priority, app.queued_at,
           app.resume_link, app.resume_filename, app.ats_coverage_score,
           app.base_resume, app.skip_reason,
           sj.title, sj.company, sj.url, sj.score, sj.tier,
           sj.sponsorship, sj.location, sj.source, sj.posted_at,
           sj.priority_employer, sj.ghost_score, {description_col},
           sj.best_resume AS suggested_resume, sj.ats_score,
           app.screenshot_path, {answers_col}, sj.ats_platform,
           app.apply_url, app.apply_platform, app.resolve_attempts,
           app.manual_rank, app.validation_errors, app.autofill_error
    FROM applications app
    JOIN scored_jobs sj ON app.job_id = sj.job_id
    WHERE app.status IN ({marks})
    ORDER BY app.priority DESC, app.queued_at ASC
"""


def get_queue(statuses: tuple = ("queued", "needs_rewrite", "tailoring", "ready"),
              *, light: bool = False) -> list:
    """Live queue joined with job details, highest priority first.

    light=True omits heavy blobs (description, autofill_answers) for the tracker UI.
    Column order MUST match SELECT order — has_* flags replace those blobs in-place.
    """
    marks = ",".join("?" * len(statuses))
    if light:
        # Keep SELECT positions identical to full query so zip(cols, row) stays aligned.
        description_col = (
            "CASE WHEN sj.description IS NOT NULL AND length(sj.description) > 20 "
            "THEN 1 ELSE 0 END"
        )
        answers_col = (
            "CASE WHEN app.autofill_answers IS NOT NULL "
            "AND length(app.autofill_answers) > 4 "
            "THEN 1 ELSE 0 END"
        )
        cols = [
            "app_id", "job_id", "status", "priority", "queued_at",
            "resume_link", "resume_filename", "ats_coverage_score",
            "base_resume", "skip_reason", "title", "company", "url", "score",
            "tier", "sponsorship", "location", "source", "posted_at",
            "priority_employer", "ghost_score", "has_description",
            "suggested_resume", "ats_score", "screenshot_path",
            "has_answers", "ats_platform", "apply_url", "apply_platform",
            "resolve_attempts", "manual_rank", "validation_errors",
            "autofill_error",
        ]
    else:
        description_col = "sj.description"
        answers_col = "app.autofill_answers"
        cols = list(_QUEUE_COLS)
    with _conn() as con:
        rows = con.execute(
            _QUEUE_SELECT.format(
                description_col=description_col,
                answers_col=answers_col,
                marks=marks,
            ),
            statuses,
        ).fetchall()
    return [dict(zip(cols, r)) for r in rows]


def get_queue_card_detail(app_id: int) -> dict:
    """Fetch heavy per-card fields on demand (JD text, stored answers)."""
    with _conn() as con:
        row = con.execute(
            """SELECT sj.description, app.autofill_answers
               FROM applications app
               JOIN scored_jobs sj ON app.job_id = sj.job_id
               WHERE app.id=?""",
            (app_id,),
        ).fetchone()
    if not row:
        return {}
    return {"description": row[0], "autofill_answers": row[1]}


def set_application_status(app_id: int, status: str, error: str | None = None):
    with _conn() as con:
        con.execute(
            "UPDATE applications SET status=?, error=COALESCE(?, error) WHERE id=?",
            (status, error, app_id),
        )
        con.commit()


def set_resolved_apply(app_id: int, url: str, platform: str):
    """Persist a successful LinkedIn → ATS resolution for reuse on later cycles."""
    with _conn() as con:
        con.execute(
            """UPDATE applications SET apply_url=?, apply_platform=?,
               resolved_at=? WHERE id=?""",
            (url, platform, _now(), app_id),
        )
        con.commit()


def clear_resolved_apply(app_id: int):
    """Drop a cached apply-URL resolution (stale/poisoned) so the next cycle
    re-resolves it from the source posting."""
    with _conn() as con:
        con.execute(
            """UPDATE applications SET apply_url=NULL, apply_platform=NULL,
               resolved_at=NULL, resolve_attempts=0 WHERE id=?""",
            (app_id,),
        )
        con.commit()


def repair_poisoned_apply_cache() -> dict:
    """One-time repair after the resolver bug that scanned the wrong page
    (it read the Apply CTA off the LinkedIn feed instead of the job posting,
    so many jobs cached the same unrelated ad URL — e.g. a Fidelity careers
    ad — and their 'filled_review' screenshots show that page, not the job's
    ATS form). Clears three classes of damage, idempotently:

    1. cached apply_url still on linkedin.com (never a fillable destination);
    2. one identical apply_url cached for applications at *different*
       companies (feed-ad cross-contamination);
    3. filled_review rows whose stored answers contain no actually filled
       field (the fill ran against the wrong page) → back to ready.

    Also requeues LinkedIn jobs burned to manual_apply by failed resolves.
    """
    import json as _json
    stats = {"cache_cleared": 0, "reviews_reset": 0, "manual_requeued": 0}
    with _conn() as con:
        poisoned = {r[0] for r in con.execute(
            "SELECT id FROM applications WHERE apply_url LIKE '%linkedin.com%'"
        ).fetchall()}
        # same resolved URL for 2+ different companies = contamination
        dup_urls = [r[0] for r in con.execute(
            """SELECT a.apply_url FROM applications a
               JOIN scored_jobs s ON a.job_id = s.job_id
               WHERE a.apply_url IS NOT NULL AND a.apply_url != ''
               GROUP BY a.apply_url
               HAVING COUNT(DISTINCT s.company) > 1""").fetchall()]
        if dup_urls:
            marks = ",".join("?" * len(dup_urls))
            poisoned |= {r[0] for r in con.execute(
                f"SELECT id FROM applications WHERE apply_url IN ({marks})",
                dup_urls).fetchall()}
        # reviews that filled nothing are bogus regardless of URL
        empty_reviews = set()
        for aid, raw in con.execute(
                "SELECT id, autofill_answers FROM applications "
                "WHERE status='filled_review'").fetchall():
            try:
                data = _json.loads(raw) if raw else {}
            except Exception:
                data = {}
            if not any(k != "_unanswered" for k in data):
                empty_reviews.add(aid)

        reset_ids = poisoned | empty_reviews
        if reset_ids:
            marks = ",".join("?" * len(reset_ids))
            ids = list(reset_ids)
            cur = con.execute(
                f"""UPDATE applications SET status='ready',
                       autofill_answers=NULL, screenshot_path=NULL
                    WHERE id IN ({marks}) AND status='filled_review'""",
                ids)
            stats["reviews_reset"] = cur.rowcount
            cur = con.execute(
                f"""UPDATE applications SET apply_url=NULL, apply_platform=NULL,
                       resolved_at=NULL, resolve_attempts=0
                    WHERE id IN ({marks}) AND apply_url IS NOT NULL""",
                ids)
            stats["cache_cleared"] = cur.rowcount
        cur = con.execute(
            """UPDATE applications SET resolve_attempts=0,
                   status=CASE WHEN resume_filename IS NOT NULL
                                    AND resume_filename != ''
                               THEN 'ready' ELSE 'queued' END
               WHERE status='manual_apply' AND resolve_attempts > 0
                 AND job_id IN (SELECT job_id FROM scored_jobs
                                WHERE url LIKE '%linkedin.com%')""")
        stats["manual_requeued"] = cur.rowcount
        con.commit()
    return stats


def bump_resolve_attempt(app_id: int) -> int:
    """Increment LinkedIn resolution failure counter; return new count."""
    with _conn() as con:
        con.execute(
            "UPDATE applications SET resolve_attempts=resolve_attempts+1 WHERE id=?",
            (app_id,),
        )
        row = con.execute(
            "SELECT resolve_attempts FROM applications WHERE id=?", (app_id,)
        ).fetchone()
        con.commit()
    return row[0] if row else 0


def set_manual_order(app_ids: list[int]):
    """Persist the user's drag-and-drop queue order: rank = list position.
    Rows not in the list keep (or lack) their previous rank and sort after."""
    with _conn() as con:
        for rank, app_id in enumerate(app_ids, start=1):
            con.execute("UPDATE applications SET manual_rank=? WHERE id=?",
                        (rank, app_id))
        con.commit()


# statuses a "Clear queue" sweep may touch — in-flight tailoring/filling rows
# are left alone (the worker owns them until it finishes or is stopped)
CLEARABLE_STATUSES = ("queued", "ready", "needs_rewrite", "manual_apply",
                      "fill_failed", "filled_review", "captcha_parked",
                      "needs_attention")


def clear_queue(reason: str = "queue cleared") -> int:
    """Bulk-skip every waiting job in the queue. Recoverable: rows keep their
    data and can be requeued from the History tab. Returns rows cleared."""
    marks = ",".join("?" * len(CLEARABLE_STATUSES))
    with _conn() as con:
        cur = con.execute(
            f"""UPDATE applications SET status='skipped', skip_reason=?
                WHERE status IN ({marks})""",
            (reason, *CLEARABLE_STATUSES),
        )
        con.commit()
        return cur.rowcount


def skip_application(app_id: int, reason: str = ""):
    """One-press user veto from the tracker. Workers never touch skipped rows."""
    with _conn() as con:
        con.execute(
            "UPDATE applications SET status='skipped', skip_reason=? WHERE id=?",
            (reason, app_id),
        )
        con.commit()


def set_outcome(app_id: int, outcome: str, source: str = "manual"):
    with _conn() as con:
        con.execute(
            "UPDATE applications SET outcome=?, outcome_at=?, outcome_source=? WHERE id=?",
            (outcome, _now(), source, app_id),
        )
        con.commit()


def set_job_description(job_id: str, description: str):
    """Persist a (trimmed) JD onto a scored job — used to enrich LinkedIn rows.
    6000 chars keeps responsibilities AND qualifications (1500 used to cut the
    JD off inside the 'about the company' intro)."""
    with _conn() as con:
        con.execute("UPDATE scored_jobs SET description=? WHERE job_id=?",
                    ((description or "")[:6000], job_id))
        con.commit()


def get_application(app_id: int) -> dict | None:
    """Full application row joined with its scored job (JD text, title, etc.).

    Used by tailor.py — scored_jobs.description holds the trimmed JD for queued
    jobs; that is the tailoring input.
    """
    with _conn() as con:
        row = con.execute(
            """SELECT app.id, app.job_id, app.status, app.base_resume,
                      app.resume_filename, app.resume_link, app.ats_coverage_score,
                      app.keyword_gaps, sj.title, sj.company, sj.url,
                      sj.description, sj.location, sj.source,
                      app.autofill_answers, app.screenshot_path, sj.ats_platform,
                      app.apply_url, app.apply_platform, app.resolve_attempts
               FROM applications app
               JOIN scored_jobs sj ON app.job_id = sj.job_id
               WHERE app.id=?""",
            (app_id,),
        ).fetchone()
    if not row:
        return None
    cols = ["app_id", "job_id", "status", "base_resume", "resume_filename",
            "resume_link", "ats_coverage_score", "keyword_gaps", "title",
            "company", "url", "description", "location", "source",
            "autofill_answers", "screenshot_path", "ats_platform",
            "apply_url", "apply_platform", "resolve_attempts"]
    return dict(zip(cols, row))


def get_applications_by_status(status: str) -> list:
    """All applications in a given status, highest priority first (for schedulers)."""
    with _conn() as con:
        rows = con.execute(
            "SELECT id FROM applications WHERE status=? ORDER BY priority DESC, queued_at ASC",
            (status,),
        ).fetchall()
    return [r[0] for r in rows]


def update_application_tailoring(app_id: int, *, status: str,
                                 resume_filename: str | None = None,
                                 resume_link: str | None = None,
                                 base_resume: str | None = None,
                                 ats_coverage_score: float | None = None,
                                 keyword_gaps: str | None = None,
                                 error: str | None = None):
    """Write tailoring results back to an application row (COALESCE keeps old vals)."""
    with _conn() as con:
        con.execute(
            """UPDATE applications SET
                 status=?,
                 resume_filename=COALESCE(?, resume_filename),
                 resume_link=COALESCE(?, resume_link),
                 base_resume=COALESCE(?, base_resume),
                 ats_coverage_score=COALESCE(?, ats_coverage_score),
                 keyword_gaps=COALESCE(?, keyword_gaps),
                 error=COALESCE(?, error)
               WHERE id=?""",
            (status, resume_filename, resume_link, base_resume,
             ats_coverage_score, keyword_gaps, error, app_id),
        )
        con.commit()


# ── Autofill (auto-apply) status machine ────────────────────────────────────
# ready → filling → filled_review → submitting → submitted
# side states: fill_failed, captcha_parked, manual_apply, skipped
def set_fill_result(app_id: int, screenshot_path: str, answers_json: str):
    """Filler finished without submitting: park at filled_review for approval."""
    with _conn() as con:
        con.execute(
            """UPDATE applications SET status='filled_review',
                 screenshot_path=?, autofill_answers=?, filled_at=?,
                 fill_attempts=fill_attempts+1
               WHERE id=?""",
            (screenshot_path, answers_json, _now(), app_id),
        )
        con.commit()


def update_autofill_answers(app_id: int, answers_json: str):
    """User-edited answers from the tracker (pre-submit overrides)."""
    with _conn() as con:
        con.execute(
            "UPDATE applications SET autofill_answers=? WHERE id=?",
            (answers_json, app_id),
        )
        con.commit()


def mark_submitted(app_id: int):
    with _conn() as con:
        con.execute(
            """UPDATE applications SET status='submitted',
                 applied_at=COALESCE(applied_at, ?), submit_at=?,
                 submit_started_at=NULL WHERE id=?""",
            (_now(), _now(), app_id),
        )
        con.execute(
            """UPDATE scored_jobs SET applied=1 WHERE job_id=
                 (SELECT job_id FROM applications WHERE id=?)""",
            (app_id,),
        )
        con.commit()


def mark_fill_failed(app_id: int, err: str):
    with _conn() as con:
        con.execute(
            """UPDATE applications SET status='fill_failed',
                 autofill_error=?, fill_attempts=fill_attempts+1 WHERE id=?""",
            ((err or "")[:500], app_id),
        )
        con.commit()


def mark_needs_attention(app_id: int, errors_json: str,
                         screenshot: str | None = None,
                         error: str = ""):
    """Park for human fix: validation failed or replay could not place answers."""
    with _conn() as con:
        con.execute(
            """UPDATE applications SET status='needs_attention',
                 validation_errors=?,
                 autofill_error=?,
                 screenshot_path=COALESCE(?, screenshot_path),
                 submit_started_at=NULL
               WHERE id=?""",
            (errors_json, (error or "")[:500] or None, screenshot, app_id),
        )
        con.commit()


def set_submit_started(app_id: int):
    with _conn() as con:
        con.execute(
            """UPDATE applications SET status='submitting',
                 submit_started_at=? WHERE id=?""",
            (_now(), app_id),
        )
        con.commit()


def clear_submit_started(app_id: int):
    with _conn() as con:
        con.execute(
            "UPDATE applications SET submit_started_at=NULL WHERE id=?",
            (app_id,),
        )
        con.commit()


def mark_filled_review_after_attention(app_id: int, answers_json: str):
    """User fixed parked/validation issues — back to review gate."""
    with _conn() as con:
        con.execute(
            """UPDATE applications SET status='filled_review',
                 validation_errors=NULL, autofill_error=NULL,
                 autofill_answers=?, submit_started_at=NULL
               WHERE id=?""",
            (answers_json, app_id),
        )
        con.commit()


def queue_position(app_id: int, statuses: tuple) -> tuple[int | None, int]:
    """Return (1-based position, total) for an app in the live queue order."""
    from queue_order import DEFAULT_SORT, SORT_STATE_KEY, sort_queue
    rows = get_queue(statuses, light=True)
    mode = get_state(SORT_STATE_KEY, DEFAULT_SORT) or DEFAULT_SORT
    ordered = sort_queue(rows, mode)
    total = len(ordered)
    for i, r in enumerate(ordered, start=1):
        if r.get("app_id") == app_id:
            return i, total
    return None, total


def mark_captcha_parked(app_id: int, screenshot_path: str | None = None):
    with _conn() as con:
        con.execute(
            """UPDATE applications SET status='captcha_parked',
                 captcha_parked_at=?,
                 screenshot_path=COALESCE(?, screenshot_path)
               WHERE id=?""",
            (_now(), screenshot_path, app_id),
        )
        con.commit()


def count_fills_today() -> int:
    """Applications filled or submitted today (UTC) — the DAILY_APPLY_CAP meter."""
    today = datetime.now(timezone.utc).date().isoformat()
    with _conn() as con:
        return con.execute(
            """SELECT COUNT(*) FROM applications
               WHERE (filled_at LIKE ? || '%') OR (submit_at LIKE ? || '%')""",
            (today, today),
        ).fetchone()[0]


def count_clean_approvals(platform: str) -> int:
    """Autofilled apps on this platform the user approved through to submitted.

    The review-batch gate: auto-submit stays off until this reaches
    REVIEW_BATCH_MIN and the user flips the AUTO_SUBMIT_* flag.
    """
    with _conn() as con:
        return con.execute(
            """SELECT COUNT(*) FROM applications app
               JOIN scored_jobs sj ON app.job_id = sj.job_id
               WHERE app.status='submitted'
                 AND app.autofill_answers IS NOT NULL
                 AND sj.ats_platform=?""",
            (platform,),
        ).fetchone()[0]


# ── Resume library ("train once, reuse") ─────────────────────────────────────
def library_lookup(company_norm: str, role_family: str) -> dict | None:
    """Exact (company, role_family) cached resume — the 0-token reuse path."""
    with _conn() as con:
        row = con.execute(
            """SELECT id, company_norm, role_family, base_resume, resume_json,
                      pdf_path, keywords, coverage, use_count
               FROM resume_library
               WHERE company_norm=? AND role_family=?
               ORDER BY coverage DESC, use_count DESC LIMIT 1""",
            (company_norm, role_family),
        ).fetchone()
    return _library_row(row)


def library_best_for_family(role_family: str) -> dict | None:
    """Best cached resume for a role family (any company) — the micro-diff seed."""
    with _conn() as con:
        row = con.execute(
            """SELECT id, company_norm, role_family, base_resume, resume_json,
                      pdf_path, keywords, coverage, use_count
               FROM resume_library
               WHERE role_family=?
               ORDER BY coverage DESC, use_count DESC LIMIT 1""",
            (role_family,),
        ).fetchone()
    return _library_row(row)


def _library_row(row) -> dict | None:
    if not row:
        return None
    cols = ["id", "company_norm", "role_family", "base_resume", "resume_json",
            "pdf_path", "keywords", "coverage", "use_count"]
    return dict(zip(cols, row))


def library_save(company_norm: str, role_family: str, base_resume: str,
                 resume_json: str, pdf_path: str, keywords: str,
                 coverage: float) -> int:
    with _conn() as con:
        cur = con.execute(
            """INSERT INTO resume_library
               (company_norm, role_family, base_resume, resume_json, pdf_path,
                keywords, coverage, created_at, use_count)
               VALUES (?,?,?,?,?,?,?,?,1)""",
            (company_norm, role_family, base_resume, resume_json, pdf_path,
             keywords, coverage, _now()),
        )
        con.commit()
        return cur.lastrowid


def library_bump_use(lib_id: int):
    with _conn() as con:
        con.execute(
            "UPDATE resume_library SET use_count=use_count+1 WHERE id=?", (lib_id,)
        )
        con.commit()


def match_outcome_by_company(company: str, outcome: str, source: str) -> int:
    """W7: attach an auto-detected outcome to the most recent submitted app for a company.

    Only touches rows without an outcome yet. Returns the number updated (0 or 1).
    """
    with _conn() as con:
        row = con.execute(
            """SELECT app.id FROM applications app
               JOIN scored_jobs sj ON app.job_id = sj.job_id
               WHERE LOWER(sj.company)=? AND app.status='submitted'
                 AND (app.outcome IS NULL OR app.outcome='')
               ORDER BY app.applied_at DESC LIMIT 1""",
            (company.lower().strip(),),
        ).fetchone()
        if not row:
            return 0
        con.execute(
            "UPDATE applications SET outcome=?, outcome_at=?, outcome_source=? WHERE id=?",
            (outcome, _now(), source, row[0]),
        )
        con.commit()
    return 1


def get_applied_applications() -> list:
    """Submitted/finished apps with resume link + outcome, newest first (Applied tab)."""
    with _conn() as con:
        rows = con.execute(
            """SELECT app.id, app.job_id, app.status, app.resume_link,
                      app.resume_filename, app.base_resume, app.ats_coverage_score,
                      app.applied_at, app.outcome, app.outcome_at,
                      sj.title, sj.company, sj.url, sj.tier, sj.source
               FROM applications app
               JOIN scored_jobs sj ON app.job_id = sj.job_id
               WHERE app.status IN ('ready','submitted') OR app.outcome IS NOT NULL
               ORDER BY COALESCE(app.applied_at, app.queued_at) DESC"""
        ).fetchall()
    cols = ["app_id", "job_id", "status", "resume_link", "resume_filename",
            "base_resume", "ats_coverage_score", "applied_at", "outcome",
            "outcome_at", "title", "company", "url", "tier", "source"]
    return [dict(zip(cols, r)) for r in rows]


def get_outcomes_for_stats() -> list:
    """W7 read side: submitted/finished apps with their base resume, source, coverage."""
    with _conn() as con:
        rows = con.execute(
            """SELECT app.base_resume, sj.source, app.ats_coverage_score,
                      app.outcome, app.skip_reason, app.status
               FROM applications app
               JOIN scored_jobs sj ON app.job_id = sj.job_id"""
        ).fetchall()
    cols = ["base_resume", "source", "ats_coverage_score", "outcome",
            "skip_reason", "status"]
    return [dict(zip(cols, r)) for r in rows]


def prune_old_scored_jobs(days: int = 30, dry_run: bool = False) -> int:
    """Think-smart storage: drop never-queued, unflagged, low-score history.

    Keeps: anything with an applications row, flagged rows (audit), applied
    rows, and score >= 70. seen_jobs is never touched (dedup-critical).
    Returns the number of rows deleted (or that would be, if dry_run).
    """
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    where = """scored_at < ?
               AND (flag IS NULL OR flag = '')
               AND applied = 0
               AND score < 70
               AND job_id NOT IN (SELECT job_id FROM applications)"""
    with _conn() as con:
        if dry_run:
            n = con.execute(
                f"SELECT COUNT(*) FROM scored_jobs WHERE {where}", (cutoff,)
            ).fetchone()[0]
        else:
            cur = con.execute(
                f"DELETE FROM scored_jobs WHERE {where}", (cutoff,)
            )
            n = cur.rowcount
            con.commit()
    return n


def _sync_excel():
    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill, Alignment
        from openpyxl.utils import get_column_letter

        with _conn() as con:
            rows = con.execute("""
                SELECT sj.job_id, sj.title, sj.company, sj.url, sj.score,
                       sj.sponsorship, sj.location, sj.source, sj.posted_at,
                       sj.best_resume, sj.ats_score, sj.easy_apply,
                       sj.applied, aj.applied_at, aj.platform, aj.notes
                FROM scored_jobs sj
                LEFT JOIN applied_jobs aj ON sj.job_id = aj.job_id
                ORDER BY sj.score DESC
            """).fetchall()

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Job Applications"

        headers = [
            "Job ID", "Title", "Company", "URL", "Score", "Sponsorship",
            "Location", "Source", "Posted Date", "Best Resume", "ATS %",
            "Easy Apply", "Applied", "Applied At", "Platform", "Notes",
        ]
        header_fill = PatternFill("solid", fgColor="1F4E79")
        header_font = Font(color="FFFFFF", bold=True)

        for col, h in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=h)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")

        for row_idx, row in enumerate(rows, 2):
            for col_idx, val in enumerate(row, 1):
                ws.cell(row=row_idx, column=col_idx, value=val)
            score = row[4]
            color = "00B050" if score >= 90 else ("FF8C00" if score >= 80 else "000000")
            ws.cell(row=row_idx, column=5).font = Font(color=color, bold=True)

        col_widths = [15, 35, 22, 50, 7, 13, 22, 14, 20, 28, 7, 10, 8, 20, 14, 30]
        for i, w in enumerate(col_widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w

        wb.save(EXCEL_PATH)
    except Exception as e:
        _log_error(f"Excel sync failed: {e}")


def is_seen_staffing(job_id: str) -> bool:
    with _conn() as con:
        return con.execute(
            "SELECT 1 FROM staffing_jobs WHERE job_id=?", (job_id,)
        ).fetchone() is not None


def save_staffing_job(job: dict):
    with _conn() as con:
        con.execute(
            """INSERT OR IGNORE INTO staffing_jobs
               (job_id, title, agency, url, location, job_type, posted_at)
               VALUES (?,?,?,?,?,?,?)""",
            (job["job_id"], job["title"], job["agency"], job["url"],
             job.get("location", ""), job.get("job_type", ""), job.get("posted_at")),
        )
        con.commit()


def get_unnotified_staffing_jobs() -> list:
    with _conn() as con:
        rows = con.execute(
            """SELECT job_id, title, agency, url, location, job_type, posted_at
               FROM staffing_jobs WHERE notified=0
               ORDER BY agency, CASE WHEN posted_at IS NULL THEN 1 ELSE 0 END, posted_at DESC"""
        ).fetchall()
    return [
        {
            "job_id": r[0], "title": r[1], "agency": r[2], "url": r[3],
            "location": r[4], "job_type": r[5] or "", "posted_at": r[6],
        }
        for r in rows
    ]


def mark_staffing_notified(job_ids: list):
    if not job_ids:
        return
    with _conn() as con:
        con.executemany(
            "UPDATE staffing_jobs SET notified=1 WHERE job_id=?",
            [(jid,) for jid in job_ids],
        )
        con.commit()


def rebuild_excel():
    _sync_excel()


def _log_error(msg: str):
    from config import ERROR_LOG
    with open(ERROR_LOG, "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now(timezone.utc).isoformat()}] database.py: {msg}\n")
