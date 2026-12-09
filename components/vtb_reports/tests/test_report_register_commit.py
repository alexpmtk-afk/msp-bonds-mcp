from copy import deepcopy
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from unittest.mock import Mock

from test_report_register import entry, plan
from msp_bonds_vtb_reports.report_register import HEADER
from msp_bonds_vtb_reports.report_register_commit import (
    ACTION, build_intent, validate_intent, prepare_register_append, execute_register_append,
)
from msp_bonds_vtb_reports.report_register_journal import run_logged


class RegisterCommitTests(unittest.TestCase):
    def setUp(self):
        self.target = 'synthetic-book'
        self.snapshot = {'header':HEADER, 'existing_rows':[[], [], []],
                         'snapshot_complete':True, 'snapshot_digest':'a'*64,
                         'snapshot_version':'1', 'sheet_id':7, 'grid_rows':4}
        self.plan = plan([entry()], self.snapshot['existing_rows']) | {
            'snapshot_version':'1', 'snapshot_digest':'a'*64, 'registry_digest':'b'*64}
        self.intent = build_intent(self.plan, self.snapshot, self.target)
        self.after = deepcopy(self.snapshot)
        self.after['existing_rows'][0] = self.intent['rows'][0]
        self.after['snapshot_version'] = '2'
        self.after['snapshot_digest'] = 'c'*64
        self.fresh = Mock(return_value=(self.plan, self.snapshot))
        self.read = Mock(side_effect=[self.snapshot, self.after])
        self.append = Mock()
        self.unchanged = Mock(return_value=True)

    def execute(self, intent=None, target=None):
        return execute_register_append(
            self.intent if intent is None else intent,
            target=self.target if target is None else target, fresh=self.fresh,
            read_snapshot=self.read, append=self.append, registry_unchanged=self.unchanged)

    def test_preview_and_pending_do_not_write(self):
        p = prepare_register_append(fresh=self.fresh, target=self.target)
        self.assertEqual(p['status'], 'REPORT_REGISTER_APPEND_PREVIEW')
        self.assertFalse(p['approval_created'])
        self.assertNotIn('proposals', p)
        approve = Mock(return_value={'status':'PENDING_LOCAL_APPROVAL','action':ACTION,'plan_id':'a'*32})
        p = prepare_register_append(fresh=self.fresh,target=self.target,propose=approve)
        self.assertTrue(p['approval_created'])
        approve.assert_called_once()
        self.append.assert_not_called()

    def test_append_readback_and_exact_string_cells(self):
        r = self.execute()
        self.assertEqual(r['status'], 'REPORT_REGISTER_APPEND_VERIFIED')
        self.assertEqual(r['written'], 1)
        self.append.assert_called_once()
        request = self.append.call_args.args[0]['requests'][0]['appendCells']
        self.assertEqual(request['sheetId'], 7)
        self.assertEqual(request['rows'][0]['values'][0]['userEnteredValue'],
                         {'stringValue':self.intent['rows'][0][0]})
        self.assertEqual(request['rows'][0]['values'][13], {})

    def test_wrong_target_or_stale_plan_no_write(self):
        self.assertEqual(self.execute(target='wrong')['status'], 'REPORT_REGISTER_BLOCKED')
        changed = deepcopy(self.intent)
        changed['snapshot_version'] = '2'
        self.assertEqual(self.execute(changed)['status'], 'REPORT_REGISTER_BLOCKED')
        self.append.assert_not_called()

    def test_prewrite_changed_snapshot(self):
        self.read.side_effect = None
        self.read.return_value = self.after
        self.assertEqual(self.execute()['reason'], 'REGISTER_PREWRITE_SNAPSHOT_CHANGED')
        self.append.assert_not_called()

    def test_prewrite_changed_archive(self):
        self.unchanged.return_value = False
        self.assertEqual(self.execute()['reason'], 'REGISTER_ARCHIVE_CHANGED')
        self.append.assert_not_called()

    def test_timeout_unknown_never_retry(self):
        self.append.side_effect = TimeoutError()
        result = self.execute()
        self.assertEqual(result['status'], 'REPORT_REGISTER_OUTCOME_UNKNOWN')
        self.assertFalse(result['retry_allowed'])
        self.append.assert_called_once()

    def test_readback_mismatch_never_retry(self):
        self.read.side_effect = [self.snapshot, self.snapshot]
        result = self.execute()
        self.assertEqual(result['status'], 'REPORT_REGISTER_READBACK_REVIEW')
        self.assertFalse(result['retry_allowed'])
        self.append.assert_called_once()

    def test_invalid_intent_fields(self):
        for index, value in [(0,'invalid'), (2,'https://other.invalid'), (5,'guessed'),
                             (12,'COMPLETE'), (13,0)]:
            p = deepcopy(self.intent)
            p['rows'][0][index] = value
            with self.assertRaises(ValueError):
                validate_intent(p)

    def test_duplicate_approval_and_unresolved_outcome_stop(self):
        with TemporaryDirectory() as d:
            path = Path(d)/'journal.sqlite3'
            ok = Mock(return_value={'status':'REPORT_REGISTER_APPEND_VERIFIED','written':1})
            run_logged(path,'1'*32,self.intent,ok)
            self.assertEqual(run_logged(path,'1'*32,self.intent,ok)['status'],'REPORT_REGISTER_BLOCKED')
            ok.assert_called_once()
            bad = Mock(return_value={'status':'REPORT_REGISTER_OUTCOME_UNKNOWN','written':None})
            run_logged(path,'2'*32,self.intent,bad)
            r = run_logged(path,'3'*32,self.intent,ok)
            self.assertEqual(r['reason'],'PRIOR_OUTCOME_REQUIRES_RECONCILIATION')
            ok.assert_called_once()


if __name__ == '__main__':
    unittest.main()
