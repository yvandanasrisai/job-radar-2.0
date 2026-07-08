"""Priority-employer matching for JobRadar v2 (spec §9).

Seeds the `priority_employers` table from priority_employers.json and offers a
fuzzy `is_priority_employer()` check used by the pipeline (tier routing) and by
filters.py (staffing-block bypass for direct postings from sponsor-list firms
like Cognizant/Infosys/TCS/Wipro).

Deterministic, 0 LLM tokens.
"""
import json
import os
import re
import sqlite3

from rapidfuzz import fuzz

_SEED_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "priority_employers.json")
_MATCH_THRESHOLD = 90        # rapidfuzz token_set_ratio cutoff (spec §2)

# In-memory cache: list of (canonical_name, [name + aliases lowercased])
_cache: list[tuple[str, list[str]]] | None = None

# Strip common corporate suffixes so "Amazon.com Services LLC" ~ "Amazon".
_SUFFIX_RE = re.compile(
    r'\b(?:inc|incorporated|llc|l\.?l\.?c|ltd|limited|corp|corporation|co|'
    r'plc|lp|l\.?p|group|holdings?|company|technologies|technology|services|'
    r'solutions|systems|the)\b',
    re.IGNORECASE,
)


def _norm(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r'[.,&/()]', ' ', text)
    text = _SUFFIX_RE.sub(' ', text)
    return re.sub(r'\s+', ' ', text).strip()


def _load_seed() -> list[dict]:
    with open(_SEED_FILE, encoding="utf-8") as f:
        return json.load(f)


def seed_priority_employers(con: sqlite3.Connection | None = None) -> int:
    """Populate the priority_employers table if empty. Idempotent.

    Accepts an open connection (called from database.init_db) or opens its own.
    Returns the number of rows in the table afterward.
    """
    own = con is None
    if own:
        from config import DB_PATH
        con = sqlite3.connect(DB_PATH)
    try:
        count = con.execute("SELECT COUNT(*) FROM priority_employers").fetchone()[0]
        if count == 0:
            rows = [(e["name"], e.get("aliases", "")) for e in _load_seed()]
            con.executemany(
                "INSERT INTO priority_employers (name, aliases) VALUES (?,?)",
                rows,
            )
            con.commit()
            count = len(rows)
        return count
    finally:
        if own:
            con.close()


def _load_cache() -> list[tuple[str, list[str]]]:
    global _cache
    if _cache is not None:
        return _cache
    entries: list[tuple[str, list[str]]] = []
    try:
        from config import DB_PATH
        con = sqlite3.connect(DB_PATH)
        try:
            rows = con.execute(
                "SELECT name, aliases FROM priority_employers"
            ).fetchall()
        finally:
            con.close()
        if not rows:                       # table empty — fall back to the file
            raise ValueError("empty table")
        source = [{"name": n, "aliases": a} for n, a in rows]
    except Exception:
        source = _load_seed()
    for e in source:
        variants = [e["name"]] + [a.strip() for a in (e.get("aliases") or "").split(",") if a.strip()]
        normed = [n for n in (_norm(v) for v in variants) if n]
        entries.append((e["name"], normed))
    _cache = entries
    return _cache


def is_priority_employer(company: str) -> bool:
    """True if `company` fuzzy-matches a priority-employer name or alias."""
    target = _norm(company)
    if not target:
        return False
    for _canonical, variants in _load_cache():
        for v in variants:
            # token_set_ratio handles word-order + extra tokens
            # ("amazon web services" vs "amazon services").
            if fuzz.token_set_ratio(target, v) >= _MATCH_THRESHOLD:
                return True
    return False


def match_name(company: str) -> str | None:
    """Return the canonical priority-employer name matched, or None."""
    target = _norm(company)
    if not target:
        return None
    best_name, best_score = None, 0.0
    for canonical, variants in _load_cache():
        for v in variants:
            s = fuzz.token_set_ratio(target, v)
            if s > best_score:
                best_name, best_score = canonical, s
    return best_name if best_score >= _MATCH_THRESHOLD else None


if __name__ == "__main__":
    import sys
    n = seed_priority_employers()
    print(f"priority_employers rows: {n}")
    for probe in (sys.argv[1:] or ["AWS", "Amazon.com Services LLC",
                                    "Some Staffing LLC", "Goldman Sachs Group",
                                    "Jane Street Capital", "Tata Consultancy Services"]):
        print(f"  {probe!r:45} -> {is_priority_employer(probe)}  ({match_name(probe)})")
