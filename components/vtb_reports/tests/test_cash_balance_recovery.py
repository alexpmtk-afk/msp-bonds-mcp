import json,sqlite3,tempfile,unittest
from contextlib import closing
from pathlib import Path
from copy import deepcopy
from test_cash_balance_commit import Fixture,ID,PID
from msp_bonds_vtb_reports.cash_balance_commit import ACCOUNT,VERIFIED,PENDING,ACTION as ORIGINAL_ACTION
from msp_bonds_vtb_reports.cash_balance_batch import TABLE,JOURNAL,CONTROL,HEADERS,_snapshot
from msp_bonds_vtb_reports.cash_balance_recovery import ACTION,_digest,inspect,prepare,execute,read_original,validate_intent
from msp_bonds_vtb_reports.record_reconciliation import payload_hash

class RealDigestFixture(Fixture):
 def __init__(self):super().__init__();self.refresh()
 def refresh(self):
  for t in HEADERS:self.s[t]['snapshot_digest']=_digest(t,self.s[t],_snapshot(t,self.s[t]))
 def write(self,b):super().write(b);self.refresh()
 def partial(self):
  p=self.intent();self.fail=2;self.run(p);self.fail=0;return p

class RecoveryTests(unittest.TestCase):
 def test_no_append(self):
  f=RealDigestFixture();self.assertEqual(inspect(f.intent(),PID,f.read(),ID),('NOT_APPLIED',None))
 def test_full_already_verified(self):
  f=RealDigestFixture();p=f.intent();f.run(p);self.assertEqual(inspect(p,PID,f.read(),ID),('ALREADY_VERIFIED',None))
 def test_partial(self):
  f=RealDigestFixture();p=f.partial();state,r=inspect(p,PID,f.read(),ID);self.assertEqual(state,'PENDING_VERIFIED');self.assertEqual(r['journal_count'],2);self.assertEqual(r['start_row_index'],1)
 def test_preview_no_write(self):
  f=RealDigestFixture();p=f.partial();r=prepare(PID,target=ID,load=lambda _:p,read=f.read,unchanged=lambda _:True);self.assertEqual(r['financial_rows_to_write'],0);self.assertEqual(len(f.calls),2)
 def test_recover_only_marker(self):
  f=RealDigestFixture();p=f.partial();_,r=inspect(p,PID,f.read(),ID);before=deepcopy(f.s[TABLE]['existing_rows']);out=execute(r,target=ID,load=lambda _:p,read=f.read,mutate=f.write,unchanged=lambda _:True);self.assertEqual(out['status'],'CASH_JOURNAL_RECOVERY_VERIFIED');self.assertEqual(f.s[TABLE]['existing_rows'],before);self.assertEqual(list(f.calls[-1]['requests'][0]),['updateCells']);self.assertEqual(inspect(p,PID,f.read(),ID)[0],'ALREADY_VERIFIED')
 def test_wrong_amount(self):
  f=RealDigestFixture();p=f.partial();f.s[TABLE]['existing_rows'][0][7]=99;f.refresh();self.assertRaises(ValueError,inspect,p,PID,f.read(),ID)
 def test_unrelated_edit(self):
  f=RealDigestFixture();p=f.partial();f.s[CONTROL]['existing_rows'][10]=['unrelated'];f.refresh();self.assertRaises(ValueError,inspect,p,PID,f.read(),ID)
 def test_mixed_markers(self):
  f=RealDigestFixture();p=f.partial();f.s[JOURNAL]['existing_rows'][0][15]=VERIFIED;f.refresh();self.assertRaises(ValueError,inspect,p,PID,f.read(),ID)
 def test_wrong_account(self):
  f=RealDigestFixture();p=f.partial();f.s[ACCOUNT]['snapshot_digest']='a'*64;self.assertRaises(ValueError,inspect,p,PID,f.read(),ID)
 def test_wrong_approval(self):
  f=RealDigestFixture();p=f.partial();self.assertRaises(ValueError,inspect,p,'a'*32,f.read(),ID)
 def test_stale_recovery(self):
  f=RealDigestFixture();p=f.partial();_,r=inspect(p,PID,f.read(),ID)
  for s in f.s.values():s['snapshot_version']='9'
  out=execute(r,target=ID,load=lambda _:p,read=f.read,mutate=f.write,unchanged=lambda _:True);self.assertEqual(out['reason'],'RECOVERY_INTENT_STALE');self.assertEqual(len(f.calls),2)
 def test_original_changed(self):
  f=RealDigestFixture();p=f.partial();_,r=inspect(p,PID,f.read(),ID);out=execute(r,target=ID,load=lambda _:p,read=f.read,mutate=f.write,unchanged=lambda _:False);self.assertEqual(out['reason'],'RECOVERY_INTENT_STALE');self.assertEqual(len(f.calls),2)
 def test_timeout_unknown(self):
  f=RealDigestFixture();p=f.partial();_,r=inspect(p,PID,f.read(),ID);f.fail=3;out=execute(r,target=ID,load=lambda _:p,read=f.read,mutate=f.write,unchanged=lambda _:True);self.assertEqual(out['reason'],'RECOVERY_OUTCOME_UNKNOWN');self.assertFalse(out['retry_allowed'])
 def test_arbitrary_range_rejected(self):
  f=RealDigestFixture();p=f.partial();_,r=inspect(p,PID,f.read(),ID);r['range']='A1';self.assertRaises(ValueError,validate_intent,r)
 def test_no_automatic_replay(self):
  f=RealDigestFixture();p=f.intent();out=prepare(PID,target=ID,load=lambda _:p,read=f.read,unchanged=lambda _:True,propose=lambda *_:self.fail());self.assertEqual(out['reason'],'NO_APPEND_OBSERVED_MANUAL_REVIEW');self.assertFalse(f.calls)
 def test_consumed_original_even_if_expired(self):
  f=RealDigestFixture();p=f.intent()
  with tempfile.TemporaryDirectory() as d:
   a,e=Path(d)/'a.db',Path(d)/'e.db'
   with closing(sqlite3.connect(a)) as c,c:
    c.execute('CREATE TABLE plans(id,action,params,status,expires)');c.execute('INSERT INTO plans VALUES(?,?,?,?,?)',(PID,ORIGINAL_ACTION,json.dumps(p),'CONSUMED','2000-01-01'))
   with closing(sqlite3.connect(e)) as c,c:
    c.execute('CREATE TABLE events(plan_id,phase,digest,status)');c.execute('INSERT INTO events VALUES(?,?,?,?)',(PID,'START',payload_hash(p),'STARTED'))
   self.assertEqual(read_original(a,e,PID),p)
   with closing(sqlite3.connect(e)) as c,c:c.execute("UPDATE events SET digest='bad'")
   self.assertRaises(ValueError,read_original,a,e,PID)
   with closing(sqlite3.connect(a)) as c,c:c.execute("UPDATE plans SET status='APPROVED'")
   self.assertRaises(ValueError,read_original,a,e,PID)
 def test_missing_local_evidence(self):
  with tempfile.TemporaryDirectory() as d:
   a=Path(d)/'missing';self.assertRaises(ValueError,read_original,a,a,PID);self.assertFalse(a.exists())
if __name__=='__main__':unittest.main()
