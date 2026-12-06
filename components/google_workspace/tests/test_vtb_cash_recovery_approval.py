import json,unittest
from unittest.mock import patch
import test_vtb_cash_approval as helper
from msp_bonds_google import approvals,writes
from msp_bonds_google.utils import InputError
from msp_bonds_vtb_reports.cash_balance_recovery import ACTION,VERSION
import os

def recovery():
 p=helper.intent();return dict(version=VERSION,spreadsheet_id=p['spreadsheet_id'],original_plan_id='f'*32,original_digest='a'*64,registry_digest=p['registry_digest'],binding=p['binding'],journal_count=2,start_row_index=1)

class RecoveryApprovalTests(unittest.TestCase):
 def setUp(self):
  import tempfile
  from pathlib import Path
  d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup)
  x=patch.object(approvals,'_db_path',return_value=Path(d.name)/'approvals.sqlite3');x.start();self.addCleanup(x.stop)
  x=patch('msp_bonds_vtb_reports.cash_balance_recovery.execute_home_cash_recovery',return_value={'status':'CASH_JOURNAL_RECOVERY_VERIFIED'});self.executor=x.start();self.addCleanup(x.stop)
 def propose(self):return approvals.propose(ACTION,json.dumps(recovery()))['plan_id']
 def approve(self,p):return helper.CashApprovalIntegrationTests.approve(self,p)
 def test_pending_refused(self):
  p=self.propose()
  with patch.dict(os.environ,{'MSP_GOOGLE_WRITES_ENABLED':'1'}):self.assertRaises(InputError,writes.execute,p)
  self.executor.assert_not_called()
 def test_consumed_once(self):
  p=self.propose();self.approve(p)
  with patch.dict(os.environ,{'MSP_GOOGLE_WRITES_ENABLED':'1'}):
   self.assertEqual(writes.execute(p)['status'],'CASH_JOURNAL_RECOVERY_VERIFIED');self.assertRaises(InputError,writes.execute,p)
  self.executor.assert_called_once()
 def test_disabled(self):
  p=self.propose();self.approve(p)
  with patch.dict(os.environ,{'MSP_GOOGLE_WRITES_ENABLED':'0'}):self.assertRaises(InputError,writes.execute,p)
  self.assertEqual(approvals.get_plan(p)['status'],'APPROVED');self.executor.assert_not_called()
 def test_invalid_scope(self):
  p=recovery();p['range']='A1';self.assertRaises(InputError,approvals.propose,ACTION,json.dumps(p))
if __name__=='__main__':unittest.main()
