"""Internal SQLite prototype for reported notes, not verified evidence.

Requires an explicitly supplied dedicated SQLite connection. No path discovery,
network access, automatic creation on HOME, or MCP write registration.
"""
import json
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import re
import sqlite3

from .observation_record import normalize_notes

MAX_BATCH = 100
MAX_PAGE = 100
_SCHEMA_VERSION = 2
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
        if version == _SCHEMA_VERSION and tables == {"research_notes_v1", "research_write_approvals"}:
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
        db.execute("""
            CREATE TABLE research_write_approvals (
                digest TEXT PRIMARY KEY NOT NULL,
                expires_at TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('APPROVED','CONSUMED'))
            )
        """)
        db.execute("PRAGMA user_version = 2")
        db.commit()
    except BaseException:
        db.rollback()
        raise


def _payload(note):
    # Never persist computed freshness or a caller-supplied verification claim.
    fields = {k: note[k] for k in _FIELDS}
    if "document" in note:
        fields["document"] = note["document"]
    return json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _insert_notes(db, normalized):
    """Internal transaction body; caller owns transaction."""
    added, existing = 0, 0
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
    return {"status": "REPORTED_NOTES_STORED", "inserted": added,
            "already_present": existing, "batch_duplicates": normalized["exact_duplicates"],
            "verified_facts": 0}


def _normalized_batch(snapshot, plan, notes, now):
    if not isinstance(notes, (list, tuple)) or len(notes) > MAX_BATCH:
        raise ValueError("INVALID_STORE_BATCH")
    return normalize_notes(snapshot, plan, notes, now=now)


def save_notes(db, snapshot, plan, notes, *, now=None):
    """Atomic validated append; runtime enforces local write authorization."""
    _ready(db)
    normalized = _normalized_batch(snapshot, plan, notes, now)
    db.execute("BEGIN IMMEDIATE")
    try:
        result = _insert_notes(db, normalized)
        db.commit()
        return result
    except BaseException:
        db.rollback()
        raise


def _clock(now):
    clock = datetime.now(timezone.utc) if now is None else now
    if not isinstance(clock, datetime) or clock.utcoffset() is None:
        raise ValueError("INVALID_CLOCK")
    return clock.astimezone(timezone.utc)


def batch_digest(normalized):
    """Exact canonical payload set, including review hints and policy context."""
    rows = sorted(_payload(n) for n in normalized["notes"])
    if not rows:
        raise ValueError("EMPTY_WRITE_BATCH")
    return sha256(json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
                  .encode("utf-8")).hexdigest()


def approve_exact_batch(db, snapshot, plan, notes, *, now=None):
    """Internal local-only operation; interactive CLI must show exact batch first."""
    _ready(db)
    clock = _clock(now)
    normalized = _normalized_batch(snapshot, plan, notes, clock)
    digest = batch_digest(normalized)
    db.execute("BEGIN IMMEDIATE")
    try:
        previous = db.execute("SELECT state FROM research_write_approvals WHERE digest=?",
                              (digest,)).fetchone()
        if previous is not None and previous[0] == "CONSUMED":
            raise ValueError("APPROVAL_ALREADY_CONSUMED")
        db.execute("""
            INSERT INTO research_write_approvals(digest, expires_at, state)
            VALUES (?, ?, 'APPROVED')
            ON CONFLICT(digest) DO UPDATE SET expires_at=excluded.expires_at, state='APPROVED'
        """, (digest, (clock + timedelta(minutes=30)).isoformat()))
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return {"status": "APPROVED_LOCALLY", "batch_digest": digest}


def save_approved_batch(db, snapshot, plan, notes, *, now=None):
    """Consume exact local approval and insert notes in ONE transaction."""
    _ready(db)
    clock = _clock(now)
    normalized = _normalized_batch(snapshot, plan, notes, clock)
    digest = batch_digest(normalized)
    db.execute("BEGIN IMMEDIATE")
    try:
        approval = db.execute("SELECT expires_at, state FROM research_write_approvals WHERE digest=?",
                              (digest,)).fetchone()
        if approval is None or approval[1] != "APPROVED":
            db.rollback()
            return {"status": "LOCAL_APPROVAL_REQUIRED", "persisted": False,
                    "batch_digest": digest}
        if datetime.fromisoformat(approval[0]) <= clock:
            db.rollback()
            return {"status": "LOCAL_APPROVAL_EXPIRED", "persisted": False,
                    "batch_digest": digest}
        result = _insert_notes(db, normalized)
        db.execute("UPDATE research_write_approvals SET state='CONSUMED' WHERE digest=?",
                   (digest,))
        db.commit()
        return {**result, "persisted": True, "batch_digest": digest}
    except BaseException:
        db.rollback()
        raise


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
    notes = _decode_rows(snapshot, plan, page, now=now)
    has_more = len(rows) > limit
    return {"status": "REVIEW_REQUIRED", "notes": notes,
            "has_more": has_more, "next_after_id": page[-1][0] if has_more else None,
            "verified_facts": 0}


def _decode_rows(snapshot, plan, page, *, now=None):
    """Same integrity checks for paged and bounded aggregate reads."""
    try:
        raw = [json.loads(row[1]) for row in page]
        if any(not isinstance(n, dict) or set(n) not in (set(_FIELDS), set(_FIELDS) | {"document"}) for n in raw):
            raise ValueError("BAD_STORED_PAYLOAD")
        normalized = normalize_notes(snapshot, plan, raw, now=now)
        notes = normalized["notes"]
        if len(notes) != len(page) or any(
            n["note_id"] != r[0] or _payload(n) != r[1] for n, r in zip(notes, page)
        ):
            raise ValueError("STORED_NOTE_INTEGRITY_MISMATCH")
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ValueError("STORED_NOTE_REVIEW_REQUIRED") from None
    return notes


def storage_status(db):
    """Physical page accounting only; no cleanup, full scan or row contents."""
    _ready(db)
    pages = db.execute("PRAGMA page_count").fetchone()[0]
    free = db.execute("PRAGMA freelist_count").fetchone()[0]
    size = db.execute("PRAGMA page_size").fetchone()[0]
    return {"status": "STORE_STATUS", "database_page_bytes": pages * size,
            "reusable_page_bytes": free * size, "schema_version": _version(db)}

def _document_summary(notes):
    """Count reported versions in this context, never authorize skipping review."""
    documents = {}
    issuer_ids = {}
    metadata_notes = 0
    for note in notes:
        doc = note.get("document")
        if doc is None:
            continue
        metadata_notes += 1
        key = (note["source"], doc["scope"], doc["identifier_type"],
               doc["identifier"], doc["document_id"])
        documents.setdefault(key, set()).add(doc["artifact_sha256"])
        if doc["scope"] == "ISSUER":
            issuer_ids.setdefault(doc["identifier_type"], set()).add(doc["identifier"])
    versions = sum(len(v) for v in documents.values())
    return {"metadata_notes": metadata_notes, "legacy_or_unstructured_notes": len(notes) - metadata_notes,
            "reported_documents": len(documents), "reported_artifact_versions": versions,
            "repeated_reported_artifact_observations": metadata_notes - versions,
            "documents_with_multiple_reported_versions": sum(len(v) > 1 for v in documents.values()),
            "issuer_identifier_conflict_reported": any(len(v) > 1 for v in issuer_ids.values()),
            "issuer_identifier_schemes_reported": sorted(issuer_ids),
            "verification_status": "REPORTED_METADATA_ONLY",
            "skip_source_review_permitted": False}


def summarize_context(db, snapshot, plan, *, now=None):
    """Bounded single-query summary, not verified evidence or a decision.

    All rows of the exact current subject/policy context are validated.
    Return no partial aggregate when the bounded limit is exceeded.
    """
    from .research_routes import build_research_routes
    _ready(db)
    clock = _clock(now)
    routing = build_research_routes(snapshot, plan)
    scopes = {r["code"]: r["scope"] for r in routing["routes"]}
    normalize_notes(snapshot, plan, [], now=clock)
    rows = db.execute(
        "SELECT note_id, payload FROM research_notes_v1 "
        "WHERE subject=? AND policy_fingerprint=? ORDER BY note_id LIMIT 2001",
        (plan["isin"], snapshot.fingerprint)).fetchall()
    if len(rows) > 2000:
        return {"status": "CONTEXT_TOO_LARGE_REVIEW_REQUIRED",
                "coverage_complete": False, "verified_checks": 0}
    notes = _decode_rows(snapshot, plan, rows, now=clock)
    grouped = {c["code"]: [] for c in plan["checks"]}
    for note in notes:
        grouped[note["check_code"]].append(note)
    result = []
    for code, values in grouped.items():
        outcomes = {v["outcome"] for v in values}
        if "CONFLICT_REPORTED" in outcomes:
            state = "CONFLICT_REPORTED"
        elif "EVIDENCE_REPORTED" in outcomes:
            state = "EVIDENCE_REPORTED_UNVERIFIED"
        elif values:
            state = "GAP_REPORTED"
        else:
            state = "NOT_STARTED"
        counts = {k: sum(v["review_status"] == k for v in values)
                  for k in ("REVIEW_DATE_UNKNOWN", "REVIEW_DUE", "REVIEW_NOT_YET_DUE")}
        flags = []
        if not values:
            flags.append("NO_STORED_OBSERVATIONS")
        if "CONFLICT_REPORTED" in outcomes:
            flags.append("CONFLICT_REPORTED")
        if outcomes & {"SOURCE_UNAVAILABLE", "NO_RELEVANT_DATA"}:
            flags.append("SOURCE_GAP_REPORTED")
        if counts["REVIEW_DUE"]:
            flags.append("REVIEW_HINT_DUE")
        if counts["REVIEW_DATE_UNKNOWN"]:
            flags.append("REVIEW_DATE_UNKNOWN")
        if values:
            flags.append("OBSERVATIONS_UNVERIFIED")
        observed = [v["observed_at"] for v in values]
        result.append({"code": code, "scope": scopes[code], "state": state,
                       "notes": len(values), "review_hints": counts,
                       "first_observed_at": min(observed, default=None),
                       "last_observed_at": max(observed, default=None),
                       "review_flags": flags, "verified": False,
                       "fact_currentness": "NOT_ESTABLISHED"})
    scope_groups = []
    for scope in sorted(set(scopes.values())):
        group = [c for c in result if c["scope"] == scope]
        scope_groups.append({"scope": scope, "checks": [c["code"] for c in group],
                             "total_notes": sum(c["notes"] for c in group),
                             "reported_checks": sum(bool(c["notes"]) for c in group),
                             "verified_checks": 0})
    return {"status": "REVIEW_REQUIRED", "subject": plan["isin"],
            "policy_fingerprint": snapshot.fingerprint,
            "coverage_complete": True, "scope": "CURRENT_CONTEXT_ONLY",
            "total_notes": len(notes), "total_checks": len(result),
            "reported_checks": sum(bool(c["notes"]) for c in result),
            "verified_checks": 0, "checks": result,
            "scope_groups": scope_groups,
            "document_metadata": _document_summary(notes),
            "issuer_identity_binding": "NOT_ESTABLISHED",
            "cross_subject_reuse": "NOT_PERMITTED_WITHOUT_VERIFIED_IDENTITY_AND_PROVENANCE"}
