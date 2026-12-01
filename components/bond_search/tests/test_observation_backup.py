import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from msp_bonds_bond_search import observation_runtime as runtime
from msp_bonds_bond_search import observation_backup as backup
from msp_bonds_bond_search.observation_store import save_notes, read_notes
from test_observation_record import fixture, row, NOW


class BackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        p = patch.object(runtime, "_root", return_value=self.root)
        p.start()
        self.addCleanup(p.stop)
        runtime.initialize_local_store()
        self.snapshot, self.plan = fixture()
        with runtime._open_existing(self.root, writable=True) as db:
            save_notes(db, self.snapshot, self.plan, [row()], now=NOW)

    def test_backup_reopens_and_preserves_rows(self):
        result = backup.create_backup()
        self.assertEqual(result["status"], "BACKUP_VERIFIED")
        path = self.root / "backups" / result["filename"]
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            self.assertEqual(db.execute("PRAGMA quick_check").fetchall(), [("ok",)])
            notes = read_notes(db, self.snapshot, self.plan, now=NOW)["notes"]
            self.assertEqual(len(notes), 1)
            self.assertFalse(notes[0]["reusable_as_verified_fact"])
        finally:
            db.close()

    def test_restore_drill_preserves_live_database_and_removes_scratch(self):
        result = backup.create_backup()
        live = self.root / runtime.DB_NAME
        before = live.read_bytes()
        restored = backup.verify_latest_restore()
        self.assertEqual(restored["status"], "ISOLATED_RESTORE_VERIFIED")
        self.assertEqual(restored["filename"], result["filename"])
        self.assertEqual(restored["notes"], 1)
        self.assertEqual(restored["approval_rows"], 0)
        self.assertFalse(restored["live_database_replaced"])
        self.assertEqual(live.read_bytes(), before)
        self.assertEqual(list(self.root.glob(".restore-drill-*")), [])

    def test_cumulative_quota_stops_without_deletion(self):
        result = backup.create_backup()
        first = self.root / "backups" / result["filename"]
        before = first.read_bytes()
        with patch.object(backup, "MAX_DIRECTORY_BYTES", len(before)):
            with self.assertRaisesRegex(ValueError, "BACKUP_TOTAL_QUOTA_REACHED"):
                backup.create_backup()
        self.assertEqual(first.read_bytes(), before)
        self.assertEqual(list(first.parent.iterdir()), [first])

    def test_locked_directory_refused_without_removing_lock(self):
        directory = self.root / "backups"
        directory.mkdir()
        lock = directory / ".maintenance.lock"
        lock.write_text("external")
        with self.assertRaisesRegex(ValueError, "BACKUP_MAINTENANCE_LOCKED"):
            backup.create_backup()
        self.assertEqual(lock.read_text(), "external")

    def test_unexpected_directory_contents_refused(self):
        directory = self.root / "backups"
        directory.mkdir()
        other = directory / "foreign.txt"
        other.write_text("preserve")
        with self.assertRaisesRegex(ValueError, "BACKUP_DIRECTORY_REVIEW_REQUIRED"):
            backup.create_backup()
        self.assertEqual(other.read_text(), "preserve")

    def test_corrupt_backup_does_not_replace_live(self):
        result = backup.create_backup()
        path = self.root / "backups" / result["filename"]
        path.write_bytes(b"not sqlite")
        before = (self.root / runtime.DB_NAME).read_bytes()
        with self.assertRaises((ValueError, sqlite3.Error)):
            backup.verify_latest_restore()
        self.assertEqual((self.root / runtime.DB_NAME).read_bytes(), before)
        self.assertEqual(list(self.root.glob(".restore-drill-*")), [])

    def test_second_backup_preserves_first(self):
        a = backup.create_backup()
        b = backup.create_backup()
        self.assertNotEqual(a["filename"], b["filename"])
        self.assertEqual(len(list((self.root / "backups").glob("*.sqlite"))), 2)

    def test_size_cap(self):
        with patch.object(backup, "MAX_BACKUP_BYTES", 0):
            with self.assertRaisesRegex(ValueError, "BACKUP_SIZE_REVIEW_REQUIRED"):
                backup.create_backup()
        self.assertEqual(list((self.root / "backups").iterdir()), [])

    def test_low_disk_space(self):
        with patch.object(backup.shutil, "disk_usage", return_value=type("D", (), {"free": 0})()):
            with self.assertRaisesRegex(ValueError, "BACKUP_FREE_SPACE_LOW"):
                backup.create_backup()

    def test_foreign_table_refused(self):
        with runtime._open_existing(self.root, writable=True) as db:
            db.execute("CREATE TABLE unrelated (x)")
            db.commit()
        with self.assertRaisesRegex(ValueError, "UNEXPECTED_STORE_SCHEMA"):
            backup.create_backup()

    def test_failure_removes_only_new_temporary_files(self):
        a = backup.create_backup()
        with patch.object(backup, "_verify", side_effect=ValueError("test")):
            with self.assertRaisesRegex(ValueError, "test"):
                backup.create_backup()
        self.assertEqual([p.name for p in (self.root / "backups").iterdir()], [a["filename"]])


if __name__ == "__main__":
    unittest.main()
