from copy import deepcopy
from decimal import Decimal
import unittest

import test_security_balance_audit as fixture
from test_security_balance_audit import broker, depot, ISIN
from test_security_reference_comparison import reference
from msp_bonds_vtb_reports.security_balance_audit import HEADER
from msp_bonds_vtb_reports.security_balance_plan import (
    plan_security_balances, summarize_security_balance_plan, VERIFIED_STATUS)


class SecurityBalancePlanTests(unittest.TestCase):
    def plan(self, docs=None, refs=None, rows=(), complete=True):
        if docs is None:
            docs = [broker(1), depot(2)]
        if refs is None:
            refs = [reference() | {'issuer_country': 'RUS'}]
        audit = fixture.SecurityBalanceAuditTests().run_audit(docs)
        return plan_security_balances(audit, refs, existing_rows=rows,
                                      snapshot_complete=complete)

    def committed(self, p):
        rows = []
        for item in p['proposals']:
            c = item['cells'] | {'Дата импорта': '2026-12-10',
                                  'Статус проверки': VERIFIED_STATUS}
            rows.append([c[k] for k in HEADER])
        return rows

    def test_native_scope_and_numeric_candidates(self):
        p = self.plan()
        self.assertEqual(p['dispositions'], {'CANDIDATE': 3})
        self.assertEqual(len({x['cells']['Ключ записи'] for x in p['proposals']}), 3)
        self.assertTrue(all(x['cells']['Количество'] == 2.0 for x in p['proposals']))
        self.assertTrue(all(x['cells']['Дата импорта'] is None for x in p['proposals']))
        self.assertFalse(p['import_ready'])
        self.assertFalse(p['write_authorized'])
        self.assertNotIn(ISIN, repr(summarize_security_balance_plan(p)))

    def test_existing_rows_match_without_duplicates(self):
        p = self.plan()
        q = self.plan(rows=self.committed(p))
        self.assertEqual(q['dispositions']['MATCH'], 3)
        self.assertEqual(q['proposals'], [])

    def test_changed_existing_value_blocks(self):
        rows = self.committed(self.plan())
        rows[0][HEADER.index('Количество')] = 7
        self.assertEqual(self.plan(rows=rows)['reason'], 'EXISTING_VALUE_MISMATCH')

    def test_wrong_existing_provenance_blocks(self):
        rows = self.committed(self.plan())
        rows[0][HEADER.index('Источник в отчёте')] = 'unverified'
        self.assertEqual(self.plan(rows=rows)['reason'], 'EXISTING_PROVENANCE_OR_STATUS_MISMATCH')

    def test_unconfirmed_foreign_and_conflicting_residency(self):
        for countries, expected in [([None], 'ISSUER_RESIDENCY_UNCONFIRMED'),
                                    (['USA'], 'NON_RUSSIAN_ISSUER_CANDIDATE'),
                                    (['RUS', 'USA'], 'ISSUER_RESIDENCY_CONFLICT')]:
            p = self.plan(refs=[reference() | {'issuer_country': c} for c in countries])
            self.assertEqual(p['dispositions'], {expected: 3})
            self.assertEqual(p['proposals'], [])

    def test_missing_reference_is_hold_not_zero(self):
        p = self.plan(refs=[])
        self.assertEqual(p['dispositions'], {'INDEPENDENT_REFERENCE_MISSING_FOR_DATE': 3})
        self.assertEqual(len(p['holds']), 3)

    def test_source_conflict_stays_held(self):
        p = self.plan(docs=[broker(1), broker(2, qty=Decimal('3'))])
        self.assertEqual(p['dispositions'], {'NATIVE_STRUCTURE_REVIEW': 2})
        self.assertEqual(p['proposals'], [])

    def test_native_overlap_preserves_both_sources(self):
        p = self.plan(docs=[broker(1), broker(2)])
        self.assertEqual(len(p['proposals']), 2)
        self.assertTrue(all(len(x['source_observations']) == 2 for x in p['proposals']))

    def test_complete_snapshot_required_and_missing_residency_field(self):
        self.assertEqual(self.plan(complete=False)['reason'], 'COMPLETE_TARGET_SNAPSHOT_REQUIRED')
        self.assertEqual(self.plan(refs=[reference()])['reason'], 'RESIDENCY_EVIDENCE_REQUIRED')


if __name__ == '__main__':
    unittest.main()
