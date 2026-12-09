"""Verified archive metadata -> report register proposals, never a cloud write.

The SHA-256 identifies a document, not a financial event. Do not infer native
account keys, import completion, or processing counts from archive metadata.
Only an aggregate summary is exposed by the MCP entry point.
"""
from collections import Counter
from datetime import date
from hashlib import sha256
from pathlib import Path
import os
import re

from .native_account_runtime import ID_RE, MAX_ARCHIVE_BYTES, MAX_SHEET_ROWS, _version
from .record_reconciliation import payload_hash
from .structured_archive_runtime import (
    HEX, MAX_REGISTRY_BYTES, _read_bounded, _registry, _verified_file,
)

TAB = 'Реестр отчётов'
HEADER = (
    'SHA-256 отчёта', 'ID файла Drive', 'Ссылка на оригинал', 'Имя файла',
    'Тип отчёта', 'Ключ счёта', 'Начало периода', 'Конец периода',
    'Дата формирования', 'Дата отчётного среза', 'Версия парсера',
    'Версия схемы', 'Статус обработки', 'Извлечено записей', 'Добавлено',
    'Совпало', 'На проверке', 'Ошибки', 'ID последней загрузки', 'Дата обработки',
)
PAGE_ROWS = 500
COUNTS = frozenset(range(13, 18))
VERIFIED = 'АРХИВ ПРОВЕРЕН; ИМПОРТ НЕ ПОДТВЕРЖДЁН'
REVIEW = 'АРХИВ ПРОВЕРЕН; КЛАССИФИКАЦИЯ НА ПРОВЕРКЕ'


def _blocked(reason):
    return {'status': 'REPORT_REGISTER_BLOCKED', 'reason': reason,
            'proposals': [], 'write_authorized': False, 'import_ready': False}


def _text(v, limit=4096):
    if (not isinstance(v, str) or not v or len(v) > limit
            or v.startswith('=') or any(ord(c) < 32 for c in v)):
        raise ValueError('INVALID_TEXT')
    return v


def _day(v):
    if v is None or v == '':
        return None
    if not isinstance(v, str) or date.fromisoformat(v).isoformat() != v:
        raise ValueError('INVALID_DATE')
    return v


def _canonical(row):
    if not isinstance(row, (tuple, list)) or len(row) > len(HEADER):
        raise ValueError('ROW_WIDTH')
    result = []
    for i, v in enumerate(row):
        if v is None or v == '':
            result.append(None)
        elif i in COUNTS:
            if type(v) not in (int, float) or not 0 <= v <= 250000 or int(v) != v:
                raise ValueError('INVALID_COUNT')
            result.append(int(v))
        else:
            result.append(_text(v))
    return result + [None] * (len(HEADER) - len(result))


def _projection(record, path):
    digest = record['sha256']
    file_id = record['drive_file_id']
    if not HEX.fullmatch(digest) or not ID_RE.fullmatch(file_id):
        raise ValueError('INVALID_DOCUMENT_ID')
    classified = (record.get('classification_outcome') == 'PASS'
                  and record.get('classification_status') == 'CLASSIFIED'
                  and record.get('detected_category') == record['archive_category'])
    if record.get('classification_outcome') == 'FAIL':
        raise ValueError('CLASSIFICATION_CONFLICT')
    values = [None] * len(HEADER)
    values[:4] = [digest, file_id, 'https://drive.google.com/file/d/' + file_id + '/view',
                  _text(path.name, 1024)]
    if classified:
        values[4] = _text(record['archive_category'])
        values[6:9] = [_day(record.get(k)) for k in
                       ('period_start', 'period_end', 'generated_date')]
        if values[6] and values[7] and values[6] > values[7]:
            raise ValueError('PERIOD_ORDER')
    # report_date is not automatically an actual holdings snapshot.
    # No account key, parser/schema version, count or completion claim here.
    values[12] = VERIFIED if classified else REVIEW
    return values


def plan_report_register(entries, *, header, existing_rows, snapshot_complete=False):
    """Pure append-only metadata plan. Entries must be locally byte-verified.

    Existing progress fields are retained, never reset or inferred. An unknown
    document, identity conflict or duplicate blocks all additions.
    """
    if snapshot_complete is not True or tuple(header) != HEADER:
        return _blocked('COMPLETE_REGISTER_SNAPSHOT_REQUIRED')
    try:
        if not isinstance(existing_rows, (list, tuple)) or len(existing_rows) > MAX_SHEET_ROWS:
            raise ValueError('SNAPSHOT_LIMIT')
        old, old_ids = {}, set()
        canonical = [_canonical(row) for row in existing_rows]
        for row in canonical:
            if not any(v is not None for v in row):
                continue
            digest, file_id = row[:2]
            if (not isinstance(digest, str) or not HEX.fullmatch(digest)
                    or not isinstance(file_id, str) or not ID_RE.fullmatch(file_id)
                    or digest in old or file_id in old_ids):
                raise ValueError('EXISTING_IDENTITY_INVALID')
            old[digest] = row
            old_ids.add(file_id)
        proposed, seen, ids, decisions, families = [], set(), set(), Counter(), Counter()
        for record, path in entries:
            row = _projection(record, path)
            digest, file_id = row[:2]
            if digest in seen or file_id in ids:
                return _blocked('DUPLICATE_ARCHIVE_IDENTITY')
            seen.add(digest)
            ids.add(file_id)
            families[record['archive_category']] += 1
            if digest in old:
                previous = old[digest]
                # Immutable document identity; do not compare a mutable status
                # or previously proven account key to the blank initial proposal.
                if previous[:4] != row[:4] or any(
                    previous[i] != row[i] for i in (4, 6, 7, 8) if row[i] is not None
                ):
                    return _blocked('REGISTER_METADATA_CONFLICT')
                decisions['MATCH'] += 1
            elif file_id in old_ids:
                return _blocked('REGISTER_FILE_CONTENT_CHANGED')
            else:
                proposed.append(row)
                decisions['ADD'] += 1
        if not seen or not set(old).issubset(seen):
            return _blocked('REGISTER_DOCUMENT_MISSING_FROM_ARCHIVE')
        last = max((i + 1 for i, row in enumerate(canonical)
                    if any(v is not None for v in row)), default=0)
        if last + len(proposed) > len(canonical):
            return _blocked('REGISTER_GRID_CAPACITY')
        return {'status': 'REPORT_REGISTER_PROPOSAL_ONLY',
                'proposals': sorted(proposed, key=lambda row: row[0]),
                'documents': len(seen), 'families': dict(families),
                'decisions': dict(decisions), 'write_authorized': False,
                'import_ready': False}
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        return _blocked('REGISTER_INPUT_INVALID')


def read_register_snapshot(*, service, drive_metadata, spreadsheet_id):
    """Read the entire existing grid with formulas and version/shape checks."""
    if not isinstance(spreadsheet_id, str) or not ID_RE.fullmatch(spreadsheet_id):
        raise ValueError('INVALID_SPREADSHEET_ID')
    before = _version(drive_metadata(spreadsheet_id), spreadsheet_id)
    api = service.spreadsheets()

    def shape():
        out = api.get(spreadsheetId=spreadsheet_id,
                      fields='spreadsheetId,sheets(properties(sheetId,title,sheetType,gridProperties(rowCount,columnCount)))').execute()
        if out.get('spreadsheetId') != spreadsheet_id:
            raise ValueError('WRONG_SPREADSHEET')
        tabs = [s['properties'] for s in out.get('sheets', [])
                if s.get('properties', {}).get('title') == TAB]
        if len(tabs) != 1:
            raise ValueError('REGISTER_TAB_NOT_UNIQUE')
        t = tabs[0]
        g = t.get('gridProperties', {})
        sid, n, c = t.get('sheetId'), g.get('rowCount'), g.get('columnCount')
        if (t.get('sheetType') != 'GRID' or type(sid) is not int or sid < 0
                or type(n) is not int or not 1 <= n <= MAX_SHEET_ROWS
                or c != len(HEADER)):
            raise ValueError('REGISTER_GRID_UNSUPPORTED')
        return sid, n, c

    grid = shape()
    rows = []
    for first in range(1, grid[1] + 1, PAGE_ROWS):
        last = min(grid[1], first + PAGE_ROWS - 1)
        rng = f"'{TAB}'!A{first}:T{last}"
        out = api.values().get(spreadsheetId=spreadsheet_id, range=rng,
                               majorDimension='ROWS', valueRenderOption='FORMULA').execute()
        vals = out.get('values', [])
        if (out.get('range', '').replace("'", '') != rng.replace("'", '')
                or out.get('majorDimension', 'ROWS') != 'ROWS'
                or not isinstance(vals, list) or len(vals) > last - first + 1
                or any(not isinstance(r, list) or len(r) > len(HEADER) for r in vals)):
            raise ValueError('REGISTER_RANGE_INVALID')
        rows.extend(vals + [[] for _ in range(last - first + 1 - len(vals))])
    if shape() != grid or _version(drive_metadata(spreadsheet_id), spreadsheet_id) != before:
        raise ValueError('REGISTER_SNAPSHOT_CHANGED')
    if tuple(rows[0]) != HEADER:
        raise ValueError('REGISTER_HEADER_MISMATCH')
    canonical = [_canonical(r) for r in rows[1:]]
    return {'header': rows[0], 'existing_rows': rows[1:], 'snapshot_complete': True,
            'snapshot_version': before[0], 'snapshot_modified': before[1],
            'snapshot_digest': payload_hash({'grid': grid, 'header': HEADER, 'rows': canonical}),
            'sheet_id': grid[0], 'grid_rows': grid[1]}


def plan_registered_reports(root, registry_path, *, read_snapshot):
    try:
        if root is None:
            return _blocked('ARCHIVE_NOT_CONFIGURED')
        root = Path(root).resolve(strict=True)
        if not root.is_dir():
            return _blocked('ARCHIVE_ROOT_INVALID')
        registry_path = Path(registry_path)
        raw = _read_bounded(registry_path, MAX_REGISTRY_BYTES)
        digest = sha256(raw).hexdigest()
        entries = _registry(raw)
        if sum(r['size_bytes'] for r, _ in entries) > MAX_ARCHIVE_BYTES:
            return _blocked('ARCHIVE_BYTE_LIMIT')
        for r, p in entries:
            _verified_file(root, p, r)
        snapshot = read_snapshot()
        if (snapshot.get('snapshot_complete') is not True
                or not HEX.fullmatch(snapshot.get('snapshot_digest', ''))
                or not isinstance(snapshot.get('snapshot_version'), str)
                or not snapshot['snapshot_version'].isdigit()):
            return _blocked('UNBOUND_REGISTER_SNAPSHOT')
        plan = plan_report_register(entries, header=snapshot['header'],
                                    existing_rows=snapshot['existing_rows'], snapshot_complete=True)
        if sha256(_read_bounded(registry_path, MAX_REGISTRY_BYTES)).hexdigest() != digest:
            return _blocked('REGISTRY_CHANGED_DURING_READ')
        return plan | {'registry_digest': digest, 'snapshot_digest': snapshot['snapshot_digest'],
                       'snapshot_version': snapshot['snapshot_version']}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        return _blocked('ARCHIVE_OR_REGISTER_INVALID')
    except Exception:
        return _blocked('READ_SERVICE_UNAVAILABLE')


def preview_home_report_register():
    from .archive import archive_root
    from msp_bonds_mcp.core.paths import runtime_dir
    from msp_bonds_google import workspace as gw
    target = os.environ.get('MSP_BONDS_POLICY_SPREADSHEET_ID', '').strip()
    if not ID_RE.fullmatch(target):
        return _blocked('CONFIGURED_PORTFOLIO_REQUIRED')
    plan = plan_registered_reports(
        archive_root(), runtime_dir() / 'vtb_archive_registry.json',
        read_snapshot=lambda: read_register_snapshot(service=gw._sheets(),
                                                      drive_metadata=gw.drive_metadata,
                                                      spreadsheet_id=target))
    return {k: v for k, v in plan.items() if k != 'proposals'} | {
        'proposed_report_rows': len(plan.get('proposals', ()))}
