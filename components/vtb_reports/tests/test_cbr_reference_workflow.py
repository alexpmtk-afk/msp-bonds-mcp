from datetime import date
import sqlite3
import unittest
from unittest.mock import patch

import test_security_balance_audit as fixture
from test_security_balance_audit import broker, depot, ISIN
from test_cbr_reference_archive import archive as make_archive, ROW, URL
from msp_bonds_vtb_reports import cbr_reference_cache as cache
from msp_bonds_vtb_reports import cbr_reference_workflow as workflow

TODAY=date(2026,12,10)


def archive():
    row=ROW.copy();row[2]='TEST REG'
    return make_archive([row])


def pub(day):
    return {'publication_date':day,'url':URL.replace('20251001',day.replace('-',''))}


class ReferenceWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.audit=fixture.SecurityBalanceAuditTests().run_audit([broker(1),depot(2)])
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        cache.initialize_cache(self.db)
        self.index=[pub('2025-11-01'),pub('2026-01-01'),pub('2026-02-01'),pub('2026-03-01')]

    def test_selects_nearest_publications_only(self):
        p=workflow.select_publications(self.audit,self.index,today=TODAY)
        self.assertEqual(p,self.index[1:3])

    def test_default_no_network_and_all_groups_retained(self):
        cache.store_publication(self.db,self.index[1],archive(),today=TODAY)
        with patch.object(cache.cbr,'_fetch') as fetch:
            r=workflow.review_cached_references(self.audit,self.index,db=self.db,today=TODAY)
        fetch.assert_not_called()
        self.assertEqual(r['group_dispositions'],{'EARLIER_IDENTITY_REPORTED':3})
        self.assertEqual(r['publication_gaps'],{'CBR_CACHE_MISS':1})
        self.assertEqual(r['publication_summary'],[
            {'publication_date':'2026-01-01','status':'CBR_PUBLICATION_REPORTED_ONLY','reported_rows':1},
            {'publication_date':'2026-02-01','status':'CBR_CACHE_MISS','reported_rows':None}])
        self.assertFalse(r['import_ready'])
        self.assertNotIn(ISIN,repr(r))

    def test_downloads_once_then_reuses_cache(self):
        raw=archive()
        with patch.object(cache.cbr,'_fetch',return_value=raw) as fetch:
            for _ in range(2):
                r=workflow.review_cached_references(self.audit,self.index,db=self.db,today=TODAY,allow_download=True)
        self.assertEqual(fetch.call_count,2)
        self.assertEqual(r['publications_available'],2)
        self.assertEqual([x.args[0] for x in fetch.call_args_list],[p['url'] for p in self.index[1:3]])

    def test_download_error_not_absence(self):
        with patch.object(cache.cbr,'_fetch',side_effect=TimeoutError):
            r=workflow.review_cached_references(self.audit,self.index,db=self.db,today=TODAY,allow_download=True)
        self.assertEqual(r['group_dispositions'],{'NEAREST_PUBLICATION_UNAVAILABLE':3})
        self.assertEqual(r['publication_gaps'],{'CBR_PUBLICATION_UNAVAILABLE':2})
        self.assertEqual(len(r['publication_errors']),2)

    def test_invalid_archive_is_gap_and_next_publication_processed(self):
        with patch.object(cache.cbr,'_fetch',side_effect=[b'not a zip',archive()]) as fetch:
            r=workflow.review_cached_references(self.audit,self.index,db=self.db,
                today=TODAY,allow_download=True)
        self.assertEqual(fetch.call_count,2)
        self.assertEqual(r['publication_gaps'],{'CBR_PUBLICATION_UNAVAILABLE':1})
        self.assertEqual(r['publications_available'],1)
        self.assertEqual(r['publication_errors'][0]['error_type'],'BadZipFile')
        self.assertEqual(cache.cache_status(self.db)['archives'],1)
        self.assertFalse(r['import_ready'])

    def test_no_index_no_class_assumption(self):
        r=workflow.review_cached_references(self.audit,[],db=self.db,today=TODAY)
        self.assertEqual(r['group_dispositions'],{'NO_PUBLICATION_ON_OR_BEFORE_DATE':3})
        self.assertFalse(r['corporate_scope_verified'])

    def test_duplicate_date_rejected(self):
        with self.assertRaisesRegex(ValueError,'DUPLICATE_PUBLICATION_DATE'):
            workflow.select_publications(self.audit,self.index+[self.index[0]],today=TODAY)


if __name__=='__main__':
    unittest.main()
