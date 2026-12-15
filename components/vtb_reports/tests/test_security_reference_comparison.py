from copy import deepcopy
import unittest

import test_security_balance_audit as fixture
from test_security_balance_audit import broker, depot, ISIN
from msp_bonds_vtb_reports.security_reference_comparison import (
    compare_security_reference, summarize_reference_comparison,
)


def reference(**kw):
    return {'isin':ISIN,'instrument_class':'CORPORATE_BOND',
            'valid_from':'2026-01-01','valid_to':'2026-12-31',
            'source':'MOEX','source_url':'https://iss.moex.com/synthetic',
            'artifact_sha256':'a'*64,'locator':'synthetic:row=1'} | kw


class SecurityReferenceTests(unittest.TestCase):
    def compare(self,docs,refs):
        audit=fixture.SecurityBalanceAuditTests().run_audit(docs)
        return compare_security_reference(audit,refs)

    def test_exact_dated_reference_candidate_not_approval(self):
        r=self.compare([broker(1),depot(2)],[reference()])
        self.assertEqual(r['group_dispositions'],{'CORPORATE_REFERENCE_MATCH_CANDIDATE':3})
        self.assertEqual(r['business_keys_approved'],0)
        self.assertFalse(r['corporate_scope_verified'])
        self.assertFalse(r['write_authorized'])
        self.assertFalse(r['import_ready'])

    def test_no_reference_is_not_exclusion(self):
        r=self.compare([broker()],[])
        self.assertEqual(r['group_dispositions'],{'INDEPENDENT_REFERENCE_MISSING_FOR_DATE':2})
        self.assertEqual(r['unresolved_isin_dates'],1)

    def test_current_reference_does_not_prove_past(self):
        r=self.compare([broker()],[reference(valid_from='2026-03-01')])
        self.assertEqual(r['group_dispositions'],{'INDEPENDENT_REFERENCE_MISSING_FOR_DATE':2})

    def test_date_boundaries_and_disjoint_intervals(self):
        a=broker(1,day='2026-01-31')
        b=broker(2,day='2026-02-01')
        r=self.compare([a,b],[reference(valid_to='2026-01-31'),
                              reference(valid_from='2026-02-01',instrument_class='OTHER_BOND')])
        self.assertEqual(r['group_dispositions'],{'CORPORATE_REFERENCE_MATCH_CANDIDATE':2,
                                                  'OTHER_REFERENCE_CLASS_CANDIDATE':2})

    def test_reference_disagreement(self):
        r=self.compare([broker()],[reference(),reference(instrument_class='GOVERNMENT_BOND',
                       source='CBR',source_url='https://www.cbr.ru/synthetic')])
        self.assertEqual(r['group_dispositions'],{'INDEPENDENT_REFERENCE_CONFLICT':2})

    def test_source_reference_disagreement(self):
        r=self.compare([broker(label='АКЦИЯ')],[reference()])
        self.assertEqual(r['group_dispositions'],{'SOURCE_REFERENCE_CLASS_CONFLICT':2})

    def test_source_hold_survives_reference(self):
        r=self.compare([broker(review=True)],[reference()])
        self.assertEqual(r['group_dispositions'],{'NATIVE_STRUCTURE_REVIEW':2})

    def test_eurobond_not_excluded_by_label(self):
        r=self.compare([broker(label='ЕВРООБЛИГАЦИЯ')],[reference()])
        self.assertEqual(r['group_dispositions'],{'CORPORATE_REFERENCE_MATCH_CANDIDATE':2})

    def test_duplicate_reference_and_private_summary(self):
        r=self.compare([broker()],[reference(),reference()])
        self.assertEqual(r['reference_records'],1)
        s=summarize_reference_comparison(r)
        self.assertNotIn(ISIN,repr(s))
        self.assertNotIn('decisions',s)
        self.assertNotIn('reference_worklist',s)

    def test_invalid_reference(self):
        for bad in [reference(source='BLOG'),
                    reference(source_url='https://iss.moex.com.invalid/a'),
                    reference(source_url='https://user@iss.moex.com/a'),
                    reference(valid_to='2025-01-01'),
                    reference(artifact_sha256='invalid'),
                    reference(valid_to=None)]:
            self.assertEqual(self.compare([broker()],[bad])['status'],
                             'SECURITY_REFERENCE_COMPARISON_BLOCKED')

    def test_order_independent(self):
        a,b=broker(1),depot(2)
        refs=[reference(),reference(valid_from='2026-01-31',locator='synthetic:row=2')]
        self.assertEqual(self.compare([a,b],refs),self.compare([b,a],refs[::-1]))

    def test_unverified_audit_blocked(self):
        r=compare_security_reference({'status':'UNKNOWN'},[reference()])
        self.assertEqual(r['reason'],'VERIFIED_NATIVE_AUDIT_REQUIRED')


if __name__=='__main__':
    unittest.main()
