import unittest
from copy import deepcopy
from decimal import Decimal as D
from msp_bonds_vtb_reports.cash_balance_batch import build_batch,canonical,HEADERS,TABLE,JOURNAL,CONTROL
from msp_bonds_vtb_reports.cash_balance_plan import plan_cash_balances,summarize_cash_plan,HEADER
from msp_bonds_vtb_reports.native_account_plan import HEADER as AH
from test_cash_balance_plan import cash_doc,accounts,stored

B='a'*32;A='b'*32; T='2026-02-01T10:00:00+00:00'; E='2026-02-01T10:01:00+00:00'

class BatchTests(unittest.TestCase):
 def setUp(self):
  self.docs=[cash_doc(1),cash_doc(2,day='2026-02-02',review=True)]
  self.s={t:dict(header=list(h),snapshot_complete=True,existing_rows=[[] for _ in range(99)],grid_rows=100,sheet_id=i,snapshot_digest=str(i)*64,snapshot_version='1',snapshot_modified=T) for i,(t,h) in enumerate(HEADERS.items(),1)}
 def plan(self):
  return plan_cash_balances(self.docs,account_header=AH,account_rows=accounts(self.docs),cash_header=HEADER,cash_rows=self.s[TABLE]['existing_rows'],snapshots_complete=True)|{'snapshot_version':'1','cash_snapshot_digest':'1'*64,'registry_digest':'f'*64}
 def build(self,p=None,**kw):return build_batch(p or self.plan(),self.s,batch_id=kw.pop('batch_id',B),approval_id=kw.pop('approval_id',A),started=kw.pop('started',T),finished=kw.pop('finished',E),**kw)
 def test_counts_and_scope(self):
  b=self.build();self.assertEqual(b['status'],'BATCH_PREPARED_ONLY');self.assertEqual([len(b['rows'][t]) for t in HEADERS],[2,2,2]);self.assertEqual(len(b['requests']),3);self.assertEqual(sum(r[7] for r in b['rows'][JOURNAL]),4);self.assertEqual(sum(r[8] for r in b['rows'][JOURNAL]),2);self.assertEqual(sum(r[11] for r in b['rows'][JOURNAL]),0);self.assertTrue(all('ЧАСТИЧНО' in r[13] and r[15]=='ПОДЛЕЖИТ СВЕРКЕ' for r in b['rows'][JOURNAL]));self.assertTrue(all(r[1]==B for r in b['rows'][CONTROL]));self.assertTrue(all(r[14]==A for r in b['rows'][JOURNAL]))
 def test_numeric_amount_and_counts(self):
  b=self.build();req=b['requests'][0]['appendCells'];self.assertIn('numberValue',req['rows'][0]['values'][7]['userEnteredValue']);self.assertIn('stringValue',req['rows'][0]['values'][2]['userEnteredValue']);self.assertIn('numberValue',b['requests'][1]['appendCells']['rows'][0]['values'][7]['userEnteredValue'])
 def test_exact_readback(self):
  b=self.build();self.assertEqual(b['expected'][TABLE][:2],canonical(TABLE,b['rows'][TABLE]));self.assertEqual(b['expected'][JOURNAL][:2],canonical(JOURNAL,b['rows'][JOURNAL]));self.assertEqual(b['expected'][CONTROL][:2],canonical(CONTROL,b['rows'][CONTROL]))
 def test_repeat(self):
  b=self.build()
  for t in HEADERS:self.s[t]['existing_rows'][:len(b['rows'][t])]=b['rows'][t]
  self.assertEqual(self.build(batch_id='c'*32)['status'],'NO_CHANGES')
 def test_capacity(self):
  self.s[JOURNAL]['existing_rows'][-1]=['occupied'];self.assertRaisesRegex(ValueError,'GRID_CAPACITY',self.build)
 def test_version(self):
  self.s[CONTROL]['snapshot_version']='2';self.assertRaisesRegex(ValueError,'SNAPSHOT_BINDING',self.build)
 def test_header(self):
  self.s[JOURNAL]['header'][0]='wrong';self.assertRaisesRegex(ValueError,'SNAPSHOT_INCOMPLETE',self.build)
 def test_formula(self):
  self.s[CONTROL]['existing_rows'][-1]=['=""'];self.assertRaisesRegex(ValueError,'UNSUPPORTED_CELL',self.build)
 def test_audit_private(self):
  p=self.plan();self.assertNotIn('audit',summarize_cash_plan(p));self.assertNotIn('review',summarize_cash_plan(p));self.assertEqual(len(p['audit']),4)
 def test_duplicate_source(self):
  p=self.plan();p['audit'].append(p['audit'][0]);self.assertRaisesRegex(ValueError,'DUPLICATE_SOURCE',self.build,p)
 def test_provenance(self):
  p=self.plan();p['proposals'][0]['cells']['SHA-256 отчёта']='e'*64;self.assertRaisesRegex(ValueError,'PROPOSAL_MISMATCH',self.build,p)
 def test_review_id_conflict(self):
  r=self.build()['rows'][CONTROL][0];r[4]='e'*64;self.s[CONTROL]['existing_rows'][0]=r;self.assertRaisesRegex(ValueError,'CONTROL_KEY_CONFLICT',self.build)
 def test_resolved_issue_not_silently_reused(self):
  r=self.build()['rows'][CONTROL][0];r[10]='ЗАКРЫТО';self.s[CONTROL]['existing_rows'][0]=r;self.assertRaisesRegex(ValueError,'CONTROL_KEY_CONFLICT',self.build)
 def test_existing_rows_preserved(self):
  self.s[JOURNAL]['existing_rows'][10]=['older'];b=self.build();self.assertEqual(b['expected'][JOURNAL][10][0],'older');self.assertEqual(b['expected'][JOURNAL][11][0],B)
 def test_date_invalid(self):self.assertRaisesRegex(ValueError,'TIME_ORDER',self.build,started=E,finished=T)
 def test_no_formula_in_numeric_cell(self):
  self.assertRaises(ValueError,canonical,TABLE,[['']*7+['10.25']])
 def test_no_boolean_count(self):
  self.assertRaises(ValueError,canonical,JOURNAL,[['']*7+[True]])
 def test_duplicate_add(self):
  p=self.plan();x=deepcopy(next(x for x in p['audit'] if x['action']=='ADD'));x['sha256']='e'*64;p['audit'].append(x);self.assertRaisesRegex(ValueError,'DUPLICATE_ADD',self.build,p)

if __name__=='__main__':unittest.main()
