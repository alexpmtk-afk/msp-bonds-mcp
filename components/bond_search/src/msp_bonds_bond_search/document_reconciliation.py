"""Offline document comparison, without access to financial or external data.

A match only identifies a candidate for document-level deduplication. Supplied
source labels and metadata do not establish independent authority, truth,
legal ownership, or currentness of underlying facts. No persistence or MCP
registration.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import re

MAX_BYTES = 25_000_000


@dataclass(frozen=True)
class DocumentCapture:
    provider: str
    namespace: str
    organization_id: str
    scope: str
    object_id: str
    document_id: str
    revision: str
    artifact_sha256: str
    retrieved_at: datetime


def _validate(capture, artifact, now):
    if not isinstance(capture, DocumentCapture):
        raise ValueError("INVALID_CAPTURE")
    for value in (capture.provider, capture.namespace, capture.organization_id,
                  capture.document_id, capture.revision):
        if not isinstance(value, str) or not value or len(value) > 250 or value.strip() != value:
            raise ValueError("INVALID_IDENTIFIER")
    if capture.scope not in ("ORGANIZATION", "OBJECT"):
        raise ValueError("INVALID_SCOPE")
    if (not isinstance(capture.object_id, str) or len(capture.object_id) > 250
            or capture.object_id.strip() != capture.object_id
            or (capture.scope == "OBJECT" and not capture.object_id)
            or (capture.scope == "ORGANIZATION" and capture.object_id)):
        raise ValueError("INVALID_OBJECT_SCOPE")
    if (not isinstance(capture.retrieved_at, datetime)
            or capture.retrieved_at.utcoffset() is None
            or capture.retrieved_at > now):
        raise ValueError("INVALID_CAPTURE_TIME")
    if not isinstance(artifact, bytes) or not 0 < len(artifact) <= MAX_BYTES:
        raise ValueError("INVALID_ARTIFACT")
    if (not isinstance(capture.artifact_sha256, str)
            or not re.fullmatch(r"[0-9a-f]{64}", capture.artifact_sha256)
            or sha256(artifact).hexdigest() != capture.artifact_sha256):
        raise ValueError("ARTIFACT_INTEGRITY_MISMATCH")


def compare_captures(first, first_bytes, second, second_bytes, *, now, max_capture_age):
    """Compare exact document coordinates and actual bytes, fail closed.

    The caller must supply its own capture-recency policy. This is not a
    document-validity period. Distinct provider labels are not proof that
    providers are independent. Never authorize reuse of factual conclusions.
    """
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("INVALID_CLOCK")
    if (not isinstance(max_capture_age, timedelta)
            or not timedelta(0) < max_capture_age <= timedelta(days=366)):
        raise ValueError("INVALID_CAPTURE_AGE_POLICY")
    now = now.astimezone(timezone.utc)
    _validate(first, first_bytes, now)
    _validate(second, second_bytes, now)
    reasons = []
    if (first.namespace, first.organization_id) != (second.namespace, second.organization_id):
        reasons.append("ORGANIZATION_IDENTITY_MISMATCH")
    if (first.scope, first.object_id) != (second.scope, second.object_id):
        reasons.append("OBJECT_SCOPE_MISMATCH")
    if (first.document_id, first.revision) != (second.document_id, second.revision):
        reasons.append("DOCUMENT_VERSION_MISMATCH")
    if first.artifact_sha256 != second.artifact_sha256 or first_bytes != second_bytes:
        reasons.append("DOCUMENT_BYTES_DIFFER")
    if first.provider == second.provider:
        reasons.append("SAME_PROVIDER_LABEL")
    if any(now - item.retrieved_at > max_capture_age for item in (first, second)):
        reasons.append("CAPTURE_REVIEW_DUE")
    return {
        "status": "REVIEW_REQUIRED" if reasons else "MATCHING_DOCUMENT_CANDIDATE",
        "reasons": reasons,
        "document_metadata_match": not any(r in reasons for r in (
            "ORGANIZATION_IDENTITY_MISMATCH", "OBJECT_SCOPE_MISMATCH", "DOCUMENT_VERSION_MISMATCH")),
        "artifact_bytes_match": first_bytes == second_bytes,
        "independent_source_verification": "NOT_ESTABLISHED",
        "fact_currentness": "NOT_ESTABLISHED",
        "automatic_fact_reuse": False,
        "human_review_required": True,
    }
