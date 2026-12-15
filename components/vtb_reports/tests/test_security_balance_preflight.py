from unittest import TestCase
from unittest.mock import patch
import test_security_balance_audit as fixture
from test_security_balance_audit import broker, depot, ISIN
from test_security_reference_comparison import reference
from test_structured_append_batch import snapshots, bind
from msp_bonds_vtb_reports.security_balance_audit import TABLE, HEADER
from msp_bonds_vtb_reports.security_balance_preflight import (
    prepare_security_balance_preflight, summarize_security_balance_preflight)


class SecurityBalancePreflightTests(TestCase):
    def setUp(self):
        self.audit = fixture.SecurityBalanceAuditTests().run_audit([broker(1), depot(2)])
        self.refs = [reference() | {'issuer_country': 'RUS'}]
        self.snap = snapshots()

    def prepare(self, cells=10000, day='2026-12-10'):
        return prepare_security_balance_preflight(self.audit, self.refs, self.snap,
            workbook_grid_cells=cells, import_day=day)

    def test_batch_and_growth(self):
        p = self.prepare()
        self.assertEqual(p['status'], 'SECURITY_BALANCE_PREFLIGHT_ONLY')
        self.assertEqual(p['next_batch_rows'], 3)
        self.assertEqual(p['total_grid_rows_needed'], 1)
        self.assertEqual(p['private_next_batch']['rows_to_add'], 3)
        self.assertFalse(p['write_authorized'])
        self.assertFalse(p['import_ready'])
        self.assertNotIn(ISIN, repr(summarize_security_balance_preflight(p)))

    def test_missing_reference_no_rows(self):
        self.refs = []
        p = self.prepare()
        self.assertEqual(p['next_batch_rows'], 0)
        self.assertEqual(p['summary']['held_groups'], 3)
        self.assertEqual(p['private_next_batch']['requests'], [])

    def test_complete_capacity_before_first_page(self):
        with patch('msp_bonds_vtb_reports.security_balance_preflight.MAX_BATCH_ROWS', 1):
            p = self.prepare(cells=10000000)
        self.assertEqual(p['reason'], 'WORKBOOK_CELL_LIMIT')

    def test_bounded_next_batch_and_remaining(self):
        with patch('msp_bonds_vtb_reports.security_balance_preflight.MAX_BATCH_ROWS', 1):
            p = self.prepare()
        self.assertEqual(p['next_batch_rows'], 1)
        self.assertEqual(p['remaining_candidate_rows'], 2)
        self.assertEqual(p['total_grid_rows_needed'], 1)
        self.assertEqual(p['private_next_batch']['grid_rows_to_add'][TABLE], 0)

    def test_existing_rows_match_after_actual_readback(self):
        p = self.prepare()
        batch = p['private_next_batch']
        raw = []
        for request in batch['requests']:
            if 'appendCells' in request:
                for r in request['appendCells']['rows']:
                    raw.append([next(iter(c.get('userEnteredValue', {}).values()), None)
                                for c in r['values']])
        self.snap[TABLE]['grid_rows'] = 4
        self.snap[TABLE]['existing_rows'] = raw
        bind(TABLE, self.snap[TABLE])
        q = self.prepare()
        self.assertEqual(q['next_batch_rows'], 0)
        self.assertEqual(q['summary']['dispositions']['MATCH'], 3)

    def test_invalid_date_and_snapshot(self):
        self.assertEqual(self.prepare(day='tomorrow')['status'], 'SECURITY_BALANCE_PREFLIGHT_BLOCKED')
        self.snap[TABLE]['snapshot_digest'] = 'bad'
        self.assertEqual(self.prepare()['status'], 'SECURITY_BALANCE_PREFLIGHT_BLOCKED')
