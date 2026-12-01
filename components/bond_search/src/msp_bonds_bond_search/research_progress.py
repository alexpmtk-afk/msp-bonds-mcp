"""Pure evidence-coverage bookkeeping; no network, storage or verdicts."""
from datetime import datetime, timezone

_OUTCOMES = {"EVIDENCE_REPORTED", "SOURCE_UNAVAILABLE", "NO_RELEVANT_DATA", "CONFLICT_REPORTED"}


def _text(value, limit=500):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("INVALID_OBSERVATION_FIELD")
    return value.strip()


def review_progress(plan, observations, *, now=None):
    """Summarize caller-reported attempts against a server-built dossier plan.

    An observation is not validated evidence. Even complete reported coverage
    cannot establish correctness. No input can mark a check verified.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("INVALID_CLOCK")
    subject = _text(plan["isin"], 80)
    fingerprint = _text(plan["methodology"]["fingerprint"], 128)
    checks = [row["code"] for row in plan["checks"]]
    sources = [row["source"] for row in plan["source_ledger"]]
    if not checks or len(checks) != len(set(checks)) or not sources or len(sources) != len(set(sources)):
        raise ValueError("INVALID_PLAN")
    if not isinstance(observations, (list, tuple)) or len(observations) > 2000:
        raise ValueError("INVALID_OBSERVATION_COUNT")
    grouped = {code: [] for code in checks}
    seen = set()
    for row in observations:
        if not isinstance(row, dict) or row.get("subject") != subject or row.get("policy_fingerprint") != fingerprint:
            raise ValueError("OBSERVATION_CONTEXT_MISMATCH")
        code = _text(row.get("check_code"), 100)
        source = _text(row.get("source"), 200)
        outcome = _text(row.get("outcome"), 40)
        if code not in grouped or source not in sources or outcome not in _OUTCOMES:
            raise ValueError("UNKNOWN_CHECK_SOURCE_OR_OUTCOME")
        raw_time = _text(row.get("observed_at"), 60)
        try:
            observed = datetime.fromisoformat(raw_time)
        except ValueError:
            raise ValueError("INVALID_OBSERVATION_TIME") from None
        if observed.tzinfo is None or observed > now:
            raise ValueError("INVALID_OBSERVATION_TIME")
        reference = _text(row.get("reference"))
        locator = _text(row.get("locator"))
        key = (code, source, outcome, reference, locator, observed.astimezone(timezone.utc).isoformat())
        if key in seen:
            raise ValueError("DUPLICATE_OBSERVATION")
        seen.add(key)
        grouped[code].append({"source": source, "outcome": outcome, "reference": reference,
                              "locator": locator, "observed_at": key[-1]})
    result = []
    for code, attempts in grouped.items():
        outcomes = {a["outcome"] for a in attempts}
        if "CONFLICT_REPORTED" in outcomes:
            state = "CONFLICT_REPORTED"
        elif "EVIDENCE_REPORTED" in outcomes:
            state = "EVIDENCE_REPORTED_UNVERIFIED"
        elif attempts:
            state = "GAP_REPORTED"
        else:
            state = "NOT_STARTED"
        result.append({"code": code, "state": state, "attempts": attempts, "verified": False})
    return {"status": "REVIEW_REQUIRED", "subject": subject, "policy_fingerprint": fingerprint,
            "total_checks": len(checks), "reported_checks": sum(bool(a) for a in grouped.values()),
            "verified_checks": 0, "not_started": [r["code"] for r in result if r["state"] == "NOT_STARTED"],
            "checks": result}
