"""Internal SQLite prototype for reported notes, not verified evidence.

Requires an explicitly supplied dedicated SQLite connection. No path discovery,
network access, automatic creation on HOME, or MCP write registration.
"""
import json
import re
import sqlite3

from .observation_record import normalize_notes

MAX_BATCH = 100
MAX_PAGE = 100
_SCHEMA_VERSION = 1
_FIELDS = ("subject", "policy_fingerprint", "check_code", "source", "outcome",
           "reference", "locator", "reported_text", "observed_at", "review_by")


def _connection(db):
    if not isinstance(db, sqlite3.Connection) or db.in_transaction:
        raise ValueError("DEDICATED_IDLE_CONNECTION_REQUIRED")


def _version(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


def _ready(db):
    _connection(db)
    if _version(db) != _SCHEMA_VERSION:
        raise ValueError("OBSERVATION_STORE_SCHEMA_UNAVAILABLE")


def initialize_store(db):
    """Explicit initialization of a dedicated empty database, never implicit."""
    _connection(db)
    db.execute("BEGIN IMMEDIATE")
    try:
        version = _version(db)
        tables = {r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view','trigger') "
            "AND name NOT LIKE 'sqlite_%'")}
        if version == _SCHEMA_VERSION and tables == {"research_notes_v1"}:
            db.commit()
            return
        if version != 0 or tables:
            raise ValueError("UNEXPECTED_STORE_SCHEMA")
        db.execute("""
            CREATE TABLE research_notes_v1 (
                note_id TEXT PRIMARY KEY NOT NULL,
                subject TEXT NOT NULL,
                policy_fingerprint TEXT NOT NULL,
                payload TEXT NOT NULL
            )
        """)
        db.execute("CREATE INDEX notes_by_context ON research_notes_v1"
                   "(subject, policy_fingerprint, note_id)")
        db.execute("PRAGMA user_version = 1")
        db.commit()
    except BaseException:
        db.rollback()
        raise


def _payload(note):
    # Never persist computed freshness or a caller-supplied verification claim.
    return json.dumps({k: note[k] for k in _FIELDS}, sort_keys=True,
                      ensure_ascii=False, separators=(",", ":"))


def save_notes(db, snapshot, plan, notes, *, now=None):
    """Append normalized notes atomically; exact repeats are idempotent."""
    _ready(db)
    if not isinstance(notes, (list, tuple)) or len(notes) > MAX_BATCH:
        raise ValueError("INVALID_STORE_BATCH")
    normalized = normalize_notes(snapshot, plan, notes, now=now)
    added, existing = 0, 0
    db.execute("BEGIN IMMEDIATE")
    try:
        for note in normalized["notes"]:
            key, payload = note["note_id"], _payload(note)
            previous = db.execute(
                "SELECT subject, policy_fingerprint, payload FROM research_notes_v1 "
                "WHERE note_id=?", (key,)).fetchone()
            if previous is not None:
                if tuple(previous) != (note["subject"], note["policy_fingerprint"], payload):
                    raise ValueError("STORED_NOTE_CONFLICT")
                existing += 1
                continue
            db.execute(
                "INSERT INTO research_notes_v1(note_id, subject, policy_fingerprint, payload) "
                "VALUES (?,?,?,?)",
                (key, note["subject"], note["policy_fingerprint"], payload))
            added += 1
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return {"status": "REPORTED_NOTES_STORED", "inserted": added,
            "already_present": existing, "batch_duplicates": normalized["exact_duplicates"],
            "verified_facts": 0}


def read_notes(db, snapshot, plan, *, after_id="", limit=100, now=None):
    """Read a bounded current-context page; reevaluate review hints on read.

    The cursor is a note ID, not a snapshot token. Concurrent inserts before
    the cursor require restarting pagination. This is not an all-history scan.
    """
    _ready(db)
    if (type(limit) is not int or not 1 <= limit <= MAX_PAGE
            or not isinstance(after_id, str)
            or (after_id and not re.fullmatch(r"[0-9a-f]{64}", after_id))):
        raise ValueError("INVALID_STORE_PAGE")
    # Validate even empty pages against the current server-side plan.
    normalize_notes(snapshot, plan, [], now=now)
    rows = db.execute(
        "SELECT note_id, payload FROM research_notes_v1 "
        "WHERE subject=? AND policy_fingerprint=? AND note_id>? "
        "ORDER BY note_id LIMIT ?",
        (plan["isin"], snapshot.fingerprint, after_id, limit + 1)).fetchall()
    page = rows[:limit]
    try:
        raw = [json.loads(row[1]) for row in page]
        if any(not isinstance(n, dict) or set(n) != set(_FIELDS) for n in raw):
            raise ValueError("BAD_STORED_PAYLOAD")
        normalized = normalize_notes(snapshot, plan, raw, now=now)
        notes = normalized["notes"]
        if len(notes) != len(page) or any(
            n["note_id"] != r[0] or _payload(n) != r[1] for n, r in zip(notes, page)
        ):
            raise ValueError("STORED_NOTE_INTEGRITY_MISMATCH")
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ValueError("STORED_NOTE_REVIEW_REQUIRED") from None
    has_more = len(rows) > limit
    return {"status": "REVIEW_REQUIRED", "notes": notes,
            "has_more": has_more, "next_after_id": page[-1][0] if has_more else None,
            "verified_facts": 0}
