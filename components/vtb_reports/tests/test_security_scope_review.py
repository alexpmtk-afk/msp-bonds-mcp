import unittest
from copy import deepcopy
import test_security_balance_audit as fixture
from test_security_balance_audit import broker, depot
from msp_bonds_vtb_reports.security_scope_review import review_security_scope, summarize_security_scope

class ScopeTests(unittest.TestCase):
    def run_scope(self, docs):
        return review_security_scope(fixture.SecurityBalanceAuditTests().run_audit(docs))
    def test_bond_label_not_class(self):
        r=self.run_scope([broker()]);self.assertEqual(r['isin_dispositions'], {'BOND_LABEL_REQUIRES_INDEPENDENT_CLASS':1});self.assertFalse(r['corporate_scope_verified']);self.assertFalse(r['import_ready'])
    def test_depot_and_broker_labels_agree(self):
        r=self.run_scope([broker(1),depot(2)]);self.assertEqual(r['group_dispositions'],{'BOND_LABEL_REQUIRES_INDEPENDENT_CLASS':3});self.assertEqual(r['unique_isins'],1)
    def test_eurobond_not_excluded(self):
        r=self.run_scope([broker(label='ЕВРООБЛИГАЦИЯ')]);self.assertEqual(r['isin_dispositions'],{'EUROBOND_SCOPE_REVIEW':1})
    def test_eurobond_and_plain_label(self):
        r=self.run_scope([broker(1,label='ЕВРООБЛИГАЦИЯ'),depot(2)]);self.assertEqual(r['isin_dispositions'],{'EUROBOND_SCOPE_REVIEW':1})
    def test_equity_label(self):
        r=self.run_scope([broker(label='АКЦИЯ')]);self.assertEqual(r['isin_dispositions'],{'NONBOND_SOURCE_LABEL_ONLY':1});self.assertFalse(r['write_authorized'])
    def test_inconsistent_labels(self):
        r=self.run_scope([broker(1,label='АКЦИЯ'),depot(2)]);self.assertEqual(r['isin_dispositions'],{'SOURCE_TYPE_CONFLICT_REVIEW':1})
    def test_unknown_label(self):
        r=self.run_scope([broker(label='PRIVATE UNKNOWN')]);self.assertEqual(r['isin_dispositions'],{'UNKNOWN_SOURCE_TYPE_REVIEW':1});self.assertNotIn('PRIVATE UNKNOWN',repr(summarize_security_scope(r)))
    def test_keep_review_and_multiplicity(self):
        d=broker(review=True);broker(doc=d,row=11,review=True);r=self.run_scope([d]);self.assertEqual(r['observations'],4);self.assertEqual(r['candidate_groups'],2);self.assertEqual(sum(len(g['sources']) for g in r['worklist'][0]['groups']),4);self.assertEqual(sum(r['structural_groups_by_disposition'].values()),0)
    def test_summary_private(self):
        r=summarize_security_scope(self.run_scope([broker()]));self.assertNotIn('worklist',r);self.assertNotIn('US0378331005',repr(r))
    def test_order_independent(self):
        a,b=broker(1),depot(2);self.assertEqual(self.run_scope([a,b]),self.run_scope([b,a]))
    def test_count_mismatch(self):
        a=fixture.SecurityBalanceAuditTests().run_audit([broker()]);a['observations']+=1;self.assertEqual(review_security_scope(a)['reason'],'AUDIT_OBSERVATION_COUNT_MISMATCH')
    def test_duplicate_group(self):
        a=fixture.SecurityBalanceAuditTests().run_audit([broker()]);a['audit'].append(deepcopy(a['audit'][0]));a['candidate_groups']+=1;self.assertEqual(review_security_scope(a)['reason'],'DUPLICATE_OR_EMPTY_GROUP')
    def test_modified_identity(self):
        a=fixture.SecurityBalanceAuditTests().run_audit([broker()]);a['audit'][0]['observations'][0]['identity']['date']='2026-03-01';self.assertEqual(review_security_scope(a)['reason'],'AUDIT_EVIDENCE_INVALID')
    def test_modified_status(self):
        a=fixture.SecurityBalanceAuditTests().run_audit([broker()]);a['corporate_scope_verified']=True;self.assertEqual(review_security_scope(a)['reason'],'NATIVE_SECURITY_AUDIT_REQUIRED')
    def test_blocked_audit(self):
        self.assertEqual(review_security_scope({'status':'SECURITY_BALANCE_AUDIT_BLOCKED'})['status'],'SECURITY_SCOPE_REVIEW_BLOCKED')

if __name__=='__main__': unittest.main()
