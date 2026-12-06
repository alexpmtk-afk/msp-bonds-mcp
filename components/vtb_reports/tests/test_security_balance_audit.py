import unittest
from decimal import Decimal as D
from copy import deepcopy
from msp_bonds_vtb_reports.row_draft import _draft
from msp_bonds_vtb_reports.native_account_plan import BROKER,DEPOT,HEADER
from msp_bonds_vtb_reports.security_balance_audit import audit_security_balances,summarize_security_balance_audit,TABLE
from test_native_account_plan import draft
from test_cash_balance_plan import accounts

ISIN='US0378331005'

def broker(n=1, ids=('TEST','01'), day='2026-01-31', qty=D('2'), venue='TEST-VENUE', review=False, label='ОБЛИГАЦИЯ', name='TEST BOND', row=10, doc=None):
    if doc is None:doc=draft(n,BROKER,ids)
    doc['rows'][0]['evidence']['period']=('2026-01-01',day)
    e={'isin':ISIN,'instrument_type':label,'venue':venue,'source_instrument':name+', '+ISIN,'incoming':D('0'),'change':qty,'outgoing':qty,'planned':qty,'source_row':row}
    for kind,field in [('Исходящий','outgoing'),('Плановый исходящий','planned')]:
        doc['rows'].append(_draft(TABLE,'securities',doc['source_sha256'],(BROKER,*ids),f'row={row}',field,{'ISIN':ISIN,'Дата и время среза':day,'Дата актуальности':day,'Вид остатка':kind,'Количество':qty},e,('SOURCE_SECTION_REVIEW',) if review else ()))
    return doc


def depot(n=1, storage='STORE A', section='SECTION A', doc=None, row=10):
    ids=('TEST-DEPOT',);day='2026-01-31'
    if doc is None:doc=draft(n,DEPOT,ids)
    doc['rows'][0]['evidence']['period']=(None,day)
    e={'isin':ISIN,'section':section,'storage':storage,'quantity':D('2'),'instrument_type':'Облигации','broker_code':'TEST','name':'TEST BOND','issuer':'TEST ISSUER','registration':'TEST REG','nominal':D('1000'),'currency':'RUB','source_row':row}
    doc['rows'].append(_draft(TABLE,'depot',doc['source_sha256'],(DEPOT,*ids),f'row={row}','depot_balance',{'ISIN':ISIN,'Дата и время среза':day,'Дата актуальности':day,'Раздел учёта':section,'Вид остатка':'На конец операционного дня','Количество':e['quantity']},e,()))
    return doc

class SecurityBalanceAuditTests(unittest.TestCase):
    def run_audit(self,docs,**kw):
        return audit_security_balances(docs,account_header=kw.pop('account_header',HEADER),account_rows=kw.pop('account_rows',accounts(docs)),snapshots_complete=kw.pop('snapshots_complete',True),**kw)
    def test_exact_native_and_separate_kinds(self):
        p=self.run_audit([broker()]);self.assertEqual(p['candidate_groups'],2);self.assertEqual(p['observation_dispositions'],{'SOURCE_NATIVE_GROUP_ONLY':2});self.assertFalse(p['corporate_scope_verified']);self.assertFalse(p['write_authorized']);self.assertEqual(p['business_keys_approved'],0)
    def test_separate_native_namespaces(self):
        p=self.run_audit([broker(1),depot(2)]);self.assertEqual(p['candidate_groups'],3);self.assertEqual(p['unique_isins'],1)
    def test_broker_venue(self):
        self.assertEqual(self.run_audit([broker(1),broker(2,venue='OTHER')])['candidate_groups'],4)
    def test_depot_storage(self):
        self.assertEqual(self.run_audit([depot(1),depot(2,storage='STORE B')])['candidate_groups'],2)
    def test_depot_section(self):
        self.assertEqual(self.run_audit([depot(1),depot(2,section='SECTION B')])['candidate_groups'],2)
    def test_same_document_multiplicity(self):
        d=broker();broker(doc=d,row=11);p=self.run_audit([d]);self.assertEqual(p['observation_dispositions'],{'SAME_DOCUMENT_MULTIPLICITY':4});self.assertEqual(sum(len(x['observations']) for x in p['audit']),4)
    def test_exact_overlap_keeps_sources(self):
        p=self.run_audit([broker(1),broker(2)]);self.assertEqual(p['candidate_groups'],2);self.assertEqual(p['group_counts']['exact_cross_document_groups'],2);self.assertTrue(all(len(x['observations'])==2 for x in p['audit']))
    def test_conflicting_quantity(self):
        p=self.run_audit([broker(1),broker(2,qty=D('3'))]);self.assertEqual(p['observation_dispositions'],{'SNAPSHOT_VALUE_OR_ATTRIBUTES_CONFLICT':4})
    def test_label_change_not_collapsed(self):
        p=self.run_audit([broker(1),broker(2,name='NEW LABEL')]);self.assertEqual(p['observation_dispositions'],{'SNAPSHOT_VALUE_OR_ATTRIBUTES_CONFLICT':4})
    def test_source_review_holds_group(self):
        p=self.run_audit([broker(1),broker(2,review=True)]);self.assertEqual(p['observation_dispositions'],{'SOURCE_SECTION_REVIEW':4})
    def test_unknown_type_private(self):
        p=self.run_audit([broker(label='UNEXPECTED PRIVATE LABEL')]);self.assertEqual(p['observation_dispositions'],{'UNRECOGNIZED_SOURCE_TYPE':2});self.assertNotIn('UNEXPECTED PRIVATE LABEL',repr(summarize_security_balance_audit(p)))
    def test_precision(self):
        p=self.run_audit([broker(qty=D('123456789012345.6'))]);self.assertEqual(p['observation_dispositions'],{'NUMERIC_PRECISION_REVIEW':2})
    def test_separate_accounts(self):
        p=self.run_audit([broker(1),broker(2,ids=('TEST','02'))]);self.assertEqual(p['candidate_groups'],4)
    def test_dates(self):
        p=self.run_audit([broker(1),broker(2,day='2026-02-01')]);self.assertEqual(p['candidate_groups'],4)
    def test_missing_account(self):
        self.assertEqual(self.run_audit([broker()],account_rows=[])['reason'],'NATIVE_ACCOUNT_MATCH_REQUIRED')
    def test_bad_account_hash(self):
        d=[broker()];a=accounts(d);a[0][1]='a'*64;self.assertEqual(self.run_audit(d,account_rows=a)['reason'],'NATIVE_ACCOUNT_MATCH_REQUIRED')
    def test_no_snapshot(self):
        self.assertEqual(self.run_audit([broker()],snapshots_complete=False)['reason'],'COMPLETE_ACCOUNT_SNAPSHOT_REQUIRED')
    def test_quantity_projection(self):
        d=broker();d['rows'][-1]['cells']['Количество']=D('3');self.assertEqual(self.run_audit([d])['status'],'SECURITY_BALANCE_AUDIT_BLOCKED')
    def test_arithmetic(self):
        d=broker();d['rows'][-1]['evidence']['incoming']=D('3');self.assertEqual(self.run_audit([d])['status'],'SECURITY_BALANCE_AUDIT_BLOCKED')
    def test_bad_isin(self):
        d=broker();d['rows'][-1]['evidence']['isin']='US0378331006';d['rows'][-1]['cells']['ISIN']='US0378331006';self.assertEqual(self.run_audit([d])['status'],'SECURITY_BALANCE_AUDIT_BLOCKED')
    def test_source_reference(self):
        d=broker();d['rows'][-1]['observation_id']='a'*64;self.assertEqual(self.run_audit([d])['status'],'SECURITY_BALANCE_AUDIT_BLOCKED')
    def test_absence_not_zero(self):
        p=self.run_audit([draft(1)]);self.assertEqual(p['observations'],0);self.assertEqual(p['coverage'],{'DOCUMENT_WITHOUT_SECURITY_SNAPSHOT':1})
    def test_depot_negative(self):
        d=depot();d['rows'][-1]['evidence']['quantity']=D('-1');d['rows'][-1]['cells']['Количество']=D('-1');self.assertEqual(self.run_audit([d])['status'],'SECURITY_BALANCE_AUDIT_BLOCKED')
    def test_summary_private(self):
        s=summarize_security_balance_audit(self.run_audit([broker()]));self.assertNotIn('audit',s);self.assertNotIn(ISIN,repr(s));self.assertNotIn('TEST-VENUE',repr(s));self.assertNotIn('TEST BOND',repr(s))
    def test_deterministic(self):
        a,b=broker(1),depot(2);self.assertEqual(self.run_audit([a,b]),self.run_audit([b,a]))

if __name__=='__main__':unittest.main()
