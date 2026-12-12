"""Read-only, version-bound snapshots of the six remaining structured tables.

Fixed schema, exact numeric representation and full-grid coverage. This module
does not approve business identities, select instruments, create approvals,
resize spreadsheets, or write Google data. Capacity estimates are not import
plans. Raw rows stay local to the caller; summaries contain counts only.
"""
from collections import Counter
import re

from .cash_balance_plan import _numeric_text, _numeric_safe
from .native_account_runtime import ID_RE, MAX_SHEET_ROWS, _version
from .record_reconciliation import payload_hash
from .row_draft import SCHEMA

TARGETS = (
    'Остатки бумаг', 'Облигации', 'Сделки', 'Движение денег',
    'Движение бумаг', 'Выплаты',
)
NUMERIC = {
    'Остатки бумаг': frozenset(('Количество',)),
    'Облигации': frozenset(('Номинал',)),
    'Сделки': frozenset(('Количество', 'Цена', 'Сумма без НКД', 'НКД',
                         'Комиссия', 'Сумма расчёта')),
    'Движение денег': frozenset(('Сумма со знаком',)),
    'Движение бумаг': frozenset(('Количество со знаком',)),
    'Выплаты': frozenset(('Количество бумаг', 'Сумма начисления', 'Налог',
                         'Сумма зачисления')),
}
KEY = re.compile(r'v1:[a-f0-9]{64}\Z')
DIGEST = re.compile(r'[a-f0-9]{64}\Z')
PAGE_ROWS = 500
RANGES_PER_REQUEST = 12


def _column(n):
    if type(n) is not int or not 1 <= n <= 702:
        raise ValueError('COLUMN_LIMIT')
    result = ''
    while n:
        n, r = divmod(n-1, 26)
        result = chr(65+r) + result
    return result


def canonical_rows(tab, rows):
    """Distinguish empty cells, text, and numeric cells; never hash floats."""
    if tab not in TARGETS or not isinstance(rows, (list, tuple)) or len(rows) >= MAX_SHEET_ROWS:
        raise ValueError('TARGET_OR_ROW_LIMIT')
    header = SCHEMA[tab]
    result = []
    keys = set()
    for raw in rows:
        if not isinstance(raw, (list, tuple)) or len(raw) > len(header):
            raise ValueError('ROW_WIDTH')
        row = []
        for field, value in zip(header, raw):
            if value is None or value == '':
                row.append(None)
            elif field in NUMERIC[tab]:
                decimal = _numeric_text(value)
                if len(decimal) > 128 or not _numeric_safe(decimal):
                    raise ValueError('UNSAFE_NUMERIC_CELL')
                row.append({'numeric_decimal': decimal})
            elif (isinstance(value, str) and len(value) <= 4096
                  and not value.startswith('=') and not any(ord(c)<32 for c in value)):
                row.append(value)
            else:
                raise ValueError('UNSUPPORTED_CELL_OR_FORMULA')
        row += [None] * (len(header)-len(row))
        if any(v is not None for v in row):
            if (not isinstance(row[0],str) or not KEY.fullmatch(row[0])
                    or not isinstance(row[1],str) or not DIGEST.fullmatch(row[1])
                    or row[0] in keys):
                raise ValueError('INVALID_OR_DUPLICATE_STORED_KEY')
            keys.add(row[0])
        result.append(row)
    return result


def _shape(api, spreadsheet_id, *, whole_workbook=False):
    response = api.get(spreadsheetId=spreadsheet_id,
                       fields='spreadsheetId,sheets(properties(sheetId,title,sheetType,gridProperties(rowCount,columnCount)))').execute()
    if response.get('spreadsheetId') != spreadsheet_id:
        raise ValueError('WRONG_SPREADSHEET')
    tabs = {}
    seen = set()
    all_ids = set()
    workbook_cells = 0
    for item in response.get('sheets', []):
        p = item.get('properties', {})
        title = p.get('title')
        if whole_workbook:
            sid = p.get('sheetId')
            kind = p.get('sheetType')
            grid = p.get('gridProperties')
            if type(sid) is not int or sid < 0 or sid in all_ids:
                raise ValueError('WORKBOOK_SHEET_ID_INVALID')
            all_ids.add(sid)
            if kind in ('GRID', 'DATA_SOURCE'):
                if not isinstance(grid, dict):
                    raise ValueError('WORKBOOK_GRID_INVALID')
                nr, nc = grid.get('rowCount'), grid.get('columnCount')
                if type(nr) is not int or type(nc) is not int or min(nr, nc) < 1:
                    raise ValueError('WORKBOOK_GRID_INVALID')
                workbook_cells += nr * nc
            elif kind != 'OBJECT' or grid:
                raise ValueError('WORKBOOK_SHEET_TYPE_UNSUPPORTED')
        if title not in TARGETS:
            continue
        sid, grid = p.get('sheetId'), p.get('gridProperties', {})
        n,c = grid.get('rowCount'),grid.get('columnCount')
        if (title in tabs or p.get('sheetType') != 'GRID'
                or type(sid) is not int or sid < 0 or sid in seen
                or type(n) is not int or not 1 <= n <= MAX_SHEET_ROWS
                or type(c) is not int or c != len(SCHEMA[title])):
            raise ValueError('TARGET_GRID_INVALID')
        tabs[title]=(sid,n,c)
        seen.add(sid)
    if set(tabs) != set(TARGETS):
        raise ValueError('TARGET_TAB_MISSING')
    return (tabs, workbook_cells) if whole_workbook else tabs


def _range(tab, first, last):
    return f"'{tab}'!A{first}:{_column(len(SCHEMA[tab]))}{last}"


def _read_snapshots(*, service, drive_metadata, spreadsheet_id, whole_workbook):
    """Read all target rows, optionally binding total workbook capacity."""
    if not isinstance(spreadsheet_id, str) or not ID_RE.fullmatch(spreadsheet_id):
        raise ValueError('INVALID_SPREADSHEET_ID')
    before=_version(drive_metadata(spreadsheet_id),spreadsheet_id)
    api=service.spreadsheets()
    shape=_shape(api,spreadsheet_id,whole_workbook=whole_workbook)
    grids, total_cells = shape if whole_workbook else (shape, None)
    pages=[]
    rows={t:[] for t in TARGETS}
    for tab in TARGETS:
        for first in range(1,grids[tab][1]+1,PAGE_ROWS):
            last=min(grids[tab][1],first+PAGE_ROWS-1)
            pages.append((tab,first,last,_range(tab,first,last)))
    for offset in range(0,len(pages),RANGES_PER_REQUEST):
        batch=pages[offset:offset+RANGES_PER_REQUEST]
        response=api.values().batchGet(
            spreadsheetId=spreadsheet_id, ranges=[p[3] for p in batch],
            majorDimension='ROWS', valueRenderOption='FORMULA').execute()
        values=response.get('valueRanges')
        if (response.get('spreadsheetId')!=spreadsheet_id
                or not isinstance(values,list) or len(values)!=len(batch)):
            raise ValueError('BATCH_RESPONSE_INCOMPLETE')
        for (tab,first,last,rng), value in zip(batch,values):
            if (value.get('range','').replace("'",'') != rng.replace("'",'')
                    or value.get('majorDimension')!='ROWS'):
                raise ValueError('TARGET_RANGE_MISMATCH')
            chunk=value.get('values',[])
            if (not isinstance(chunk,list) or len(chunk)>last-first+1
                    or any(not isinstance(r,list) or len(r)>len(SCHEMA[tab]) for r in chunk)):
                raise ValueError('TARGET_RANGE_INVALID')
            rows[tab].extend(chunk+[[] for _ in range(last-first+1-len(chunk))])
    if (_shape(api,spreadsheet_id,whole_workbook=whole_workbook)!=shape
            or _version(drive_metadata(spreadsheet_id),spreadsheet_id)!=before):
        raise ValueError('TARGET_SNAPSHOT_CHANGED')
    snapshots={}
    for tab in TARGETS:
        sid,n,c=grids[tab]
        if len(rows[tab])!=n or tuple(rows[tab][0])!=SCHEMA[tab]:
            raise ValueError('TARGET_HEADER_OR_COVERAGE_INVALID')
        canonical=canonical_rows(tab,rows[tab][1:])
        snapshots[tab]={
            'header':list(SCHEMA[tab]),'existing_rows':rows[tab][1:],
            'snapshot_complete':True,'sheet_id':sid,'grid_rows':n,
            'snapshot_version':before[0],'snapshot_modified':before[1],
            'snapshot_digest':payload_hash({'grid':(sid,n,c),'header':SCHEMA[tab],'rows':canonical}),
        }
    return (snapshots, total_cells) if whole_workbook else snapshots


def read_structured_target_snapshots(*, service, drive_metadata, spreadsheet_id):
    """Read every physical row of all six tabs at one stable Drive version."""
    return _read_snapshots(service=service, drive_metadata=drive_metadata,
                           spreadsheet_id=spreadsheet_id, whole_workbook=False)


def read_structured_append_context(*, service, drive_metadata, spreadsheet_id):
    """Read target grids and total capacity including every non-target sheet."""
    return _read_snapshots(service=service, drive_metadata=drive_metadata,
                           spreadsheet_id=spreadsheet_id, whole_workbook=True)


def capacity_preview(snapshots, requested_counts=None):
    """Calculate room for a caller's hypothetical additions, without resizing."""
    if not isinstance(snapshots,dict) or set(snapshots)!=set(TARGETS):
        raise ValueError('ALL_TARGET_SNAPSHOTS_REQUIRED')
    counts={} if requested_counts is None else requested_counts
    if (not isinstance(counts,dict) or not set(counts)<=set(TARGETS)
            or any(type(v) is not int or not 0<=v<=250000 for v in counts.values())):
        raise ValueError('INVALID_HYPOTHETICAL_COUNTS')
    versions=set()
    ids=set()
    result={}
    for tab in TARGETS:
        s=snapshots[tab]
        n,sid=s.get('grid_rows'),s.get('sheet_id')
        version,modified=s.get('snapshot_version'),s.get('snapshot_modified')
        if (s.get('snapshot_complete') is not True or tuple(s.get('header',()))!=SCHEMA[tab]
                or type(n) is not int or not 1<=n<=MAX_SHEET_ROWS
                or type(sid) is not int or sid<0 or sid in ids
                or not isinstance(version,str) or not version.isdigit()
                or not isinstance(modified,str) or not modified
                or len(s.get('existing_rows',()))!=n-1):
            raise ValueError('TARGET_SNAPSHOT_INVALID')
        rows=canonical_rows(tab,s['existing_rows'])
        if payload_hash({'grid':(sid,n,len(SCHEMA[tab])),
                         'header':SCHEMA[tab],'rows':rows})!=s.get('snapshot_digest'):
            raise ValueError('TARGET_SNAPSHOT_DIGEST_MISMATCH')
        ids.add(sid)
        versions.add((version,modified))
        occupied=[i+1 for i,row in enumerate(rows) if any(v is not None for v in row)]
        last=max(occupied,default=0)
        free=n-1-last
        asked=counts.get(tab,0)
        result[tab]={'existing_records':len(occupied),'grid_rows':n,
                     'free_append_rows':free,'hypothetical_additions':asked,
                     'additional_grid_rows_needed':max(0,asked-free),
                     'within_supported_grid_limit':last+asked+1<=MAX_SHEET_ROWS}
    if len(versions)!=1:
        raise ValueError('CROSS_TAB_VERSION_MISMATCH')
    return {'status':'STRUCTURED_TARGET_CAPACITY_PREVIEW_ONLY',
            'tables':result,'snapshot_version':next(iter(versions))[0],
            'write_authorized':False,'import_ready':False}
