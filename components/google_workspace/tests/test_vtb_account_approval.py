"""Synthetic integration tests of the existing approval/execute gate.

No network, credential store or real account data. The scoped executor is
mocked here; its full-snapshot and recovery tests live in the VTB suite.
"""
import io,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from msp_bonds_google import approvals,writes
from msp_bonds_google.utils import InputError
from msp_bonds_vtb_reports.native_account_commit import ACTION,VERSION,_utc_date
from msp_bonds_vtb_reports.native_account_plan import HEADER,BROKER,_native
from msp_bonds_vtb_reports.record_reconciliation import payload_hash


def intent():
    key,business=_native(BROKER,('TEST-ACCOUNT','001'));cells=dict.fromkeys(HEADER);cells.update(business)
    cells.update({'Ключ записи':key,'Хеш данных':payload_hash(business),'SHA-256 отчёта':'a'*64,'Источник в отчёте':'metadata:report_metadata:native_account','Версия парсера':'native-account-v1','Дата импорта':_utc_date(),'Статус проверки':'NATIVE_ID_VERIFIED'})
    return {'version':VERSION,'spreadsheet_id':'TEST_BOOK','sheet_id':42,'registry_digest':'b'*64,'snapshot_digest':'c'*64,'snapshot_version':'1','rows':[[v or '' for v in cells.values()]],'import_date':_utc_date(),'source_observations':{key:[['a'*64,'metadata:report_metadata:native_account','draft-v1']]}}


class ApprovalIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        q=patch.object(approvals,'_db_path',return_value=Path(self.tmp.name)/'approvals.sqlite3');q.start();self.addCleanup(q.stop)
        q=patch('msp_bonds_vtb_reports.native_account_commit.execute_home_account_append',return_value={'status':'NATIVE_ACCOUNT_APPEND_VERIFIED','written':1});self.executor=q.start();self.addCleanup(q.stop)
    def prepare(self):return approvals.propose(ACTION,json.dumps(intent(),ensure_ascii=False))['plan_id']
    def approve(self,p):
        with patch('builtins.input',return_value='APPROVE'),patch('sys.stdout',new=io.StringIO()):return approvals.approve_interactively(p)
    def test_pending_refused(self):
        p=self.prepare()
        with patch.dict(os.environ,{'MSP_GOOGLE_WRITES_ENABLED':'1'}):self.assertRaises(InputError,writes.execute,p)
        self.executor.assert_not_called()
    def test_global_disabled_not_consumed(self):
        p=self.prepare();self.approve(p)
        with patch.dict(os.environ,{'MSP_GOOGLE_WRITES_ENABLED':'0'}):self.assertRaises(InputError,writes.execute,p)
        self.assertEqual(approvals.get_plan(p)['status'],'APPROVED');self.executor.assert_not_called()
    def test_approved_once(self):
        p=self.prepare();self.assertTrue(self.approve(p)['approved'])
        with patch.dict(os.environ,{'MSP_GOOGLE_WRITES_ENABLED':'1'}):
            self.assertEqual(writes.execute(p)['written'],1);self.assertRaises(InputError,writes.execute,p)
        self.assertEqual(self.executor.call_count,1);self.assertEqual(self.executor.call_args.args[1],p)
        self.assertEqual(approvals.get_plan(p)['status'],'CONSUMED')
    def test_invalid_payload(self):
        p=intent();p['range']='ANY';self.assertRaises(InputError,approvals.propose,ACTION,json.dumps(p))
        self.executor.assert_not_called()
    def test_no_automatic_approval(self):
        p=self.prepare()
        with patch('builtins.input',return_value='NO'),patch('sys.stdout',new=io.StringIO()):self.assertFalse(approvals.approve_interactively(p)['approved'])
        self.assertEqual(approvals.get_plan(p)['status'],'PENDING')
if __name__=='__main__':unittest.main()
