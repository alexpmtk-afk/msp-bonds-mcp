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
        rules=[SimpleNamespace(rule_id=n, status="ДЕЙСТВУЕТ") for n in range(1, rule_count + 1)],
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

    def test_routing_failure_is_not_reported_as_success(self):
        with patch.dict(os.environ, {"MSP_BONDS_POLICY_SPREADSHEET_ID": "synthetic-id"}), \
                patch("msp_bonds_bond_search.google_source.load_from_existing_workspace",
                      return_value=sample_snapshot()), \
                patch("msp_bonds_bond_search.research_routes.build_research_routes",
                      side_effect=ValueError("private details")):
            p = analyze_bond("RU000A10FGE6")
        self.assertEqual(p["status"], "POLICY_UNAVAILABLE_OR_INVALID")
        self.assertNotIn("private details", repr(p))


if __name__ == "__main__":
    unittest.main()
