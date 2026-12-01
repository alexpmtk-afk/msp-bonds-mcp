import sqlite3
import unittest
from msp_bonds_bond_search.observation_store import initialize_store, save_notes, summarize_context
from test_observation_record import fixture, row, NOW


class ContextSummaryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        initialize_store(self.db)
        self.snapshot, self.plan = fixture()

    def save(self, *notes):
        return save_notes(self.db, self.snapshot, self.plan, notes, now=NOW)

    def summary(self):
        return summarize_context(self.db, self.snapshot, self.plan, now=NOW)

    def test_empty(self):
        r = self.summary()
        self.assertTrue(r["coverage_complete"])
        self.assertEqual(r["reported_checks"], 0)
        self.assertEqual(r["verified_checks"], 0)
        self.assertTrue(all(c["state"] == "NOT_STARTED" for c in r["checks"]))

    def test_conflict_and_review_dates_remain_visible(self):
        self.save(row(), row(locator="B", outcome="CONFLICT_REPORTED",
                             review_by=NOW.isoformat()))
        self.save(row(locator="C", review_by="2026-01-03T00:00:00+00:00"))
        r = self.summary()
        c = next(c for c in r["checks"] if c["code"] == "financial_statements")
        self.assertEqual(r["total_notes"], 3)
        self.assertEqual(c["state"], "CONFLICT_REPORTED")
        self.assertEqual(c["review_hints"], {"REVIEW_DATE_UNKNOWN": 1,
                                             "REVIEW_DUE": 1,
                                             "REVIEW_NOT_YET_DUE": 1})
        self.assertFalse(c["verified"])

    def test_other_policy_not_merged(self):
        self.save(row())
        self.snapshot.fingerprint = "different"
        self.plan["methodology"]["fingerprint"] = "different"
        self.assertEqual(self.summary()["total_notes"], 0)

    def test_bad_payload_refused(self):
        self.save(row())
        self.db.execute("UPDATE research_notes_v1 SET payload='{}'")
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "STORED_NOTE_REVIEW_REQUIRED"):
            self.summary()

    def test_oversize_context_not_silently_truncated(self):
        self.db.executemany("INSERT INTO research_notes_v1 VALUES (?,?,?,?)",
                            [(str(i), self.plan["isin"], self.snapshot.fingerprint, "{}")
                             for i in range(2001)])
        self.db.commit()
        r = self.summary()
        self.assertFalse(r["coverage_complete"])
        self.assertEqual(r["status"], "CONTEXT_TOO_LARGE_REVIEW_REQUIRED")
        self.assertNotIn("checks", r)


if __name__ == "__main__":
    unittest.main()
