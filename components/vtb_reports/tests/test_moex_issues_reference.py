import sqlite3
import unittest
import ssl
from msp_bonds_vtb_reports import moex_issues_reference as m

def page(n,more=True):
    links='<a href="javascript:fChPage(%d)">next</a>'%(n+1) if more else ''
    rows=''.join('<tr><td>%d.</td><td>Облигация корпоративная</td><td></td><td>TEST%d</td><td>REG%d</td><td>US0378331005</td></tr>'%(i,i,i) for i in range((n-1)*50+1,n*50+1))
    return ('<html><form name="issuesearchfm" action="/ru/spot/issues.aspx" method="post"><input name="pge" value="%d"><input name="issrch" value="1"><input name="exsstr" value=""><input name="sstr" value=""></form><table><tr><td>Страницы:%s</td></tr></table><table><tr>'%(n,links)+''.join('<th>'+v+'</th>' for v in m.HEADER)+'</tr><tr><td> </td><td>Issuer</td></tr>'+rows+'</table></html>').encode()

class IssuesReferenceTests(unittest.TestCase):
    def test_parse_schema_and_issuer(self):
        p=m.parse_page(page(1),1)
        self.assertEqual(len(p['rows']),50)
        self.assertEqual(p['rows'][0]['issuer'],'Issuer')
        self.assertEqual(p['next_page'],2)

    def test_form_binding(self):
        with self.assertRaisesRegex(ValueError,'FORM_PAGE_BINDING'):m.parse_page(page(1),2)

    def test_resume_without_repeating_saved_page(self):
        calls=[]
        def fetch(n):
            calls.append(n)
            return page(n,n<2)
        with sqlite3.connect(':memory:') as db:
            a=m.run_catalog(db,fetch,max_pages=1)
            b=m.run_catalog(db,fetch,max_pages=1)
            self.assertEqual((a['next_page'],b['next_page']),(2,None))
            self.assertEqual(calls,[1,2])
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
