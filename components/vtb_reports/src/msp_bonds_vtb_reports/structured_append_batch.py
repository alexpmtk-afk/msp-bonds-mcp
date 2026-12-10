"""Pure append batch with automatic, bounded grid growth.

This is an internal request builder, not an MCP write tool or an approval.
Only a future authorized importer may supply independently validated rows
and fresh complete snapshots. No caller-supplied Google requests, deletes,
shrinking, replacement, column edits or arbitrary destination selection.
The executor must re-derive the exact batch before sending it once and
compare complete readback to the expected state.
"""
from .native_account_runtime import MAX_SHEET_ROWS
from .record_reconciliation import payload_hash
from .row_draft import SCHEMA
from .structured_target_snapshot import (
    TARGETS, NUMERIC, canonical_rows, capacity_preview, read_structured_append_context,
)

MAX_BATCH_ROWS = 500
MAX_WORKBOOK_CELLS = 10_000_000


def build_structured_append_batch(snapshots, additions, *, workbook_grid_cells):
    """Plan growth only for the exact rows already admitted by an importer.

    All existing physical rows, including holes, are preserved. Reserve
    precisely the missing rows in the same atomic batch as appendCells.
    Workbook capacity must come from fresh whole-workbook metadata, not
    the sum of the six destination grids alone.
    """
    if not isinstance(additions, dict) or not set(additions) <= set(TARGETS):
        raise ValueError('FIXED_TARGETS_REQUIRED')
    if any(not isinstance(rows, (list, tuple)) for rows in additions.values()):
        raise ValueError('ADDITIONS_INVALID')
    counts = {tab: len(rows) for tab, rows in additions.items()}
    if sum(counts.values()) > MAX_BATCH_ROWS:
        raise ValueError('APPEND_BATCH_LIMIT')
    capacity = capacity_preview(snapshots, counts)
    known_cells = sum(snapshots[t]['grid_rows'] * len(SCHEMA[t]) for t in TARGETS)
    if (type(workbook_grid_cells) is not int
            or not known_cells <= workbook_grid_cells <= MAX_WORKBOOK_CELLS):
        raise ValueError('COMPLETE_WORKBOOK_CAPACITY_REQUIRED')
    growth = {t: v['additional_grid_rows_needed']
              for t,v in capacity['tables'].items()}
    if any(not v['within_supported_grid_limit'] for v in capacity['tables'].values()):
        raise ValueError('TARGET_ROW_LIMIT')
    added_cells = sum(growth[t] * len(SCHEMA[t]) for t in TARGETS)
    if workbook_grid_cells + added_cells > MAX_WORKBOOK_CELLS:
        raise ValueError('WORKBOOK_CELL_LIMIT')
    requests = []
    expected = {}
    for tab in TARGETS:
        snap = snapshots[tab]
        header = SCHEMA[tab]
        old = canonical_rows(tab, snap['existing_rows'])
        raw = additions.get(tab, ())
        if any(not isinstance(r,(tuple,list)) or len(r)!=len(header) for r in raw):
            raise ValueError('EXACT_APPEND_ROW_REQUIRED')
        new = canonical_rows(tab, raw)
        if any(not all(row[i] is not None for i in
                   (0, 1, len(header)-5, len(header)-4, len(header)-3,
                    len(header)-2, len(header)-1)) for row in new):
            raise ValueError('APPEND_PROVENANCE_REQUIRED')
        old_keys = {r[0] for r in old if any(v is not None for v in r)}
        if any(r[0] in old_keys for r in new):
            raise ValueError('APPEND_EXISTING_KEY')
        sid = snap['sheet_id']
        n = snap['grid_rows']
        if growth[tab]:
            requests.append({'appendDimension':{
                'sheetId':sid,'dimension':'ROWS','length':growth[tab]}})
        if new:
            cells = []
            for row in raw:
                values = []
                for field,v in zip(header,row):
                    if v is None or v=='':
                        values.append({})
                    elif field in NUMERIC[tab]:
                        values.append({'userEnteredValue':{'numberValue':v}})
                    else:
                        values.append({'userEnteredValue':{'stringValue':v}})
                cells.append({'values':values})
            requests.append({'appendCells':{'sheetId':sid,'rows':cells,
                                           'fields':'userEnteredValue'}})
        last = max((i+1 for i,r in enumerate(old) if any(v is not None for v in r)),default=0)
        final = old + [[None]*len(header) for _ in range(growth[tab])]
        final[last:last+len(new)] = new
        final_n = n + growth[tab]
        if len(final)!=final_n-1 or final_n>MAX_SHEET_ROWS:
            raise ValueError('EXPECTED_GRID_INVALID')
        expected[tab] = {
            'sheet_id':sid,'grid_rows':final_n,'header':list(header),
            'canonical_rows':final,
            'snapshot_digest':payload_hash({
                'grid':(sid,final_n,len(header)),'header':header,'rows':final}),
        }
    return {
        'status':'STRUCTURED_APPEND_BATCH_PREPARED_ONLY' if requests else 'NO_CHANGES',
        'requests':requests,'expected':expected,
        'rows_to_add':sum(counts.values()),'grid_rows_to_add':growth,
        'workbook_cells_before':workbook_grid_cells,
        'workbook_cells_after':workbook_grid_cells+added_cells,
        'snapshot_version':capacity['snapshot_version'],
        'write_authorized':False,'import_ready':False,
    }


def verify_structured_append_readback(batch, snapshots):
    """Compare every destination grid, not merely the new row count."""
    if batch.get('status')!='STRUCTURED_APPEND_BATCH_PREPARED_ONLY':
        raise ValueError('PREPARED_BATCH_REQUIRED')
    capacity_preview(snapshots)
    if set(batch.get('expected',{}))!=set(TARGETS):
        raise ValueError('EXPECTED_TARGETS_INVALID')
    for tab in TARGETS:
        actual=snapshots[tab]
        expected=batch['expected'][tab]
        if (actual['sheet_id']!=expected['sheet_id']
                or actual['grid_rows']!=expected['grid_rows']
                or actual['snapshot_digest']!=expected['snapshot_digest']
                or canonical_rows(tab,actual['existing_rows'])!=expected['canonical_rows']):
            return {'status':'STRUCTURED_APPEND_READBACK_REVIEW',
                    'readback_matches':False,'retry_allowed':False}
    return {'status':'STRUCTURED_APPEND_READBACK_VERIFIED',
            'readback_matches':True,'retry_allowed':False}


def prepare_structured_append_from_live_snapshot(*, service, drive_metadata,
                                                  spreadsheet_id, additions):
    """Internal preview: bind exact admitted additions to fresh workbook geometry.

    This is not a callable MCP write tool. The input must come from an internal
    evidence admission adapter. No spreadsheet mutations are performed here.
    """
    snapshots, total_cells = read_structured_append_context(
        service=service, drive_metadata=drive_metadata,
        spreadsheet_id=spreadsheet_id)
    return build_structured_append_batch(snapshots, additions,
                                         workbook_grid_cells=total_cells)
