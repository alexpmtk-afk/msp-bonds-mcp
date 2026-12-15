"""Read-only preflight for the complete native security balance import.

Only internal caller-supplied fresh audit and verified reference evidence.
Reads no credentials, creates no approval, and makes no spreadsheet writes.
Each execution must re-read and re-plan; a preview is never a write permit.
"""
from .cash_balance_plan import _day
from .record_reconciliation import payload_hash
from .security_balance_plan import plan_security_balances, summarize_security_balance_plan, VERIFIED_STATUS
from .security_balance_audit import TABLE, HEADER
from .structured_target_snapshot import capacity_preview, read_structured_append_context
from .structured_append_batch import MAX_BATCH_ROWS, MAX_WORKBOOK_CELLS, build_structured_append_batch


def prepare_security_balance_preflight(audit, references, snapshots, *, workbook_grid_cells, import_day):
    """Check total capacity for all candidates and preview one bounded batch.

    Existing keys are checked against the entire verified archive before each
    batch. Later batches must start from a newly read full snapshot, never a
    simulated state. No rows from other tables or caller-selected destination.
    """
    def blocked(reason):
        return {'status': 'SECURITY_BALANCE_PREFLIGHT_BLOCKED', 'reason': reason,
                'write_authorized': False, 'import_ready': False}
    try:
        _day(import_day)
        capacity_preview(snapshots)
        plan = plan_security_balances(audit, references,
            existing_rows=snapshots[TABLE]['existing_rows'], snapshot_complete=True)
        if plan['status'] != 'SECURITY_BALANCE_PROPOSAL_ONLY':
            return blocked(plan['reason'])
        proposed = plan['proposals']
        capacity = capacity_preview(snapshots, {TABLE: len(proposed)})
        target = capacity['tables'][TABLE]
        known_cells = sum(s['grid_rows'] * len(s['header']) for s in snapshots.values())
        if (type(workbook_grid_cells) is not int
                or not known_cells <= workbook_grid_cells <= MAX_WORKBOOK_CELLS):
            return blocked('COMPLETE_WORKBOOK_CAPACITY_REQUIRED')
        growth = target['additional_grid_rows_needed']
        if not target['within_supported_grid_limit']:
            return blocked('TARGET_ROW_LIMIT')
        if workbook_grid_cells + growth * len(HEADER) > MAX_WORKBOOK_CELLS:
            return blocked('WORKBOOK_CELL_LIMIT')
        # Bounded deterministic next page only. Held records remain visible
        # through private plan evidence and count-only summaries.
        rows = []
        for proposal in proposed[:MAX_BATCH_ROWS]:
            cells = proposal['cells'] | {'Дата импорта': import_day,
                                         'Статус проверки': VERIFIED_STATUS}
            rows.append([cells[name] for name in HEADER])
        batch = build_structured_append_batch(snapshots, {TABLE: rows},
                                              workbook_grid_cells=workbook_grid_cells)
        return {'status': 'SECURITY_BALANCE_PREFLIGHT_ONLY',
                'summary': summarize_security_balance_plan(plan),
                'total_candidate_rows': len(proposed),
                'next_batch_rows': len(rows),
                'remaining_candidate_rows': len(proposed)-len(rows),
                'total_grid_rows_needed': growth,
                'snapshot_version': capacity['snapshot_version'],
                'reference_plan_digest': payload_hash({'candidates': [
                    {'key': p['cells']['Ключ записи'], 'data': p['cells']['Хеш данных'],
                     'sources': p['source_observations'], 'reference': p['reference_digests']}
                    for p in proposed]}) if proposed else None,
                'private_next_batch': batch,
                'private_holds': plan['holds'],
                'write_authorized': False, 'import_ready': False}
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError):
        return blocked('INVALID_SECURITY_BALANCE_PREFLIGHT')


def read_security_balance_preflight(audit, references, *, service, drive_metadata,
                                    spreadsheet_id, import_day):
    """Read fresh full target grids and workbook size before preview."""
    snapshots, cells = read_structured_append_context(
        service=service, drive_metadata=drive_metadata, spreadsheet_id=spreadsheet_id)
    return prepare_security_balance_preflight(audit, references, snapshots,
        workbook_grid_cells=cells, import_day=import_day)


def summarize_security_balance_preflight(result):
    return {k: v for k, v in result.items() if not k.startswith('private_')}
