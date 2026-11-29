"""Bounded research-note normalization and refresh triage, without document I/O.

A caller report never proves the underlying fact. Dates supplied by a caller
are review scheduling hints, not verified freshness or acceptance thresholds.
"""
from datetime import datetime, timezone
from hashlib import sha256
import json

from .research_routes import build_research_routes, validate_reported_route

MAX_NOTES = 2000


def _text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("INVALID_NOTE_TEXT")
    return value.strip()


def _stamp(value):
    try:
        t = datetime.fromisoformat(_text(value, 60))
        if t.utcoffset() is None:
            raise ValueError()
        return t.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("INVALID_NOTE_TIMESTAMP") from None


def normalize_notes(snapshot, plan, notes, *, now=None):
    """Deduplicate exact notes and report refresh needs against a trusted plan.

    No inference, scoring, fact confirmation, persistence or cross-issuer
    reuse. The same text at different source locations remains distinct.
    """
    clock = datetime.now(timezone.utc) if now is None else now
    if not isinstance(clock, datetime) or clock.utcoffset() is None:
        raise ValueError("INVALID_CLOCK")
    clock = clock.astimezone(timezone.utc)
    routing = build_research_routes(snapshot, plan)
    subject = _text(plan.get("isin"), 80)
    if not isinstance(notes, (list, tuple)) or len(notes) > MAX_NOTES:
        raise ValueError("INVALID_NOTE_COUNT")
    output = {}
    duplicates = 0
    for row in notes:
        if (not isinstance(row, dict) or row.get("subject") != subject
                or row.get("policy_fingerprint") != snapshot.fingerprint):
            raise ValueError("NOTE_CONTEXT_MISMATCH")
        code = _text(row.get("check_code"), 100)
        source = _text(row.get("source"), 200)
        validate_reported_route(routing, fingerprint=snapshot.fingerprint, code=code, source=source)
        observed = _stamp(row.get("observed_at"))
        if observed > clock:
            raise ValueError("FUTURE_OBSERVATION")
        review_by = None if row.get("review_by") is None else _stamp(row["review_by"])
        if review_by is not None and review_by < observed:
            raise ValueError("REVIEW_BEFORE_OBSERVATION")
        outcome = row.get("outcome", "EVIDENCE_REPORTED")
        if outcome not in ("EVIDENCE_REPORTED", "SOURCE_UNAVAILABLE",
                           "NO_RELEVANT_DATA", "CONFLICT_REPORTED"):
            raise ValueError("INVALID_NOTE_OUTCOME")
        note = {
            "outcome": outcome,
            "subject": subject, "policy_fingerprint": snapshot.fingerprint,
            "check_code": code, "source": source,
            "reference": _text(row.get("reference"), 1500),
            "locator": _text(row.get("locator"), 300),
            "reported_text": _text(row.get("reported_text"), 1000),
            "observed_at": observed.isoformat(),
            "review_by": review_by.isoformat() if review_by is not None else None,
        }
        # Schedule hints are excluded from identity. A conflicting hint does
        # not silently extend the review date; it requires explicit review.
        identity = {k: v for k, v in note.items() if k != "review_by"}
        key = sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True,
                                separators=(",", ":")).encode("utf-8")).hexdigest()
        if key in output:
            if output[key]["review_by"] != note["review_by"]:
                raise ValueError("CONFLICTING_REVIEW_HINT")
            duplicates += 1
            continue
        note["note_id"] = key
        note["review_status"] = (
            "REVIEW_DATE_UNKNOWN" if review_by is None else
            "REVIEW_DUE" if review_by <= clock else "REVIEW_NOT_YET_DUE"
        )
        note["verification_status"] = "REPORTED_UNVERIFIED"
        note["reusable_as_verified_fact"] = False
        output[key] = note
    return {"status": "REVIEW_REQUIRED", "notes": list(output.values()),
            "unique_notes": len(output), "exact_duplicates": duplicates,
            "verified_facts": 0}
