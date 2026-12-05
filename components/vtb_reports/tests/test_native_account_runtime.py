import json,tempfile,unittest
from pathlib import Path
from hashlib import sha256
from unittest.mock import patch
from types import SimpleNamespace
from msp_bonds_vtb_reports.native_account_runtime import read_account_snapshot,plan_registered_accounts,HEADER
from test_native_account_plan import draft
from msp_bonds_vtb_reports.structured_archive_runtime import FAMILY
ID='TEST_SPREADSHEET'; CAT=next(iter(FAMILY))
class Service:
 def __init__(self):self.calls=[];self.extra={};self.n=401;self.cols=14;self.version='1';self.sheet_id=1;self.change=False;self.bad_range=False
 def spreadsheets(self):return self
 def values(self):return self
 def drive(self,spreadsheet_id):
  v=self.version
  if self.change and self.calls:v='2'
  return dict(id=spreadsheet_id,mimeType='application/vnd.google-apps.spreadsheet',trashed=False,version=v,modifiedTime='2026-01-01T00:00:00Z')
 def get(self,**kw):
  if 'range' not in kw:return SimpleNamespace(execute=lambda:dict(spreadsheetId=ID,sheets=[dict(properties=dict(sheetId=self.sheet_id,title='Счета',sheetType='GRID',gridProperties=dict(rowCount=self.n,columnCount=self.cols)))]))
  self.calls.append(kw);r=kw['range'];a=int(r.split('!A')[1].split(':')[0]);rows=[list(HEADER)] if a==1 else []
  return SimpleNamespace(execute=lambda:dict(range='wrong' if self.bad_range else r,majorDimension='ROWS',values=self.extra.get(a,rows)))
class SnapshotTests(unittest.TestCase):
 def read(self,s):return read_account_snapshot(service=s,drive_metadata=s.drive,spreadsheet_id=ID)
 def test_entire_grid(self):
  s=Service();r=self.read(s);self.assertEqual(len(r['existing_rows']),400);self.assertEqual(len(s.calls),3);self.assertTrue(all(c['valueRenderOption']=='FORMULA' for c in s.calls));self.assertTrue(r['snapshot_complete'])
 def test_tail_data(self):
  s=Service();s.extra[401]=[['tail']];self.assertEqual(self.read(s)['existing_rows'][-1],['tail'])
 def test_tail_formula(self):
  s=Service();s.extra[401]=[['=""']];self.assertRaisesRegex(ValueError,'ACCOUNT_SNAPSHOT_FORMULA',self.read,s)
 def test_version_change(self):
  s=Service();s.change=True;self.assertRaisesRegex(ValueError,'ACCOUNT_SNAPSHOT_CHANGED',self.read,s)
 def test_header_change(self):
  s=Service();s.extra[1]=[['bad']];self.assertRaisesRegex(ValueError,'ACCOUNT_HEADER_MISMATCH',self.read,s)
 def test_wrong_range(self):
  s=Service();s.bad_range=True;self.assertRaisesRegex(ValueError,'ACCOUNT_RANGE_MISMATCH',self.read,s)
 def test_grid_size(self):
  s=Service();s.cols=15;self.assertRaisesRegex(ValueError,'ACCOUNT_GRID_UNSUPPORTED',self.read,s)
 def test_digest_changes(self):
  s=Service();a=self.read(s);s.extra[401]=[['tail']];b=self.read(s);self.assertNotEqual(a['snapshot_digest'],b['snapshot_digest'])
class ArchiveTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.reg=self.root/'registry.json';self.p=self.root/CAT/'synthetic'/'file.xlsx';self.p.parent.mkdir(parents=True);self.p.write_bytes(b'1');self.data=dict(status='OK',errors=[],total=1,records=[dict(archive_ref='V0001',relative_path=f'{CAT}/synthetic/file.xlsx',archive_category=CAT,detected_category=CAT,sha256=sha256(b'1').hexdigest(),size_bytes=1,drive_verification='MATCH',drive_file_id='fake',drive_parent_folder_id='fake',classification_status='CLASSIFIED',classification_outcome='PASS')]);self.save();self.s=Service()
  self.mock=patch('msp_bonds_vtb_reports.native_account_runtime.draft_document',return_value=draft(1));self.mock.start();self.addCleanup(self.mock.stop)
 def save(self):self.reg.write_text(json.dumps(self.data),encoding='utf-8')
 def snap(self):return read_account_snapshot(service=self.s,drive_metadata=self.s.drive,spreadsheet_id=ID)
 def plan(self,reader=None):return plan_registered_accounts(self.root,self.reg,read_snapshot=reader or self.snap)
 def test_valid(self):self.assertEqual(self.plan()['account_decisions'],{'ADD':1})
 def test_mutated_file(self):self.p.write_bytes(b'2');self.assertEqual(self.plan()['status'],'NATIVE_ACCOUNT_RUNTIME_BLOCKED')
 def test_registry_change(self):
  def read():self.data['changed']=True;self.save();return self.snap()
  self.assertEqual(self.plan(read)['reason'],'REGISTRY_CHANGED_DURING_READ')
 def test_invalid_snapshot_binding(self):self.assertEqual(self.plan(lambda: {})['reason'],'UNBOUND_ACCOUNT_SNAPSHOT')
 def test_classification_review(self):self.data['records'][0]['classification_outcome']='NEEDS_REVIEW';self.save();self.assertEqual(self.plan()['reason'],'REGISTRY_CLASSIFICATION_REVIEW')
 def test_no_service(self):
  def read():raise RuntimeError('private identifier')
  p=self.plan(read);self.assertEqual(p['reason'],'READ_SERVICE_UNAVAILABLE');self.assertNotIn('private identifier',str(p))
if __name__=='__main__':unittest.main()
