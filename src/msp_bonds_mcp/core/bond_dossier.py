"""Read-only single-ISIN dossier entry point for the existing MCP stdio host.

Stage 1 intentionally returns a COMPLETE *map* of required work, not a claim
that due diligence is complete. Sources and policy text are read afresh from
the existing authorized Google Workspace component; no new OAuth is created.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

# Public routing metadata ONLY; no private portfolio or rating thresholds.
# 27 checks from the approved dossier design, mapped to canonical rule IDs.
CHECKS = (
    ("issue_identity", "MOEX ISS", (1, 4, 59, 60, 68, 72, 74, 79)),
    ("issuer_identity", "ФНС — Прозрачный бизнес", (4, 24, 37, 45, 55, 78, 79)),
    ("coupon_terms", "НРД / NSD Data", (5, 11, 32, 35, 66, 80)),
    ("principal_amortization", "НРД / NSD Data", (7, 11, 32, 80)),
    ("offers_calls", "НРД / NSD Data", (6, 35, 80)),
    ("seniority_security", "Интерфакс — раскрытие", (37, 40, 80)),
    ("coupon_entitlement", "НРД / NSD Data", (36, 80)),
    ("issue_rating", "Эксперт РА", (17, 38, 61, 62, 81)),
    ("issuer_rating", "АКРА", (17, 38, 61, 62, 79, 81)),
    ("rating_history", "Банк России — рейтинговый репозитарий", (17, 19, 38, 39, 55, 56, 81)),
    ("payment_history", "НРД / NSD Data", (19, 44, 85)),
    ("financial_statements", "ФНС — БФО", (18, 41, 56, 82)),
    ("earnings_cashflow", "Официальный сайт эмитента", (18, 31, 41, 82, 83)),
    ("debt_cover", "Интерфакс — раскрытие", (18, 29, 31, 41, 83)),
    ("refinancing", "Официальный сайт эмитента", (28, 29, 41, 42, 84)),
    ("covenants", "Интерфакс — раскрытие", (37, 43, 84)),
    ("default_events", "Федресурс", (19, 31, 44, 85)),
    ("bankruptcy_cases", "Картотека арбитражных дел", (19, 45, 85)),
    ("stress_case", "Официальный сайт эмитента", (29, 30, 42, 71, 84, 88, 89)),
    ("float_or_step", "НРД / NSD Data", (33, 34, 35, 65, 66, 80)),
    ("current_quote", "MOEX ISS", (8, 16, 46, 70, 86)),
    ("market_depth", "MOEX ISS", (16, 46, 70, 86)),
    ("entry_cost", "MOEX ISS", (9, 10, 47, 60, 87)),
    ("cashflow_yield", "НРД / NSD Data", (11, 12, 13, 14, 15, 53, 87)),
    ("peers_benchmark", "MOEX ISS", (20, 48, 67, 87)),
    ("macro_context", "Банк России — ключевая ставка", (15, 42, 67, 87)),
    ("risk_conclusion", "Единая таблица «Портфель облигаций»", (22, 24, 31, 51, 54, 55, 71, 75, 76, 77, 78, 88, 89, 90)),
)
CONTEXT_ONLY = frozenset((2, 3, 21, 23, 25, 26, 27, 49, 50, 52, 57, 58, 63, 64, 69, 73, 91, 92, 93, 94, 95, 96))
# The reviewed 01 Dec extension is carried as manual-only registry entries.
# It does not expand automated checks, authorize transactions or assert evidence.
MANUAL_EXTENSION = frozenset(range(98, 112))
# Rule 97 governs the entire second-level research workflow; mapping is not evidence.
CHECKS = tuple((code, source, ids + (97,)) for code, source, ids in CHECKS)


def valid_isin(isin: str) -> bool:
    """Validate ISO-6166 structure and Luhn check digit, not just prefix."""
    if not isinstance(isin, str) or len(isin) != 12 or not isin.startswith("RU"):
        return False
    if not all(c.isdigit() or ("A" <= c <= "Z") for c in isin):
        return False
    expanded = "".join(str(ord(c) - 55) if c.isalpha() else c for c in isin)
    total = 0
    for i, digit in enumerate(reversed(expanded)):
        value = int(digit) * (2 if i % 2 else 1)
        total += divmod(value, 10)[0] + divmod(value, 10)[1]
    return total % 10 == 0


def build_plan(snapshot, *, include_ledger: bool = False) -> dict:
    """Return source-routing plan; NEVER treat mappings as executed checks."""
    snapshot.assert_fresh()
    ids = [x.rule_id for x in snapshot.rules]
    if len(ids) < 97 or len(ids) > 500 or set(ids) != set(range(1, len(ids) + 1)):
        raise ValueError("CANONICAL_RULES_INCOMPLETE_OR_NOT_CONTIGUOUS")
    sources = {s.name: s for s in snapshot.resources}
    if len(sources) < 26:
        raise ValueError("CANONICAL_SOURCES_INCOMPLETE")
    missing = sorted({name for _, name, _ in CHECKS if name not in sources})
    if missing:
        raise ValueError("REQUIRED_SOURCE_MISSING")

    cover = {}
    for code, _, rule_ids in CHECKS:
        for n in rule_ids:
            cover.setdefault(n, []).append(code)
    extension = set(ids) & MANUAL_EXTENSION
    if extension and extension != MANUAL_EXTENSION:
        raise ValueError("RULES_WITHOUT_MAPPING_OR_CONTEXT")
    no_route = tuple(n for n in ids if n not in cover and n not in CONTEXT_ONLY and n not in extension)
    if no_route:
        raise ValueError("RULES_WITHOUT_MAPPING_OR_CONTEXT")

    result = {
        "status": "RESEARCH_NOT_COMPLETED",
        "methodology": {
            "fingerprint": snapshot.fingerprint,
            "fetched_at": snapshot.fetched_at.isoformat(),
            "rules": len(ids),
            "registered_sources": len(sources),
            "mapped_checks": len(CHECKS),
            "executed_credit_checks": 0,
            "manual_extension_count": len(extension),
        },
        "checks": [
            {"code": code, "status": "NOT_COLLECTED", "planned_source": name,
             "rule_ids": list(rule_ids), "primary_evidence_verified": False}
            for code, name, rule_ids in CHECKS
        ],
        "source_status": "NOT_QUERIED",
        "manual_extension": {
            "status": "NOT_EXECUTED" if extension else "NOT_PRESENT",
            "rule_ids": sorted(extension),
            "automatic_execution": False,
        },
        "gates": {"LEGAL": "INCOMPLETE", "CREDIT": "INCOMPLETE", "MARKET": "INCOMPLETE",
                  "FULL_DOSSIER": "NOT_READY"},
        "recommendation": "NONE",
        "limitations": [
            "The 27 mapped checks are planned, NOT performed.",
            "No rating, legal document, financial metrics, court search, quote, or cash flow is verified.",
            "A source URL or a successful ISIN lookup is not evidence of issuer solvency.",
        ],
    }
    # Construct routes from the current server-side catalog, not client input.
    from msp_bonds_bond_search.research_routes import build_research_routes
    source_ledger = [
        {"source": s.name, "status": "NOT_QUERIED",
         "related_checks": [code for code, name, _ in CHECKS if name == s.name]}
        for s in snapshot.resources
    ]
    routing = build_research_routes(snapshot, {**result, "source_ledger": source_ledger})
    route_by_code = {row["code"]: row for row in routing["routes"]}
    from msp_bonds_bond_search.research_requirements import build_document_requirements
    requirements = build_document_requirements(route_by_code)
    for check in result["checks"]:
        route = route_by_code[check["code"]]
        check.update(scope=route["scope"], route_status=route["status"],
                     route_sources=[p["source"] for p in route["providers"]],
                     missing_alternatives=route["missing_alternatives"],
                     document_guidance=requirements["guidance"][check["code"]])
    result["suggested_review_order"] = requirements["suggested_review_order"]
    result["observation_metadata"] = requirements["observation_metadata"]
    result["routing_summary"] = {
        "status": routing["status"],
        "policy_fingerprint": routing["policy_fingerprint"],
        "routed_checks": len(routing["routes"]),
        "unrouted_sources": routing["registry_sources_not_routed"],
    }
    if include_ledger:
        result["research_routes"] = routing
        for source in source_ledger:
            source["routed_checks"] = [
                row["code"] for row in routing["routes"]
                if any(p["source"] == source["source"] for p in row["providers"])
            ]
        rules_by_id = {r.rule_id: r for r in snapshot.rules}
        result["rule_ledger"] = [
            {"id": n, "policy_status": rules_by_id[n].status,
             "registry_topic": rules_by_id[n].topic,
             "registry_requirement": rules_by_id[n].requirement,
             "registry_procedure": rules_by_id[n].procedure,
             "registry_reference": rules_by_id[n].reference,
             "registry_note": rules_by_id[n].note,
             "scope": ("MANUAL_REVIEW_NOT_EXECUTED" if n in extension else
                       "CONTEXT_OR_DEVELOPMENT" if n in CONTEXT_ONLY else "MAPPED_NOT_EXECUTED"),
             "planned_checks": cover.get(n, [])}
            for n in ids
        ]
        result["source_ledger"] = source_ledger
    return result


def analyze_bond(isin: str, *, check_moex: bool = False, include_ledger: bool = False) -> dict:
    """Run one explicitly invoked, read-only research-planning request.

    The connected HOME MCP host performs caller authorization; this function
    never accepts caller-supplied "verified" facts or changes any remote data.
    """
    if not valid_isin(isin):
        return {"status": "INVALID_ISIN", "recommendation": "NONE"}
    sheet_id = os.environ.get("MSP_BONDS_POLICY_SPREADSHEET_ID", "").strip()
    if not sheet_id:
        return {"status": "NOT_CONFIGURED",
                "reason": "MSP_BONDS_POLICY_SPREADSHEET_ID is not configured locally",
                "recommendation": "NONE"}
    try:
        from msp_bonds_bond_search.google_source import load_from_existing_workspace
        snapshot = load_from_existing_workspace(sheet_id)
        # Internal full plan is needed by the routed review; compact callers
        # still receive only the lightweight routing fields.
        report = build_plan(snapshot, include_ledger=True)
        report["isin"] = isin
        from msp_bonds_bond_search.research_routes import review_routed_progress
        progress = review_routed_progress(snapshot, report, [])
        report["research_progress"] = {
            "status": progress["status"],
            "total_checks": progress["total_checks"],
            "reported_checks": progress["reported_checks"],
            "verified_checks": progress["verified_checks"],
            "not_started": progress["not_started"],
        }
        # Storage coverage is distinct from the initial blank plan. Never
        # report zero stored notes merely because the store is unavailable.
        from msp_bonds_bond_search.observation_runtime import summarize_local_context
        accumulated = summarize_local_context(snapshot, report)
        report["stored_observation_coverage"] = accumulated
        if accumulated.get("coverage_complete") is True:
            report["research_progress"] = {
                "status": "REVIEW_REQUIRED",
                "scope": "CURRENT_CONTEXT_REPORTED_NOT_VERIFIED",
                "total_checks": accumulated["total_checks"],
                "reported_checks": accumulated["reported_checks"],
                "verified_checks": 0,
                "not_started": [c["code"] for c in accumulated["checks"]
                                if c["state"] == "NOT_STARTED"],
            }
        else:
            report["research_progress"]["scope"] = "INITIAL_PLAN_ONLY"
            report["research_progress"]["stored_coverage_unknown"] = True
        if not include_ledger:
            for key in ("rule_ledger", "source_ledger", "research_routes"):
                del report[key]
    except Exception:
        # Never expose account identifiers, API responses, tokens or private paths.
        return {"status": "POLICY_UNAVAILABLE_OR_INVALID", "recommendation": "NONE"}

    report["isin"] = isin
    report["generated_at"] = datetime.now(timezone.utc).isoformat()
    report["moex_lookup"] = {"status": "NOT_REQUESTED"}
    report["moex_facts"] = {"status": "NOT_REQUESTED"}
    if check_moex:
        try:
            from msp_bonds_bond_search.discovery import lookup_moex_isin
            match = lookup_moex_isin(isin)
            report["moex_lookup"] = {
                "status": match.state,
                "matched": match.matched,
                "security_id": match.security_id if match.matched else "",
                "short_name": match.short_name if match.matched else "",
                "source_url": match.source_url,
                "fetched_at": match.fetched_at.isoformat(),
                "scan_complete": match.scan_complete,
            }
            if match.matched and match.security_id:
                from msp_bonds_bond_search.moex_bond_facts import fetch_moex_bond_facts
                report["moex_facts"] = fetch_moex_bond_facts(
                    isin,
                    match.security_id,
                    identifier_source_url=match.source_url,
                    identifier_fetched_at=match.fetched_at,
                )
            else:
                report["moex_facts"] = {
                    "status": "NOT_FETCHED",
                    "reason_code": "EXACT_MOEX_IDENTIFIER_NOT_CONFIRMED",
                }
        except Exception:
            report["moex_lookup"] = {"status": "INCONCLUSIVE", "reason": "MOEX_LOOKUP_FAILED"}
            report["moex_facts"] = {"status": "INCONCLUSIVE", "reason_code": "MOEX_FACTS_FAILED"}
    return report


def review_bond_observations(isin: str, policy_fingerprint: str, observations_json: str,
                             *, _write=False, _local_approval=False) -> dict:
    """Read-only validation of a bounded caller-reported batch; no persistence."""
    import json
    from msp_bonds_bond_search.observation_record import normalize_notes
    from msp_bonds_bond_search.research_routes import review_routed_progress

    if not valid_isin(isin):
        return {"status": "INVALID_ISIN"}
    if (not isinstance(policy_fingerprint, str) or not 0 < len(policy_fingerprint) <= 128
            or not isinstance(observations_json, str) or len(observations_json) > 128000):
        return {"status": "INVALID_OBSERVATION_REQUEST"}

    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("DUPLICATE_JSON_KEY")
            obj[key] = value
        return obj

    def reject_constant(_):
        raise ValueError("NONFINITE_JSON_CONSTANT")

    try:
        rows = json.loads(observations_json, object_pairs_hook=unique_object,
                          parse_constant=reject_constant)
        if not isinstance(rows, list) or len(rows) > 100:
            raise ValueError("INVALID_BATCH")
        required = {"check_code", "source", "outcome", "reference", "locator",
                    "reported_text", "observed_at"}
        for row in rows:
            if (not isinstance(row, dict) or not required <= row.keys()
                    or row.keys() - required - {"review_by", "document"}
                    or ("document" in row and not isinstance(row["document"], dict))
                    or any(not isinstance(row[key], str) for key in required)
                    or (row.get("review_by") is not None and not isinstance(row["review_by"], str))
                    or len(row["reference"]) > 500):
                raise ValueError("INVALID_ROW")
    except (ValueError, TypeError, RecursionError):
        return {"status": "INVALID_OBSERVATION_REQUEST"}

    sheet_id = os.environ.get("MSP_BONDS_POLICY_SPREADSHEET_ID", "").strip()
    if not sheet_id:
        return {"status": "NOT_CONFIGURED"}
    try:
        from msp_bonds_bond_search.google_source import load_from_existing_workspace
        snapshot = load_from_existing_workspace(sheet_id)
        plan = build_plan(snapshot, include_ledger=True)
        plan["isin"] = isin
    except Exception:
        return {"status": "POLICY_UNAVAILABLE_OR_INVALID"}
    if snapshot.fingerprint != policy_fingerprint:
        return {"status": "POLICY_CHANGED", "refresh_plan": True}

    try:
        clock = datetime.now(timezone.utc)
        notes = normalize_notes(snapshot, plan, [
            {**row, "subject": isin, "policy_fingerprint": policy_fingerprint}
            for row in rows
        ], now=clock)
        # Multiple distinct notes at the same locator can describe one attempt.
        # Deduplicate that projection without discarding any normalized note.
        keys = ("check_code", "source", "outcome", "reference", "locator", "observed_at")
        attempts = {}
        for note in notes["notes"]:
            key = tuple(note[k] for k in keys)
            attempts[key] = {k: note[k] for k in (*keys, "subject", "policy_fingerprint")}
        progress = review_routed_progress(snapshot, plan, list(attempts.values()), now=clock)
    except (ValueError, TypeError, OverflowError):
        return {"status": "INVALID_OBSERVATION_BATCH"}
    if _write or _local_approval:
        if not notes["notes"]:
            return {"status": "INVALID_OBSERVATION_BATCH", "persisted": False}
        from msp_bonds_bond_search.observation_runtime import (
            WRITE_ENV, _root, _open_existing, write_local_notes,
        )
        from msp_bonds_bond_search.observation_store import approve_exact_batch, batch_digest
        if _write:
            return write_local_notes(snapshot, plan, [
                {**row, "subject": isin, "policy_fingerprint": policy_fingerprint}
                for row in rows
            ], now=clock)
        # This branch is reachable only by the local CLI, not by an MCP parameter.
        # Escape control characters in displayed untrusted text.
        print(json.dumps(notes["notes"], ensure_ascii=True, indent=2))
        print("Exact batch digest:", batch_digest(notes))
        if input("Type APPROVE to allow one exact local note batch: ") != "APPROVE":
            return {"status": "LOCAL_APPROVAL_DECLINED"}
        import sqlite3
        try:
            with _open_existing(_root(), writable=True) as db:
                return approve_exact_batch(db, snapshot, plan, notes["notes"])
        except (ValueError, OSError, sqlite3.Error):
            return {"status": "RESEARCH_STORE_UNAVAILABLE_OR_REVIEW_REQUIRED"}
    # These are reported observations, not independently validated facts.
    return {
        "status": "REVIEW_REQUIRED", "isin": isin,
        "policy_fingerprint": policy_fingerprint,
        "persisted": False, "verified_facts": 0,
        "unique_notes": notes["unique_notes"],
        "exact_duplicates": notes["exact_duplicates"],
        "notes": notes["notes"],
        "research_progress": progress,
    }


def read_bond_observations(isin: str, policy_fingerprint: str, after_id: str = "", limit: int = 100) -> dict:
    """Read a bounded page of reported notes from the locally enabled store."""
    import re
    if not valid_isin(isin):
        return {"status": "INVALID_ISIN"}
    if (not isinstance(policy_fingerprint, str) or not 0 < len(policy_fingerprint) <= 128
            or type(limit) is not int or not 1 <= limit <= 100
            or not isinstance(after_id, str)
            or (after_id and not re.fullmatch(r"[0-9a-f]{64}", after_id))):
        return {"status": "INVALID_OBSERVATION_REQUEST"}
    from msp_bonds_bond_search.observation_runtime import ENABLE_ENV, read_local_notes
    if os.environ.get(ENABLE_ENV) != "1":
        return {"status": "RESEARCH_STORE_READ_DISABLED"}
    sheet_id = os.environ.get("MSP_BONDS_POLICY_SPREADSHEET_ID", "").strip()
    if not sheet_id:
        return {"status": "NOT_CONFIGURED"}
    try:
        from msp_bonds_bond_search.google_source import load_from_existing_workspace
        snapshot = load_from_existing_workspace(sheet_id)
        plan = build_plan(snapshot, include_ledger=True)
        plan["isin"] = isin
    except Exception:
        return {"status": "POLICY_UNAVAILABLE_OR_INVALID"}
    if snapshot.fingerprint != policy_fingerprint:
        return {"status": "POLICY_CHANGED", "refresh_plan": True}
    return read_local_notes(snapshot, plan, after_id=after_id, limit=limit)


def save_bond_observations(isin: str, policy_fingerprint: str, observations_json: str) -> dict:
    """Append reported observations under the locally configured write policy."""
    from msp_bonds_bond_search.observation_runtime import WRITE_ENV
    if os.environ.get(WRITE_ENV) != "1":
        return {"status": "RESEARCH_STORE_WRITE_DISABLED", "persisted": False}
    return review_bond_observations(isin, policy_fingerprint, observations_json, _write=True)
