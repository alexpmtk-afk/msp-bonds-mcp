from copy import deepcopy
import unittest

import test_security_balance_audit as fixture
from test_security_balance_audit import broker, depot, ISIN
from test_cbr_reference_archive import archive, ROW, URL
from msp_bonds_vtb_reports.cbr_reference_archive import parse_publication
from msp_bonds_vtb_reports.cbr_reference_match import compare_publications, summarize_comparison


def publication(day='2026-01-31',rows=None):
    return parse_publication(archive(rows=rows),url=URL.replace('20251001',day.replace('-','')))


class MatchTests(unittest.TestCase):
    def compare(self,publications,docs=None):
        a=fixture.SecurityBalanceAuditTests().run_audit([broker()] if docs is None else docs)
        return compare_publications(a,publications)

    def test_same_day_is_identity_only(self):
        r=self.compare([publication()])
        self.assertEqual(r['group_dispositions'],{'SAME_DATE_IDENTITY_REPORTED':2})
        self.assertFalse(r['historical_validity_verified'])
        self.assertFalse(r['corporate_scope_verified'])
        self.assertFalse(r['write_authorized'])
        self.assertEqual(r['business_keys_approved'],0)

    def test_later_publication_never_backdated(self):
        r=self.compare([publication('2026-02-01')])
        self.assertEqual(r['group_dispositions'],{'NO_PUBLICATION_ON_OR_BEFORE_DATE':2})
        self.assertTrue(r['decisions'][0]['later_evidence'])

    def test_earlier_publication_not_interval(self):
        r=self.compare([publication('2026-01-01')])
        self.assertEqual(r['group_dispositions'],{'EARLIER_IDENTITY_REPORTED':2})
        self.assertFalse(r['historical_validity_verified'])

    def test_missing_latest_row_does_not_fall_back(self):
        other=ROW.copy();other[1]='US5949181045'
        r=self.compare([publication('2026-01-01'),publication('2026-01-31',[other])])
        self.assertEqual(r['group_dispositions'],{'ISIN_NOT_REPORTED_IN_NEAREST_PUBLICATION':2})

    def test_multiple_variants_are_conflict(self):
        other=ROW.copy();other[7]='ANOTHER ISSUER'
        r=self.compare([publication(rows=[ROW,other])])
        self.assertEqual(r['group_dispositions'],{'PUBLICATION_IDENTITY_CONFLICT':2})

    def test_unavailable_nearest_date_blocks_old_fallback(self):
        r=self.compare([publication('2026-01-01'),
                        {'status':'CBR_PUBLICATION_VERSION_CONFLICT','publication_date':'2026-01-31'}])
        self.assertEqual(r['group_dispositions'],{'NEAREST_PUBLICATION_UNAVAILABLE':2})

    def test_binding_and_count_validation(self):
        p=publication();p['records'][0]['artifact_sha256']='a'*64
        self.assertEqual(self.compare([p])['status'],'CBR_COMPARISON_BLOCKED')
        p=publication();p['counts']['reported_rows']+=1
        self.assertEqual(self.compare([p])['reason'],'PUBLICATION_ROW_COUNT')

    def test_no_private_rows_in_summary(self):
        r=summarize_comparison(self.compare([publication()]))
        self.assertNotIn(ISIN,repr(r))
        self.assertNotIn('decisions',r)

    def test_structural_hold_preserved_and_all_groups_counted(self):
        r=self.compare([publication()],[broker(1,review=True),depot(2)])
        self.assertEqual(r['groups'],3)
        self.assertEqual(sum(d['structural_status']=='SOURCE_SECTION_REVIEW' for d in r['decisions']),2)

    def test_duplicate_dates_fail_closed(self):
        p=publication()
        self.assertEqual(self.compare([p,deepcopy(p)])['reason'],'PUBLICATION_IDENTITY_CONFLICT')


    def test_isin_coverage_same_date_and_source_scope(self):
        r=self.compare([publication()])
        self.assertEqual(r['unique_isins'],1)
        self.assertEqual(r['isins_found_in_any_selected_publication'],1)
        self.assertEqual(r['isin_coverage'],{'IDENTITY_REPORTED_AT_OR_BEFORE_ALL_DATES':1})
        self.assertEqual(r['snapshot_date_min'],'2026-01-31')
        self.assertEqual(sum(sum(v.values()) for v in r['isin_coverage_by_source_scope'].values()),1)
        self.assertNotIn(ISIN,repr(summarize_comparison(r)))

    def test_isin_coverage_later_evidence_not_admitted(self):
        r=self.compare([publication('2026-02-01')])
        self.assertEqual(r['isin_coverage'],{'IDENTITY_REPORTED_ONLY_OUTSIDE_SELECTED_EARLIER_DATES':1})
        self.assertEqual(r['isins_found_in_any_selected_publication'],1)
        self.assertFalse(r['corporate_scope_verified'])

    def test_isin_coverage_missing_publication_vs_missing_isin(self):
        other=ROW.copy();other[1]='US5949181045'
        r=self.compare([publication(rows=[other])])
        self.assertEqual(r['isin_coverage'],{'ISIN_NOT_REPORTED_IN_SELECTED_AVAILABLE_PUBLICATIONS':1})
        self.assertEqual(r['isins_found_in_any_selected_publication'],0)
        r=self.compare([{'status':'CBR_PUBLICATION_UNAVAILABLE','publication_date':'2026-01-31'}])
        self.assertEqual(r['isin_coverage'],{'PUBLICATION_COVERAGE_INCOMPLETE':1})

    def test_isin_coverage_conflict_not_accepted(self):
        other=ROW.copy();other[7]='ANOTHER ISSUER'
        r=self.compare([publication(rows=[ROW,other])])
        self.assertEqual(r['isin_coverage'],{'IDENTITY_CONFLICT_AT_SELECTED_DATE':1})
        self.assertEqual(r['isins_found_in_any_selected_publication'],1)


if __name__=='__main__':
    unittest.main()
