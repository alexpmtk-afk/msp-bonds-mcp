import json,tempfile,unittest
from pathlib import Path
from hashlib import sha256
from unittest.mock import patch
from msp_bonds_vtb_reports.security_balance_runtime import (audit_registered_security_balances, prepare_registered_security_balances,
    prepare_registered_security_audit_batch, summarize_registered_security_audit_batch)
from test_structured_append_batch import snapshots
from test_security_reference_comparison import reference
from msp_bonds_vtb_reports.structured_archive_runtime import FAMILY
from test_security_balance_audit import broker,accounts,HEADER

CAT=next(k for k,v in FAMILY.items() if v=='broker')

class SecurityRuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name);self.reg=self.root/'registry.json';self.p=self.root/CAT/'synthetic'/'file.xlsx';self.p.parent.mkdir(parents=True);self.p.write_bytes(b'1')
        self.doc=broker();self.data=dict(status='OK',errors=[],total=1,records=[dict(archive_ref='V0001',relative_path=f'{CAT}/synthetic/file.xlsx',archive_category=CAT,detected_category=CAT,sha256=sha256(b'1').hexdigest(),size_bytes=1,drive_verification='MATCH',drive_file_id='fake',drive_parent_folder_id='fake',classification_status='CLASSIFIED',classification_outcome='PASS')]);self.save()
        self.mock=patch('msp_bonds_vtb_reports.security_balance_runtime.draft_document',return_value=self.doc);self.mock.start();self.addCleanup(self.mock.stop)
    def save(self):self.reg.write_text(json.dumps(self.data),encoding='utf-8')
    def snapshot(self):return dict(header=HEADER,existing_rows=accounts([self.doc]),snapshot_complete=True,snapshot_digest='a'*64,snapshot_version='1',snapshot_modified='2026-01-01T00:00:00Z',sheet_id=1)
    def audit(self,reader=None):return audit_registered_security_balances(self.root,self.reg,read_snapshot=reader or self.snapshot)
    def test_valid(self):
        p=self.audit();self.assertEqual(p['status'],'SECURITY_BALANCE_EVIDENCE_ONLY');self.assertEqual(p['observations'],2);self.assertEqual(p['snapshot_version'],'1');self.assertNotIn('audit',p);self.assertNotIn('TEST-VENUE',repr(p))
    def test_scope_summary(self):
        p=self.audit();self.assertEqual(p['scope_review']['isin_dispositions'],{'BOND_LABEL_REQUIRES_INDEPENDENT_CLASS':1});self.assertEqual(p['scope_review']['observations'],2);self.assertNotIn('worklist',p['scope_review']);self.assertNotIn('US0378331005',repr(p));self.assertFalse(p['scope_review']['corporate_scope_verified'])
    def test_scope_failure(self):
        with patch('msp_bonds_vtb_reports.security_balance_runtime.review_security_scope',return_value={'status':'SECURITY_SCOPE_REVIEW_BLOCKED'}):
            self.assertEqual(self.audit()['reason'],'SECURITY_SCOPE_AUDIT_FAILED')
    def test_mutated_file(self):
        self.p.write_bytes(b'2');self.assertEqual(self.audit()['status'],'SECURITY_BALANCE_RUNTIME_BLOCKED')
    def test_registry_change(self):
        def read():self.data['changed']=True;self.save();return self.snapshot()
        self.assertEqual(self.audit(read)['reason'],'REGISTRY_CHANGED_DURING_READ')
    def test_bad_snapshot(self):self.assertEqual(self.audit(lambda:{})['reason'],'UNBOUND_ACCOUNT_SNAPSHOT')
    def test_bad_snapshot_version(self):self.assertEqual(self.audit(lambda:self.snapshot()|{'snapshot_version':'bad'})['reason'],'UNBOUND_ACCOUNT_SNAPSHOT')
    def test_missing_account(self):self.assertEqual(self.audit(lambda:self.snapshot()|{'existing_rows':[]})['reason'],'NATIVE_ACCOUNT_MATCH_REQUIRED')
    def test_classification(self):
        self.data['records'][0]['classification_outcome']='NEEDS_REVIEW';self.save();self.assertEqual(self.audit()['reason'],'REGISTRY_CLASSIFICATION_REVIEW')
    def test_service_error_private(self):
        def read():raise RuntimeError('private source data')
        p=self.audit(read);self.assertEqual(p['reason'],'READ_SERVICE_UNAVAILABLE');self.assertNotIn('private source data',repr(p))
    def test_unknown_root(self):self.assertEqual(audit_registered_security_balances(None,self.reg,read_snapshot=self.snapshot)['reason'],'ARCHIVE_NOT_CONFIGURED')


    def target_context(self):
        grids = snapshots()
        for i,s in enumerate(grids.values(), 10):
            # Bind the actual sheet IDs and same version as the account read.
            from test_structured_append_batch import bind
            s['sheet_id'] = i
            s['snapshot_version'] = '1'
            s['snapshot_modified'] = '2026-01-01T00:00:00Z'
        for tab,s in grids.items():
            bind(tab,s)
        return grids,10000
    def prepare(self, refs=None, reader=None):
        return prepare_registered_security_balances(self.root,self.reg,
            read_snapshot=self.snapshot,read_target_context=reader or self.target_context,
            references=[] if refs is None else refs,import_day='2026-12-11')
    def test_registered_preflight_without_reference_holds_everything(self):
        r=self.prepare()
        self.assertEqual(r['status'],'SECURITY_BALANCE_PREFLIGHT_ONLY')
        self.assertEqual(r['next_batch_rows'],0)
        self.assertEqual(r['summary']['held_groups'],2)
        self.assertNotIn('private_next_batch',r)
        self.assertNotIn('US0378331005',repr(r))
    def test_registered_preflight_verified_reference_candidates(self):
        r=self.prepare([reference()|{'issuer_country':'RUS'}])
        self.assertEqual(r['next_batch_rows'],2)
        self.assertEqual(r['source_observations'],2)
        self.assertFalse(r['write_authorized'])
        self.assertFalse(r['import_ready'])
    def test_registered_preflight_cross_version(self):
        def read():
            grids,cells=self.target_context()
            for s in grids.values():s['snapshot_version']='2'
            return grids,cells
        self.assertEqual(self.prepare(reader=read)['reason'],'CROSS_TAB_SNAPSHOT_CHANGED')
    def test_registered_preflight_registry_changes_after_target_read(self):
        def read():
            self.data['changed']=True
            self.save()
            return self.target_context()
        self.assertEqual(self.prepare(reader=read)['reason'],'REGISTRY_CHANGED_DURING_READ')
    def test_registered_preflight_bad_target_is_blocked(self):
        self.assertEqual(self.prepare(reader=lambda:({},10000))['status'],'SECURITY_BALANCE_RUNTIME_BLOCKED')


    def audit_context(self):
        from msp_bonds_vtb_reports.cash_balance_batch import JOURNAL, CONTROL, HEADERS, canonical
        from msp_bonds_vtb_reports.security_balance_journal import _fingerprint
        grids,cells=self.target_context()
        companions={}
        for i,t in enumerate((JOURNAL,CONTROL),90):
            s=dict(header=list(HEADERS[t]),existing_rows=[[]],grid_rows=2,sheet_id=i,
                snapshot_complete=True,snapshot_version='1',snapshot_modified='2026-01-01T00:00:00Z')
            s.update(_fingerprint(t,i,2,canonical(t,s['existing_rows'])))
            companions[t]=s
        return self.snapshot(),grids,companions,cells
    def audit_batch(self,refs=None,reader=None):
        return prepare_registered_security_audit_batch(self.root,self.reg,
            read_context=reader or self.audit_context,references=[] if refs is None else refs,
            batch_id='a'*32,approval_id='b'*32,started='2026-12-11T12:00:00+00:00',
            finished='2026-12-11T12:01:00+00:00')
    def test_full_registered_batch_review_only_without_references(self):
        b=self.audit_batch()
        self.assertEqual(b['status'],'SECURITY_AUDIT_BATCH_PREPARED_ONLY')
        self.assertEqual((b['rows_to_add'],b['review_rows'],b['journal_rows']),(0,2,1))
        self.assertFalse(b['write_authorized'])
        s=summarize_registered_security_audit_batch(b)
        self.assertNotIn('requests',s)
        self.assertNotIn('expected',s)
        self.assertNotIn('US0378331005',repr(s))
    def test_full_registered_batch_verified_candidates(self):
        b=self.audit_batch([reference()|{'issuer_country':'RUS'}])
        self.assertEqual((b['rows_to_add'],b['review_rows'],b['journal_rows']),(2,0,1))
        self.assertEqual(b['account_snapshot_digest'],'a'*64)
    def test_full_registered_batch_version_mismatch(self):
        def read():
            a,g,c,n=self.audit_context()
            for s in c.values():s['snapshot_version']='2'
            return a,g,c,n
        self.assertEqual(self.audit_batch(reader=read)['reason'],'CROSS_TAB_SNAPSHOT_CHANGED')


    def review_references(self,reader=None,digest=None,publications=None):
        from msp_bonds_vtb_reports.security_balance_runtime import review_registered_reference_sources
        from test_moex_listing_reference import html
        from test_cbr_reference_match import publication
        from test_cbr_reference_archive import ROW
        row=ROW.copy();row[2]='TEST REG'
        raw=html()
        return review_registered_reference_sources(self.root,self.reg,read_snapshot=reader or self.snapshot,
            publications=[publication(rows=[row])] if publications is None else publications,
            listing_raw=raw,listing_sha256=sha256(raw).hexdigest() if digest is None else digest)
    def test_integrated_reference_review(self):
        r=self.review_references()
        self.assertEqual(r['status'],'COMBINED_REFERENCE_REVIEW_ONLY')
        self.assertEqual(r['listing']['combined_identity_candidates'],1)
        self.assertEqual(r['candidate_groups'],2)
        self.assertFalse(r['historical_class_verified'])
        self.assertFalse(r['import_ready'])
        self.assertNotIn('US0378331005',repr(r))
    def test_combined_review_unverified_listing(self):
        self.assertEqual(self.review_references(digest='b'*64)['reason'],'LISTING_ARTIFACT_UNVERIFIED')
    def test_combined_review_account_version_changed(self):
        calls=[]
        def read():
            calls.append(1)
            return self.snapshot()|{'snapshot_version':str(len(calls))}
        self.assertEqual(self.review_references(reader=read)['reason'],'ACCOUNT_SNAPSHOT_CHANGED_DURING_REVIEW')
    def test_combined_review_registry_changes_during_reference_read(self):
        def pubs():
            self.data['changed']=True;self.save()
            yield from ()
        self.assertEqual(self.review_references(publications=pubs())['reason'],'REGISTRY_CHANGED_DURING_READ')

if __name__=='__main__':unittest.main()
