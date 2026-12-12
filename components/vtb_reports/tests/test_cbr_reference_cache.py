from datetime import date
from hashlib import sha256
import sqlite3
import unittest
from unittest.mock import patch

from msp_bonds_vtb_reports import cbr_reference_cache as cache
from test_cbr_reference_archive import archive, ROW, URL

DAY=date(2026,1,1)
PUB={'publication_date':'2025-10-01','url':URL}


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        cache.initialize_cache(self.db)
        self.raw=archive()

    def test_exact_cache_reuse_no_download(self):
        with patch.object(cache.cbr,'_fetch',return_value=self.raw) as fetch:
            first=cache.get_or_fetch_publication(self.db,PUB,today=DAY)
            second=cache.get_or_fetch_publication(self.db,PUB,today=DAY)
        self.assertEqual(first,second)
        fetch.assert_called_once_with(URL,cache.cbr.MAX_ARCHIVE_BYTES)
        self.assertEqual(cache.cache_status(self.db)['archives'],1)

    def test_duplicate_is_idempotent(self):
        self.assertTrue(cache.store_publication(self.db,PUB,self.raw,today=DAY)['stored'])
        self.assertFalse(cache.store_publication(self.db,PUB,self.raw,today=DAY)['stored'])

    def test_revision_conflict_preserves_both(self):
        cache.store_publication(self.db,PUB,self.raw,today=DAY)
        row=ROW.copy();row[7]='CHANGED ISSUER'
        s=cache.store_publication(self.db,PUB,archive([row]),today=DAY)
        self.assertEqual(s['status'],'CBR_PUBLICATION_VERSION_CONFLICT')
        self.assertEqual(cache.cache_status(self.db)['archives'],2)
        with patch.object(cache.cbr,'_fetch') as fetch:
            r=cache.get_or_fetch_publication(self.db,PUB,today=DAY)
        self.assertEqual(r['status'],'CBR_PUBLICATION_VERSION_CONFLICT')
        fetch.assert_not_called()

    def test_invalid_archive_not_cached(self):
        with self.assertRaises(Exception):
            cache.store_publication(self.db,PUB,b'bad',today=DAY)
        self.assertEqual(cache.cache_status(self.db)['archives'],0)

    def test_corruption_stops_without_network(self):
        cache.store_publication(self.db,PUB,self.raw,today=DAY)
        self.db.execute('UPDATE cbr_publications SET archive=?',(b'bad',))
        self.db.commit()
        with patch.object(cache.cbr,'_fetch') as fetch:
            with self.assertRaisesRegex(ValueError,'CBR_CACHE_INTEGRITY'):
                cache.get_or_fetch_publication(self.db,PUB,today=DAY)
        fetch.assert_not_called()

    def test_size_cap_and_rollback(self):
        with patch.object(cache,'MAX_CACHE_BYTES',1):
            with self.assertRaisesRegex(ValueError,'CBR_CACHE_LIMIT'):
                cache.store_publication(self.db,PUB,self.raw,today=DAY)
        self.assertEqual(cache.cache_status(self.db)['archives'],0)

    def test_wrong_schema_no_mutation(self):
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE unrelated(a)')
            with self.assertRaisesRegex(ValueError,'CBR_CACHE_SCHEMA'):
                cache.initialize_cache(db)
            self.assertEqual(cache._tables(db),{'unrelated'})

    def test_mismatch_and_future_date_stop(self):
        for pub,today in [(PUB,date(2025,1,1)),(PUB|{'publication_date':'2025-10-02'},DAY)]:
            with self.assertRaises(ValueError):
                cache.load_publication(self.db,pub,today=today)

    def test_no_class_inference(self):
        cache.store_publication(self.db,PUB,self.raw,today=DAY)
        r=cache.load_publication(self.db,PUB,today=DAY)
        self.assertFalse(r['historical_validity_verified'])
        self.assertFalse(r['corporate_scope_verified'])
        self.assertNotIn('instrument_class',r['records'][0])

    def test_verified_local_seed_reuses_without_network(self):
        digest=sha256(self.raw).hexdigest()
        with patch.object(cache.cbr,'_fetch') as fetch:
            r=cache.store_verified_local_publication(self.db,PUB,self.raw,today=DAY,expected_sha256=digest)
            self.assertTrue(r['stored'])
            self.assertFalse(cache.store_verified_local_publication(self.db,PUB,self.raw,today=DAY,expected_sha256=digest)['stored'])
            p=cache.get_or_fetch_publication(self.db,PUB,today=DAY)
        fetch.assert_not_called()
        self.assertEqual(p['artifact_sha256'],digest)

    def test_local_seed_requires_verified_digest(self):
        for digest in ('', 'a'*64, None):
            with self.assertRaisesRegex(ValueError,'CBR_LOCAL_ARTIFACT_UNVERIFIED'):
                cache.store_verified_local_publication(self.db,PUB,self.raw,today=DAY,expected_sha256=digest)
        self.assertEqual(cache.cache_status(self.db)['archives'],0)

    def test_verified_seed_keeps_conflicting_revisions(self):
        a=self.raw
        row=ROW.copy();row[7]='CHANGED ISSUER'
        b=archive([row])
        for raw in (a,b):
            r=cache.store_verified_local_publication(self.db,PUB,raw,today=DAY,expected_sha256=sha256(raw).hexdigest())
        self.assertEqual(r['status'],'CBR_PUBLICATION_VERSION_CONFLICT')
        self.assertEqual(cache.cache_status(self.db)['archives'],2)


if __name__=='__main__':
    unittest.main()
