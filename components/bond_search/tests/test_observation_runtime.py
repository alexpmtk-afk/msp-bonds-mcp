import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from msp_bonds_bond_search import observation_runtime as runtime
from msp_bonds_bond_search.observation_store import save_notes
from test_observation_record import fixture, row, NOW


class ObservationRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.path = self.root / runtime.DB_NAME
        self.snapshot, self.plan = fixture()
        self.root_patch = patch.object(runtime, "_root", return_value=self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)

    def read(self, **kw):
        return runtime.read_local_notes(self.snapshot, self.plan, now=NOW, **kw)

    def test_disabled_does_not_create_or_open(self):
        with patch.dict(os.environ, {runtime.ENABLE_ENV: "0"}):
            self.assertEqual(self.read()["status"], "RESEARCH_STORE_READ_DISABLED")
        self.assertFalse(self.path.exists())
        self.root_patch.stop()
        self.root_patch.start()

    def test_enabled_missing_is_not_created(self):
        with patch.dict(os.environ, {runtime.ENABLE_ENV: "1"}):
            self.assertEqual(self.read()["status"], "RESEARCH_STORE_UNAVAILABLE_OR_REVIEW_REQUIRED")
        self.assertFalse(self.path.exists())

    def test_local_initialization_and_read(self):
        self.assertEqual(runtime.initialize_local_store()["status"], "RESEARCH_STORE_INITIALIZED")
        db = sqlite3.connect(self.path)
        try:
            save_notes(db, self.snapshot, self.plan, [row()], now=NOW)
        finally:
            db.close()
        with patch.dict(os.environ, {runtime.ENABLE_ENV: "1"}):
            result = self.read()
        self.assertEqual(len(result["notes"]), 1)
        self.assertEqual(result["verified_facts"], 0)

    def test_read_connection_cannot_write(self):
        runtime.initialize_local_store()
        with runtime._open_existing(self.root) as db:
            with self.assertRaises(sqlite3.Error):
                db.execute("DELETE FROM research_notes_v1")

    def test_unrelated_database_is_not_reinitialized(self):
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE unrelated (x)")
        db.commit()
        db.close()
        with self.assertRaises(ValueError):
            runtime.initialize_local_store()
        with patch.dict(os.environ, {runtime.ENABLE_ENV: "1"}):
            self.assertEqual(self.read()["status"], "RESEARCH_STORE_UNAVAILABLE_OR_REVIEW_REQUIRED")

    def test_invalid_page_and_context_is_not_success(self):
        runtime.initialize_local_store()
        with patch.dict(os.environ, {runtime.ENABLE_ENV: "1"}):
            self.assertEqual(self.read(limit=101)["status"], "RESEARCH_STORE_UNAVAILABLE_OR_REVIEW_REQUIRED")

    def test_path_is_fixed_and_no_symlink(self):
        self.assertEqual(runtime.APPROVED_ROOT, r"C:\MCP-HOME\msp-bonds-research-data")
        target = self.root / "other.sqlite"
        target.touch()
        try:
            self.path.symlink_to(target)
        except (OSError, NotImplementedError):
            # Windows CI may lack symlink privileges. Directly exercise the check.
            from types import SimpleNamespace
            with patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=0, st_file_attributes=0x400)):
                with self.assertRaises(ValueError):
                    runtime._check_path(self.path)
        else:
            with self.assertRaises(ValueError):
                runtime._check_path(self.path)


if __name__ == "__main__":
    unittest.main()
