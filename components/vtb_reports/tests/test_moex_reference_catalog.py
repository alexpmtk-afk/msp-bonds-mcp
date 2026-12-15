import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from msp_bonds_vtb_reports import moex_reference_catalog as moex

def row(secid='TEST',isin='US0378331005'):
    return [secid,'TEST SHORT','TEST REG','TEST NAME',isin,0,1,'TEST ISSUER','1234567890',None,'test','test_group',None,None]

def page(*rows):
    return json.dumps({'securities':{'columns':list(moex.REQUIRED),'data':list(rows)}}).encode()

class MoexCatalogTests(unittest.TestCase):
    def test_pagination_short_page_not_end(self):
        calls=[]
        data={0:page(row()),1:page(row('OTHER',None)),2:page()}
        def fetch(start):
            calls.append(start)
            return data[start]
        r=moex.acquire_catalog(None,None,fetch=fetch)
        self.assertEqual(calls,[0,1,2])
        self.assertEqual(r['record_count'],2)
        self.assertEqual(r['page_count'],3)
        self.assertFalse(r['historical_validity_verified'])
        self.assertFalse(r['corporate_scope_verified'])
        self.assertFalse(r['write_authorized'])
        self.assertNotIn('US0378331005',repr(moex.summarize_catalog(r)))

    def test_repeat_page_blocks(self):
        with self.assertRaisesRegex(ValueError,'REPEATED_PAGE'):
            moex.acquire_catalog(None,None,fetch=lambda _:page(row()))

    def test_duplicate_rows_block(self):
        with self.assertRaisesRegex(ValueError,'REPEATED_ROW'):
            moex.acquire_catalog(None,None,fetch=lambda _:page(row(),row()))

    def test_missing_columns_block(self):
        with self.assertRaisesRegex(ValueError,'PAGE_SCHEMA'):
            moex.parse_page(b'{"securities":{"columns":["isin"],"data":[]}}',0)

    def test_wrong_width_blocks(self):
        with self.assertRaisesRegex(ValueError,'ROW_SCHEMA'):
            moex.parse_page(page(row()[:-1]),0)

    def test_bundle_digest_before_tls(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'ca.pem';p.write_bytes(b'bad')
            with self.assertRaisesRegex(ValueError,'BUNDLE_DIGEST'):
                moex.verified_context(p,'a'*64)

    def test_only_public_fixed_url(self):
        self.assertEqual(moex.page_url(100),moex.URL+'?iss.meta=off&start=100&limit=100')
        for bad in ('1&query=secret',-1,True):
            with self.assertRaises(ValueError):
                moex.page_url(bad)

    def test_limits_fail_closed(self):
        with patch.object(moex,'MAX_PAGES',1):
            with self.assertRaisesRegex(ValueError,'PAGE_LIMIT'):
                moex.acquire_catalog(None,None,fetch=lambda _:page(row()))


    def test_atomic_cache_and_idempotent_reuse(self):
        r=moex.acquire_catalog(None,None,fetch=lambda start:page(row()) if start==0 else page())
        with sqlite3.connect(':memory:') as db:
            first=moex.save_catalog(db,r)
            second=moex.save_catalog(db,r)
            self.assertTrue(first['stored'])
            self.assertFalse(second['stored'])
            self.assertEqual(first['snapshot_sha256'],second['snapshot_sha256'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM moex_catalog_pages').fetchone()[0],2)

    def test_cache_invalid_page_binding_rejected(self):
        r=moex.acquire_catalog(None,None,fetch=lambda start:page(row()) if start==0 else page())
        r['pages'][0]['sha256']='a'*64
        with sqlite3.connect(':memory:') as db:
            with self.assertRaisesRegex(ValueError,'CACHE_PAGE_BINDING'):
                moex.save_catalog(db,r)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM sqlite_master').fetchone()[0],0)

    def test_cache_does_not_modify_unrelated_database(self):
        r=moex.acquire_catalog(None,None,fetch=lambda start:page(row()) if start==0 else page())
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE unrelated(a)')
            with self.assertRaisesRegex(ValueError,'CACHE_SCHEMA'):
                moex.save_catalog(db,r)
            self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),[('unrelated',)])
