"""Explicit local access to the approved dedicated research-note store.

No caller-supplied paths, no network, no implicit creation from MCP.
Initialization is local-only and must be run by the authorized operator.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import stat

from .observation_store import initialize_store, read_notes

APPROVED_ROOT = r"C:\MCP-HOME\msp-bonds-research-data"
DB_NAME = "research.sqlite"
ENABLE_ENV = "MSP_BONDS_RESEARCH_READ_ENABLED"


def _check_path(path, *, allow_missing_leaf=False):
    """Reject symlinks/reparse points along the existing path.

    This is a best-effort path check, not an OS sandbox. The directory ACL
    must prevent untrusted users from changing paths between check and open.
    """
    for current in reversed((path, *path.parents)):
        try:
            info = current.lstat()
        except FileNotFoundError:
            if allow_missing_leaf and current == path:
                continue
            raise ValueError("RESEARCH_STORE_PATH_MISSING") from None
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("RESEARCH_STORE_REPARSE_PATH")


def _root():
    if os.name != "nt":
        raise ValueError("RESEARCH_STORE_REQUIRES_WINDOWS")
    return Path(APPROVED_ROOT)


@contextmanager
def _open_existing(root):
    path = root / DB_NAME
    _check_path(path)
    if not path.is_file():
        raise ValueError("RESEARCH_STORE_NOT_FILE")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        db.execute("PRAGMA query_only = ON")
        db.execute("PRAGMA trusted_schema = OFF")
        yield db
    finally:
        db.close()


def read_local_notes(snapshot, plan, *, after_id="", limit=100, now=None):
    if os.environ.get(ENABLE_ENV) != "1":
        return {"status": "RESEARCH_STORE_READ_DISABLED"}
    try:
        with _open_existing(_root()) as db:
            return read_notes(db, snapshot, plan, after_id=after_id, limit=limit, now=now)
    except (ValueError, OSError, sqlite3.Error):
        # Do not return paths, payloads or SQLite diagnostics on failure.
        return {"status": "RESEARCH_STORE_UNAVAILABLE_OR_REVIEW_REQUIRED"}


def initialize_local_store():
    """Local operator action only. Parent must exist and ACL be configured."""
    root = _root()
    _check_path(root)
    if not root.is_dir():
        raise ValueError("RESEARCH_STORE_NOT_DIRECTORY")
    path = root / DB_NAME
    _check_path(path, allow_missing_leaf=True)
    if path.exists() and not path.is_file():
        raise ValueError("RESEARCH_STORE_NOT_FILE")
    db = sqlite3.connect(path.as_uri() + "?mode=rwc", uri=True, timeout=5)
    try:
        db.execute("PRAGMA trusted_schema = OFF")
        initialize_store(db)
    finally:
        db.close()
    return {"status": "RESEARCH_STORE_INITIALIZED"}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Local research store initialization")
    parser.add_argument("--initialize", action="store_true", required=True)
    parser.add_argument("--confirm-local-approval", action="store_true", required=True)
    parser.parse_args()
    try:
        print(initialize_local_store()["status"])
    except (ValueError, OSError, sqlite3.Error):
        raise SystemExit("RESEARCH_STORE_INITIALIZATION_FAILED") from None
