"""Local-only snapshot backup of the dedicated SQLite research store.

No remote tool, schedule, restoration, history deletion, or arbitrary path.
SQLite online backup preserves a consistent snapshot rather than copying a
possibly active database file. Backup files inherit the restricted root ACL.
"""
from datetime import datetime, timezone
from pathlib import Path
import os
import shutil
import sqlite3
import tempfile
import time
from uuid import uuid4

from . import observation_runtime as runtime
from .observation_store import storage_status

MAX_BACKUP_BYTES = 4 * 1024**3
MIN_FREE_RESERVE = 1024**3
TIME_LIMIT_SECONDS = 120


def _check_schema(db):
    status = storage_status(db)
    expected = {"research_notes_v1", "research_write_approvals"}
    actual = {r[0] for r in db.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view','trigger') "
        "AND name NOT LIKE 'sqlite_%'")}
    if actual != expected:
        raise ValueError("UNEXPECTED_STORE_SCHEMA")
    for table, names in (
        ("research_notes_v1", ["note_id", "subject", "policy_fingerprint", "payload"]),
        ("research_write_approvals", ["digest", "expires_at", "state"]),
    ):
        if [r[1] for r in db.execute("PRAGMA table_info(" + table + ")")] != names:
            raise ValueError("UNEXPECTED_STORE_COLUMNS")
    return status


def _verify(db):
    status = _check_schema(db)
    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("BACKUP_INTEGRITY_FAILED")
    return status


def create_backup():
    """Operator-invoked, consistent verified snapshot. Existing files untouched."""
    root = runtime._root()
    runtime._check_path(root)
    directory = root / "backups"
    runtime._check_path(directory, allow_missing_leaf=True)
    with runtime._open_existing(root) as source:
        before = _check_schema(source)
        size = before["database_page_bytes"]
        if size > MAX_BACKUP_BYTES:
            raise ValueError("BACKUP_SIZE_REVIEW_REQUIRED")
        if shutil.disk_usage(root).free < size + MIN_FREE_RESERVE:
            raise ValueError("BACKUP_FREE_SPACE_LOW")
        directory.mkdir(exist_ok=True)
        runtime._check_path(directory)
        if not directory.is_dir():
            raise ValueError("BACKUP_NOT_DIRECTORY")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        final = directory / ("research-" + stamp + "-" + uuid4().hex + ".sqlite")
        fd, name = tempfile.mkstemp(prefix=".research-", suffix=".partial", dir=directory)
        os.close(fd)
        temp = Path(name)
        page_size = source.execute("PRAGMA page_size").fetchone()[0]
        started = time.monotonic()
        def progress(status, remaining, total):
            if time.monotonic() - started > TIME_LIMIT_SECONDS:
                raise TimeoutError("BACKUP_TIMEOUT")
            if total * page_size > MAX_BACKUP_BYTES:
                raise ValueError("BACKUP_SIZE_REVIEW_REQUIRED")
        try:
            dest = sqlite3.connect(temp.as_uri() + "?mode=rw", uri=True, timeout=5)
            try:
                source.backup(dest, pages=128, progress=progress, sleep=0.1)
                dest.execute("PRAGMA trusted_schema = OFF")
                verified = _verify(dest)
            finally:
                dest.close()
            # Do not publish a file with auxiliary SQLite state.
            if any(temp.with_name(temp.name + suffix).exists()
                   for suffix in ("-wal", "-shm", "-journal")):
                raise ValueError("BACKUP_SIDECAR_PRESENT")
            with temp.open("rb+") as f:
                os.fsync(f.fileno())
            # UUID name; fail instead of overwriting if a collision occurs.
            if final.exists():
                raise ValueError("BACKUP_NAME_COLLISION")
            temp.rename(final)
            return {"status": "BACKUP_VERIFIED", "filename": final.name,
                    "bytes": final.stat().st_size,
                    "schema_version": verified["schema_version"]}
        finally:
            # Remove only the new temporary files owned by this invocation.
            for path in (temp, *(temp.with_name(temp.name + suffix)
                               for suffix in ("-journal", "-wal", "-shm"))):
                if path.exists():
                    path.unlink()


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description="Create verified local research SQLite backup")
    parser.add_argument("--backup", action="store_true", required=True)
    parser.add_argument("--confirm-local-approval", action="store_true", required=True)
    parser.parse_args()
    try:
        print(json.dumps(create_backup()))
    except (ValueError, OSError, sqlite3.Error):
        raise SystemExit("RESEARCH_BACKUP_FAILED") from None
