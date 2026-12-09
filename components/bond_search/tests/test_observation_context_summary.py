import sqlite3
import unittest
from msp_bonds_bond_search.observation_store import initialize_store, save_notes, summarize_context
from test_observation_record import fixture, row, document, NOW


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

    def test_scope_and_review_flags(self):
        self.save(row(), row(locator="B", outcome="SOURCE_UNAVAILABLE",
                             review_by=NOW.isoformat()))
        self.save(row(check_code="issue_identity", source="MOEX ISS",
                      locator="C", review_by="2026-01-03T00:00:00+00:00"))
        summary = self.summary()
        by_code = {c["code"]: c for c in summary["checks"]}
        self.assertEqual(by_code["financial_statements"]["scope"], "ISSUER")
        self.assertEqual(by_code["issue_identity"]["scope"], "ISSUE")
        self.assertIn("SOURCE_GAP_REPORTED", by_code["financial_statements"]["review_flags"])
        self.assertIn("REVIEW_HINT_DUE", by_code["financial_statements"]["review_flags"])
        self.assertIn("REVIEW_DATE_UNKNOWN", by_code["financial_statements"]["review_flags"])
        self.assertIn("OBSERVATIONS_UNVERIFIED", by_code["issue_identity"]["review_flags"])
        self.assertEqual(by_code["issue_identity"]["fact_currentness"], "NOT_ESTABLISHED")
        self.assertEqual(by_code["financial_statements"]["last_observed_at"], row()["observed_at"])
        self.assertEqual(sum(g["total_notes"] for g in summary["scope_groups"]), 3)
        self.assertEqual(sum(len(g["checks"]) for g in summary["scope_groups"]), len(by_code))
        self.assertEqual(summary["issuer_identity_binding"], "NOT_ESTABLISHED")

    def test_no_cross_subject_reuse_even_with_identical_text(self):
        self.save(row())
        self.plan["isin"] = "other-synthetic-subject"
        self.save(row(subject=self.plan["isin"]))
        summary = self.summary()
        self.assertEqual(summary["total_notes"], 1)
        self.assertEqual(summary["cross_subject_reuse"],
                         "NOT_PERMITTED_WITHOUT_VERIFIED_IDENTITY_AND_PROVENANCE")

    def test_missing_check_has_no_observation_dates(self):
        summary = self.summary()
        for c in summary["checks"]:
            self.assertEqual(c["review_flags"], ["NO_STORED_OBSERVATIONS"])
            self.assertIsNone(c["first_observed_at"])
            self.assertIsNone(c["last_observed_at"])
            self.assertEqual(c["fact_currentness"], "NOT_ESTABLISHED")

    def test_reported_document_versions_and_legacy_rows(self):
        legacy = self.save(row())
        self.assertEqual(legacy["inserted"], 1)
        self.save(row(document=document(), reference="https://example.invalid/a"),
                  row(document=document(), reference="https://example.invalid/a", locator="B"),
                  row(document=document(artifact_sha256="b"*64), reference="https://example.invalid/a", locator="C"))
        meta = self.summary()["document_metadata"]
        self.assertEqual(meta["metadata_notes"], 3)
        self.assertEqual(meta["legacy_or_unstructured_notes"], 1)
        self.assertEqual(meta["reported_documents"], 1)
        self.assertEqual(meta["reported_artifact_versions"], 2)
        self.assertEqual(meta["repeated_reported_artifact_observations"], 1)
        self.assertEqual(meta["documents_with_multiple_reported_versions"], 1)
        self.assertFalse(meta["skip_source_review_permitted"])
        self.assertEqual(self.summary()["issuer_identity_binding"], "NOT_ESTABLISHED")

    def test_reported_issuer_identifier_conflict_does_not_bind(self):
        self.save(row(document=document(), reference="https://example.invalid/a"),
                  row(document=document(identifier="9999999980"), reference="https://example.invalid/a", locator="B"))
        result = self.summary()
        self.assertTrue(result["document_metadata"]["issuer_identifier_conflict_reported"])
        self.assertEqual(result["issuer_identity_binding"], "NOT_ESTABLISHED")
        self.assertEqual(result["verified_checks"], 0)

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
