from copy import deepcopy
import unittest
from unittest.mock import Mock

from msp_bonds_vtb_reports.structured_target_snapshot import (
    TARGETS, NUMERIC, PAGE_ROWS, canonical_rows, capacity_preview,
    read_structured_target_snapshots, read_structured_append_context, _range,
)
from msp_bonds_vtb_reports.row_draft import SCHEMA


class TargetSnapshotsTests(unittest.TestCase):
    def setUp(self):
        self.target='synthetic-book'
        self.meta={'id':self.target,'mimeType':'application/vnd.google-apps.spreadsheet',
                   'trashed':False,'version':'7','modifiedTime':'2026-01-01T00:00:00Z'}
        self.shape={'spreadsheetId':self.target,'sheets':[
            {'properties':{'title':tab,'sheetId':i+1,'sheetType':'GRID',
                           'gridProperties':{'rowCount':3,'columnCount':len(SCHEMA[tab])}}}
            for i,tab in enumerate(TARGETS)]}
        self.data={_range(tab,1,3):[list(SCHEMA[tab])] for tab in TARGETS}
        self.service=Mock()
        self.api=self.service.spreadsheets.return_value
        self.api.get.return_value.execute.return_value=self.shape
        self.api.values.return_value.batchGet.side_effect=self.batch
        self.metadata=Mock(return_value=self.meta)

    def batch(self,**kwargs):
        self.assertEqual(kwargs['valueRenderOption'],'FORMULA')
        self.assertEqual(kwargs['spreadsheetId'],self.target)
        response={'spreadsheetId':self.target,'valueRanges':[
            {'range':rng,'majorDimension':'ROWS','values':self.data[rng]}
            for rng in kwargs['ranges']]}
        result=Mock()
        result.execute.return_value=response
        return result

    def read(self):
        return read_structured_target_snapshots(service=self.service,
            drive_metadata=self.metadata,spreadsheet_id=self.target)

    def record(self,tab):
        row=[None]*len(SCHEMA[tab])
        row[:2]=['v1:'+'a'*64,'b'*64]
        return row

    def test_six_targets_and_trailing_empty_rows(self):
        snap=self.read()
        self.assertEqual(set(snap),set(TARGETS))
        self.assertTrue(all(len(s['existing_rows'])==2 for s in snap.values()))
        self.api.values.return_value.batchGet.assert_called_once()
        p=capacity_preview(snap,{'Остатки бумаг':5})
        self.assertEqual(p['tables']['Остатки бумаг']['additional_grid_rows_needed'],3)
        self.assertFalse(p['write_authorized'])
        self.assertFalse(p['import_ready'])
        self.api.batchUpdate.assert_not_called()

    def test_holes_are_not_append_space(self):
        tab='Остатки бумаг'
        row=self.record(tab)
        row[SCHEMA[tab].index('Количество')]=12.5
        self.data[_range(tab,1,3)]=[list(SCHEMA[tab]),[],row]
        p=capacity_preview(self.read(),{tab:1})['tables'][tab]
        self.assertEqual(p['existing_records'],1)
        self.assertEqual(p['free_append_rows'],0)
        self.assertEqual(p['additional_grid_rows_needed'],1)

    def test_numeric_type_and_no_formula(self):
        tab='Остатки бумаг'
        row=self.record(tab)
        idx=SCHEMA[tab].index('Количество')
        row[idx]=12.5
        self.assertEqual(canonical_rows(tab,[row])[0][idx],{'numeric_decimal':'12.5'})
        for value in ('12.5','=1+1',True,float('inf'),float('nan')):
            row[idx]=value
            with self.assertRaises((ValueError,ArithmeticError)):
                canonical_rows(tab,[row])
        row[idx]=None
        row[2]='=HYPERLINK("https://invalid.example")'
        with self.assertRaises(ValueError):
            canonical_rows(tab,[row])

    def test_duplicate_existing_key_rejected(self):
        row=self.record('Облигации')
        with self.assertRaisesRegex(ValueError,'INVALID_OR_DUPLICATE_STORED_KEY'):
            canonical_rows('Облигации',[row,row])

    def test_changed_version_rejected(self):
        self.metadata.side_effect=[self.meta,self.meta|{'version':'8'}]
        with self.assertRaisesRegex(ValueError,'TARGET_SNAPSHOT_CHANGED'):
            self.read()

    def test_malformed_headers_rejected(self):
        self.data[_range('Выплаты',1,3)]=[['wrong']]
        with self.assertRaisesRegex(ValueError,'TARGET_HEADER_OR_COVERAGE_INVALID'):
            self.read()

    def test_missing_sheet_rejected(self):
        self.shape['sheets'].pop()
        with self.assertRaisesRegex(ValueError,'TARGET_TAB_MISSING'):
            self.read()

    def test_grid_reads_beyond_initial_page(self):
        tab='Остатки бумаг'
        self.shape['sheets'][0]['properties']['gridProperties']['rowCount']=PAGE_ROWS+1
        self.data[_range(tab,1,PAGE_ROWS)]=[list(SCHEMA[tab])]
        self.data[_range(tab,PAGE_ROWS+1,PAGE_ROWS+1)]=[self.record(tab)]
        p=capacity_preview(self.read(),{tab:1})['tables'][tab]
        self.assertEqual(p['existing_records'],1)
        self.assertEqual(p['free_append_rows'],0)

    def test_incomplete_or_reordered_batch_rejected(self):
        def incomplete(**kwargs):
            result=self.batch(**kwargs)
            result.execute.return_value['valueRanges'].pop()
            return result
        self.api.values.return_value.batchGet.side_effect=incomplete
        with self.assertRaisesRegex(ValueError,'BATCH_RESPONSE_INCOMPLETE'):
            self.read()

    def test_whole_workbook_capacity_includes_unrelated_grids(self):
        self.shape['sheets'].append({'properties':{'title':'Other','sheetId':99,
            'sheetType':'GRID','gridProperties':{'rowCount':100,'columnCount':25}}})
        snapshots,cells=read_structured_append_context(service=self.service,
            drive_metadata=self.metadata,spreadsheet_id=self.target)
        self.assertEqual(set(snapshots),set(TARGETS))
        self.assertEqual(cells,2500+sum(3*len(SCHEMA[t]) for t in TARGETS))
        self.api.batchUpdate.assert_not_called()

    def test_whole_workbook_capacity_rejects_missing_dimensions(self):
        self.shape['sheets'].append({'properties':{'title':'Other','sheetId':99,
            'sheetType':'GRID','gridProperties':{'rowCount':100}}})
        with self.assertRaisesRegex(ValueError,'WORKBOOK_GRID_INVALID'):
            read_structured_append_context(service=self.service,
                drive_metadata=self.metadata,spreadsheet_id=self.target)

    def test_whole_workbook_capacity_rejects_changed_geometry(self):
        other={'properties':{'title':'Other','sheetId':99,'sheetType':'GRID',
            'gridProperties':{'rowCount':100,'columnCount':25}}}
        self.shape['sheets'].append(other)
        changed=deepcopy(self.shape)
        changed['sheets'][-1]['properties']['gridProperties']['rowCount']=101
        self.api.get.return_value.execute.side_effect=[self.shape,changed]
        with self.assertRaisesRegex(ValueError,'TARGET_SNAPSHOT_CHANGED'):
            read_structured_append_context(service=self.service,
                drive_metadata=self.metadata,spreadsheet_id=self.target)

    def test_live_batch_preview_checks_entire_book_limit(self):
        from msp_bonds_vtb_reports.structured_append_batch import prepare_structured_append_from_live_snapshot
        self.shape['sheets'].append({'properties':{'title':'Other','sheetId':99,
            'sheetType':'GRID','gridProperties':{'rowCount':1000000,'columnCount':10}}})
        with self.assertRaisesRegex(ValueError,'COMPLETE_WORKBOOK_CAPACITY_REQUIRED'):
            prepare_structured_append_from_live_snapshot(service=self.service,
                drive_metadata=self.metadata,spreadsheet_id=self.target,additions={})
        self.api.batchUpdate.assert_not_called()

    def test_capacity_is_bound_to_fingerprint_and_limits(self):
        snap=self.read()
        self.assertFalse(capacity_preview(snap,{'Сделки':10000})['tables']['Сделки']['within_supported_grid_limit'])
        changed=deepcopy(snap)
        changed['Сделки']['existing_rows'][0]=self.record('Сделки')
        with self.assertRaisesRegex(ValueError,'TARGET_SNAPSHOT_DIGEST_MISMATCH'):
            capacity_preview(changed)
        with self.assertRaises(ValueError):
            capacity_preview(snap,{'Сделки':True})
        changed=deepcopy(snap)
        changed['Сделки']['snapshot_version']='8'
        with self.assertRaisesRegex(ValueError,'CROSS_TAB_VERSION_MISMATCH'):
            capacity_preview(changed)


if __name__=='__main__':
    unittest.main()
