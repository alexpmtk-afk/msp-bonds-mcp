import unittest
from datetime import datetime, timezone
from msp_bonds_bond_search.research_progress import review_progress

NOW = datetime(2026, 1, 2, tzinfo=timezone.utc)
PLAN = {"isin": "synthetic-subject", "methodology": {"fingerprint": "synthetic-v1"},
        "checks": [{"code": "identity"}, {"code": "financials"}],
        "source_ledger": [{"source": "registry"}, {"source": "statement"}]}


def observation(**changes):
    return dict({"subject": "synthetic-subject", "policy_fingerprint": "synthetic-v1",
                 "check_code": "identity", "source": "registry", "outcome": "EVIDENCE_REPORTED",
                 "observed_at": "2026-01-01T12:00:00+00:00", "reference": "synthetic-document",
                 "locator": "page 1"}, **changes)


class ResearchProgressTests(unittest.TestCase):
    def review(self, *rows):
        return review_progress(PLAN, rows, now=NOW)

    def test_empty(self):
        r = self.review()
        self.assertEqual(r["not_started"], ["identity", "financials"])
        self.assertEqual(r["reported_checks"], 0)

    def test_full_reported_coverage_is_not_verification(self):
        r = self.review(observation(), observation(check_code="financials", source="statement", verified=True))
        self.assertEqual(r["reported_checks"], 2)
        self.assertEqual(r["verified_checks"], 0)
        self.assertEqual(r["status"], "REVIEW_REQUIRED")
        self.assertTrue(all(not c["verified"] for c in r["checks"]))

    def test_gap_and_conflict(self):
        r = self.review(observation(), observation(outcome="CONFLICT_REPORTED"),
                        observation(check_code="financials", outcome="SOURCE_UNAVAILABLE"))
        self.assertEqual([c["state"] for c in r["checks"]], ["CONFLICT_REPORTED", "GAP_REPORTED"])

    def test_context_mismatch(self):
        for changes in ({"subject": "other"}, {"policy_fingerprint": "old"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.review(observation(**changes))

    def test_unknown_check_source_or_outcome(self):
        for changes in ({"check_code": "unknown"}, {"source": "unknown"}, {"outcome": "VERIFIED"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.review(observation(**changes))

    def test_required_locator(self):
        with self.assertRaises(ValueError):
            self.review(observation(locator=""))

    def test_time(self):
        for t in ("invalid", "2026-01-01T12:00:00", "2026-01-03T00:00:00+00:00"):
            with self.subTest(t=t), self.assertRaises(ValueError):
                self.review(observation(observed_at=t))

    def test_duplicate_normalized_time(self):
        with self.assertRaises(ValueError):
            self.review(observation(), observation(observed_at="2026-01-01T13:00:00+01:00"))

    def test_duplicate_plan(self):
        with self.assertRaises(ValueError):
            review_progress(dict(PLAN, checks=PLAN["checks"] * 2), [], now=NOW)

    def test_bounded_batch(self):
        with self.assertRaises(ValueError):
            self.review(*([observation()] * 2001))
