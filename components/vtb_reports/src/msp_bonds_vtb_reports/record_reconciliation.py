"""Pure, fail-closed record reconciliation; no I/O or write authorization."""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Mapping


_HASH = re.compile(r"[0-9a-f]{64}\Z")


def _canonical(value):
    """Input must already be normalized by a validated, versioned parser."""
    if value is None:
        return ["null"]
    if isinstance(value, bool):
        return ["bool", value]
    if isinstance(value, str):
        return ["text", value]
    if isinstance(value, (Decimal, int)):
        number = Decimal(value)
        if not number.is_finite():
            raise ValueError("Non-finite financial number")
        result = format(number, "f")
        if "." in result:
            result = result.rstrip("0").rstrip(".")
        return ["decimal", "0" if number == 0 else result]
    if isinstance(value, Mapping):
        if not all(isinstance(k, str) for k in value):
            raise ValueError("Non-text field name")
        return ["object", [[k, _canonical(value[k])] for k in sorted(value)]]
    if isinstance(value, (tuple, list)):
        return ["array", [_canonical(v) for v in value]]
    raise ValueError("Unsupported value type; binary floats are not accepted")


def _digest(value):
    raw = json.dumps(_canonical(value), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def stable_key(kind: str, account: str, namespace: str, broker_id: str, scope: str) -> str:
    """Use ONLY after the adapter proves ID uniqueness in this scope."""
    parts = (kind, account, namespace, broker_id, scope)
    if not all(isinstance(p, str) and p and p == p.strip() for p in parts):
        raise ValueError("Key parts must be nonempty normalized strings")
    return "v1:" + _digest(parts)


def payload_hash(payload: Mapping) -> str:
    """Exclude provenance, mutable processing metadata and row coordinates."""
    if not isinstance(payload, Mapping) or not payload:
        raise ValueError("Empty or invalid business payload")
    return _digest(payload)


@dataclass(frozen=True)
class Record:
    table: str
    key: str | None
    data_hash: str
    source_ref: str


@dataclass(frozen=True)
class Decision:
    source_ref: str
    action: str
    reason: str


@dataclass(frozen=True)
class Plan:
    decisions: tuple[Decision, ...]
    blocked: bool
    issues: tuple[str, ...] = ()

    @property
    def counts(self) -> dict[str, int]:
        return dict(Counter(d.action for d in self.decisions))


def _valid(r: Record, *, existing: bool) -> bool:
    return (
        isinstance(r.table, str) and bool(r.table.strip())
        and isinstance(r.source_ref, str) and bool(r.source_ref.strip())
        and isinstance(r.data_hash, str) and bool(_HASH.fullmatch(r.data_hash))
        and ((r.key is None and not existing) or (
            isinstance(r.key, str) and r.key.startswith("v1:")
            and bool(_HASH.fullmatch(r.key[3:]))))
    )


def reconcile(existing: Iterable[Record], candidates: Iterable[Record]) -> Plan:
    """Compare fresh snapshot and parsed records, not just the last date.

    A candidate without proven identity is held for review, even if its
    fingerprint is unique. A multiset-based fallback is intentionally deferred
    until coverage and identity evidence are validated on actual formats.
    ADD is a proposal only. No update, delete, or automatic write is possible.
    """
    existing, candidates = tuple(existing), tuple(candidates)
    old: dict[tuple[str, str], Record] = {}
    issues = []
    for r in existing:
        if not _valid(r, existing=True):
            issues.append("INVALID_EXISTING_RECORD")
            continue
        k = (r.table, r.key)
        if k in old:
            issues.append("DUPLICATE_EXISTING_KEY")
        else:
            old[k] = r
    if len({r.source_ref for r in candidates}) != len(candidates):
        issues.append("DUPLICATE_CANDIDATE_SOURCE_REFERENCE")
    if issues:
        return Plan(tuple(Decision(r.source_ref, "BLOCKED", "INVALID_SNAPSHOT_OR_BATCH")
                          for r in candidates), True, tuple(sorted(set(issues))))

    decisions: dict[int, Decision] = {}
    groups = defaultdict(list)
    for i, r in enumerate(candidates):
        if not _valid(r, existing=False):
            decisions[i] = Decision(r.source_ref, "REVIEW", "INVALID_CANDIDATE")
        elif r.key is None:
            decisions[i] = Decision(r.source_ref, "REVIEW", "IDENTITY_NOT_PROVEN")
        else:
            groups[(r.table, r.key)].append(i)
    for k, indexes in groups.items():
        hashes = {candidates[i].data_hash for i in indexes}
        previous = old.get(k)
        if len(hashes) != 1 or (previous is not None and previous.data_hash not in hashes):
            for i in indexes:
                decisions[i] = Decision(candidates[i].source_ref, "CONFLICT", "KEY_PAYLOAD_MISMATCH")
            continue
        for position, i in enumerate(indexes):
            r = candidates[i]
            action, reason = (("MATCH", "EXISTING_KEY_AND_HASH") if previous is not None else
                              ("ADD", "NEW_PROVEN_KEY") if position == 0 else
                              ("MATCH", "SAME_KEY_AND_HASH_IN_BATCH"))
            decisions[i] = Decision(r.source_ref, action, reason)
    return Plan(tuple(decisions[i] for i in range(len(candidates))), False)
