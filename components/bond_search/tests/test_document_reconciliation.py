from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import unittest

from msp_bonds_bond_search.document_reconciliation import DocumentCapture, compare_captures

NOW = datetime(2026, 12, 2, tzinfo=timezone.utc)
DATA = b"synthetic document version 1"


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.a = DocumentCapture("synthetic-A", "synthetic-registry", "org-1",
                                 "ORGANIZATION", "", "doc-1", "v1",
                                 sha256(DATA).hexdigest(), NOW)
        self.b = replace(self.a, provider="synthetic-B")

    def compare(self, a=None, b=None, data=DATA, **kwargs):
        return compare_captures(a or self.a, DATA, b or self.b, data, now=NOW,
                                max_capture_age=kwargs.get("age", timedelta(days=1)))

    def test_exact_match_remains_candidate_only(self):
        r = self.compare()
        self.assertEqual(r["status"], "MATCHING_DOCUMENT_CANDIDATE")
        self.assertFalse(r["automatic_fact_reuse"])
        self.assertTrue(r["human_review_required"])
        self.assertEqual(r["independent_source_verification"], "NOT_ESTABLISHED")
        self.assertEqual(r["fact_currentness"], "NOT_ESTABLISHED")

    def test_identifier_namespace_matters(self):
        for other in (replace(self.b, namespace="other"), replace(self.b, organization_id="org-2")):
            with self.subTest(other=other):
                self.assertIn("ORGANIZATION_IDENTITY_MISMATCH", self.compare(b=other)["reasons"])

    def test_scope_and_object_id_must_match(self):
        a = replace(self.a, scope="OBJECT", object_id="object-a")
        b = replace(self.b, scope="OBJECT", object_id="object-b")
        self.assertIn("OBJECT_SCOPE_MISMATCH", self.compare(a=a, b=b)["reasons"])
        self.assertIn("OBJECT_SCOPE_MISMATCH", self.compare(b=b)["reasons"])

    def test_changed_version(self):
        self.assertIn("DOCUMENT_VERSION_MISMATCH", self.compare(b=replace(self.b, revision="v2"))["reasons"])

    def test_changed_bytes(self):
        data = b"synthetic document version 2"
        b = replace(self.b, artifact_sha256=sha256(data).hexdigest())
        self.assertIn("DOCUMENT_BYTES_DIFFER", self.compare(b=b, data=data)["reasons"])

    def test_false_hash_rejected(self):
        with self.assertRaisesRegex(ValueError, "ARTIFACT_INTEGRITY_MISMATCH"):
            self.compare(data=b"tampered")

    def test_same_provider_not_independent(self):
        self.assertIn("SAME_PROVIDER_LABEL", self.compare(b=self.a)["reasons"])

    def test_old_capture_requires_review(self):
        b = replace(self.b, retrieved_at=NOW - timedelta(days=2))
        self.assertIn("CAPTURE_REVIEW_DUE", self.compare(b=b)["reasons"])

    def test_future_or_naive_timestamp_refused(self):
        for time in (NOW + timedelta(seconds=1), NOW.replace(tzinfo=None)):
            with self.subTest(time=time), self.assertRaisesRegex(ValueError, "INVALID_CAPTURE_TIME"):
                self.compare(b=replace(self.b, retrieved_at=time))

    def test_missing_object_id_or_recency_policy_refused(self):
        with self.assertRaisesRegex(ValueError, "INVALID_OBJECT_SCOPE"):
            self.compare(b=replace(self.b, scope="OBJECT"))
        with self.assertRaisesRegex(ValueError, "INVALID_CAPTURE_AGE_POLICY"):
            self.compare(age=timedelta(0))

    def test_organization_scope_refuses_object_identifier(self):
        with self.assertRaisesRegex(ValueError, "INVALID_OBJECT_SCOPE"):
            self.compare(b=replace(self.b, object_id="unexpected"))


if __name__ == "__main__":
    unittest.main()
