from copy import deepcopy
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from test_report_register import entry, plan
from msp_bonds_vtb_reports.report_register import HEADER, _canonical
from msp_bonds_vtb_reports.report_register_commit import ACTION, build_intent
from msp_bonds_vtb_reports.report_register_journal import run_logged
from msp_bonds_vtb_reports.report_register_recovery import inspect, reconcile
from msp_bonds_vtb_reports.record_reconciliation import payload_hash


class RegisterRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.target = 'synthetic-book'
        self.before = {'header':HEADER, 'existing_rows':[[], [], []],
                       'snapshot_complete':True, 'snapshot_version':'1',
                       'sheet_id':7, 'grid_rows':4}
        self.bind(self.before)
        p = plan([entry()], self.before['existing_rows']) | {
            'snapshot_version':'1','snapshot_digest':self.before['snapshot_digest'],
            'registry_digest':'b'*64}
        self.intent = build_intent(p, self.before, self.target)
        self.after = deepcopy(self.before)
        self.after['existing_rows'][0] = deepcopy(self.intent['rows'][0])
        self.after['snapshot_version'] = '2'
        self.bind(self.after)
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.approvals = Path(self.tmp.name)/'approvals.sqlite3'
        self.events = Path(self.tmp.name)/'events.sqlite3'
        self.pid = 'a'*32
        with closing(sqlite3.connect(self.approvals)) as c, c:
            c.execute('CREATE TABLE plans(id TEXT PRIMARY KEY,action TEXT,params TEXT,status TEXT)')
            c.execute('INSERT INTO plans VALUES(?,?,?,?)',
                      (self.pid,ACTION,json.dumps(self.intent),'CONSUMED'))
        run_logged(self.events,self.pid,self.intent,lambda:{
            'status':'REPORT_REGISTER_OUTCOME_UNKNOWN','written':None})
        self.read = Mock(return_value=self.after)
        self.unchanged = Mock(return_value=True)

    def bind(self,s):
        s['snapshot_digest'] = payload_hash({
            'grid':(s['sheet_id'],s['grid_rows'],len(HEADER)),
            'header':HEADER,'rows':[_canonical(row) for row in s['existing_rows']]})

    def recover(self):
        return reconcile(self.pid,approval_db=self.approvals,event_db=self.events,
                         target=self.target,read_snapshot=self.read,
                         registry_unchanged=self.unchanged)

    def test_exact_append_verified_and_unblocks_next_local_attempt(self):
        self.assertEqual(inspect(self.intent,self.after,self.target),'EXACT_APPEND_PROVEN')
        result = self.recover()
        self.assertEqual(result['status'],'REPORT_REGISTER_RECOVERY_VERIFIED')
        self.assertEqual(result['verified_rows'],1)
        self.assertEqual(result['cloud_rows_written'],0)
        self.assertEqual(self.recover()['status'],'REPORT_REGISTER_ALREADY_RECOVERED')
        op = Mock(return_value={'status':'REPORT_REGISTER_APPEND_VERIFIED','written':1})
        self.assertEqual(run_logged(self.events,'c'*32,self.intent,op)['status'],
                         'REPORT_REGISTER_APPEND_VERIFIED')
        op.assert_called_once()

    def test_no_append_never_replay(self):
        self.read.return_value = self.before
        self.assertEqual(self.recover()['reason'],'NO_APPEND_OBSERVED')
        op = Mock()
        self.assertEqual(run_logged(self.events,'c'*32,self.intent,op)['reason'],
                         'PRIOR_OUTCOME_REQUIRES_RECONCILIATION')
        op.assert_not_called()

    def test_partial_or_changed_row_rejected(self):
        changed = deepcopy(self.after)
        changed['existing_rows'][0][3] = 'changed.xlsx'
        self.bind(changed)
        self.read.return_value = changed
        self.assertEqual(self.recover()['status'],'REPORT_REGISTER_RECOVERY_REVIEW')

    def test_unrelated_grid_change_rejected(self):
        changed = deepcopy(self.after)
        changed['existing_rows'][1] = ['other']
        self.bind(changed)
        self.read.return_value = changed
        self.assertEqual(self.recover()['status'],'REPORT_REGISTER_RECOVERY_REVIEW')

    def test_missing_end_requires_review_without_reading_cloud(self):
        with closing(sqlite3.connect(self.events)) as c, c:
            c.execute("DELETE FROM events WHERE phase='END'")
        self.assertEqual(self.recover()['status'],'REPORT_REGISTER_RECOVERY_REVIEW')
        self.read.assert_not_called()

    def test_unconsumed_plan_rejected(self):
        with closing(sqlite3.connect(self.approvals)) as c, c:
            c.execute("UPDATE plans SET status='APPROVED'")
        self.assertEqual(self.recover()['status'],'REPORT_REGISTER_RECOVERY_REVIEW')
        self.read.assert_not_called()

    def test_archive_changed_blocks_recovery(self):
        self.unchanged.side_effect = [True,False]
        self.assertEqual(self.recover()['reason'],'ARCHIVE_CHANGED')
        self.assertEqual(self.recover_without_archive()['status'],'REPORT_REGISTER_RECOVERY_REVIEW')

    def recover_without_archive(self):
        self.unchanged.side_effect = None
        self.unchanged.return_value = False
        return self.recover()


if __name__ == '__main__':
    unittest.main()
