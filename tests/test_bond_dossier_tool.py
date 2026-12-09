"""No-network checks for the read-only dossier MCP entrypoint."""
import os
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from msp_bonds_mcp.core.bond_dossier import CHECKS, build_plan, analyze_bond, valid_isin


def sample_snapshot(rule_count=97):
    from msp_bonds_bond_search.routes import EVIDENCE_ROUTES
    from msp_bonds_bond_search.research_routes import _FIELDS
    names = {name for _, name, _ in CHECKS}
    names.update(name for _, groups in _FIELDS.values()
                 for group in groups for name in EVIDENCE_ROUTES[group])
    names.update("extra-registered-source-" + str(i) for i in range(26 - len(names)))
    return SimpleNamespace(
        rules=[SimpleNamespace(rule_id=n, status="ДЕЙСТВУЕТ",
                               topic="synthetic topic", requirement="synthetic requirement",
                               procedure="synthetic procedure", reference="synthetic reference",
                               note="synthetic note") for n in range(1, rule_count + 1)],
        resources=[SimpleNamespace(name=n, url="https://example.invalid/",
                                   purpose="synthetic purpose", procedure="synthetic procedure",
                                   status="synthetic status") for n in sorted(names)],
        fingerprint="synthetic-policy",
        fetched_at=datetime.now(timezone.utc),
        assert_fresh=lambda: None,
    )


class DossierToolTests(unittest.TestCase):
    def test_valid_isin_with_check_digit(self):
        self.assertTrue(valid_isin("RU000A10FGE6"))
        self.assertFalse(valid_isin("RU000A10FGE7"))
        self.assertFalse(valid_isin("RU000A10FGE6\n"))

    def test_no_local_policy_config_causes_no_external_access(self):
        with patch.dict(os.environ, {"MSP_BONDS_POLICY_SPREADSHEET_ID": ""}):
            result = analyze_bond("RU000A10FGE6", check_moex=True)
        self.assertEqual(result["status"], "NOT_CONFIGURED")

    def test_covers_all_97_rules_without_false_positives(self):
        plan = build_plan(sample_snapshot(), include_ledger=True)
        self.assertEqual(plan["methodology"]["rules"], 97)
        self.assertEqual(plan["methodology"]["mapped_checks"], 27)
        self.assertGreaterEqual(plan["methodology"]["registered_sources"], 26)
        self.assertEqual(len(plan["rule_ledger"]), 97)
        self.assertEqual(plan["recommendation"], "NONE")
        self.assertEqual(plan["gates"]["FULL_DOSSIER"], "NOT_READY")
        self.assertTrue(all(x["status"] == "NOT_COLLECTED" for x in plan["checks"]))

    def test_workflow_rule_mapping(self):
        plan = build_plan(sample_snapshot(), include_ledger=True)
        ledger = {row["id"]: row for row in plan["rule_ledger"]}
        for n in (95, 96):
            self.assertEqual(ledger[n]["scope"], "CONTEXT_OR_DEVELOPMENT")
            self.assertEqual(ledger[n]["planned_checks"], [])
        self.assertEqual(ledger[97]["scope"], "MAPPED_NOT_EXECUTED")
        self.assertEqual(ledger[97]["planned_checks"], [code for code, _, _ in CHECKS])
        self.assertEqual(plan["methodology"]["executed_credit_checks"], 0)
        self.assertEqual(plan["source_status"], "NOT_QUERIED")
        self.assertEqual(len(plan["source_ledger"]), 26)

    def test_stale_policy_rejected(self):
        with self.assertRaisesRegex(ValueError, "CANONICAL_RULES"):
            build_plan(sample_snapshot(94))

    def test_unmapped_future_rule_rejected(self):
        with self.assertRaisesRegex(ValueError, "RULES_WITHOUT_MAPPING_OR_CONTEXT"):
            build_plan(sample_snapshot(98))

    def test_111_rules_preserved_without_expanding_automation(self):
        plan = build_plan(sample_snapshot(111), include_ledger=True)
        self.assertEqual(plan["methodology"]["rules"], 111)
        self.assertEqual(plan["methodology"]["manual_extension_count"], 14)
        self.assertEqual(plan["manual_extension"]["rule_ids"], list(range(98, 112)))
        self.assertFalse(plan["manual_extension"]["automatic_execution"])
        self.assertEqual(plan["methodology"]["executed_credit_checks"], 0)
        self.assertEqual(len(plan["checks"]), 27)
        self.assertEqual(len(plan["rule_ledger"]), 111)
        self.assertTrue(all(r["scope"] == "MANUAL_REVIEW_NOT_EXECUTED" and not r["planned_checks"]
                            for r in plan["rule_ledger"] if r["id"] >= 98))
        self.assertEqual(plan["recommendation"], "NONE")

    def test_unreviewed_rule_after_extension_rejected(self):
        with self.assertRaisesRegex(ValueError, "RULES_WITHOUT_MAPPING_OR_CONTEXT"):
            build_plan(sample_snapshot(112))

    def test_skipped_rule_rejected(self):
        broken = sample_snapshot()
        broken.rules.pop()
        broken.rules.append(SimpleNamespace(rule_id=98, status="ДЕЙСТВУЕТ"))
        with self.assertRaisesRegex(ValueError, "CANONICAL_RULES"):
            build_plan(broken)

    def test_disconnected_policy_returns_safe_status(self):
        with patch.dict(os.environ, {"MSP_BONDS_POLICY_SPREADSHEET_ID": "synthetic-id"}):
            result = analyze_bond("RU000A10FGE6")
        self.assertEqual(result["status"], "POLICY_UNAVAILABLE_OR_INVALID")

    def test_compact_plan_returns_all_routes_without_full_ledger(self):
        p = build_plan(sample_snapshot())
        self.assertEqual(p["routing_summary"]["routed_checks"], 27)
        self.assertNotIn("research_routes", p)
        self.assertNotIn("source_ledger", p)
        self.assertTrue(all(c["route_sources"][0] == c["planned_source"]
                            for c in p["checks"]))
        self.assertTrue(all(c["route_status"] == "ROUTE_ONLY_NOT_VERIFIED"
                            and not c["primary_evidence_verified"] for c in p["checks"]))

    def test_full_plan_preserves_alternatives_and_source_ledger(self):
        p = build_plan(sample_snapshot(), include_ledger=True)
        self.assertEqual(p["research_routes"]["policy_fingerprint"], "synthetic-policy")
        self.assertEqual(len(p["research_routes"]["routes"]), 27)
        ratings = next(c for c in p["checks"] if c["code"] == "issue_rating")
        self.assertIn("АКРА", ratings["route_sources"])
        source = next(r for r in p["source_ledger"] if r["source"] == "АКРА")
        self.assertIn("issue_rating", source["routed_checks"])
        self.assertEqual(source["status"], "NOT_QUERIED")

    def test_missing_alternative_remains_visible(self):
        s = sample_snapshot()
        s.resources = [r for r in s.resources if r.name != "НРА"]
        s.resources.append(SimpleNamespace(name="replacement", url="https://example.invalid/",
                                           purpose="synthetic", procedure="", status="synthetic"))
        p = build_plan(s)
        self.assertIn("НРА", next(c for c in p["checks"]
                                   if c["code"] == "issue_rating")["missing_alternatives"])

    def test_analyze_initial_progress_no_market_fetch(self):
        with patch.dict(os.environ, {"MSP_BONDS_POLICY_SPREADSHEET_ID": "synthetic-id"}), \
                patch("msp_bonds_bond_search.google_source.load_from_existing_workspace",
                      return_value=sample_snapshot()), \
                patch("msp_bonds_bond_search.discovery.lookup_moex_isin") as lookup:
            for full in (False, True):
                p = analyze_bond("RU000A10FGE6", include_ledger=full)
                self.assertEqual(p["status"], "RESEARCH_NOT_COMPLETED")
                self.assertEqual(p["research_progress"]["reported_checks"], 0)
                self.assertEqual(p["research_progress"]["verified_checks"], 0)
                self.assertEqual(len(p["research_progress"]["not_started"]), 27)
                self.assertEqual("research_routes" in p, full)
                self.assertEqual("rule_ledger" in p, full)
                self.assertEqual(p["recommendation"], "NONE")
                self.assertEqual(p["moex_lookup"]["status"], "NOT_REQUESTED")
            lookup.assert_not_called()

    def test_accumulated_coverage_replaces_only_reported_progress(self):
        import sqlite3
        from msp_bonds_bond_search.observation_store import initialize_store, save_notes, summarize_context
        snapshot = sample_snapshot()
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        initialize_store(db)
        plan = build_plan(snapshot, include_ledger=True)
        plan["isin"] = "RUZZZZZZZZZ4"
        row = {"subject": plan["isin"], "policy_fingerprint": snapshot.fingerprint,
               "check_code": "financial_statements", "source": "ФНС — БФО",
               "outcome": "CONFLICT_REPORTED", "reference": "synthetic",
               "locator": "section A", "reported_text": "synthetic conflict",
               "observed_at": "2026-01-01T00:00:00+00:00"}
        save_notes(db, snapshot, plan, [row])
        with patch.dict(os.environ, {"MSP_BONDS_POLICY_SPREADSHEET_ID": "synthetic-id"}), \
                patch("msp_bonds_bond_search.google_source.load_from_existing_workspace",
                      return_value=snapshot), \
                patch("msp_bonds_bond_search.observation_runtime.summarize_local_context",
                      side_effect=lambda s, p: summarize_context(db, s, p)):
            report = analyze_bond(plan["isin"])
        self.assertEqual(report["research_progress"]["reported_checks"], 1)
        self.assertEqual(report["research_progress"]["verified_checks"], 0)
        self.assertNotIn("financial_statements", report["research_progress"]["not_started"])
        self.assertEqual(report["status"], "RESEARCH_NOT_COMPLETED")
        self.assertEqual(report["recommendation"], "NONE")
        self.assertEqual(report["gates"]["FULL_DOSSIER"], "NOT_READY")
        self.assertNotIn("rule_ledger", report)
        check = next(c for c in report["stored_observation_coverage"]["checks"]
                     if c["code"] == "financial_statements")
        self.assertEqual(check["state"], "CONFLICT_REPORTED")

    def test_unavailable_store_is_not_empty_store(self):
        for status in ("RESEARCH_STORE_READ_DISABLED",
                       "RESEARCH_STORE_UNAVAILABLE_OR_REVIEW_REQUIRED",
                       "CONTEXT_TOO_LARGE_REVIEW_REQUIRED"):
            with self.subTest(status=status), \
                    patch.dict(os.environ, {"MSP_BONDS_POLICY_SPREADSHEET_ID": "synthetic-id"}), \
                    patch("msp_bonds_bond_search.google_source.load_from_existing_workspace",
                          return_value=sample_snapshot()), \
                    patch("msp_bonds_bond_search.observation_runtime.summarize_local_context",
                          return_value={"status": status, "coverage_complete": False,
                                        "verified_checks": 0}):
                report = analyze_bond("RUZZZZZZZZZ4")
            self.assertEqual(report["stored_observation_coverage"]["status"], status)
            self.assertTrue(report["research_progress"]["stored_coverage_unknown"])
            self.assertEqual(report["research_progress"]["scope"], "INITIAL_PLAN_ONLY")
            self.assertEqual(report["recommendation"], "NONE")

    def test_routing_failure_is_not_reported_as_success(self):
        with patch.dict(os.environ, {"MSP_BONDS_POLICY_SPREADSHEET_ID": "synthetic-id"}), \
                patch("msp_bonds_bond_search.google_source.load_from_existing_workspace",
                      return_value=sample_snapshot()), \
                patch("msp_bonds_bond_search.research_routes.build_research_routes",
                      side_effect=ValueError("private details")):
            p = analyze_bond("RU000A10FGE6")
        self.assertEqual(p["status"], "POLICY_UNAVAILABLE_OR_INVALID")
        self.assertNotIn("private details", repr(p))

    def test_document_guidance_and_suggested_review_order(self):
        p = build_plan(sample_snapshot())
        codes = [c["code"] for c in p["checks"]]
        order = p["suggested_review_order"]
        self.assertEqual(set(order), set(codes))
        self.assertEqual(len(order), 27)
        for c in p["checks"]:
            g = c["document_guidance"]
            self.assertTrue(g["document_candidates"])
            self.assertTrue(g["inspection_topics"])
            self.assertEqual(g["status"], "GUIDANCE_ONLY_NOT_VERIFIED")
            self.assertTrue(all(order.index(dep) < order.index(c["code"])
                                for dep in g["review_after"]))
        self.assertEqual(order[-1], "risk_conclusion")
        self.assertIn("reporting_period_if_applicable", p["observation_metadata"])

    def test_detailed_rules_are_current_catalog_values(self):
        s = sample_snapshot()
        s.rules[17].procedure = "changed synthetic procedure"
        p = build_plan(s, include_ledger=True)
        row = next(r for r in p["rule_ledger"] if r["id"] == 18)
        self.assertEqual(row["registry_procedure"], "changed synthetic procedure")
        self.assertEqual(row["scope"], "MAPPED_NOT_EXECUTED")
        self.assertNotIn("rule_ledger", build_plan(s))

    def test_guidance_rejects_incomplete_or_duplicate_checks(self):
        from msp_bonds_bond_search.research_requirements import build_document_requirements
        codes = [code for code, _, _ in CHECKS]
        for invalid in (codes[:-1], codes + [codes[0]], codes[:-1] + ["unknown"]):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "CHECK_MISMATCH"):
                build_document_requirements(invalid)


class ObservationExchangeTests(unittest.TestCase):
    def setUp(self):
        import json
        self.json = json
        self.snapshot = sample_snapshot()
        self.env = patch.dict(os.environ, {"MSP_BONDS_POLICY_SPREADSHEET_ID": "synthetic-id"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.reader = patch("msp_bonds_bond_search.google_source.load_from_existing_workspace",
                            return_value=self.snapshot)
        self.reader.start()
        self.addCleanup(self.reader.stop)

    def row(self, **changes):
        return dict({"check_code": "financial_statements", "source": "ФНС — БФО",
                     "outcome": "EVIDENCE_REPORTED", "reference": "fixture",
                     "locator": "section A", "reported_text": "synthetic note",
                     "observed_at": "2026-01-01T00:00:00+00:00"}, **changes)

    def call(self, rows, fingerprint="synthetic-policy"):
        from msp_bonds_mcp.core.bond_dossier import review_bond_observations
        return review_bond_observations("RU000A10FGE6", fingerprint, self.json.dumps(rows))

    def test_batch_and_duplicate(self):
        r = self.call([self.row(), self.row()])
        self.assertEqual(r["status"], "REVIEW_REQUIRED")
        self.assertEqual(r["unique_notes"], 1)
        self.assertEqual(r["exact_duplicates"], 1)
        self.assertEqual(r["research_progress"]["reported_checks"], 1)
        self.assertEqual(r["verified_facts"], 0)
        self.assertFalse(r["persisted"])

    def test_multiple_notes_preserve_one_attempt(self):
        r = self.call([self.row(), self.row(reported_text="second observation")])
        self.assertEqual(r["unique_notes"], 2)
        check = next(c for c in r["research_progress"]["checks"]
                     if c["code"] == "financial_statements")
        self.assertEqual(len(check["attempts"]), 1)

    def test_gap_and_conflict_remain_visible(self):
        r = self.call([self.row(outcome="SOURCE_UNAVAILABLE"),
                       self.row(outcome="CONFLICT_REPORTED")])
        check = next(c for c in r["research_progress"]["checks"]
                     if c["code"] == "financial_statements")
        self.assertEqual(check["state"], "CONFLICT_REPORTED")
        self.assertFalse(check["verified"])

    def test_stale_policy(self):
        self.assertEqual(self.call([], "old")["status"], "POLICY_CHANGED")

    def test_invalid_input_no_read(self):
        from msp_bonds_mcp.core.bond_dossier import review_bond_observations
        for raw in ('[{"x":1,"x":2}]', '[NaN]', '{}', '['*10000, ' '*128001):
            self.assertEqual(review_bond_observations("RU000A10FGE6", "synthetic-policy", raw)["status"],
                             "INVALID_OBSERVATION_REQUEST")
        self.assertEqual(self.call([self.row(verified=True)])["status"], "INVALID_OBSERVATION_REQUEST")
        self.assertEqual(self.call([self.row()]*101)["status"], "INVALID_OBSERVATION_REQUEST")
        # Invalid payloads do not touch the policy reader.
        from msp_bonds_bond_search.google_source import load_from_existing_workspace
        load_from_existing_workspace.assert_not_called()

    def test_unrelated_source_and_outcome(self):
        for row in (self.row(source="Smart-Lab"), self.row(outcome="VERIFIED")):
            self.assertEqual(self.call([row])["status"], "INVALID_OBSERVATION_BATCH")

    def test_empty_batch_and_no_market_request(self):
        with patch("msp_bonds_bond_search.discovery.lookup_moex_isin") as lookup:
            r = self.call([])
        self.assertEqual(len(r["research_progress"]["not_started"]), 27)
        lookup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
