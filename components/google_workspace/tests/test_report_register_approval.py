"""Real approval database and dispatcher, synthetic document metadata only."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from msp_bonds_google import approvals, writes
from msp_bonds_google.utils import InputError
from msp_bonds_vtb_reports import report_register_commit as register


def synthetic_intent():
    row = [None] * 20
    row[:5] = ['a'*64, 'synthetic-file',
               'https://drive.google.com/file/d/synthetic-file/view',
               'report.xlsx', 'Брокерский отчёт']
    row[12] = register.VERIFIED
    return {'version':register.VERSION, 'spreadsheet_id':'synthetic-book', 'sheet_id':7,
            'registry_digest':'b'*64, 'snapshot_digest':'c'*64, 'snapshot_version':'1',
            'rows':[row]}


class RegisterApprovalIntegrationTests(unittest.TestCase):
    def test_explicit_gate_and_consumption(self):
        with TemporaryDirectory() as d, \
             patch.object(approvals, '_db_path', return_value=Path(d)/'approvals.sqlite3'), \
             patch.object(register, 'execute_home_register_append',
                          return_value={'status':'REPORT_REGISTER_APPEND_VERIFIED'}) as executor:
            intent = synthetic_intent()
            plan_id = approvals.propose(register.ACTION, json.dumps(intent))['plan_id']
            with patch.dict(os.environ, {'MSP_GOOGLE_WRITES_ENABLED':'0'}):
                with self.assertRaises(InputError):
                    writes.execute(plan_id)
            self.assertEqual(approvals.get_plan(plan_id)['status'], 'PENDING')
            with patch.dict(os.environ, {'MSP_GOOGLE_WRITES_ENABLED':'1'}):
                with self.assertRaises(InputError):
                    writes.execute(plan_id)
                executor.assert_not_called()
                with patch('builtins.input', return_value='APPROVE'), patch('builtins.print'):
                    self.assertTrue(approvals.approve_interactively(plan_id)['approved'])
                self.assertEqual(writes.execute(plan_id)['status'], 'REPORT_REGISTER_APPEND_VERIFIED')
                executor.assert_called_once_with(intent, plan_id)
                self.assertEqual(approvals.get_plan(plan_id)['status'], 'CONSUMED')
                with self.assertRaises(InputError):
                    writes.execute(plan_id)
                executor.assert_called_once()

    def test_reject_arbitrary_fields_and_financial_status(self):
        with TemporaryDirectory() as d, patch.object(approvals, '_db_path',
                                                     return_value=Path(d)/'approvals.sqlite3'):
            p = synthetic_intent()
            p['range'] = 'A1'
            with self.assertRaises(InputError):
                approvals.propose(register.ACTION, json.dumps(p))
            p = synthetic_intent()
            p['rows'][0][13] = 100
            with self.assertRaises(InputError):
                approvals.propose(register.ACTION, json.dumps(p))


if __name__ == '__main__':
    unittest.main()
