import unittest
from decimal import Decimal
from msp_bonds_vtb_reports.record_reconciliation import Record, reconcile, stable_key, payload_hash


def record(ref, broker_id="001", amount="10.00", account="test-A", table="Сделки", scope="scope-A"):
    key = None if broker_id is None else stable_key("trade", account, "broker-trade-id", broker_id, scope)
    return Record(table, key, payload_hash({"amount": Decimal(amount), "date": "2026-01-01"}), ref)


class ReconciliationTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(reconcile([], []).counts, {})

    def test_new(self):
        self.assertEqual(reconcile([], [record("a")]).counts, {"ADD": 1})

    def test_repeat(self):
        self.assertEqual(reconcile([record("old")], [record("new")]).counts, {"MATCH": 1})

    def test_overlap_and_late_new_record(self):
        self.assertEqual(reconcile([record("old")], [record("repeat"), record("late", "002")]).counts,
                         {"MATCH": 1, "ADD": 1})

    def test_duplicate_sections(self):
        self.assertEqual(reconcile([], [record("concluded"), record("settled")]).counts,
                         {"ADD": 1, "MATCH": 1})

    def test_conflicting_new_group(self):
        self.assertEqual(reconcile([], [record("a"), record("b", amount="11")]).counts, {"CONFLICT": 2})

    def test_conflicting_existing(self):
        self.assertEqual(reconcile([record("old")], [record("new", amount="11")]).counts, {"CONFLICT": 1})

    def test_equal_legitimate_operations(self):
        self.assertEqual(reconcile([], [record("a", "001"), record("b", "002")]).counts, {"ADD": 2})

    def test_distinct_account_and_id_scope(self):
        self.assertEqual(reconcile([], [record("a"), record("b", account="test-B"), record("c", scope="scope-B")]).counts,
                         {"ADD": 3})

    def test_missing_id_never_guessed(self):
        self.assertEqual(reconcile([], [record("a", None), record("b", None)]).counts, {"REVIEW": 2})
        self.assertEqual(reconcile([record("old")], [record("a", None)]).counts, {"REVIEW": 1})

    def test_duplicate_existing_key_blocks(self):
        p = reconcile([record("old-a"), record("old-b")], [record("new", "002")])
        self.assertTrue(p.blocked)
        self.assertEqual(p.counts, {"BLOCKED": 1})

    def test_invalid_existing_blocks(self):
        self.assertTrue(reconcile([record("old", None)], [record("new")]).blocked)

    def test_candidate_provenance_collision_blocks(self):
        self.assertTrue(reconcile([], [record("same"), record("same", "002")]).blocked)

    def test_invalid_candidate_review(self):
        self.assertEqual(reconcile([], [Record("Сделки", "bad", "bad", "a")]).counts, {"REVIEW": 1})

    def test_decimal_hash_order_and_precision(self):
        self.assertEqual(payload_hash({"a": Decimal("1.000"), "b": None}), payload_hash({"b": None, "a": 1}))
        self.assertEqual(payload_hash({"a": Decimal("-0.00")}), payload_hash({"a": 0}))
        self.assertNotEqual(payload_hash({"a": Decimal("1.0000000000000000001")}), payload_hash({"a": 1}))
        self.assertNotEqual(payload_hash({"a": "1"}), payload_hash({"a": 1}))
        self.assertNotEqual(payload_hash({"a": None}), payload_hash({"a": 0}))
        self.assertNotEqual(payload_hash({"a": None}), payload_hash({"b": None}))

    def test_float_nonfinite_rejected(self):
        for value in [0.1, Decimal("NaN"), Decimal("Infinity")]:
            with self.assertRaises(ValueError):
                payload_hash({"a": value})

    def test_id_leading_zeros_preserved(self):
        self.assertNotEqual(record("a", "001").key, record("b", "1").key)

    def test_blank_identity_rejected(self):
        with self.assertRaises(ValueError):
            stable_key("trade", "", "scope", "id", "year")


if __name__ == "__main__":
    unittest.main()
