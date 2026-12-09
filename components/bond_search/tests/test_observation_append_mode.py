import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from msp_bonds_bond_search import observation_runtime as runtime
from msp_bonds_bond_search.observation_store import read_notes
from test_observation_record import fixture, row, NOW


class AppendModeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / runtime.DB_NAME
        self.snapshot, self.plan = fixture()
        root_patch = patch.object(runtime, "_root", return_value=self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        self.env = patch.dict(os.environ, {runtime.WRITE_ENV: "1",
                                            runtime.ENABLE_ENV: "1",
                                            runtime.WRITE_MODE_ENV: "APPEND_ONLY"})
        self.env.start()
        self.addCleanup(self.env.stop)
        runtime.initialize_local_store()

    def write(self, *notes):
        return runtime.write_local_notes(self.snapshot, self.plan, notes, now=NOW)

    def notes(self):
        with runtime._open_existing(self.root) as db:
            return read_notes(db, self.snapshot, self.plan, now=NOW)["notes"]

    def test_append_without_per_batch_approval_and_replay(self):
        r = self.write(row(), row())
        self.assertTrue(r["persisted"])
        self.assertEqual(r["inserted"], 1)
        self.assertEqual(r["batch_duplicates"], 1)
        r = self.write(row())
        self.assertEqual(r["already_present"], 1)
        self.assertEqual(len(self.notes()), 1)
        self.assertFalse(self.notes()[0]["reusable_as_verified_fact"])

    def test_disabled_write_overrides_mode(self):
        with patch.dict(os.environ, {runtime.WRITE_ENV: "0"}):
            self.assertEqual(self.write(row())["status"], "RESEARCH_STORE_WRITE_DISABLED")
        self.assertEqual(self.notes(), [])

    def test_missing_mode_retains_exact_approval(self):
        os.environ.pop(runtime.WRITE_MODE_ENV, None)
        self.assertEqual(self.write(row())["status"], "LOCAL_APPROVAL_REQUIRED")
        self.assertEqual(self.notes(), [])

    def test_invalid_mode_fails_closed(self):
        with patch.dict(os.environ, {runtime.WRITE_MODE_ENV: "append"}):
            self.assertEqual(self.write(row())["status"], "RESEARCH_STORE_WRITE_MODE_INVALID")
        self.assertEqual(self.notes(), [])

    def test_invalid_route_and_conflict_rollback(self):
        self.write(row())
        self.assertFalse(self.write(row(locator="B"), row(source="Smart-Lab"))["persisted"])
        self.assertFalse(self.write(row(locator="B"), row(review_by="2026-01-03T00:00:00+00:00"))["persisted"])
        self.assertEqual(len(self.notes()), 1)

    def test_missing_db_not_created(self):
        self.path.unlink()
        self.assertFalse(self.write(row())["persisted"])
        self.assertFalse(self.path.exists())

    def test_status_reports_effective_mode(self):
        r = runtime.local_storage_status()
        self.assertEqual(r["write_mode"], "APPEND_ONLY")
        self.assertTrue(r["write_enabled"])
        with patch.dict(os.environ, {runtime.WRITE_ENV: "0"}):
            self.assertFalse(runtime.local_storage_status()["write_enabled"])

    def test_local_summary_and_disabled_read(self):
        self.write(row(), row(locator="B", outcome="CONFLICT_REPORTED"))
        summary = runtime.summarize_local_context(self.snapshot, self.plan, now=NOW)
        self.assertEqual(summary["total_notes"], 2)
        self.assertEqual(summary["verified_checks"], 0)
        self.assertTrue(summary["coverage_complete"])
        with patch.dict(os.environ, {runtime.ENABLE_ENV: "0"}):
            result = runtime.summarize_local_context(self.snapshot, self.plan, now=NOW)
        self.assertFalse(result["coverage_complete"])
        self.assertNotIn("total_notes", result)

    def test_missing_database_summary_is_not_empty(self):
        self.path.unlink()
        result = runtime.summarize_local_context(self.snapshot, self.plan, now=NOW)
        self.assertEqual(result["status"], "RESEARCH_STORE_UNAVAILABLE_OR_REVIEW_REQUIRED")
        self.assertFalse(result["coverage_complete"])
        self.assertFalse(self.path.exists())

    def test_empty_batch_refused(self):
        self.assertFalse(self.write()["persisted"])
        self.assertEqual(self.notes(), [])


if __name__ == "__main__":
    unittest.main()
