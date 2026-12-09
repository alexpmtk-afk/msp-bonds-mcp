"""Reconcile a finished, ambiguous register append using read-only cloud evidence.

Only a local audit event is appended. No Google write, replay, approval
creation, or change of permission. A START without END requires separate
review, since a writer might still be active. Missing rows do not prove that
a timed-out provider operation cannot still complete.
"""
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

from .record_reconciliation import payload_hash
from .report_register import HEADER, _canonical
from .report_register_commit import ACTION, validate_intent, _home_adapters
from .native_account_runtime import MAX_SHEET_ROWS
from .report_register_journal import _now

PID = re.compile(r'[a-f0-9]{32}\Z')
UNKNOWN = ('REPORT_REGISTER_OUTCOME_UNKNOWN', 'REPORT_REGISTER_READBACK_REVIEW')
RECOVERED = 'REPORT_REGISTER_RECOVERY_VERIFIED'


def _result(status, **extra):
    return {'status': status, 'cloud_rows_written': 0, 'write_authorized': False,
            'retry_allowed': False, 'import_ready': False, **extra}


def _connect_existing(path, mode):
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise ValueError('LOCAL_EVIDENCE_MISSING')
    return sqlite3.connect(path.resolve(strict=True).as_uri() + '?mode=' + mode,
                           uri=True, timeout=10)


def read_original(approval_db, plan_id):
    if not isinstance(plan_id, str) or not PID.fullmatch(plan_id):
        raise ValueError('INVALID_PLAN_ID')
    # Expiry does not turn a consumed approval into a fresh permission.
    with closing(_connect_existing(approval_db, 'ro')) as c:
        row = c.execute('SELECT action,params,status FROM plans WHERE id=?',
                        (plan_id,)).fetchone()
    if not row or row[0] != ACTION or row[2] != 'CONSUMED' or len(row[1]) > 150000:
        raise ValueError('CONSUMED_APPROVAL_REQUIRED')
    return validate_intent(json.loads(row[1]))


def inspect(original, snapshot, target):
    """Prove exact appended suffix and the entire pre-append grid fingerprint."""
    validate_intent(original)
    if original['spreadsheet_id'] != target:
        raise ValueError('TARGET_CHANGED')
    n = snapshot.get('grid_rows')
    if (snapshot.get('snapshot_complete') is not True
            or tuple(snapshot.get('header', ())) != HEADER
            or snapshot.get('sheet_id') != original['sheet_id']
            or type(n) is not int or not 1 <= n <= MAX_SHEET_ROWS
            or len(snapshot['existing_rows']) != n - 1):
        raise ValueError('SNAPSHOT_INCOMPLETE_OR_GRID_CHANGED')
    rows = [_canonical(row) for row in snapshot['existing_rows']]
    grid = (original['sheet_id'], n, len(HEADER))

    def digest(cells):
        return payload_hash({'grid': grid, 'header': HEADER, 'rows': cells})

    if digest(rows) != snapshot.get('snapshot_digest'):
        raise ValueError('SNAPSHOT_DIGEST_INVALID')
    if digest(rows) == original['snapshot_digest']:
        return 'NO_APPEND_OBSERVED'
    end = max((i+1 for i, row in enumerate(rows) if any(v is not None for v in row)),
              default=0)
    start = end - len(original['rows'])
    if start < 0 or rows[start:end] != original['rows']:
        raise ValueError('EXACT_APPEND_NOT_PROVEN')
    before = rows[:start] + [[None]*len(HEADER) for _ in range(len(rows)-start)]
    if digest(before) != original['snapshot_digest']:
        raise ValueError('PREVIOUS_GRID_NOT_PROVEN')
    used = [row for row in rows if any(v is not None for v in row)]
    for i in (0, 1):
        if any(not isinstance(row[i], str) or not row[i] for row in used):
            raise ValueError('REGISTER_IDENTITY_INVALID')
        if len({row[i] for row in used}) != len(used):
            raise ValueError('REGISTER_DUPLICATE')
    return 'EXACT_APPEND_PROVEN'


def _events(conn, plan_id):
    rows = conn.execute('SELECT phase,intent_hash,status,candidate_count,written '
                        'FROM events WHERE plan_id=?', (plan_id,)).fetchall()
    return {r[0]: tuple(r[1:]) for r in rows}


def _verify_events(events, digest, count):
    if events.get('START') != (digest, 'STARTED', count, None):
        raise ValueError('ORIGINAL_START_MISMATCH')
    if events.get('RECOVERY') == (digest, RECOVERED, count, count):
        return 'ALREADY_RECOVERED'
    end = events.get('END')
    if (end == (digest, 'REPORT_REGISTER_APPEND_VERIFIED', count, count)):
        return 'ALREADY_VERIFIED'
    if (not end or end[0] != digest or end[1] not in UNKNOWN
            or end[2:] != (count, None) or 'RECOVERY' in events):
        raise ValueError('FINISHED_AMBIGUOUS_ATTEMPT_REQUIRED')
    return 'RECOVERY_REQUIRED'


def reconcile(plan_id, *, approval_db, event_db, target, read_snapshot, registry_unchanged):
    """Persist only a verified recovery marker in the existing local journal."""
    try:
        original = read_original(approval_db, plan_id)
        digest, count = payload_hash(original), len(original['rows'])
        if original['spreadsheet_id'] != target:
            raise ValueError('TARGET_CHANGED')
        with closing(_connect_existing(event_db, 'ro')) as c:
            initial = _events(c, plan_id)
        state = _verify_events(initial, digest, count)
        if state != 'RECOVERY_REQUIRED':
            return _result('REPORT_REGISTER_' + state)
        if not registry_unchanged(original['registry_digest']):
            return _result('REPORT_REGISTER_RECOVERY_REVIEW', reason='ARCHIVE_CHANGED')
        if inspect(original, read_snapshot(), target) != 'EXACT_APPEND_PROVEN':
            return _result('REPORT_REGISTER_RECOVERY_REVIEW', reason='NO_APPEND_OBSERVED')
        if not registry_unchanged(original['registry_digest']):
            return _result('REPORT_REGISTER_RECOVERY_REVIEW', reason='ARCHIVE_CHANGED')
        # A concurrent local change cannot be mistaken for our recovery.
        with closing(_connect_existing(event_db, 'rw')) as c, c:
            c.execute('BEGIN IMMEDIATE')
            if _events(c, plan_id) != initial:
                return _result('REPORT_REGISTER_RECOVERY_REVIEW', reason='LOCAL_EVIDENCE_CHANGED')
            c.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?)',
                      (plan_id, 'RECOVERY', _now(), digest, RECOVERED, count, count))
        return _result(RECOVERED, verified_rows=count, local_recovery_recorded=True)
    except Exception:
        return _result('REPORT_REGISTER_RECOVERY_REVIEW', reason='RECOVERY_EVIDENCE_NOT_PROVEN')


def reconcile_home_report_register(original_plan_id):
    try:
        from msp_bonds_mcp.core.paths import runtime_dir
        target, _, read, _, unchanged = _home_adapters()
        root = runtime_dir()
        return reconcile(original_plan_id, approval_db=root/'approvals.sqlite3',
                         event_db=root/'vtb_report_register_append.sqlite3',
                         target=target, read_snapshot=read, registry_unchanged=unchanged)
    except Exception:
        return _result('REPORT_REGISTER_RECOVERY_REVIEW', reason='HOME_ADAPTER_FAILED')
