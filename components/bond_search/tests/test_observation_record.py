import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from msp_bonds_bond_search.observation_record import normalize_notes
from msp_bonds_bond_search.research_routes import _FIELDS
from msp_bonds_bond_search.routes import EVIDENCE_ROUTES

NOW = datetime(2026, 1, 2, tzinfo=timezone.utc)


def fixture():
    names = sorted({n for names in EVIDENCE_ROUTES.values() for n in names} | {"context"})
    resources = [SimpleNamespace(name=n, url="https://example.invalid/", purpose="synthetic",
                                 procedure="synthetic", status="synthetic") for n in names]
    snapshot = SimpleNamespace(resources=resources, fingerprint="synthetic-v1",
                               assert_fresh=lambda: None)
    plan = {"isin": "synthetic-subject", "methodology": {"fingerprint": snapshot.fingerprint},
            "checks": [{"code": c, "planned_source": EVIDENCE_ROUTES[g[0]][0] if g else "context"}
                       for c, (_, g) in _FIELDS.items()],
            "source_ledger": [{"source": n} for n in names]}
    return snapshot, plan


def row(**changes):
    return dict({"subject": "synthetic-subject", "policy_fingerprint": "synthetic-v1",
                 "check_code": "financial_statements", "source": "ФНС — БФО",
                 "reference": "synthetic-reference", "locator": "section A",
                 "reported_text": "synthetic observation",
                 "observed_at": "2026-01-01T12:00:00+00:00"}, **changes)


def document(**changes):
    # Synthetic identifier, not a registry lookup.
    return dict({"scope": "ISSUER", "identifier_type": "INN", "identifier": "9999999998",
                 "document_id": "synthetic-doc", "artifact_sha256": "a"*64,
                 "document_date": "2026-01-01"}, **changes)


class ObservationRecordTests(unittest.TestCase):
    def normalize(self, *notes):
        s, p = fixture()
        return normalize_notes(s, p, notes, now=NOW)

    def test_document_metadata_is_reported_only(self):
        r = self.normalize(row(document=document(), reference="https://example.invalid/a"))
        self.assertEqual(r["notes"][0]["document"], document())
        self.assertEqual(r["notes"][0]["verification_status"], "REPORTED_UNVERIFIED")
        self.assertFalse(r["notes"][0]["reusable_as_verified_fact"])

    def test_document_wrong_scope_identity_and_source_rejected(self):
        for doc, ref in ((document(scope="ISSUE", identifier_type="ISIN", identifier="synthetic-subject"),
                          "https://example.invalid/a"),
                         (document(identifier="9999999999"), "https://example.invalid/a"),
                         (document(), "https://other.invalid/a"),
                         (document(artifact_sha256="bad"), "https://example.invalid/a"),
                         (document(document_date="2026-01-03"), "https://example.invalid/a")):
            with self.subTest(doc=doc, ref=ref), self.assertRaises(ValueError):
                self.normalize(row(document=doc, reference=ref))
        with self.assertRaisesRegex(ValueError, "DOCUMENT_SUBJECT_MISMATCH"):
            self.normalize(row(check_code="issue_identity", source="MOEX ISS",
                               document=document(scope="ISSUE", identifier_type="ISIN",
                                                 identifier="other"), reference="https://example.invalid/a"))

    def test_issue_document_exact_subject(self):
        r = self.normalize(row(check_code="issue_identity", source="MOEX ISS",
                               document=document(scope="ISSUE", identifier_type="ISIN",
                                                 identifier="synthetic-subject"), reference="https://example.invalid/a"))
        self.assertEqual(r["notes"][0]["document"]["identifier"], "synthetic-subject")

    def test_document_fields_reject_untrusted_verification_status(self):
        with self.assertRaisesRegex(ValueError, "INVALID_DOCUMENT_METADATA"):
            self.normalize(row(document=document(verified=True), reference="https://example.invalid/a"))

    def test_empty(self):
        self.assertEqual(self.normalize()["unique_notes"], 0)

    def test_exact_duplicate_and_timezone(self):
        result = self.normalize(row(), row(observed_at="2026-01-01T13:00:00+01:00"))
        self.assertEqual(result["unique_notes"], 1)
        self.assertEqual(result["exact_duplicates"], 1)

    def test_different_locator_preserved(self):
        self.assertEqual(self.normalize(row(), row(locator="section B"))["unique_notes"], 2)

    def test_review_triage_is_not_fact_freshness(self):
        r = self.normalize(row(), row(locator="B", review_by="2026-01-02T00:00:00+00:00"),
                           row(locator="C", review_by="2026-01-03T00:00:00+00:00", verified=True))
        self.assertEqual([n["review_status"] for n in r["notes"]],
                         ["REVIEW_DATE_UNKNOWN", "REVIEW_DUE", "REVIEW_NOT_YET_DUE"])
        self.assertEqual(r["verified_facts"], 0)
        self.assertTrue(all(not n["reusable_as_verified_fact"] for n in r["notes"]))

    def test_conflicting_review_hint(self):
        with self.assertRaisesRegex(ValueError, "CONFLICTING_REVIEW_HINT"):
            self.normalize(row(), row(review_by="2026-01-03T00:00:00+00:00"))

    def test_context_and_source(self):
        for changes in ({"subject": "other"}, {"policy_fingerprint": "old"},
                        {"source": "Smart-Lab"}, {"check_code": "unknown"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.normalize(row(**changes))

    def test_dates(self):
        for changes in ({"observed_at": "2026-01-01"}, {"observed_at": "2026-01-03T00:00:00+00:00"},
                        {"review_by": "2025-12-31T00:00:00+00:00"}, {"review_by": "bad"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.normalize(row(**changes))

    def test_required_fields_and_limits(self):
        for changes in ({"reference": ""}, {"locator": ""}, {"reported_text": "x"*1001}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.normalize(row(**changes))
        with self.assertRaisesRegex(ValueError, "INVALID_NOTE_COUNT"):
            self.normalize(*([row()] * 2001))


if __name__ == "__main__":
    unittest.main()
