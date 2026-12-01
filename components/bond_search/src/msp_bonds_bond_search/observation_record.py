"""Bounded research-note normalization and refresh triage, without document I/O.

A caller report never proves the underlying fact. Dates supplied by a caller
are review scheduling hints, not verified freshness or acceptance thresholds.
"""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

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


def _document_metadata(value, *, scope, subject, observed, reference, registered_url):
    """Validate reported document coordinates, never the truth of the report.

    Corporate identifier checksum is a syntax check, not registry attestation.
    Explicit issue scope is confined to the current plan; an issuer identifier
    is only a reported identifier, never an established issuer/issue binding.
    """
    required = {"scope", "identifier_type", "identifier", "document_id",
                "artifact_sha256", "document_date"}
    if not isinstance(value, dict) or set(value) != required:
        raise ValueError("INVALID_DOCUMENT_METADATA")
    claimed_scope = value["scope"]
    if claimed_scope not in ("ISSUE", "ISSUER") or scope not in (claimed_scope, "ISSUE_OR_ISSUER"):
        raise ValueError("DOCUMENT_SCOPE_MISMATCH")
    kind, identifier = value["identifier_type"], value["identifier"]
    if not isinstance(identifier, str):
        raise ValueError("INVALID_DOCUMENT_IDENTIFIER")
    if claimed_scope == "ISSUE":
        if kind != "ISIN" or identifier != subject:
            raise ValueError("DOCUMENT_SUBJECT_MISMATCH")
    elif kind == "INN":
        if not re.fullmatch(r"[0-9]{10}", identifier) or identifier == "0"*10:
            raise ValueError("INVALID_CORPORATE_IDENTIFIER")
        if sum(int(n)*w for n,w in zip(identifier[:9], (2,4,10,3,5,9,4,6,8))) % 11 % 10 != int(identifier[-1]):
            raise ValueError("INVALID_CORPORATE_IDENTIFIER")
    elif kind == "OGRN":
        if not re.fullmatch(r"[0-9]{13}", identifier) or identifier == "0"*13 or int(identifier[:12]) % 11 % 10 != int(identifier[-1]):
            raise ValueError("INVALID_CORPORATE_IDENTIFIER")
    else:
        raise ValueError("INVALID_CORPORATE_IDENTIFIER")
    artifact = value["artifact_sha256"]
    if not isinstance(artifact, str) or not re.fullmatch(r"[0-9a-f]{64}", artifact):
        raise ValueError("INVALID_DOCUMENT_HASH")
    try:
        raw_date = value["document_date"]
        if not isinstance(raw_date, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw_date):
            raise ValueError()
        document_date = date.fromisoformat(raw_date)
        if document_date > observed.date():
            raise ValueError()
    except (TypeError, ValueError):
        raise ValueError("INVALID_DOCUMENT_DATE") from None
    try:
        ref, registered = urlsplit(reference), urlsplit(registered_url)
        if any(u.scheme != "https" or not u.hostname or u.username or u.password or u.port for u in (ref, registered)):
            raise ValueError()
        host = registered.hostname.lower().removeprefix("www.")
        actual = ref.hostname.lower().removeprefix("www.")
        if actual != host and not actual.endswith("." + host):
            raise ValueError()
    except (TypeError, ValueError, AttributeError):
        raise ValueError("DOCUMENT_SOURCE_MISMATCH") from None
    return {"scope": claimed_scope, "identifier_type": kind, "identifier": identifier,
            "document_id": _text(value["document_id"], 200),
            "artifact_sha256": artifact, "document_date": document_date.isoformat()}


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
    routes = {r["code"]: r for r in routing["routes"]}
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
        if "document" in row:
            if outcome not in ("EVIDENCE_REPORTED", "CONFLICT_REPORTED"):
                raise ValueError("DOCUMENT_REQUIRES_REPORTED_EVIDENCE")
            route = routes[code]
            registered = next(p["registry_url"] for p in route["providers"] if p["source"] == source)
            note["document"] = _document_metadata(row["document"], scope=route["scope"],
                subject=subject, observed=observed, reference=note["reference"], registered_url=registered)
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
