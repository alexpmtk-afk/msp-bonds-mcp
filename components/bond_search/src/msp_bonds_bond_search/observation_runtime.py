"""Explicit local access to the approved dedicated research-note store.

No caller-supplied paths, no network, no implicit creation from MCP.
Initialization is local-only and must be run by the authorized operator.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import stat

from .observation_store import initialize_store, read_notes, storage_status, save_approved_batch, approve_exact_batch, save_notes, summarize_context

APPROVED_ROOT = r"C:\MCP-HOME\msp-bonds-research-data"
DB_NAME = "research.sqlite"
ENABLE_ENV = "MSP_BONDS_RESEARCH_READ_ENABLED"
WRITE_ENV = "MSP_BONDS_RESEARCH_WRITE_ENABLED"
WRITE_MODE_ENV = "MSP_BONDS_RESEARCH_WRITE_MODE"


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
def _open_existing(root, *, writable=False):
    path = root / DB_NAME
    _check_path(path)
    if not path.is_file():
        raise ValueError("RESEARCH_STORE_NOT_FILE")
    # Refuse reparse points on existing SQLite sidecars as well.
    for suffix in ("-journal", "-wal", "-shm"):
        _check_path(path.with_name(path.name + suffix), allow_missing_leaf=True)
    db = sqlite3.connect(path.as_uri() + ("?mode=rw" if writable else "?mode=ro"),
                         uri=True, timeout=5)
    try:
        if not writable:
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


def summarize_local_context(snapshot, plan, *, now=None):
    """Report only validated stored observation coverage; never infer empty on error."""
    if os.environ.get(ENABLE_ENV) != "1":
        return {"status": "RESEARCH_STORE_READ_DISABLED", "coverage_complete": False,
                "verified_checks": 0}
    try:
        with _open_existing(_root()) as db:
            return summarize_context(db, snapshot, plan, now=now)
    except (ValueError, OSError, sqlite3.Error):
        return {"status": "RESEARCH_STORE_UNAVAILABLE_OR_REVIEW_REQUIRED",
                "coverage_complete": False, "verified_checks": 0}


def local_storage_status():
    if os.environ.get(ENABLE_ENV) != "1":
        return {"status": "RESEARCH_STORE_READ_DISABLED"}
    try:
        import shutil
        root = _root()
        with _open_existing(root) as db:
            result = storage_status(db)
        result["volume_free_bytes"] = shutil.disk_usage(root).free
        mode = os.environ.get(WRITE_MODE_ENV, "EXACT_APPROVAL")
        result["write_mode"] = (mode if mode in ("EXACT_APPROVAL", "APPEND_ONLY") else "INVALID")
        result["write_enabled"] = (os.environ.get(WRITE_ENV) == "1"
                                   and result["write_mode"] != "INVALID")
        return result
    except (ValueError, OSError, sqlite3.Error):
        return {"status": "RESEARCH_STORE_UNAVAILABLE_OR_REVIEW_REQUIRED"}


def write_local_notes(snapshot, plan, notes, *, now=None):
    if os.environ.get(WRITE_ENV) != "1":
        return {"status": "RESEARCH_STORE_WRITE_DISABLED", "persisted": False}
    mode = os.environ.get(WRITE_MODE_ENV, "EXACT_APPROVAL")
    if mode not in ("EXACT_APPROVAL", "APPEND_ONLY"):
        return {"status": "RESEARCH_STORE_WRITE_MODE_INVALID", "persisted": False}
    if not isinstance(notes, (list, tuple)) or not notes:
        return {"status": "INVALID_OBSERVATION_BATCH", "persisted": False}
    try:
        with _open_existing(_root(), writable=True) as db:
            if mode == "APPEND_ONLY":
                result = save_notes(db, snapshot, plan, notes, now=now)
                return {**result, "persisted": True, "write_mode": "APPEND_ONLY"}
            return save_approved_batch(db, snapshot, plan, notes, now=now)
    except (ValueError, OSError, sqlite3.Error):
        return {"status": "RESEARCH_STORE_UNAVAILABLE_OR_REVIEW_REQUIRED", "persisted": False}


def approve_local_request(isin, fingerprint, observations_json):
    """Only the local operator may invoke this interactive function."""
    import json
    from msp_bonds_mcp.core.bond_dossier import review_bond_observations
    result = review_bond_observations(isin, fingerprint, observations_json,
                                      _local_approval=True)
    return result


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
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--initialize", action="store_true")
    actions.add_argument("--approve-request", action="store_true")
    parser.add_argument("--confirm-local-approval", action="store_true", required=True)
    args = parser.parse_args()
    try:
        if args.initialize:
            print(initialize_local_store()["status"])
        else:
            # The request is pasted locally, not loaded from caller-chosen paths.
            import json
            raw = input("Paste exact request JSON (one line): ")
            if len(raw) > 140000:
                raise ValueError("REQUEST_TOO_LARGE")
            request = json.loads(raw)
            if set(request) != {"isin", "policy_fingerprint", "observations_json"}:
                raise ValueError("INVALID_REQUEST")
            result = approve_local_request(request["isin"], request["policy_fingerprint"],
                                           request["observations_json"])
            print(result["status"])
    except (ValueError, TypeError, EOFError, OSError, sqlite3.Error):
        raise SystemExit("RESEARCH_STORE_LOCAL_ACTION_FAILED") from None
