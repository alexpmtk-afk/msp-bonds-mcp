"""Local-only snapshot backup of the dedicated SQLite research store.

No remote tool, automatic task registration, live restoration, history deletion,
or arbitrary path. Isolated restoration drills never replace the live database.
SQLite online backup preserves a consistent snapshot rather than copying a
possibly active database file. Backup files inherit the restricted root ACL.
"""
from datetime import datetime, timezone
from pathlib import Path
import os
import re
from contextlib import contextmanager, closing
from hashlib import sha256
import shutil
import sqlite3
import tempfile
import time
from uuid import uuid4

from . import observation_runtime as runtime
from .observation_store import storage_status

MAX_BACKUP_BYTES = 4 * 1024**3
MAX_DIRECTORY_BYTES = 4 * 1024**3
MAX_BACKUP_FILES = 10000
BACKUP_PATTERN = re.compile(r"research-\d{8}T\d{6}Z-[0-9a-f]{32}\.sqlite\Z")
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


@contextmanager
def _maintenance_lock(directory):
    runtime._check_path(directory, allow_missing_leaf=True)
    directory.mkdir(exist_ok=True)
    runtime._check_path(directory)
    if not directory.is_dir():
        raise ValueError("BACKUP_NOT_DIRECTORY")
    lock = directory / ".maintenance.lock"
    # Exclusive creation; a crash leaves a lock for operator review. Never
    # remove a foreign/stale lock or follow a reparse point.
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise ValueError("BACKUP_MAINTENANCE_LOCKED") from None
    try:
        os.close(fd)
        yield
    finally:
        lock.unlink()


def _inventory(directory):
    total = 0
    snapshots = []
    for index, path in enumerate(directory.iterdir()):
        if index >= MAX_BACKUP_FILES:
            raise ValueError("BACKUP_DIRECTORY_REVIEW_REQUIRED")
        runtime._check_path(path)
        if path.name == ".maintenance.lock":
            continue
        if not path.is_file() or not BACKUP_PATTERN.fullmatch(path.name):
            raise ValueError("BACKUP_DIRECTORY_REVIEW_REQUIRED")
        size = path.stat().st_size
        if size <= 0 or size > MAX_BACKUP_BYTES:
            raise ValueError("BACKUP_SIZE_REVIEW_REQUIRED")
        total += size
        snapshots.append(path)
    return total, sorted(snapshots, key=lambda p: p.name)


def create_backup():
    """Operator-invoked snapshot; no deletion, bounded cumulative storage."""
    root = runtime._root()
    runtime._check_path(root)
    directory = root / "backups"
    with _maintenance_lock(directory):
        used, _ = _inventory(directory)
        return _create_backup(root, directory, used)


def _create_backup(root, directory, used):
    with runtime._open_existing(root) as source:
        before = _check_schema(source)
        size = before["database_page_bytes"]
        if size > MAX_BACKUP_BYTES:
            raise ValueError("BACKUP_SIZE_REVIEW_REQUIRED")
        if used + size > MAX_DIRECTORY_BYTES:
            raise ValueError("BACKUP_TOTAL_QUOTA_REACHED")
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
            if used + total * page_size > MAX_DIRECTORY_BYTES:
                raise ValueError("BACKUP_TOTAL_QUOTA_REACHED")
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
            if temp.stat().st_size + used > MAX_DIRECTORY_BYTES:
                raise ValueError("BACKUP_TOTAL_QUOTA_REACHED")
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


def _digest_rows(db):
    """Deterministic streaming digest of exact row values; no payload output."""
    import json
    digest = sha256()
    counts = []
    for table, order in (("research_notes_v1", "note_id"),
                         ("research_write_approvals", "digest")):
        n = 0
        digest.update((table + "\n").encode())
        for row in db.execute("SELECT * FROM " + table + " ORDER BY " + order):
            digest.update(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode())
            digest.update(b"\n")
            n += 1
        counts.append(n)
    return digest.hexdigest(), tuple(counts)


def verify_latest_restore():
    """Restore newest named snapshot into temporary scratch, never the live DB.

    A read-only original and isolated restored copy must have the same schema
    and exact row contents. Temporary approval rows never become active.
    """
    root = runtime._root()
    runtime._check_path(root)
    directory = root / "backups"
    runtime._check_path(directory)
    with _maintenance_lock(directory):
        used, snapshots = _inventory(directory)
        if not snapshots:
            raise ValueError("NO_BACKUP_TO_RESTORE")
        if used > MAX_DIRECTORY_BYTES:
            raise ValueError("BACKUP_TOTAL_QUOTA_REACHED")
        source_path = snapshots[-1]
        if shutil.disk_usage(root).free < source_path.stat().st_size + MIN_FREE_RESERVE:
            raise ValueError("RESTORE_FREE_SPACE_LOW")
        # No caller-provided filename and no restore over the production file.
        with tempfile.TemporaryDirectory(prefix=".restore-drill-", dir=root) as scratch:
            dest_path = Path(scratch) / "isolated.sqlite"
            with closing(sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True, timeout=5)) as source:
                source.execute("PRAGMA query_only=ON")
                source.execute("PRAGMA trusted_schema=OFF")
                before = _verify(source)
                expected = _digest_rows(source)
                page_size = source.execute("PRAGMA page_size").fetchone()[0]
                started = time.monotonic()
                def progress(status, remaining, total):
                    if time.monotonic() - started > TIME_LIMIT_SECONDS:
                        raise TimeoutError("RESTORE_TIMEOUT")
                    if total * page_size > MAX_BACKUP_BYTES:
                        raise ValueError("BACKUP_SIZE_REVIEW_REQUIRED")
                with closing(sqlite3.connect(dest_path.as_uri() + "?mode=rwc", uri=True, timeout=5)) as dest:
                    source.backup(dest, pages=128, progress=progress, sleep=0.1)
                    dest.execute("PRAGMA trusted_schema=OFF")
                    after = _verify(dest)
                    if before["schema_version"] != after["schema_version"] or expected != _digest_rows(dest):
                        raise ValueError("RESTORE_CONTENT_MISMATCH")
            # Reopen the scratch database in a new connection, not just memory.
            with closing(sqlite3.connect(dest_path.as_uri() + "?mode=ro", uri=True, timeout=5)) as reopened:
                reopened.execute("PRAGMA query_only=ON")
                reopened.execute("PRAGMA trusted_schema=OFF")
                _verify(reopened)
                if expected != _digest_rows(reopened):
                    raise ValueError("RESTORE_READBACK_MISMATCH")
        return {"status": "ISOLATED_RESTORE_VERIFIED",
                "filename": source_path.name, "schema_version": before["schema_version"],
                "notes": expected[1][0], "approval_rows": expected[1][1],
                "live_database_replaced": False}


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description="Create verified local research SQLite backup")
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--backup", action="store_true")
    actions.add_argument("--verify-restore", action="store_true")
    parser.add_argument("--confirm-local-approval", action="store_true", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(create_backup() if args.backup else verify_latest_restore()))
    except (ValueError, OSError, sqlite3.Error):
        raise SystemExit("RESEARCH_BACKUP_FAILED") from None
