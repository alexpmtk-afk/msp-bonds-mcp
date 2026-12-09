"""Exact, approved append of verified document metadata to the report register.

Uses the ordinary Google write gate. No financial values, arbitrary target,
row selector, replacement, or retry after ambiguous outcome is authorized.
Sheets does not offer a compare-and-swap; exclusive editing is required.
"""
import json
import os
from hashlib import sha256
from pathlib import Path

from .report_register import (
    HEADER, VERIFIED, REVIEW, _canonical, _blocked, plan_registered_reports,
    read_register_snapshot,
)
from .native_account_runtime import ID_RE, MAX_ARCHIVE_BYTES
from .structured_archive_runtime import (
    HEX, MAX_REGISTRY_BYTES, _read_bounded, _registry, _verified_file,
)
from .record_reconciliation import payload_hash

ACTION = 'vtb_report_register_append'
VERSION = 'report-register-append-v1'
MAX_APPEND = 500


def validate_intent(p):
    required = {'version', 'spreadsheet_id', 'sheet_id', 'registry_digest',
                'snapshot_digest', 'snapshot_version', 'rows'}
    if not isinstance(p, dict) or set(p) != required or p['version'] != VERSION:
        raise ValueError('INVALID_REGISTER_INTENT')
    if (not isinstance(p['spreadsheet_id'], str) or not ID_RE.fullmatch(p['spreadsheet_id'])
            or type(p['sheet_id']) is not int or p['sheet_id'] < 0):
        raise ValueError('INVALID_REGISTER_TARGET')
    if any(not isinstance(p[k], str) or not HEX.fullmatch(p[k])
           for k in ('registry_digest', 'snapshot_digest')):
        raise ValueError('INVALID_REGISTER_DIGEST')
    if not isinstance(p['snapshot_version'], str) or not p['snapshot_version'].isdigit():
        raise ValueError('INVALID_REGISTER_VERSION')
    rows = p['rows']
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_APPEND:
        raise ValueError('REGISTER_BATCH_LIMIT')
    digests, ids = set(), set()
    for row in rows:
        if not isinstance(row, list) or len(row) != len(HEADER) or _canonical(row) != row:
            raise ValueError('INVALID_REGISTER_ROW')
        digest, file_id = row[:2]
        if (not isinstance(digest, str) or not HEX.fullmatch(digest)
                or not isinstance(file_id, str) or not ID_RE.fullmatch(file_id)
                or digest in digests or file_id in ids
                or row[2] != 'https://drive.google.com/file/d/' + file_id + '/view'
                or not isinstance(row[3], str) or not row[3]
                or row[12] not in (VERIFIED, REVIEW)
                or any(row[i] is not None for i in (5, 9, 10, 11, 13, 14, 15, 16, 17, 18, 19))):
            raise ValueError('INVALID_REGISTER_PROVENANCE')
        if row[12] == REVIEW and any(row[i] is not None for i in (4, 6, 7, 8)):
            raise ValueError('UNPROVEN_CLASSIFICATION')
        if row[12] == VERIFIED and row[4] not in (
                'Брокерский отчёт', 'Выписка по счёту депо', 'Отчёт о выплатах по ценным бумагам'):
            raise ValueError('INVALID_REGISTER_CATEGORY')
        digests.add(digest)
        ids.add(file_id)
    if rows != sorted(rows, key=lambda row: row[0]):
        raise ValueError('UNSTABLE_REGISTER_ORDER')
    if len(json.dumps(p, ensure_ascii=False)) > 150000:
        raise ValueError('REGISTER_INTENT_TOO_LARGE')
    return p


def build_intent(plan, snapshot, target):
    if (plan.get('status') != 'REPORT_REGISTER_PROPOSAL_ONLY'
            or plan.get('write_authorized') is not False
            or plan.get('import_ready') is not False
            or snapshot.get('snapshot_complete') is not True
            or tuple(snapshot.get('header', ())) != HEADER
            or any(plan.get(k) != snapshot.get(k) for k in ('snapshot_digest', 'snapshot_version'))):
        raise ValueError('REGISTER_PLAN_NOT_BOUND')
    old = [_canonical(row) for row in snapshot['existing_rows']]
    rows = plan['proposals']
    last = max((i + 1 for i, row in enumerate(old) if any(v is not None for v in row)), default=0)
    if len(old) + 1 != snapshot['grid_rows'] or last + len(rows) > len(old):
        raise ValueError('REGISTER_GRID_CAPACITY')
    if not rows:
        return None
    return validate_intent({
        'version': VERSION, 'spreadsheet_id': target, 'sheet_id': snapshot['sheet_id'],
        'registry_digest': plan['registry_digest'], 'snapshot_digest': snapshot['snapshot_digest'],
        'snapshot_version': snapshot['snapshot_version'], 'rows': rows,
    })


def prepare_register_append(*, fresh, target, propose=None):
    try:
        plan, snapshot = fresh()
        intent = build_intent(plan, snapshot, target)
        result = {k: v for k, v in plan.items() if k != 'proposals'}
        result['proposed_report_rows'] = len(plan['proposals'])
        if intent is None:
            return result | {'status': 'REPORT_REGISTER_NO_ADDITIONS', 'approval_created': False}
        if propose is None:
            return result | {'status': 'REPORT_REGISTER_APPEND_PREVIEW', 'approval_created': False}
        p = propose(ACTION, json.dumps(intent, ensure_ascii=False))
        if (p.get('status') != 'PENDING_LOCAL_APPROVAL' or p.get('action') != ACTION
                or not isinstance(p.get('plan_id'), str)):
            raise ValueError('APPROVAL_CONTRACT')
        return result | {'status': 'REPORT_REGISTER_PENDING_LOCAL_APPROVAL',
                         'approval_created': True, 'plan_id': p['plan_id']}
    except Exception:
        return _blocked('REGISTER_APPEND_PREPARATION_FAILED')


def execute_register_append(intent, *, target, fresh, read_snapshot, append, registry_unchanged):
    """Fixed local adapters only; caller cannot supply an arbitrary write target."""
    attempted = False
    try:
        validate_intent(intent)
        if intent['spreadsheet_id'] != target:
            return _blocked('REGISTER_TARGET_CHANGED')
        plan, snapshot = fresh()
        if build_intent(plan, snapshot, target) != intent:
            return _blocked('REGISTER_APPROVED_INTENT_STALE')
        if not registry_unchanged(intent['registry_digest']):
            return _blocked('REGISTER_ARCHIVE_CHANGED')
        check = read_snapshot()
        if (check.get('snapshot_complete') is not True or tuple(check.get('header', ())) != HEADER
                or any(check.get(k) != snapshot.get(k) for k in
                       ('snapshot_version', 'snapshot_digest', 'sheet_id', 'grid_rows'))):
            return _blocked('REGISTER_PREWRITE_SNAPSHOT_CHANGED')
        old = [_canonical(row) for row in check['existing_rows']]
        last = max((i + 1 for i, row in enumerate(old) if any(v is not None for v in row)), default=0)
        if last + len(intent['rows']) > len(old):
            return _blocked('REGISTER_GRID_CAPACITY')
        expected = old[:]
        expected[last:last+len(intent['rows'])] = intent['rows']
        body = {'requests': [{'appendCells': {
            'sheetId': intent['sheet_id'],
            'rows': [{'values': [{'userEnteredValue': {'stringValue': v}} if v is not None
                                 else {} for v in row]} for row in intent['rows']],
            'fields': 'userEnteredValue',
        }}]}
        attempted = True
        append(body)
        after = read_snapshot()
        if (after.get('snapshot_complete') is not True or after.get('sheet_id') != intent['sheet_id']
                or after.get('grid_rows') != check['grid_rows']
                or tuple(after.get('header', ())) != HEADER
                or [_canonical(row) for row in after['existing_rows']] != expected
                or not registry_unchanged(intent['registry_digest'])):
            return {'status': 'REPORT_REGISTER_READBACK_REVIEW', 'written': None,
                    'retry_allowed': False, 'import_ready': False}
        return {'status': 'REPORT_REGISTER_APPEND_VERIFIED', 'written': len(intent['rows']),
                'readback_matches': True, 'import_ready': False}
    except Exception:
        if attempted:
            return {'status': 'REPORT_REGISTER_OUTCOME_UNKNOWN', 'written': None,
                    'retry_allowed': False, 'import_ready': False}
        return _blocked('REGISTER_APPEND_PREFLIGHT_FAILED')


def _home_adapters():
    from .archive import archive_root
    from msp_bonds_mcp.core.paths import runtime_dir
    from msp_bonds_google import workspace as gw
    target = os.environ.get('MSP_BONDS_POLICY_SPREADSHEET_ID', '').strip()
    if not ID_RE.fullmatch(target):
        raise ValueError('CONFIGURED_PORTFOLIO_REQUIRED')
    root = archive_root()
    registry = runtime_dir() / 'vtb_archive_registry.json'

    def read():
        return read_register_snapshot(service=gw._sheets(), drive_metadata=gw.drive_metadata,
                                      spreadsheet_id=target)

    def fresh():
        seen = []
        def capture():
            snapshot = read()
            seen.append(snapshot)
            return snapshot
        plan = plan_registered_reports(root, registry, read_snapshot=capture)
        return plan, seen[0] if len(seen) == 1 else {}

    def unchanged(digest):
        raw = _read_bounded(registry, MAX_REGISTRY_BYTES)
        if sha256(raw).hexdigest() != digest:
            return False
        entries = _registry(raw)
        if sum(r['size_bytes'] for r, _ in entries) > MAX_ARCHIVE_BYTES:
            return False
        resolved = Path(root).resolve(strict=True)
        for r, p in entries:
            _verified_file(resolved, p, r)
        return sha256(_read_bounded(registry, MAX_REGISTRY_BYTES)).hexdigest() == digest

    def append(body):
        return gw._sheets().spreadsheets().batchUpdate(
            spreadsheetId=target, body=body).execute(num_retries=0)
    return target, fresh, read, append, unchanged


def prepare_home_register_append(create_approval=False):
    if type(create_approval) is not bool:
        return _blocked('INVALID_APPROVAL_REQUEST')
    try:
        target, fresh, _, _, _ = _home_adapters()
        from msp_bonds_google.approvals import propose
        return prepare_register_append(fresh=fresh, target=target,
                                       propose=propose if create_approval else None)
    except Exception:
        return _blocked('REGISTER_HOME_ADAPTER_FAILED')


def execute_home_register_append(intent, plan_id):
    # The dispatcher has already consumed the separate local approval.
    # Do not expose this executor as a new approval-free MCP tool.
    if os.environ.get('MSP_GOOGLE_WRITES_ENABLED', '0') != '1':
        return _blocked('GOOGLE_WRITES_DISABLED')
    from .report_register_journal import run_logged
    from msp_bonds_mcp.core.paths import runtime_dir
    validate_intent(intent)
    target, fresh, read, append, unchanged = _home_adapters()
    return run_logged(runtime_dir() / 'vtb_report_register_append.sqlite3', plan_id, intent,
                      lambda: execute_register_append(intent, target=target, fresh=fresh,
                                                      read_snapshot=read, append=append,
                                                      registry_unchanged=unchanged))
