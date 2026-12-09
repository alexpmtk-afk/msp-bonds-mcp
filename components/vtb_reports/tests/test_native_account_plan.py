import unittest
from hashlib import sha256
from copy import deepcopy
from msp_bonds_vtb_reports.native_account_plan import plan_native_accounts, summarize_account_plan, HEADER, BROKER, DEPOT
from msp_bonds_vtb_reports.row_draft import _draft


def draft(n, ns=BROKER, ids=('TEST-001','001')):
    digest=sha256(str(n).encode()).hexdigest()
    m=_draft('Счета','metadata',digest,(ns,*ids),'report_metadata','native_account',{'Брокер':'ВТБ','ID счёта':ids[0],'ID субсчёта':ids[1] if ns==BROKER else None,'Тип счёта':'Счёт депо' if ns==DEPOT else None},{'source_namespace':ns,'native_ids':ids,'period':('2026-01-01','2026-01-31')}, {'NATIVE_ACCOUNT_NOT_ALIAS'})
    x=_draft('Движение денег','cash',digest,(ns,*ids),'row=1','movement',{}, {}, {'MISSING_OPERATION_ID'})
    return dict(status='DRAFT_REVIEW_ONLY',source_sha256=digest,rows=[m,x],informational_evidence=[],write_authorized=False,import_ready=False)


class NativePlanTests(unittest.TestCase):
    def plan(self, docs, existing=(), **kw):
        return plan_native_accounts(docs,header=kw.pop('header',HEADER),existing_rows=existing,snapshot_complete=kw.pop('snapshot_complete',True),**kw)
    def test_duplicates_distinct_namespaces(self):
        p=self.plan([draft(1),draft(2),draft(3,DEPOT,('TEST-001',))]);self.assertEqual(p['account_decisions'],{'ADD':2,'MATCH':1});self.assertEqual(len(p['proposals']),2);self.assertEqual(p['other_observations_review'],{'Движение денег':3});self.assertFalse(p['alias_approved']);self.assertFalse(p['write_authorized']);self.assertFalse(p['import_ready'])
    def test_retry(self):
        docs=[draft(1),draft(2)];a=self.plan(docs);b=self.plan(docs,[list(x['cells'].values()) for x in a['proposals']]);self.assertEqual(b['account_decisions'],{'MATCH':2});self.assertEqual(b['proposals'],[])
    def test_distinct_subaccount(self):self.assertEqual(self.plan([draft(1),draft(2,ids=('TEST-001','1'))])['native_accounts'],2)
    def test_complete_required(self):self.assertEqual(self.plan([draft(1)],snapshot_complete=False)['status'],'NATIVE_ACCOUNT_PLAN_BLOCKED')
    def test_header(self):self.assertEqual(self.plan([draft(1)],header=['wrong'])['status'],'NATIVE_ACCOUNT_PLAN_BLOCKED')
    def test_blocked_doc(self):self.assertEqual(self.plan([dict(status='DRAFT_BLOCKED',write_authorized=False,import_ready=False)])['status'],'NATIVE_ACCOUNT_PLAN_BLOCKED')
    def test_duplicate_doc(self):self.assertEqual(self.plan([draft(1),draft(1)])['status'],'NATIVE_ACCOUNT_PLAN_BLOCKED')
    def test_metadata_disagree(self):
        d=draft(1);d['rows'][0]['evidence']['native_ids']=('OTHER','001');self.assertEqual(self.plan([d])['status'],'NATIVE_ACCOUNT_PLAN_BLOCKED')
    def test_account_scope_disagree(self):
        d=draft(1);d['rows'][1]['native_account']=('OTHER','001');self.assertEqual(self.plan([d])['status'],'NATIVE_ACCOUNT_PLAN_BLOCKED')
    def test_existing_tampered(self):
        a=self.plan([draft(1)]);v=list(a['proposals'][0]['cells'].values());v[3]='MODIFIED';self.assertEqual(self.plan([draft(1)],[v])['status'],'NATIVE_ACCOUNT_PLAN_BLOCKED')
    def test_existing_duplicate(self):
        a=self.plan([draft(1)]);v=list(a['proposals'][0]['cells'].values());self.assertEqual(self.plan([draft(1)],[v,v])['status'],'NATIVE_ACCOUNT_PLAN_BLOCKED')
    def test_formula_in_snapshot(self):self.assertEqual(self.plan([draft(1)],[['=1+1']])['status'],'NATIVE_ACCOUNT_PLAN_BLOCKED')
    def test_formula_native_id(self):self.assertEqual(self.plan([draft(1,ids=('=1','001'))])['status'],'NATIVE_ACCOUNT_PLAN_BLOCKED')
    def test_source_reference(self):
        d=draft(1);d['rows'][0]['observation_id']='a'*64;self.assertEqual(self.plan([d])['status'],'NATIVE_ACCOUNT_PLAN_BLOCKED')
    def test_deterministic_representative(self):
        a,b=draft(1),draft(2);self.assertEqual(self.plan([a,b]),self.plan([b,a]))
    def test_summary_private(self):
        s=summarize_account_plan(self.plan([draft(1)]));self.assertNotIn('TEST-001',repr(s));self.assertNotIn('proposals',s);self.assertEqual(s['proposed_account_rows'],1)
    def test_empty_snapshot_rows(self):self.assertEqual(self.plan([draft(1)],[[],[None]*14])['account_decisions'],{'ADD':1})

if __name__=='__main__':unittest.main()
