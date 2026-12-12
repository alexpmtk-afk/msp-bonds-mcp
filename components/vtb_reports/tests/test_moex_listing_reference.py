import unittest
from msp_bonds_vtb_reports import moex_listing_reference as listing
from msp_bonds_vtb_reports.cbr_reference_match import compare_publications
from test_cbr_reference_match import publication
from test_cbr_reference_archive import ROW
from test_security_balance_audit import SecurityBalanceAuditTests, broker, depot, ISIN

def html(reg='TEST REG',extra=''):
    return ('<html><table><tr><th>№</th><th>Наименование эмитента</th><th>Вид, категория</th><th>Регистрационный номер</th></tr>'
            '<tr><td>1</td><td>TEST ISSUER</td><td>Облигация биржевая</td><td>'+reg+' от 01.01.2020</td></tr>'+extra+'</table></html>').encode()

class ListingTests(unittest.TestCase):
    def test_parse_reported_category(self):
        r=listing.parse_listing(html())
        self.assertEqual(r['rows_with_registration'],1)
        self.assertEqual(r['records'][0]['registration'],'TEST REG')
        self.assertFalse(r['historical_validity_verified'])
        self.assertFalse(r['write_authorized'])

    def test_invalid_page_and_truncated_table(self):
        for raw in (b'<html>error</html>',html().replace(b'</table>',b'')):
            with self.assertRaises(ValueError):listing.parse_listing(raw)

    def test_unparseable_registration_counted(self):
        r=listing.parse_listing(html(extra='<tr><td>2</td><td>A</td><td>B</td><td>unknown</td></tr>'))
        self.assertEqual(r['rows_without_parsed_registration'],1)

    def test_exact_native_registration_match(self):
        a=SecurityBalanceAuditTests().run_audit([depot()])
        row=ROW.copy();row[2]='TEST REG'
        c=compare_publications(a,[publication(rows=[row])])
        r=listing.compare_listing(a,c,html())
        self.assertEqual(r['dispositions'],{'REGISTRATION_MATCH_CANDIDATE':1})
        self.assertFalse(r['import_ready'])
        self.assertNotIn(ISIN,repr(listing.summarize_listing(r)))

    def test_missing_native_and_cbr_registration_is_distinct(self):
        a=SecurityBalanceAuditTests().run_audit([broker()])
        c=compare_publications(a,[])
        r=listing.compare_listing(a,c,html())
        self.assertEqual(r['dispositions'],{'NO_REGISTRATION_EVIDENCE':1})

    def test_multiple_cbr_registrations_not_selected_arbitrarily(self):
        a=SecurityBalanceAuditTests().run_audit([broker()])
        other=ROW.copy();other[0]='124';other[2]='TEST REG'
        c=compare_publications(a,[publication(rows=[ROW,other])])
        r=listing.compare_listing(a,c,html())
        self.assertEqual(r['dispositions'],{'MULTIPLE_CBR_REGISTRATIONS':1})

    def test_mismatch_and_registration_binding(self):
        a=SecurityBalanceAuditTests().run_audit([depot()])
        c=compare_publications(a,[publication()])
        r=listing.compare_listing(a,c,html())
        self.assertEqual(r['dispositions'],{'NATIVE_CBR_DISAGREEMENT':1})
        c['decisions']=[]
        with self.assertRaisesRegex(ValueError,'CBR_GROUP_COVERAGE'):
            listing.compare_listing(a,c,html())


    def test_registration_from_non_nearest_publication_preserved(self):
        a=SecurityBalanceAuditTests().run_audit([broker()])
        other=ROW.copy();other[1]='US5949181045'
        # Native report is in January 2026. Older archive contains the
        # instrument but the nearest archive does not.
        row=ROW.copy();row[2]='TEST REG'
        c=compare_publications(a,[publication('2026-01-01',rows=[row]),
                                  publication('2026-01-31',rows=[other])])
        r=listing.compare_listing(a,c,html())
        self.assertEqual(r['dispositions'],{'REGISTRATION_MATCH_CANDIDATE':1})
        self.assertEqual(r['cbr_compatible_at_some_source_date'],0)
        self.assertEqual(r['listing_additional_candidates'],1)
        self.assertEqual(r['historical_class_review_groups'],2)
        self.assertFalse(r['historical_validity_verified'])

    def test_combined_coverage_does_not_double_count(self):
        a=SecurityBalanceAuditTests().run_audit([depot()])
        row=ROW.copy();row[2]='TEST REG'
        c=compare_publications(a,[publication(rows=[row])])
        r=listing.compare_listing(a,c,html())
        self.assertEqual(r['combined_identity_candidates'],1)
        self.assertEqual(r['listing_additional_candidates'],0)
        self.assertEqual(r['remaining_without_identity_candidate'],0)

    def test_private_worklist_not_returned_in_summary(self):
        a=SecurityBalanceAuditTests().run_audit([broker()])
        c=compare_publications(a,[])
        r=listing.compare_listing(a,c,html())
        self.assertEqual(r['remaining_without_identity_candidate'],1)
        self.assertEqual(r['private_identity_worklist'][0]['isin'],ISIN)
        self.assertNotIn(ISIN,repr(listing.summarize_listing(r)))
        self.assertNotIn('private_identity_worklist',listing.summarize_listing(r))

    def test_missing_full_registration_evidence_blocks(self):
        a=SecurityBalanceAuditTests().run_audit([broker()])
        c=compare_publications(a,[])
        del c['private_registration_evidence']
        with self.assertRaisesRegex(ValueError,'CBR_REGISTRATION_EVIDENCE_REQUIRED'):
            listing.compare_listing(a,c,html())
