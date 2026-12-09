from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
import unittest

from msp_bonds_vtb_reports.report_register import (
    HEADER, VERIFIED, REVIEW, plan_report_register, plan_registered_reports,
)


def entry(data=b'one', file_id='synthetic-one', name='report.xlsx'):
    path = PurePosixPath('Брокерский отчёт/БР/' + name)
    return ({'archive_ref': 'V0001', 'archive_category': 'Брокерский отчёт',
             'detected_category': 'Брокерский отчёт',
             'classification_outcome': 'PASS', 'classification_status': 'CLASSIFIED',
             'drive_verification': 'MATCH', 'drive_file_id': file_id,
             'drive_parent_folder_id': 'synthetic-parent',
             'relative_path': path.as_posix(), 'sha256': sha256(data).hexdigest(),
             'size_bytes': len(data), 'period_start': '2026-01-01',
             'period_end': '2026-01-31', 'generated_date': '2026-02-01',
             'report_date': '2026-01-31', 'account_ids': ['synthetic']}, path)


def plan(entries, rows=None, **kw):
    return plan_report_register(entries, header=kw.pop('header', HEADER),
                                existing_rows=rows if rows is not None else [[] for _ in range(5)],
                                snapshot_complete=kw.pop('snapshot_complete', True), **kw)


class ReportRegisterTests(unittest.TestCase):
    def test_initial_metadata_only(self):
        p = plan([entry()])
        self.assertEqual(p['decisions'], {'ADD': 1})
        r = p['proposals'][0]
        self.assertEqual(r[12], VERIFIED)
        self.assertEqual(r[6:9], ['2026-01-01', '2026-01-31', '2026-02-01'])
        self.assertTrue(all(r[i] is None for i in (5, 9, 10, 11, 13, 14, 15, 16, 17, 18, 19)))
        self.assertFalse(p['write_authorized'])

    def test_repeat_and_progress_not_reset(self):
        e = entry()
        row = plan([e])['proposals'][0]
        row[5], row[12], row[14] = 'verified-account-key', 'ЧАСТИЧНО', 7
        original = deepcopy(row)
        p = plan([e], [row, []])
        self.assertEqual(p['decisions'], {'MATCH': 1})
        self.assertEqual(p['proposals'], [])
        self.assertEqual(row, original)

    def test_partial_new_register(self):
        a, b = entry(), entry(b'two', 'synthetic-two', 'two.xlsx')
        p = plan([a, b], [plan([a])['proposals'][0], [], []])
        self.assertEqual(p['decisions'], {'MATCH': 1, 'ADD': 1})

    def test_conflict_blocks_all(self):
        e = entry()
        row = plan([e])['proposals'][0]
        row[3] = 'different.xlsx'
        p = plan([e, entry(b'two', 'two')], [row, [], []])
        self.assertEqual(p['reason'], 'REGISTER_METADATA_CONFLICT')
        self.assertEqual(p['proposals'], [])

    def test_duplicate_sha_or_file_id(self):
        for other in (entry(b'one', 'other'), entry(b'two', 'synthetic-one')):
            self.assertEqual(plan([entry(), other])['reason'], 'DUPLICATE_ARCHIVE_IDENTITY')

    def test_changed_bytes_under_same_file_id(self):
        row = plan([entry()])['proposals'][0]
        self.assertEqual(plan([entry(b'two')], [row, []])['reason'],
                         'REGISTER_FILE_CONTENT_CHANGED')

    def test_orphan_and_duplicate_existing(self):
        e = entry()
        row = plan([e])['proposals'][0]
        self.assertEqual(plan([e], [row, row])['status'], 'REPORT_REGISTER_BLOCKED')
        self.assertEqual(plan([entry(b'two', 'two')], [row, []])['reason'],
                         'REGISTER_DOCUMENT_MISSING_FROM_ARCHIVE')

    def test_incomplete_or_capacity_or_formula(self):
        e = entry()
        self.assertEqual(plan([e], snapshot_complete=False)['status'], 'REPORT_REGISTER_BLOCKED')
        self.assertEqual(plan([e], header=HEADER[:-1])['status'], 'REPORT_REGISTER_BLOCKED')
        self.assertEqual(plan([e], [])['reason'], 'REGISTER_GRID_CAPACITY')
        row = plan([e])['proposals'][0]
        row[12] = '=1+1'
        self.assertEqual(plan([e], [row])['status'], 'REPORT_REGISTER_BLOCKED')

    def test_review_does_not_assert_classification(self):
        e = entry()
        e[0]['classification_outcome'] = 'NEEDS_REVIEW'
        row = plan([e])['proposals'][0]
        self.assertEqual(row[12], REVIEW)
        self.assertIsNone(row[4])
        self.assertEqual(row[6:9], [None, None, None])

    def test_invalid_period_and_failed_classification(self):
        e = entry()
        e[0]['period_end'] = '2025-01-01'
        self.assertEqual(plan([e])['status'], 'REPORT_REGISTER_BLOCKED')
        e = entry()
        e[0]['classification_outcome'] = 'FAIL'
        self.assertEqual(plan([e])['status'], 'REPORT_REGISTER_BLOCKED')

    def test_runtime_verified_bytes_and_changed_registry(self):
        e = entry()
        with TemporaryDirectory() as d:
            root = Path(d)
            source = root / e[1]
            source.parent.mkdir(parents=True)
            source.write_bytes(b'one')
            registry = root / 'registry.json'
            registry.write_text(json.dumps({'status':'OK', 'errors':[], 'total':1,
                                            'records':[e[0]]}), encoding='utf-8')
            snapshot = {'header':HEADER, 'existing_rows':[[], []],
                        'snapshot_complete':True, 'snapshot_digest':'a'*64,
                        'snapshot_version':'1'}
            p = plan_registered_reports(root, registry, read_snapshot=lambda:snapshot)
            self.assertEqual(p['decisions'], {'ADD':1})
            def changed():
                registry.write_text('{}', encoding='utf-8')
                return snapshot
            self.assertEqual(plan_registered_reports(root, registry, read_snapshot=changed)['reason'],
                             'REGISTRY_CHANGED_DURING_READ')

    def test_runtime_rejects_changed_original_before_sheet_read(self):
        e = entry()
        with TemporaryDirectory() as d:
            root = Path(d)
            source = root / e[1]
            source.parent.mkdir(parents=True)
            source.write_bytes(b'two')
            registry = root / 'registry.json'
            registry.write_text(json.dumps({'status':'OK', 'errors':[], 'total':1,
                                            'records':[e[0]]}), encoding='utf-8')
            def forbidden():
                self.fail('Unverified archive must not reach Sheets')
            self.assertEqual(plan_registered_reports(root, registry, read_snapshot=forbidden)['status'],
                             'REPORT_REGISTER_BLOCKED')


if __name__ == '__main__':
    unittest.main()
