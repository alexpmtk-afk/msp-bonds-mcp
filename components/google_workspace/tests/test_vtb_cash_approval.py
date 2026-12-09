"""Exercise the actual local approval database and scoped write dispatcher.

No network/credential store: the cash executor is substituted only here.
"""
import io,json,os,tempfile,unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
from msp_bonds_google import approvals,writes
from msp_bonds_google.utils import InputError
from msp_bonds_vtb_reports.cash_balance_commit import ACTION,VERSION,VERIFIED,ACCOUNT
from msp_bonds_vtb_reports.cash_balance_batch import TABLE,JOURNAL,CONTROL,HEADERS

def intent():
    now=datetime.now(timezone.utc).isoformat();batch='b'*32
    r=['v1:'+'c'*64,'d'*64,'v1:'+'e'*64,'RUB','2026-01-31','scope','kind',{'decimal':'1.25'},'2026-01-31','f'*64,'cash:row=15:outgoing_total','test','2026-01-31','REPORTED_DATE_ONLY_VERIFIED']
    return dict(version=VERSION,spreadsheet_id='TEST_BOOK',registry_digest='a'*64,binding={t:dict(sheet_id=i,grid_rows=100,snapshot_digest=str(i)*64,snapshot_version='1',snapshot_modified=now) for i,t in enumerate((ACCOUNT,*HEADERS),1)},batch_id=batch,started=now,finished=now,rows={TABLE:[r],JOURNAL:[],CONTROL:[]},source_audit=[],finalize_journal_readback=VERIFIED)

class CashApprovalIntegrationTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup)
        p=patch.object(approvals,'_db_path',return_value=Path(d.name)/'approvals.sqlite3');p.start();self.addCleanup(p.stop)
        p=patch('msp_bonds_vtb_reports.cash_balance_commit.execute_home_cash_append',return_value={'status':'CASH_BALANCE_APPEND_VERIFIED','written':1});self.executor=p.start();self.addCleanup(p.stop)
    def propose(self):return approvals.propose(ACTION,json.dumps(intent(),ensure_ascii=False))['plan_id']
    def approve(self,p):
        with patch('builtins.input',return_value='APPROVE'),patch('sys.stdout',new=io.StringIO()):return approvals.approve_interactively(p)
    def test_pending_refused(self):
        p=self.propose()
        with patch.dict(os.environ,{'MSP_GOOGLE_WRITES_ENABLED':'1'}):self.assertRaises(InputError,writes.execute,p)
        self.executor.assert_not_called()
    def test_approved_once(self):
        p=self.propose();self.assertTrue(self.approve(p)['approved'])
        with patch.dict(os.environ,{'MSP_GOOGLE_WRITES_ENABLED':'1'}):
            self.assertEqual(writes.execute(p)['written'],1);self.assertRaises(InputError,writes.execute,p)
        self.executor.assert_called_once();self.assertEqual(self.executor.call_args.args[1],p)
    def test_disabled_not_consumed(self):
        p=self.propose();self.approve(p)
        with patch.dict(os.environ,{'MSP_GOOGLE_WRITES_ENABLED':'0'}):self.assertRaises(InputError,writes.execute,p)
        self.assertEqual(approvals.get_plan(p)['status'],'APPROVED');self.executor.assert_not_called()
    def test_extra_field_rejected(self):
        p=intent();p['range']='A1';self.assertRaises(InputError,approvals.propose,ACTION,json.dumps(p));self.executor.assert_not_called()
    def test_unrelated_sheet_rejected(self):
        p=intent();p['rows']['Other']=[];self.assertRaises(InputError,approvals.propose,ACTION,json.dumps(p))
if __name__=='__main__':unittest.main()
