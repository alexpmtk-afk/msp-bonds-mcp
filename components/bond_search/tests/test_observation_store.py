import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from msp_bonds_bond_search.observation_store import initialize_store, save_notes, read_notes
from test_observation_record import fixture, row, NOW


class ObservationStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "synthetic-notes.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.snapshot, self.plan = fixture()
        initialize_store(self.db)

    def save(self, *notes):
        return save_notes(self.db, self.snapshot, self.plan, notes, now=NOW)

    def read(self, **kw):
        return read_notes(self.db, self.snapshot, self.plan, now=kw.pop("now", NOW), **kw)

    def test_empty_and_idempotent_initialization(self):
        initialize_store(self.db)
        self.assertEqual(self.read()["notes"], [])

    def test_persists_after_reopen(self):
        self.assertEqual(self.save(row())["inserted"], 1)
        self.db.close()
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        notes = self.read()["notes"]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["verification_status"], "REPORTED_UNVERIFIED")

    def test_replay_and_batch_duplicates(self):
        self.assertEqual(self.save(row(), row())["batch_duplicates"], 1)
        r = self.save(row(observed_at="2026-01-01T13:00:00+01:00"))
        self.assertEqual((r["inserted"], r["already_present"]), (0, 1))
        self.assertEqual(len(self.read()["notes"]), 1)

    def test_conflict_rolls_back_entire_batch(self):
        self.save(row())
        with self.assertRaisesRegex(ValueError, "STORED_NOTE_CONFLICT"):
            self.save(row(locator="new"), row(review_by="2026-01-03T00:00:00+00:00"))
        self.assertEqual(len(self.read()["notes"]), 1)

    def test_invalid_route_does_not_write(self):
        with self.assertRaises(ValueError):
            self.save(row(), row(source="Smart-Lab"))
        self.assertEqual(self.read()["notes"], [])

    def test_no_context_leak(self):
        self.save(row())
        self.plan["isin"] = "other"
        self.assertEqual(self.read()["notes"], [])
        self.plan["isin"] = "synthetic-subject"
        self.snapshot.fingerprint = "changed"
        self.plan["methodology"]["fingerprint"] = "changed"
        self.assertEqual(self.read()["notes"], [])

    def test_review_hint_recomputed_not_verified(self):
        self.save(row(review_by="2026-01-03T00:00:00+00:00", verified=True))
        before = self.read()["notes"][0]
        after = self.read(now=datetime(2026, 1, 4, tzinfo=timezone.utc))["notes"][0]
        self.assertEqual(before["review_status"], "REVIEW_NOT_YET_DUE")
        self.assertEqual(after["review_status"], "REVIEW_DUE")
        self.assertFalse(after["reusable_as_verified_fact"])

    def test_page_and_cursor(self):
        self.save(row(), row(locator="B"), row(locator="C"))
        a = self.read(limit=2)
        b = self.read(limit=2, after_id=a["next_after_id"])
        self.assertTrue(a["has_more"])
        self.assertFalse(b["has_more"])
        self.assertEqual(len({n["note_id"] for n in a["notes"] + b["notes"]}), 3)

    def test_tampered_payload_fails_closed(self):
        self.save(row())
        self.db.execute("UPDATE research_notes_v1 SET payload=?", ('{}',))
        self.db.commit()
        with self.assertRaisesRegex(ValueError, "STORED_NOTE_REVIEW_REQUIRED"):
            self.read()

    def test_schema_and_transaction_guards(self):
        with sqlite3.connect(":memory:") as other:
            other.execute("CREATE TABLE unrelated (x)")
            other.commit()
            with self.assertRaises(ValueError):
                initialize_store(other)
            with self.assertRaises(ValueError):
                read_notes(other, self.snapshot, self.plan, now=NOW)
        self.db.execute("BEGIN")
        try:
            with self.assertRaises(ValueError):
                self.save(row())
        finally:
            self.db.rollback()

    def test_limits(self):
        with self.assertRaises(ValueError):
            self.save(*([row()] * 101))
        for kw in ({"limit": 0}, {"limit": True}, {"limit": 101}, {"after_id": "bad"}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.read(**kw)


if __name__ == "__main__":
    unittest.main()
