import json,tempfile,unittest
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from msp_bonds_vtb_reports.cash_balance_runtime import read_cash_snapshot,read_cash_and_account_snapshots,plan_registered_cash_balances,HEADER,TABLE
from msp_bonds_vtb_reports.native_account_plan import HEADER as ACCOUNT_HEADER
from msp_bonds_vtb_reports.structured_archive_runtime import FAMILY
from test_cash_balance_plan import cash_doc,accounts

ID='TEST_SPREADSHEET'; CAT=next(iter(FAMILY))
class Service:
 def __init__(self):self.calls=[];self.extra={};self.rows=401;self.cols=14;self.version='1';self.change_after_account=False;self.change_on_cash=False;self.bad_range=False
 def spreadsheets(self):return self
 def values(self):return self
 def drive(self,spreadsheet_id):
  return dict(id=spreadsheet_id,mimeType='application/vnd.google-apps.spreadsheet',trashed=False,version=self.version,modifiedTime='2026-01-01T00:00:00Z')
 def get(self,**kw):
  if 'range' not in kw:
   return SimpleNamespace(execute=lambda:dict(spreadsheetId=ID,sheets=[dict(properties=dict(sheetId=i,title=tab,sheetType='GRID',gridProperties=dict(rowCount=self.rows,columnCount=self.cols))) for i,tab in [(1,'Счета'),(2,TABLE)]]))
  self.calls.append(kw);r=kw['range'];tab=r.split('!')[0].strip("'");a=int(r.split('!A')[1].split(':')[0]);rows=[list(HEADER if tab==TABLE else ACCOUNT_HEADER)] if a==1 else []
  if self.change_on_cash and tab==TABLE:self.version='2'
  return SimpleNamespace(execute=lambda:dict(range='wrong' if self.bad_range else r,majorDimension='ROWS',values=self.extra.get((tab,a),rows)))

class SnapshotTests(unittest.TestCase):
 def read(self,s):return read_cash_snapshot(service=s,drive_metadata=s.drive,spreadsheet_id=ID)
 def both(self,s):return read_cash_and_account_snapshots(service=s,drive_metadata=s.drive,spreadsheet_id=ID)
 def test_entire_grid(self):
  s=Service();r=self.read(s);self.assertEqual(len(r['existing_rows']),400);self.assertEqual(len(s.calls),3);self.assertTrue(all(c['valueRenderOption']=='FORMULA' for c in s.calls));self.assertTrue(r['snapshot_complete'])
 def test_tail_formula(self):
  s=Service();s.extra[TABLE,401]=[['=""']];self.assertRaisesRegex(ValueError,'CASH_SNAPSHOT_NON_CANONICAL_OR_FORMULA',self.read,s)
 def test_tail_data(self):
  s=Service();s.extra[TABLE,401]=[['tail']];self.assertEqual(self.read(s)['existing_rows'][-1],['tail'])
 def test_grid_size(self):
  s=Service();s.cols=15;self.assertRaisesRegex(ValueError,'CASH_GRID_UNSUPPORTED',self.read,s)
 def test_header_change(self):
  s=Service();s.extra[TABLE,1]=[['bad']];self.assertRaisesRegex(ValueError,'CASH_HEADER_MISMATCH',self.read,s)
 def test_wrong_range(self):
  s=Service();s.bad_range=True;self.assertRaisesRegex(ValueError,'CASH_RANGE_MISMATCH',self.read,s)
 def test_numeric_cell_rejected(self):
  s=Service();s.extra[TABLE,401]=[[1.25]];self.assertRaisesRegex(ValueError,'CASH_SNAPSHOT_NON_CANONICAL_OR_FORMULA',self.read,s)
 def test_numeric_amount_accepted_and_bound(self):
  s=Service();s.extra[TABLE,401]=[['']*7+[1.25]];a=self.read(s);self.assertEqual(a['existing_rows'][-1][-1],1.25);s.extra[TABLE,401]=[['']*7+[1.5]];self.assertNotEqual(a['snapshot_digest'],self.read(s)['snapshot_digest'])
 def test_both_same_version(self):
  s=Service();a,c=self.both(s);self.assertEqual(a['snapshot_version'],c['snapshot_version']);self.assertNotEqual(a['sheet_id'],c['sheet_id']);self.assertEqual(len(s.calls),6)
 def test_cross_version(self):
  s=Service();s.change_on_cash=True;self.assertRaisesRegex(ValueError,'CASH_SNAPSHOT_CHANGED',self.both,s)
 def test_digest_changes(self):
  s=Service();a=self.read(s);s.extra[TABLE,401]=[['tail']];self.assertNotEqual(a['snapshot_digest'],self.read(s)['snapshot_digest'])

class ArchiveTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.reg=self.root/'registry.json';self.p=self.root/CAT/'synthetic'/'file.xlsx';self.p.parent.mkdir(parents=True);self.p.write_bytes(b'1');self.data=dict(status='OK',errors=[],total=1,records=[dict(archive_ref='V0001',relative_path=f'{CAT}/synthetic/file.xlsx',archive_category=CAT,detected_category=CAT,sha256=sha256(b'1').hexdigest(),size_bytes=1,drive_verification='MATCH',drive_file_id='fake',drive_parent_folder_id='fake',classification_status='CLASSIFIED',classification_outcome='PASS')]);self.save();self.s=Service();self.doc=cash_doc(1);self.s.extra['Счета',1]=[list(ACCOUNT_HEADER),*accounts([self.doc])];self.mock=patch('msp_bonds_vtb_reports.cash_balance_runtime.draft_document',return_value=self.doc);self.mock.start();self.addCleanup(self.mock.stop)
 def save(self):self.reg.write_text(json.dumps(self.data),encoding='utf-8')
 def snap(self):return read_cash_and_account_snapshots(service=self.s,drive_metadata=self.s.drive,spreadsheet_id=ID)
 def plan(self,reader=None):return plan_registered_cash_balances(self.root,self.reg,read_snapshots=reader or self.snap)
 def test_valid(self):
  p=self.plan();self.assertEqual(p['decisions'],{'ADD':2});self.assertEqual(p['snapshot_version'],'1');self.assertEqual(len(p['snapshot_binding']),64);self.assertFalse(p['write_authorized'])
 def test_mutated_file(self):self.p.write_bytes(b'2');self.assertEqual(self.plan()['status'],'CASH_BALANCE_RUNTIME_BLOCKED')
 def test_registry_change(self):
  def read():self.data['changed']=True;self.save();return self.snap()
  self.assertEqual(self.plan(read)['reason'],'REGISTRY_CHANGED_DURING_READ')
 def test_invalid_snapshot_binding(self):self.assertEqual(self.plan(lambda: ({},{}))['reason'],'SNAPSHOTS_NOT_BOUND')
 def test_classification_review(self):self.data['records'][0]['classification_outcome']='NEEDS_REVIEW';self.save();self.assertEqual(self.plan()['reason'],'REGISTRY_CLASSIFICATION_REVIEW')
 def test_no_service(self):
  def read():raise RuntimeError('private identifier')
  p=self.plan(read);self.assertEqual(p['reason'],'READ_SERVICE_UNAVAILABLE');self.assertNotIn('private identifier',str(p))
if __name__=='__main__':unittest.main()
