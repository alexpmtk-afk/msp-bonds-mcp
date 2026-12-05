import unittest
from copy import deepcopy
from msp_bonds_vtb_reports.native_account_commit import (build_intent,validate_intent,prepare_account_append,execute_account_append,_utc_date,ACTION)
from msp_bonds_vtb_reports.native_account_plan import plan_native_accounts,HEADER
from msp_bonds_vtb_reports.record_reconciliation import payload_hash
from test_native_account_plan import draft

TARGET='TEST_WORKBOOK'
REG='a'*64
class Fixture:
 def __init__(self):self.rows=[[] for _ in range(10)];self.version='1';self.docs=[draft(1),draft(2),draft(3,ids=('TEST-002','002'))];self.reg=REG;self.requests=[];self.reads=0
 def read(self):
  self.reads+=1
  return dict(header=list(HEADER),existing_rows=deepcopy(self.rows),snapshot_complete=True,grid_rows=len(self.rows)+1,sheet_id=42,snapshot_version=self.version,snapshot_digest=payload_hash({'rows':self.rows}))
 def fresh(self):
  s=self.read();p=plan_native_accounts(self.docs,header=s['header'],existing_rows=s['existing_rows'],snapshot_complete=True)
  return p|{k:s[k] for k in ('snapshot_version','snapshot_digest')}|{'registry_digest':self.reg},s
 def intent(self):return build_intent(*self.fresh(),TARGET,import_date=_utc_date())
 def append(self,req):
  self.requests.append(req);a=req['requests'][0]['appendCells'];r=[[c.get('userEnteredValue',{}).get('stringValue','') for c in row['values']] for row in a['rows']];last=max((i+1 for i,row in enumerate(self.rows) if any(v is not None and v!='' for v in row)),default=0);self.rows[last:last+len(r)]=r;self.version=str(int(self.version)+1)
 def execute(self,p,**kw):return execute_account_append(p,target=kw.get('target',TARGET),fresh=kw.get('fresh',self.fresh),read_snapshot=kw.get('read_snapshot',self.read),append=kw.get('append',self.append),registry_unchanged=kw.get('registry_unchanged',lambda x:x==self.reg))
class CommitTests(unittest.TestCase):
 def setUp(self):self.f=Fixture()
 def test_valid(self):
  p=self.f.intent();r=self.f.execute(p);self.assertEqual(r['status'],'NATIVE_ACCOUNT_APPEND_VERIFIED');self.assertEqual(r['written'],2);self.assertEqual(len(self.f.requests),1);self.assertIsNone(self.f.intent());self.assertEqual(self.f.requests[0]['requests'][0]['appendCells']['sheetId'],42)
 def test_raw_leading_zero(self):
  self.f.execute(self.f.intent());v=self.f.requests[0]['requests'][0]['appendCells']['rows'];self.assertIn('001',[c.get('userEnteredValue',{}).get('stringValue') for r in v for c in r['values']]);self.assertNotIn('formulaValue',str(v))
 def test_repeat_old_intent(self):
  p=self.f.intent();self.f.execute(p);self.assertEqual(self.f.execute(p)['status'],'NATIVE_ACCOUNT_APPEND_BLOCKED');self.assertEqual(len(self.f.requests),1)
 def test_partial_retry(self):
  p=self.f.intent();self.f.rows[0]=p['rows'][0];self.f.version='2';self.assertEqual(len(self.f.intent()['rows']),1)
 def test_wrong_target(self):self.assertEqual(self.f.execute(self.f.intent(),target='OTHER')['status'],'NATIVE_ACCOUNT_APPEND_BLOCKED');self.assertFalse(self.f.requests)
 def test_stale_snapshot(self):
  p=self.f.intent();self.f.version='2';self.assertEqual(self.f.execute(p)['reason'],'ACCOUNT_APPROVED_INTENT_STALE');self.assertFalse(self.f.requests)
 def test_changed_registry(self):
  p=self.f.intent();self.f.reg='b'*64;self.assertEqual(self.f.execute(p)['reason'],'ACCOUNT_APPROVED_INTENT_STALE');self.assertFalse(self.f.requests)
 def test_prewrite_registry_change(self):self.assertEqual(self.f.execute(self.f.intent(),registry_unchanged=lambda x:False)['reason'],'ACCOUNT_PREWRITE_BINDING_CHANGED');self.assertFalse(self.f.requests)
 def test_prewrite_snapshot_change(self):
  p=self.f.intent();self.assertEqual(self.f.execute(p,read_snapshot=lambda:self.f.read()|{'snapshot_version':'3'})['reason'],'ACCOUNT_PREWRITE_BINDING_CHANGED');self.assertFalse(self.f.requests)
 def test_tamper(self):
  p=self.f.intent();p['rows'][0][3]='TAMPER';self.assertEqual(self.f.execute(p)['status'],'NATIVE_ACCOUNT_APPEND_BLOCKED');self.assertFalse(self.f.requests)
 def test_unexpected_parameters(self):
  p=self.f.intent();p['range']='ANY';self.assertRaises(ValueError,validate_intent,p)
 def test_formula(self):
  p=self.f.intent();p['rows'][0][3]='=1';self.assertRaises(ValueError,validate_intent,p)
 def test_numeric(self):
  p=self.f.intent();p['rows'][0][3]=123;self.assertRaises(ValueError,validate_intent,p)
 def test_duplicate_rows(self):
  p=self.f.intent();p['rows'].append(p['rows'][0]);self.assertRaises(ValueError,validate_intent,p)
 def test_expired_date(self):
  p=self.f.intent();p['import_date']='2020-01-01';p['rows']=[r[:12]+[p['import_date']]+r[13:] for r in p['rows']];self.assertEqual(self.f.execute(p)['reason'],'ACCOUNT_TARGET_OR_DATE_CHANGED')
 def test_no_capacity(self):
  self.f.rows=[[]];self.assertRaisesRegex(ValueError,'ACCOUNT_GRID_CAPACITY',self.f.intent)
 def test_unknown_after_commit(self):
  def append(req):self.f.append(req);raise TimeoutError('private')
  r=self.f.execute(self.f.intent(),append=append);self.assertEqual(r['status'],'NATIVE_ACCOUNT_OUTCOME_UNKNOWN');self.assertFalse(r['retry_allowed']);self.assertIsNone(self.f.intent())
 def test_readback_conflict(self):
  def append(req):self.f.append(req);self.f.rows[-1]=['MANUAL_EDIT']
  r=self.f.execute(self.f.intent(),append=append);self.assertEqual(r['status'],'NATIVE_ACCOUNT_READBACK_REVIEW');self.assertFalse(r['retry_allowed'])
 def test_dry(self):
  r=prepare_account_append(fresh=self.f.fresh,target=TARGET);self.assertEqual(r['status'],'NATIVE_ACCOUNT_APPEND_PREVIEW');self.assertNotIn('TEST-001',str(r));self.assertFalse(self.f.requests)
 def test_prepare_approval(self):
  captured=[]
  def propose(a,p):captured.append((a,p));return dict(action=a,status='PENDING_LOCAL_APPROVAL',plan_id='synthetic')
  r=prepare_account_append(fresh=self.f.fresh,target=TARGET,propose=propose);self.assertEqual(r['status'],'NATIVE_ACCOUNT_PENDING_LOCAL_APPROVAL');self.assertEqual(captured[0][0],ACTION);self.assertNotIn('TEST-001',str(r));self.assertFalse(self.f.requests)
 def test_missing_source_group(self):
  p=self.f.intent();p['source_observations'].clear();self.assertRaises(ValueError,validate_intent,p)
 def test_partial_prewrite_snapshot(self):
  self.assertEqual(self.f.execute(self.f.intent(),read_snapshot=lambda:self.f.read()|{'snapshot_complete':False})['reason'],'ACCOUNT_PREWRITE_BINDING_CHANGED');self.assertFalse(self.f.requests)
 def test_noop_approval(self):
  self.f.execute(self.f.intent());r=prepare_account_append(fresh=self.f.fresh,target=TARGET,propose=lambda *_:self.fail());self.assertEqual(r['status'],'NATIVE_ACCOUNT_NO_ADDITIONS')
if __name__=='__main__':unittest.main()
