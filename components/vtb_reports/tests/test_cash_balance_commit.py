import unittest
from copy import deepcopy
from datetime import datetime,timezone
from msp_bonds_vtb_reports.cash_balance_commit import (ACCOUNT,ACTION,VERSION,VERIFIED,build_intent,validate_intent,execute,prepare,read_audit_snapshot)
from msp_bonds_vtb_reports.cash_balance_batch import TABLE,JOURNAL,CONTROL,HEADERS
from msp_bonds_vtb_reports.record_reconciliation import payload_hash
from msp_bonds_vtb_reports.native_account_plan import HEADER as AH
from msp_bonds_vtb_reports.cash_balance_plan import plan_cash_balances,HEADER
from test_cash_balance_plan import cash_doc,accounts

ID='TEST_WORKBOOK';PID='f'*32;T=datetime.now(timezone.utc).isoformat()
class Fixture:
 def __init__(self):
  self.docs=[cash_doc(1),cash_doc(2,day='2026-02-02',review=True)]
  self.s={t:dict(header=list(h),snapshot_complete=True,existing_rows=[[] for _ in range(99)],grid_rows=100,sheet_id=i,snapshot_digest=str(i)*64,snapshot_version='1',snapshot_modified=T) for i,(t,h) in enumerate({ACCOUNT:AH,**HEADERS}.items(),1)}
  a=accounts(self.docs);self.s[ACCOUNT]['existing_rows'][:len(a)]=a
  self.calls=[];self.reads=0;self.on_read=None;self.fail=0;self.skip=0
 def fresh(self):
  p=plan_cash_balances(self.docs,account_header=AH,account_rows=self.s[ACCOUNT]['existing_rows'],cash_header=HEADER,cash_rows=self.s[TABLE]['existing_rows'],snapshots_complete=True)
  p.update(snapshot_version=self.s[TABLE]['snapshot_version'],cash_snapshot_digest=self.s[TABLE]['snapshot_digest'],account_snapshot_digest=self.s[ACCOUNT]['snapshot_digest'],registry_digest='e'*64)
  return p,deepcopy(self.s)
 def read(self):
  self.reads+=1
  if self.on_read:self.on_read(self)
  return deepcopy(self.s)
 def write(self,b):
  self.calls.append(b);n=len(self.calls)
  if n==self.fail:raise TimeoutError()
  if n==self.skip:return
  for r in b['requests']:
   op=next(iter(r));v=r[op];sid=v['sheetId'] if op=='appendCells' else v['range']['sheetId'];tab=next(t for t,x in self.s.items() if x['sheet_id']==sid);s=self.s[tab]
   if op=='appendCells':
    start=max((i+1 for i,row in enumerate(s['existing_rows']) if any(x not in ('',None) for x in row)),default=0)
    rows=[[next(iter(c.get('userEnteredValue',{}).values()),None) for c in row['values']] for row in v['rows']]
    s['existing_rows'][start:start+len(rows)]=rows
   else:
    for i,row in enumerate(v['rows'],v['range']['startRowIndex']-1):s['existing_rows'][i][15]=row['values'][0]['userEnteredValue']['stringValue']
   s['snapshot_digest']=payload_hash({'tab':tab,'counter':n})
  for s in self.s.values():s['snapshot_version']=str(n+1)
 def intent(self):return build_intent(*self.fresh(),ID,started=T,finished=T)
 def run(self,p=None,**kw):return execute(p or self.intent(),PID,target=ID,fresh=self.fresh,read=self.read,mutate=self.write,registry_unchanged=kw.get('registry_unchanged',lambda x:True))

class CommitTests(unittest.TestCase):
 def test_full_verified(self):
  f=Fixture();r=f.run();self.assertEqual(r['status'],'CASH_BALANCE_APPEND_VERIFIED');self.assertEqual(r['written'],2);self.assertEqual(r['journal_rows'],2);self.assertEqual(r['review_rows'],2);self.assertEqual(len(f.calls),2);self.assertTrue(all(row[15]==VERIFIED for row in f.s[JOURNAL]['existing_rows'][:2]));self.assertIsNone(f.intent())
 def test_preview_private(self):
  f=Fixture();r=prepare(target=ID,fresh=f.fresh);self.assertEqual(r['status'],'CASH_BALANCE_APPEND_PREVIEW');self.assertNotIn('source_audit',r);self.assertNotIn('audit',r);self.assertNotIn('rows',r);self.assertFalse(f.calls)
 def test_pending_exact(self):
  f=Fixture();seen=[]
  def propose(a,p):seen.append((a,p));return dict(status='PENDING_LOCAL_APPROVAL',action=a,plan_id=PID)
  r=prepare(target=ID,fresh=f.fresh,propose=propose);self.assertEqual(r['plan_id'],PID);self.assertEqual(seen[0][0],ACTION);self.assertFalse(f.calls)
 def test_tampered_amount(self):
  f=Fixture();p=f.intent();p['rows'][TABLE][0][7]={'decimal':'999'};r=f.run(p);self.assertEqual(r['reason'],'APPROVED_INTENT_STALE');self.assertFalse(f.calls)
 def test_tampered_source(self):
  f=Fixture();p=f.intent();p['source_audit'][0]['sha256']='0'*64;self.assertEqual(f.run(p)['reason'],'APPROVED_INTENT_STALE');self.assertFalse(f.calls)
 def test_account_changed(self):
  f=Fixture();p=f.intent();f.s[ACCOUNT]['snapshot_digest']='a'*64;self.assertEqual(f.run(p)['reason'],'APPROVED_INTENT_STALE');self.assertFalse(f.calls)
 def test_audit_changed(self):
  f=Fixture();p=f.intent();f.s[JOURNAL]['snapshot_digest']='a'*64;self.assertEqual(f.run(p)['reason'],'APPROVED_INTENT_STALE');self.assertFalse(f.calls)
 def test_prewrite_version_change(self):
  f=Fixture();f.on_read=lambda f:f.s[CONTROL].update(snapshot_version='9');self.assertEqual(f.run()['written'],0);self.assertFalse(f.calls)
 def test_original_changed(self):
  f=Fixture();self.assertEqual(f.run(registry_unchanged=lambda _:False)['reason'],'PREWRITE_BINDING_CHANGED');self.assertFalse(f.calls)
 def test_failed_first_request_unknown(self):
  f=Fixture();f.fail=1;r=f.run();self.assertEqual(r['status'],'CASH_BALANCE_OUTCOME_UNKNOWN');self.assertFalse(r['retry_allowed']);self.assertEqual(len(f.calls),1)
 def test_first_readback_mismatch(self):
  f=Fixture();f.skip=1;r=f.run();self.assertEqual(r['reason'],'BATCH_READBACK_MISMATCH');self.assertEqual(len(f.calls),1)
 def test_finalization_failure(self):
  f=Fixture();f.fail=2;r=f.run();self.assertEqual(r['reason'],'JOURNAL_FINALIZATION_UNKNOWN');self.assertEqual(len(f.calls),2);self.assertEqual(len([x for x in f.s[TABLE]['existing_rows'] if x]),2)
 def test_finalization_mismatch(self):
  f=Fixture();f.skip=2;r=f.run();self.assertEqual(r['reason'],'FINAL_READBACK_MISMATCH');self.assertEqual(len(f.calls),2)
 def test_intervening_edit(self):
  f=Fixture()
  def hook(f):
   if f.reads==3:
    for s in f.s.values():s['snapshot_version']='9'
  f.on_read=hook;r=f.run();self.assertEqual(r['status'],'CASH_BALANCE_DATA_VERIFIED_JOURNAL_PENDING');self.assertEqual(len(f.calls),1)
 def test_no_empty_approval(self):
  f=Fixture();f.run();r=prepare(target=ID,fresh=f.fresh,propose=lambda *_:self.fail('approval'));self.assertEqual(r['status'],'CASH_BALANCE_NO_ADDITIONS')
 def test_invalid_approval_id(self):
  f=Fixture();r=execute(f.intent(),'bad',target=ID,fresh=f.fresh,read=f.read,mutate=f.write,registry_unchanged=lambda _:True);self.assertEqual(r['written'],0);self.assertFalse(f.calls)
 def test_extra_field(self):
  p=Fixture().intent();p['range']='A1';self.assertRaises(ValueError,validate_intent,p)
 def test_pending_journal_blocks_new_prepare(self):
  f=Fixture();f.fail=2;f.run();r=prepare(target=ID,fresh=f.fresh);self.assertEqual(r['reason'],'PREVIOUS_CASH_JOURNAL_PENDING')

class ReadAuditTests(unittest.TestCase):
 class Service:
  def __init__(self):self.calls=[];self.version='1';self.override={};self.changed=False
  def spreadsheets(self):return self
  def values(self):return self
  def drive(self,spreadsheet_id):return dict(id=spreadsheet_id,mimeType='application/vnd.google-apps.spreadsheet',trashed=False,version=self.version,modifiedTime=T)
  def get(self,**kw):
   from types import SimpleNamespace
   if 'range' not in kw:return SimpleNamespace(execute=lambda:{'spreadsheetId':ID,'sheets':[{'properties':{'title':t,'sheetId':i,'sheetType':'GRID','gridProperties':{'rowCount':401,'columnCount':len(h)}}} for i,(t,h) in enumerate(HEADERS.items(),1)]})
   self.calls.append(kw);r=kw['range'];t=r.split('!')[0].strip("'");i=int(r.split('!A')[1].split(':')[0]);rows=self.override.get((t,i),[list(HEADERS[t])] if i==1 else [])
   if self.changed:self.version='2'
   return SimpleNamespace(execute=lambda:{'range':r,'majorDimension':'ROWS','values':rows})
 def read(self,s,t=JOURNAL):return read_audit_snapshot(service=s,drive_metadata=s.drive,spreadsheet_id=ID,tab=t)
 def test_entire_grid(self):
  s=self.Service();r=self.read(s);self.assertEqual(len(r['existing_rows']),400);self.assertEqual(len(s.calls),3);self.assertTrue(all(x['valueRenderOption']=='FORMULA' for x in s.calls))
 def test_tail_formula(self):
  s=self.Service();s.override[JOURNAL,401]=[['=""']];self.assertRaises(ValueError,self.read,s)
 def test_changed_version(self):
  s=self.Service();s.changed=True;self.assertRaisesRegex(ValueError,'AUDIT_SNAPSHOT_CHANGED',self.read,s)
 def test_numeric_count(self):
  s=self.Service();s.override[JOURNAL,401]=[['']*7+[2]];r=self.read(s);self.assertEqual(r['existing_rows'][-1][-1],2)
 def test_wrong_header(self):
  s=self.Service();s.override[CONTROL,1]=[['wrong']];self.assertRaisesRegex(ValueError,'AUDIT_SNAPSHOT_CHANGED',self.read,s,CONTROL)
if __name__=='__main__':unittest.main()
