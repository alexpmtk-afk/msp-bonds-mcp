import sqlite3
import unittest
import ssl
from msp_bonds_vtb_reports import moex_issues_reference as m

def page(n,more=True,total=None):
    total=total if total is not None else (n+int(more))*50
    links='<a href="javascript:fChPage(%d)">next</a>'%(n+1) if more else ''
    rows=''.join('<tr><td>%d.</td><td>Облигация корпоративная</td><td></td><td>TEST%d</td><td>REG%d</td><td>US0378331005</td></tr>'%(i,i,i) for i in range((n-1)*50+1,min(n*50,total)+1))
    return ('<html><form name="issuesearchfm" action="/ru/spot/issues.aspx" method="post"><input name="pge" value="%d"><input name="issrch" value="1"><input name="exsstr" value=""><input name="sstr" value=""></form><p class="mt15">Найдено записей: %d</p><table><tr><td>Страницы:<span class="pnav_act">%d</span>%s</td></tr></table><table><tr>'%(n,total,n,links)+''.join('<th>'+v+'</th>' for v in m.HEADER)+'</tr><tr><td> </td><td>Issuer</td></tr>'+rows+'</table></html>').encode()

class IssuesReferenceTests(unittest.TestCase):
    def test_parse_schema_and_issuer(self):
        p=m.parse_page(page(1),1)
        self.assertEqual(len(p['rows']),50)
        self.assertEqual(p['rows'][0]['issuer'],'Issuer')
        self.assertEqual(p['next_page'],2)

    def test_form_binding(self):
        with self.assertRaisesRegex(ValueError,'VISIBLE_PAGE_BINDING'):m.parse_page(page(1),2)

    def test_resume_revalidates_anchor_without_duplicate_storage(self):
        calls=[]
        def fetch(n):
            calls.append(n)
            return page(n,n<2)
        with sqlite3.connect(':memory:') as db:
            a=m.run_catalog(db,fetch,max_pages=1)
            b=m.run_catalog(db,fetch,max_pages=1)
            self.assertEqual((a['next_page'],b['next_page']),(2,None))
            self.assertEqual(calls,[1,1,2])
            self.assertEqual(b['checkpoint_pages_revalidated'],1)
            self.assertEqual(b['rows_saved'],100)
            self.assertFalse(b['historical_validity_verified'])

    def test_retry_after_budget_defers(self):
        def fetch(n):raise m.RetryableResponse(429,1000)
        with sqlite3.connect(':memory:') as db:
            r=m.run_catalog(db,fetch,run_seconds=5)
            self.assertEqual(r['reason'],'RETRY_DEFERRED')
            self.assertEqual(r['next_page'],1)

    def test_transient_retry(self):
        calls=[]
        def fetch():
            calls.append(1)
            if len(calls)==1:raise TimeoutError()
            return b'ok'
        self.assertEqual(m.retry_read(fetch,deadline=100,clock=lambda:0,sleep=lambda _:None),(b'ok',None))
        self.assertEqual(len(calls),2)

    def test_tls_failure_not_retried(self):
        calls=[]
        def fetch():
            calls.append(1)
            raise ssl.SSLCertVerificationError('bad')
        with self.assertRaises(ssl.SSLError):
            m.retry_read(fetch,deadline=100,clock=lambda:0,sleep=lambda _:None)
        self.assertEqual(len(calls),1)

    def test_timeout_preserves_checkpoint(self):
        with sqlite3.connect(':memory:') as db:
            m.run_catalog(db,lambda n:page(n),max_pages=1)
            def fetch(n):raise TimeoutError()
            r=m.run_catalog(db,fetch,run_seconds=1,clock=lambda:0,sleep=lambda _:None)
            self.assertEqual(r['next_page'],2)
            self.assertEqual(r['rows_saved'],50)

    def test_tamper_detected(self):
        with sqlite3.connect(':memory:') as db:
            m.run_catalog(db,lambda n:page(n),max_pages=1)
            with db:db.execute("UPDATE issue_pages SET digest='bad'")
            with self.assertRaisesRegex(ValueError,'CACHE_PAGE_INTEGRITY'):m.load_checkpoint(db)

    def test_unrelated_database_not_changed(self):
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE unrelated(a)')
            with self.assertRaisesRegex(ValueError,'CACHE_SCHEMA'):m.load_checkpoint(db)

    def test_malformed_page_does_not_commit(self):
        with sqlite3.connect(':memory:') as db:
            with self.assertRaises(ValueError):m.run_catalog(db,lambda n:b'error')
            self.assertEqual(m.load_checkpoint(db)[1],0)


    def test_retry_after_survives_reopen(self):
        import tempfile
        from pathlib import Path
        calls=[]
        def fetch(n):
            calls.append(n)
            raise m.RetryableResponse(429,1000)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'cache.sqlite3'
            db=sqlite3.connect(p)
            a=m.run_catalog(db,fetch,run_seconds=5,wall_clock=lambda:100)
            db.close()
            db=sqlite3.connect(p)
            b=m.run_catalog(db,fetch,run_seconds=5,wall_clock=lambda:200)
            self.assertEqual(calls,[1])
            self.assertEqual(a['resume_not_before_utc'],b['resume_not_before_utc'])
            self.assertEqual(b['reason'],'RETRY_DEFERRED')
            c=m.run_catalog(db,lambda n:page(n,False),run_seconds=5,wall_clock=lambda:1101)
            self.assertEqual(c['status'],'CATALOG_WALK_COMPLETE')
            self.assertIsNone(c['resume_not_before_utc'])
            db.close()


    def test_changed_anchor_preserves_old_generation(self):
        with sqlite3.connect(':memory:') as db:
            m.run_catalog(db,lambda n:page(n),max_pages=1)
            original=db.execute('SELECT raw FROM issue_pages').fetchone()[0]
            calls=[]
            def changed(n):
                calls.append(n)
                return page(n).replace(b'TEST1</td>',b'NEW1</td>')
            r=m.run_catalog(db,changed,max_pages=1)
            self.assertEqual(r['status'],'CATALOG_REFRESH_REQUIRED')
            self.assertEqual(r['reason'],'SOURCE_CHECKPOINT_CHANGED')
            self.assertEqual(calls,[1])
            self.assertEqual(r['next_page'],2)
            self.assertEqual(r['pages_added'],0)
            self.assertEqual(db.execute('SELECT raw FROM issue_pages').fetchone()[0],original)
            self.assertFalse(r['coherent_provider_snapshot_verified'])

    def test_resume_revalidates_first_and_last_only(self):
        with sqlite3.connect(':memory:') as db:
            m.run_catalog(db,lambda n:page(n,total=200),max_pages=3)
            calls=[]
            def fetch(n):
                calls.append(n)
                return page(n,False)
            # Keep both anchor pages identical to their original versions.
            def same_anchors(n):
                return fetch(n) if n==4 else (calls.append(n) or page(n,total=200))
            r=m.run_catalog(db,same_anchors,max_pages=1)
            self.assertEqual(calls,[1,3,4])
            self.assertEqual(r['status'],'CATALOG_WALK_COMPLETE')
            self.assertEqual(r['rows_saved'],200)
            self.assertFalse(r['coherent_provider_snapshot_verified'])


    def test_versioned_source_change_creates_new_generation(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve(strict=True)/'cache'
            first=m.run_versioned_catalog(root,lambda n:page(n),max_pages=1)
            old=root/'issues-0001.sqlite3'
            original=old.read_bytes()
            calls=[]
            def changed(n):
                calls.append(n)
                return page(n).replace(b'TEST1</td>',b'NEW1</td>')
            second=m.run_versioned_catalog(root,changed,max_pages=1)
            self.assertEqual(first['generation'],1)
            self.assertEqual(second['generation'],2)
            self.assertEqual(second['previous_generation'],1)
            self.assertTrue(second['new_generation_created'])
            self.assertEqual(calls,[1,1])
            self.assertEqual(old.read_bytes(),original)
            self.assertTrue((root/'issues-0002.sqlite3').exists())

    def test_versioned_completed_cache_not_downloaded_again(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve(strict=True)/'cache'
            first=m.run_versioned_catalog(root,lambda n:page(n,False))
            def unexpected(n):self.fail('completed cache must be reused')
            second=m.run_versioned_catalog(root,unexpected)
            self.assertEqual(first['status'],'CATALOG_WALK_COMPLETE')
            self.assertEqual(second['generation'],1)
            self.assertEqual(second['pages_added'],0)

    def test_versioned_rejects_unrelated_directory(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve(strict=True)
            (root/'unrelated.txt').write_text('keep')
            with self.assertRaisesRegex(ValueError,'CACHE_DIRECTORY_CONTENT'):
                m.run_versioned_catalog(root,lambda n:page(n))
            self.assertEqual((root/'unrelated.txt').read_text(),'keep')

    def test_versioned_retention_no_eviction(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d,patch.object(m,'MAX_GENERATIONS',1):
            root=Path(d).resolve(strict=True)/'cache'
            m.run_versioned_catalog(root,lambda n:page(n),max_pages=1)
            r=m.run_versioned_catalog(root,lambda n:page(n).replace(b'TEST1</td>',b'NEW1</td>'))
            self.assertEqual(r['reason'],'GENERATION_RETENTION_LIMIT')
            self.assertEqual(r['generation'],1)
            self.assertFalse(r['new_generation_created'])
            self.assertTrue((root/'issues-0001.sqlite3').exists())


    def test_versioned_lock_prevents_concurrent_network_access(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve(strict=True)/'cache'
            m.run_versioned_catalog(root,lambda n:page(n),max_pages=1)
            lock=sqlite3.connect(root/'generation-lock.sqlite3')
            try:
                lock.execute('BEGIN IMMEDIATE')
                r=m.run_versioned_catalog(root,lambda n:self.fail('concurrent fetch'))
                self.assertEqual(r['reason'],'CACHE_IN_USE')
            finally:
                lock.rollback()
                lock.close()

    def test_versioned_orphan_journal_rejected(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve(strict=True)
            (root/'issues-0001.sqlite3-journal').write_bytes(b'keep')
            with self.assertRaisesRegex(ValueError,'ORPHAN_CACHE_JOURNAL'):
                m.run_versioned_catalog(root,lambda n:self.fail('orphan journal'))
            self.assertEqual((root/'issues-0001.sqlite3-journal').read_bytes(),b'keep')


    def test_hidden_page_reset_does_not_override_visible_page(self):
        raw=page(2,False).replace(b'name="pge" value="2"',b'name="pge" value="1"')
        self.assertEqual(m.parse_page(raw,2)['reported_total'],100)
        with self.assertRaisesRegex(ValueError,'VISIBLE_PAGE_BINDING'):
            m.parse_page(raw,1)

    def test_partial_final_page(self):
        p=m.parse_page(page(2,False,total=63),2)
        self.assertEqual(len(p['rows']),13)
        self.assertIsNone(p['next_page'])

    def test_changed_total_during_walk_is_not_committed(self):
        with sqlite3.connect(':memory:') as db:
            r=m.run_catalog(db,lambda n:page(n,total=100) if n==1 else page(n,total=150))
            self.assertEqual(r['status'],'CATALOG_REFRESH_REQUIRED')
            self.assertEqual(r['reason'],'SOURCE_TOTAL_CHANGED')
            self.assertEqual(r['rows_saved'],50)

    def test_incomplete_page_with_missing_next_link(self):
        with self.assertRaisesRegex(ValueError,'PAGINATION_TOTAL_MISMATCH'):
            m.parse_page(page(1,False,total=100),1)

    def test_nonempty_search_rejected(self):
        raw=page(1).replace(b'name="sstr" value=""',b'name="sstr" value="filtered"')
        with self.assertRaisesRegex(ValueError,'FORM_SEARCH_BINDING'):
            m.parse_page(raw,1)


    def test_missing_type_is_preserved_without_inference(self):
        raw=page(1,False).replace('Облигация корпоративная'.encode(),b'',3)
        p=m.parse_page(raw,1)
        self.assertEqual(len(p['rows']),50)
        self.assertEqual(p['missing_reported_type_rows'],3)
        self.assertEqual(p['rows'][0]['reported_type'],'')
        self.assertFalse(p['rows'][0]['reported_type_available'])
        self.assertIn('reported_type',p['rows'][0]['missing_reference_fields'])
        self.assertTrue(p['rows'][3]['reported_type_available'])
        self.assertFalse(p['historical_validity_verified'])
        self.assertFalse(p['rows'][0]['registration']=='')

    def test_missing_registration_not_filled(self):
        raw=page(1,False).replace(b'<td>REG1</td>',b'<td></td>')
        p=m.parse_page(raw,1)
        self.assertEqual(p['rows'][0]['registration'],'')
        self.assertIn('registration',p['rows'][0]['missing_reference_fields'])

    def test_missing_type_count_persisted_after_reopen(self):
        raw=page(1,False).replace('Облигация корпоративная'.encode(),b'',3)
        with sqlite3.connect(':memory:') as db:
            a=m.run_catalog(db,lambda n:raw)
            b=m.run_catalog(db,lambda n:self.fail('unexpected fetch'))
            self.assertEqual(a['missing_reported_type_rows'],3)
            self.assertEqual(b['missing_reported_type_rows'],3)
            self.assertFalse(b['import_ready'])
            self.assertEqual(b['rows_saved'],50)

    def test_missing_trading_code_still_rejected(self):
        raw=page(1,False).replace(b'<td>TEST1</td>',b'<td></td>')
        with self.assertRaisesRegex(ValueError,'CATALOG_ROW'):
            m.parse_page(raw,1)
