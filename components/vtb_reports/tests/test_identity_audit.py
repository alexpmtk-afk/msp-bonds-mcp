import unittest
from decimal import Decimal as D
from msp_bonds_vtb_reports.row_draft import _draft
from msp_bonds_vtb_reports.identity_audit import audit_identities
from test_native_account_plan import draft, BROKER

def cash(n,amount='1',count=1):
 d=draft(n);digest=d['source_sha256'];ns=(BROKER,'TEST-001','001');d['rows']=d['rows'][:1]
 for i in range(count):
  e=dict(date='2026-01-01',amount=D(amount),currency='RUR',market='TEST',operation_type='TEST',comment=None,operation_id=None,source_row=i+1)
  d['rows'].append(_draft('Движение денег','cash',digest,ns,f'row={i+1}','movement',{'Сумма со знаком':D(amount)},e,{'MISSING_OPERATION_ID'}))
 return d

def trade(n,amount='1',account='TEST-001'):
 d=draft(n,ids=(account,'001'));digest=d['source_sha256'];ns=(BROKER,account,'001');d['rows']=d['rows'][:1]
 e=dict(broker_trade_id='B001',quantity=D(amount),venue='TEST',source_observations=[dict(section='CONCLUDED',row=1)],reported_states=['CONCLUDED'])
 d['rows'].append(_draft('Сделки','ordinary_trades',digest,ns,'CONCLUDED:row=1','trade',{'ID сделки':'B001'},e,{'TRADE_ID_SCOPE_NOT_PROVEN'}));return d

class IdentityTests(unittest.TestCase):
 def test_no_id_keeps_multiplicity(self):
  r=audit_identities([cash(1,count=2),cash(2)]);s=r['tables']['Движение денег'];self.assertEqual(s['observations'],3);self.assertEqual(s['same_document_multiplicity_groups'],1);self.assertEqual(s['no_broker_id_observations'],3);self.assertEqual(s['max_observed_multiplicity_sum'],2);self.assertFalse(r['import_ready'])
 def test_exact_trade_group(self):
  s=audit_identities([trade(1),trade(2)])['tables']['Сделки'];self.assertEqual(s['exact_cross_document_groups'],1);self.assertEqual(s['additional_equal_observations'],1)
 def test_trade_variant(self):
  s=audit_identities([trade(1),trade(2,'2')])['tables']['Сделки'];self.assertEqual(s['payload_variant_groups'],1);self.assertNotIn('exact_cross_document_groups',s)
 def test_other_scope_not_merged(self):
  a,b=trade(1),trade(2,account='OTHER');s=audit_identities([a,b])['tables']['Сделки'];self.assertEqual(s['candidate_groups'],2)
 def test_mismatched_scope_blocked(self):
  a=trade(1);a['rows'][1]['native_account']=('OTHER','001');self.assertEqual(audit_identities([a])['reason'],'DOCUMENT_ACCOUNT_MISMATCH')
 def test_duplicate_doc_blocked(self):self.assertEqual(audit_identities([trade(1),trade(1)])['status'],'IDENTITY_AUDIT_BLOCKED')
 def test_summary_private(self):
  r=audit_identities([trade(1)]);self.assertNotIn('TEST-001',repr(r));self.assertNotIn('B001',repr(r));self.assertEqual(r['business_keys_approved'],0)
if __name__=='__main__':unittest.main()
