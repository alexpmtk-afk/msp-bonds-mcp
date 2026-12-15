from copy import deepcopy
import unittest

from msp_bonds_vtb_reports.structured_append_batch import (
    MAX_WORKBOOK_CELLS, build_structured_append_batch, verify_structured_append_readback,
)
from msp_bonds_vtb_reports.structured_target_snapshot import TARGETS, canonical_rows
from msp_bonds_vtb_reports.record_reconciliation import payload_hash
from msp_bonds_vtb_reports.row_draft import SCHEMA


def bind(tab,s):
    s['snapshot_digest']=payload_hash({'grid':(s['sheet_id'],s['grid_rows'],len(SCHEMA[tab])),
        'header':SCHEMA[tab],'rows':canonical_rows(tab,s['existing_rows'])})


def snapshots():
    result={}
    for i,tab in enumerate(TARGETS):
        s={'header':list(SCHEMA[tab]),'existing_rows':[[],[]],
           'snapshot_complete':True,'sheet_id':i+1,'grid_rows':3,
           'snapshot_version':'7','snapshot_modified':'2026-01-01T00:00:00Z'}
        bind(tab,s);result[tab]=s
    return result


def row(tab,idx):
    values=[None]*len(SCHEMA[tab])
    values[:2]=['v1:'+format(idx,'064x'),'b'*64]
    values[-5:]=['c'*64,'synthetic:row=1','synthetic-parser','2026-01-01','VERIFIED']
    if tab=='Остатки бумаг':
        values[SCHEMA[tab].index('Количество')]=12.5
    return values


class StructuredAppendTests(unittest.TestCase):
    def setUp(self):
        self.snap=snapshots()
        self.tab='Остатки бумаг'

    def plan(self,additions=None,cells=10000):
        return build_structured_append_batch(self.snap,additions or {},
                                            workbook_grid_cells=cells)

    def test_exact_growth_and_append_in_same_batch(self):
        p=self.plan({self.tab:[row(self.tab,i) for i in (1,2,3)]})
        self.assertEqual(p['rows_to_add'],3)
        self.assertEqual(p['grid_rows_to_add'][self.tab],1)
        self.assertEqual(p['requests'][0],{'appendDimension':{'sheetId':1,'dimension':'ROWS','length':1}})
        self.assertEqual(len(p['requests']),2)
        self.assertEqual(p['requests'][1]['appendCells']['sheetId'],1)
        self.assertEqual(p['expected'][self.tab]['grid_rows'],4)
        self.assertEqual(p['workbook_cells_after'],10000+len(SCHEMA[self.tab]))
        self.assertFalse(p['write_authorized'])

    def test_no_growth_when_space_exists(self):
        p=self.plan({self.tab:[row(self.tab,1)]})
        self.assertEqual(len(p['requests']),1)
        self.assertIn('appendCells',p['requests'][0])
        self.assertEqual(p['grid_rows_to_add'][self.tab],0)

    def test_holes_are_preserved(self):
        s=self.snap[self.tab]
        s['existing_rows']=[[],row(self.tab,1)]
        bind(self.tab,s)
        p=self.plan({self.tab:[row(self.tab,2)]})
        expected=p['expected'][self.tab]['canonical_rows']
        self.assertTrue(all(v is None for v in expected[0]))
        self.assertEqual(expected[1][0],row(self.tab,1)[0])
        self.assertEqual(expected[2][0],row(self.tab,2)[0])
        self.assertEqual(p['grid_rows_to_add'][self.tab],1)

    def test_two_tabs_and_fixed_scope(self):
        other='Выплаты'
        p=self.plan({self.tab:[row(self.tab,i) for i in (1,2,3)],
                     other:[row(other,4)]})
        self.assertEqual(len(p['requests']),3)
        self.assertEqual(p['grid_rows_to_add'][other],0)
        with self.assertRaises(ValueError):
            self.plan({'arbitrary':[row(self.tab,1)]})

    def test_duplicate_and_existing_keys(self):
        r=row(self.tab,1)
        with self.assertRaises(ValueError):
            self.plan({self.tab:[r,r]})
        s=self.snap[self.tab]
        s['existing_rows'][0]=r
        bind(self.tab,s)
        with self.assertRaisesRegex(ValueError,'APPEND_EXISTING_KEY'):
            self.plan({self.tab:[r]})

    def test_missing_provenance_and_formulas(self):
        r=row(self.tab,1);r[-5]=None
        with self.assertRaisesRegex(ValueError,'APPEND_PROVENANCE_REQUIRED'):
            self.plan({self.tab:[r]})
        r=row(self.tab,1);r[-1]='=1+1'
        with self.assertRaises(ValueError):
            self.plan({self.tab:[r]})

    def test_workbook_limit_and_batch_limit(self):
        with self.assertRaisesRegex(ValueError,'WORKBOOK_CELL_LIMIT'):
            self.plan({self.tab:[row(self.tab,i) for i in (1,2,3)]},
                      cells=MAX_WORKBOOK_CELLS)
        with self.assertRaisesRegex(ValueError,'COMPLETE_WORKBOOK_CAPACITY_REQUIRED'):
            self.plan(cells=0)
        with self.assertRaisesRegex(ValueError,'APPEND_BATCH_LIMIT'):
            self.plan({self.tab:[row(self.tab,i) for i in range(501)]})

    def test_no_changes(self):
        p=self.plan()
        self.assertEqual(p['status'],'NO_CHANGES')
        self.assertEqual(p['requests'],[])
        self.assertEqual(p['workbook_cells_after'],10000)

    def test_exact_readback_and_unrelated_mutation(self):
        additions=[row(self.tab,i) for i in (1,2,3)]
        p=self.plan({self.tab:additions})
        after=deepcopy(self.snap)
        for s in after.values():
            s['snapshot_version']='8'
            s['snapshot_modified']='2026-01-01T00:01:00Z'
        after[self.tab]['grid_rows']=4
        after[self.tab]['existing_rows']=additions
        bind(self.tab,after[self.tab])
        self.assertTrue(verify_structured_append_readback(p,after)['readback_matches'])
        other='Облигации'
        after[other]['existing_rows'][0]=row(other,5)
        bind(other,after[other])
        self.assertFalse(verify_structured_append_readback(p,after)['readback_matches'])

    def test_partial_readback_never_retry(self):
        p=self.plan({self.tab:[row(self.tab,i) for i in (1,2,3)]})
        result=verify_structured_append_readback(p,self.snap)
        self.assertFalse(result['readback_matches'])
        self.assertFalse(result['retry_allowed'])


if __name__=='__main__':
    unittest.main()
