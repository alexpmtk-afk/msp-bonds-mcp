import sqlite3,tempfile,unittest
from contextlib import closing
from pathlib import Path
from msp_bonds_vtb_reports.native_account_journal import run_logged
from test_native_account_commit import Fixture

class JournalTests(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.p=Path(self.tmp.name)/'journal.sqlite';self.intent=Fixture().intent();self.id='a'*32;self.calls=0
 def op(self):self.calls+=1;return {'status':'NATIVE_ACCOUNT_APPEND_VERIFIED','written':2}
 def run_op(self,op=None):return run_logged(self.p,self.id,self.intent,op or self.op)
 def test_valid(self):
  self.assertEqual(self.run_op()['written'],2)
  with closing(sqlite3.connect(self.p)) as c:rows=c.execute('SELECT phase,status,written FROM events ORDER BY at_utc').fetchall()
  self.assertEqual(rows,[('START','STARTED',None),('END','NATIVE_ACCOUNT_APPEND_VERIFIED',2)])
  self.assertNotIn(b'TEST-001',self.p.read_bytes())
 def test_duplicate(self):self.run_op();self.assertEqual(self.run_op()['status'],'NATIVE_ACCOUNT_APPEND_BLOCKED');self.assertEqual(self.calls,1)
 def test_unknown(self):
  def op():raise TimeoutError('private')
  self.assertEqual(self.run_op(op)['status'],'NATIVE_ACCOUNT_OUTCOME_UNKNOWN');self.assertEqual(self.run_op()['status'],'NATIVE_ACCOUNT_APPEND_BLOCKED');self.assertEqual(self.calls,0)
 def test_unavailable(self):self.p=self.p/'nonexistent'/'journal.sqlite';self.assertEqual(self.run_op()['written'],0);self.assertEqual(self.calls,0)
 def test_bad_id(self):self.id='bad';self.assertRaises(ValueError,self.run_op)
if __name__=='__main__':unittest.main()
