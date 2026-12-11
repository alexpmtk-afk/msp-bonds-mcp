from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from msp_bonds_vtb_reports.cash_balance_batch import JOURNAL, CONTROL, HEADERS, canonical
from msp_bonds_vtb_reports.security_balance_audit import TABLE
from msp_bonds_vtb_reports.security_balance_journal import (
    build_security_audit_batch, inspect_security_audit_batch, prepare_security_journal_marker, _fingerprint, VERIFIED, PENDING)
import test_security_balance_audit as fixture
from test_security_balance_audit import broker, depot
from test_security_reference_comparison import reference
from test_structured_append_batch import snapshots, bind


class SecurityJournalTests(TestCase):
    def setUp(self):
        self.audit=fixture.SecurityBalanceAuditTests().run_audit([broker(1),depot(2)])
        self.refs=[reference()|{'issuer_country':'RUS'}]
        self.targets=snapshots()
        self.companions={t:{'sheet_id':90+i,'grid_rows':2,'header':list(HEADERS[t]),
                           'existing_rows':[[]],'snapshot_version':'7',
                           'snapshot_modified':'2026-01-01T00:00:00Z','snapshot_complete':True}
                         for i,t in enumerate((JOURNAL,CONTROL))}
        for t in self.companions:self.bind_audit(t)

    def bind_audit(self,t):
        s=self.companions[t]
        s.update(_fingerprint(t,s['sheet_id'],s['grid_rows'],canonical(t,s['existing_rows'])))

    def prepare(self, cells=10000, batch_id='a'*32):
        return build_security_audit_batch(self.audit,self.refs,self.targets,self.companions,
            workbook_grid_cells=cells,batch_id=batch_id,approval_id='b'*32,
            started='2026-12-11T12:00:00+00:00',finished='2026-12-11T12:01:00+00:00')

    def apply(self,b,verify=False):
        for req in b['requests']:
            op,body=next(iter(req.items()))
            t,s=next((t,s) for t,s in (self.targets|self.companions).items() if s['sheet_id']==body['sheetId'])
            if op=='appendDimension':
                s['grid_rows']+=body['length'];s['existing_rows'] += [[] for _ in range(body['length'])]
            elif op=='appendCells':
                last=max((i+1 for i,r in enumerate(s['existing_rows']) if any(v is not None for v in r)),default=0)
                for i,r in enumerate(body['rows']):
                    s['existing_rows'][last+i]=[next(iter(c.get('userEnteredValue',{}).values()),None) for c in r['values']]
            else:raise AssertionError(op)
        if verify:
            for r in self.companions[JOURNAL]['existing_rows']:
                if r and r[0]=='a'*32:r[15]=VERIFIED
        for t,s in self.targets.items():bind(t,s)
        for t in self.companions:self.bind_audit(t)
        for s in (self.targets|self.companions).values():
            s['snapshot_version']='8';s['snapshot_modified']='2026-12-11T12:02:00Z'

    def inspect(self,b,cells=None):
        return inspect_security_audit_batch(b,self.targets,self.companions,
            workbook_grid_cells=b['workbook_cells_after'] if cells is None else cells)

    def test_atomic_batch_journal_and_growth(self):
        b=self.prepare()
        self.assertEqual((b['rows_to_add'],b['journal_rows'],b['review_rows']),(3,2,0))
        self.assertEqual(b['journal_marker']['row_count'],2)
        self.assertFalse(b['write_authorized'])
        self.assertEqual(self.inspect(b,10000)['status'],'NOT_APPLIED')
        self.apply(b)
        self.assertEqual(self.inspect(b)['status'],'DATA_VERIFIED_JOURNAL_PENDING')
        self.assertFalse(self.inspect(b)['retry_allowed'])

    def test_verified_recovery_no_replay(self):
        b=self.prepare();self.apply(b,verify=True)
        self.assertEqual(self.inspect(b)['status'],'ALREADY_VERIFIED')
        q=self.prepare(cells=b['workbook_cells_after'],batch_id='c'*32)
        self.assertEqual(q['status'],'NO_CHANGES')

    def test_unrelated_change_blocks_recovery(self):
        b=self.prepare();self.apply(b)
        self.companions[JOURNAL]['existing_rows'][0][7]=99
        self.bind_audit(JOURNAL)
        self.assertEqual(self.inspect(b)['status'],'OUTCOME_REVIEW_REQUIRED')

    def test_missing_reference_control_only_and_dedup(self):
        self.refs=[]
        b=self.prepare()
        self.assertEqual((b['rows_to_add'],b['review_rows'],b['journal_rows']),(0,3,2))
        self.apply(b,verify=True)
        q=self.prepare(cells=b['workbook_cells_after'],batch_id='c'*32)
        self.assertEqual(q['status'],'NO_CHANGES')
        self.assertEqual(q['already_recorded_reviews'],3)

    def test_pending_journal_prevents_next_page(self):
        b=self.prepare();self.apply(b)
        with self.assertRaisesRegex(ValueError,'PREVIOUS_SECURITY_JOURNAL_PENDING'):
            self.prepare(cells=b['workbook_cells_after'],batch_id='c'*32)

    def test_review_page_bound_and_full_capacity(self):
        self.refs=[]
        with patch('msp_bonds_vtb_reports.security_balance_journal.MAX_REVIEW_ROWS',1):
            b=self.prepare()
            self.assertEqual((b['review_rows'],b['remaining_review_rows']),(1,2))
            with self.assertRaisesRegex(ValueError,'WORKBOOK_CELL_LIMIT'):
                self.prepare(cells=10000000)

    def test_companion_fingerprint_and_version(self):
        self.companions[CONTROL]['snapshot_version']='9'
        with self.assertRaisesRegex(ValueError,'CROSS_TAB_BINDING_REQUIRED'):self.prepare()
        self.companions[CONTROL]['snapshot_version']='7'
        self.companions[CONTROL]['snapshot_digest']='bad'
        with self.assertRaisesRegex(ValueError,'COMPANION_FINGERPRINT_MISMATCH'):self.prepare()

    def test_wrong_workbook_capacity_blocks_recovery(self):
        b=self.prepare();self.apply(b)
        self.assertEqual(self.inspect(b,b['workbook_cells_after']+1)['status'],'OUTCOME_REVIEW_REQUIRED')


    def test_marker_only_after_exact_readback(self):
        b=self.prepare()
        def marker(cells):
            return prepare_security_journal_marker(b,self.targets,self.companions,
                                                  workbook_grid_cells=cells)
        self.assertEqual(marker(10000)['requests'],[])
        self.apply(b)
        m=marker(b['workbook_cells_after'])
        self.assertEqual(m['status'],'JOURNAL_MARKER_PREPARED_ONLY')
        self.assertEqual(len(m['requests']),1)
        request=m['requests'][0]['updateCells']
        self.assertEqual(request['range'],{'sheetId':self.companions[JOURNAL]['sheet_id'],
            'startRowIndex':1,'endRowIndex':3,'startColumnIndex':15,'endColumnIndex':16})
        self.assertFalse(m['write_authorized'])
        for r in self.companions[JOURNAL]['existing_rows']:r[15]=VERIFIED
        self.bind_audit(JOURNAL)
        self.assertEqual(marker(b['workbook_cells_after'])['requests'],[])
