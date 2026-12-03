import json,tempfile,unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from msp_bonds_vtb_reports.structured_archive_runtime import preview_registered_archive,FAMILY
CAT=next(iter(FAMILY))
class RegistryPreviewTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.reg=self.root/'registry.json';self.rows=[]
  for n in (1,2):
   p=self.root/CAT/'synthetic'/f'{n}.xlsx';p.parent.mkdir(parents=True,exist_ok=True);data=f'test{n}'.encode();p.write_bytes(data)
   self.rows.append(dict(archive_ref=f'V{n:04d}',relative_path=f'{CAT}/synthetic/{n}.xlsx',archive_category=CAT,detected_category=CAT,sha256=sha256(data).hexdigest(),size_bytes=len(data),drive_verification='MATCH',drive_file_id=f'fake{n}',drive_parent_folder_id='fakefolder',classification_status='CLASSIFIED',classification_outcome='PASS'))
  self.save()
  self.mock=patch('msp_bonds_vtb_reports.structured_archive_runtime.preview_document',return_value={'status':'PREVIEW_SECTIONS_VALIDATED','write_authorized':False,'import_ready':False});self.parser=self.mock.start();self.addCleanup(self.mock.stop)
 def save(self,**kw):self.reg.write_text(json.dumps(dict(status='OK',errors=[],total=len(self.rows),records=self.rows)|kw),encoding='utf-8')
 def run_preview(self,**kw):return preview_registered_archive(self.root,self.reg,**kw)
 def test_valid(self):
  a=self.run_preview();self.assertEqual(a['next_offset'],1);self.assertEqual(a['documents'][0]['archive_ref'],'V0001');self.assertFalse(a['import_ready']);b=self.run_preview(offset=1,expected_registry_sha256=a['registry_sha256']);self.assertIsNone(b['next_offset'])
 def test_changed_bytes(self):
  (self.root/CAT/'synthetic'/'1.xlsx').write_bytes(b'testx');r=self.run_preview();self.assertEqual(r['documents'][0]['status'],'PREVIEW_REVIEW_REQUIRED');self.parser.assert_not_called()
 def test_next_requires_digest(self):self.assertEqual(self.run_preview(offset=1)['reason'],'REGISTRY_DIGEST_REQUIRED_FOR_NEXT_PAGE')
 def test_registry_changed(self):
  a=self.run_preview();self.rows.reverse();self.save();self.assertEqual(self.run_preview(offset=1,expected_registry_sha256=a['registry_sha256'])['reason'],'REGISTRY_CHANGED')
 def test_traversal(self):self.rows[0]['relative_path']=f'{CAT}/../private.xlsx';self.save();self.assertEqual(self.run_preview()['status'],'REGISTERED_PREVIEW_BLOCKED');self.parser.assert_not_called()
 def test_duplicate_path(self):self.rows[1]['relative_path']=self.rows[0]['relative_path'];self.save();self.assertEqual(self.run_preview()['status'],'REGISTERED_PREVIEW_BLOCKED')
 def test_wrong_category(self):self.rows[0]['detected_category']='wrong';self.save();self.assertEqual(self.run_preview()['documents'][0]['status'],'PREVIEW_REVIEW_REQUIRED');self.parser.assert_not_called()
 def test_remote_unverified(self):self.rows[0]['drive_verification']='UNVERIFIED';self.save();self.assertEqual(self.run_preview()['status'],'REGISTERED_PREVIEW_BLOCKED')
 def test_partial(self):self.save(status='PARTIAL');self.assertEqual(self.run_preview()['status'],'REGISTERED_PREVIEW_BLOCKED')
 def test_bounds(self):self.assertEqual(self.run_preview(limit=6)['reason'],'INVALID_PAGE');self.assertEqual(self.run_preview(offset=True)['reason'],'INVALID_PAGE')
 def test_no_private_output(self):self.assertNotIn('fake',json.dumps(self.run_preview()));self.assertNotIn('synthetic',json.dumps(self.run_preview()))
 def test_symlink(self):
  p=self.root/CAT/'synthetic'/'1.xlsx';p.unlink()
  try:p.symlink_to(self.root/CAT/'synthetic'/'2.xlsx')
  except OSError:self.skipTest('symlinks unavailable')
  self.assertEqual(self.run_preview()['documents'][0]['status'],'PREVIEW_REVIEW_REQUIRED');self.parser.assert_not_called()
if __name__=='__main__':unittest.main()
