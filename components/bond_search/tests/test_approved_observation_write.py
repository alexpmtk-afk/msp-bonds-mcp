import os
import sqlite3
import unittest
from datetime import timedelta
from unittest.mock import patch
from msp_bonds_bond_search.observation_store import (
    initialize_store, approve_exact_batch, save_approved_batch, read_notes, storage_status,
)
from msp_bonds_bond_search.observation_runtime import WRITE_ENV, write_local_notes
from test_observation_record import fixture, row, NOW


class ApprovedWriteTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        initialize_store(self.db)
        self.snapshot, self.plan = fixture()

    def approve(self, *rows):
        return approve_exact_batch(self.db, self.snapshot, self.plan, rows, now=NOW)

    def save(self, *rows, now=NOW):
        return save_approved_batch(self.db, self.snapshot, self.plan, rows, now=now)

    def notes(self):
        return read_notes(self.db, self.snapshot, self.plan, now=NOW)["notes"]

    def test_unapproved_no_write(self):
        self.assertEqual(self.save(row())["status"], "LOCAL_APPROVAL_REQUIRED")
        self.assertEqual(self.notes(), [])

    def test_exact_approval_and_replay(self):
        approved = self.approve(row())
        result = self.save(row())
        self.assertTrue(result["persisted"])
        self.assertEqual(result["batch_digest"], approved["batch_digest"])
        self.assertEqual(result["inserted"], 1)
        self.assertEqual(self.save(row())["status"], "LOCAL_APPROVAL_REQUIRED")
        self.assertEqual(len(self.notes()), 1)

    def test_changed_payload_not_approved(self):
        self.approve(row())
        self.assertEqual(self.save(row(reported_text="different"))["status"], "LOCAL_APPROVAL_REQUIRED")
        self.assertEqual(self.save(row(review_by="2026-01-03T00:00:00+00:00"))["status"],
                         "LOCAL_APPROVAL_REQUIRED")
        self.assertEqual(self.notes(), [])

    def test_expiry(self):
        self.approve(row())
        self.assertEqual(self.save(row(), now=NOW + timedelta(minutes=30))["status"],
                         "LOCAL_APPROVAL_EXPIRED")
        self.assertEqual(self.notes(), [])

    def test_conflict_rolls_back_approval_and_insert(self):
        self.approve(row())
        self.save(row())
        changed = row(review_by="2026-01-03T00:00:00+00:00")
        self.approve(row(locator="B"), changed)
        with self.assertRaisesRegex(ValueError, "STORED_NOTE_CONFLICT"):
            self.save(row(locator="B"), changed)
        self.assertEqual(len(self.notes()), 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM research_write_approvals "
                                         "WHERE state='APPROVED'").fetchone()[0], 1)

    def test_status_and_disabled_write(self):
        self.assertEqual(storage_status(self.db)["schema_version"], 2)
        with patch.dict(os.environ, {WRITE_ENV: "0"}):
            self.assertEqual(write_local_notes(self.snapshot, self.plan, [row()])["status"],
                             "RESEARCH_STORE_WRITE_DISABLED")

    def test_empty_batch(self):
        with self.assertRaisesRegex(ValueError, "EMPTY_WRITE_BATCH"):
            self.approve()


if __name__ == "__main__":
    unittest.main()
