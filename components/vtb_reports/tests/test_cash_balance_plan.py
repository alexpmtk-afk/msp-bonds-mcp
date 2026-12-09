import unittest
from copy import deepcopy
from decimal import Decimal as D
from msp_bonds_vtb_reports.cash_balance_plan import plan_cash_balances,summarize_cash_plan,HEADER,KINDS,SCOPE,MARKETS
from msp_bonds_vtb_reports.native_account_plan import plan_native_accounts,HEADER as ACCOUNT_HEADER,BROKER,DEPOT
from msp_bonds_vtb_reports.row_draft import _draft
from test_native_account_plan import draft


def cash_doc(n=1, ids=('TEST-001','001'), amount=D('10.25'), planned=D('8.50'), day='2026-01-31', review=False, currency='RUB', components=None):
    doc=draft(n, ids=ids); meta=doc['rows'][0]; meta['evidence']['period']=('2026-01-01',day)
    incoming=dict(zip(MARKETS,[D('0')]*3)); outgoing=dict(zip(MARKETS,components or [amount,D('0'),D('0')]))
    e={'currency':currency,'incoming_by_market':incoming,'incoming_total':D('0'),'change':amount,'outgoing_by_market':outgoing,'outgoing_total':amount,'planned_total':planned,'source_row':15}
    for kind, field in KINDS.items():
        doc['rows'].append(_draft('Остатки денег','cash',doc['source_sha256'],(BROKER,*ids),'row=15',field,{'Валюта':currency,'Дата и время среза':day,'Вид остатка':kind,'Сумма':e[field],'Дата актуальности':day},e,{'SOURCE_SECTION_REVIEW'} if review else ()))
    return doc


def accounts(docs):
    p=plan_native_accounts(docs,header=ACCOUNT_HEADER,existing_rows=[],snapshot_complete=True)
    return [list(x['cells'].values()) for x in p['proposals']]


def stored(plan):
    rows=[]
    for x in plan['proposals']:
        c=x['cells'].copy(); c['Дата импорта']='2026-02-01'; c['Статус проверки']='REPORTED_DATE_ONLY_VERIFIED'; c['Сумма']=float(c['Сумма']); rows.append(list(c.values()))
    return rows


class CashBalancePlanTests(unittest.TestCase):
    def plan(self, docs, cash_rows=(), **kw):
        return plan_cash_balances(docs, account_header=kw.pop('account_header',ACCOUNT_HEADER), account_rows=kw.pop('account_rows',accounts(docs)), cash_header=kw.pop('cash_header',HEADER), cash_rows=cash_rows, snapshots_complete=kw.pop('snapshots_complete',True),**kw)
    def test_exact_native_scope_and_date(self):
        p=self.plan([cash_doc()]);self.assertEqual(p['decisions'],{'ADD':2}); c=[x['cells'] for x in p['proposals']];self.assertEqual(len({x['Ключ записи'] for x in c}),2);self.assertEqual({x['Сумма'] for x in c},{'10.25','8.5'});self.assertTrue(all(x['Раздел учёта']==SCOPE and x['Дата и время среза']=='2026-01-31' for x in c));self.assertFalse(p['write_authorized']);self.assertFalse(p['import_ready']);self.assertEqual(p['other_observations_review'],{'Движение денег':1})
    def test_repeat_and_partial(self):
        d=[cash_doc()];p=self.plan(d);s=stored(p);self.assertEqual(self.plan(d,s)['decisions'],{'MATCH':2});self.assertEqual(self.plan(d,s[:1])['decisions'],{'MATCH':1,'ADD':1})
    def test_same_account_different_dates(self):
        self.assertEqual(self.plan([cash_doc(1),cash_doc(2,day='2026-02-01')])['decisions'],{'ADD':4})
    def test_same_date_different_accounts(self):
        self.assertEqual(self.plan([cash_doc(1),cash_doc(2,ids=('TEST-001','002'))])['decisions'],{'ADD':4})
    def test_same_date_different_currency(self):
        self.assertEqual(self.plan([cash_doc(1),cash_doc(2,currency='USD')])['decisions'],{'ADD':4})
    def test_same_snapshot_cross_document(self):
        p=self.plan([cash_doc(1),cash_doc(2)]);self.assertEqual(p['decisions'],{'ADD':2,'MATCH':2});self.assertTrue(all(len(x['source_observations'])==2 for x in p['proposals']))
    def test_outgoing_conflict_not_planned(self):
        p=self.plan([cash_doc(1),cash_doc(2,amount=D('11.25'))]);self.assertEqual(p['decisions'],{'ADD':1,'MATCH':1});self.assertEqual(p['review_reasons'],{'SNAPSHOT_VALUE_OR_SCOPE_CONFLICT':2})
    def test_outgoing_market_conflict(self):
        p=self.plan([cash_doc(1),cash_doc(2,components=[D('0'),D('10.25'),D('0')])]);self.assertEqual(p['review_reasons'],{'SNAPSHOT_VALUE_OR_SCOPE_CONFLICT':2})
    def test_review_blocks_whole_group(self):
        p=self.plan([cash_doc(1),cash_doc(2,review=True)]);self.assertEqual(p['proposals'],[]);self.assertEqual(p['review_reasons'],{'SOURCE_SECTION_REVIEW':4})
    def test_same_document_multiplicity(self):
        d=cash_doc();x=deepcopy(d['rows'][2]);x['evidence']['source_row']=16;x['cells']['Источник в отчёте']='cash:row=16:outgoing_total';from msp_bonds_vtb_reports.record_reconciliation import payload_hash;x['observation_id']=payload_hash({'document':d['source_sha256'],'table':'Остатки денег','locator':x['cells']['Источник в отчёте']});d['rows'].append(x);p=self.plan([d]);self.assertEqual(p['review_reasons'],{'SAME_DOCUMENT_MULTIPLICITY':2})
    def test_no_native_account(self):
        self.assertEqual(self.plan([cash_doc()],account_rows=[])['reason'],'NATIVE_ACCOUNT_MATCH_REQUIRED')
    def test_bad_snapshot_header(self):
        self.assertEqual(self.plan([cash_doc()],cash_header=['other'])['status'],'CASH_BALANCE_PLAN_BLOCKED')
    def test_incomplete_snapshot(self):
        self.assertEqual(self.plan([cash_doc()],snapshots_complete=False)['status'],'CASH_BALANCE_PLAN_BLOCKED')
    def test_bad_source_projection(self):
        d=cash_doc();d['rows'][2]['cells']['Сумма']=D('11');self.assertEqual(self.plan([d])['status'],'CASH_BALANCE_PLAN_BLOCKED')
    def test_bad_evidence_arithmetic(self):
        d=cash_doc();d['rows'][2]['evidence']['change']=D('11');self.assertEqual(self.plan([d])['reason'],'CASH_BALANCE_ARITHMETIC_MISMATCH')
    def test_existing_tampered(self):
        d=[cash_doc()];s=stored(self.plan(d));s[0][7]=11;self.assertEqual(self.plan(d,s)['status'],'CASH_BALANCE_PLAN_BLOCKED')
    def test_duplicate_existing(self):
        d=[cash_doc()];s=stored(self.plan(d));self.assertEqual(self.plan(d,s+s)['status'],'CASH_BALANCE_PLAN_BLOCKED')
    def test_changed_existing_value_not_overwritten(self):
        a=[cash_doc()];s=stored(self.plan(a));p=self.plan([cash_doc(amount=D('11.25'))],s);self.assertEqual(p['decisions'],{'CONFLICT':1,'MATCH':1});self.assertEqual(p['proposals'],[])
    def test_stale_key_not_ignored(self):
        a=[cash_doc()];s=stored(self.plan(a));self.assertEqual(self.plan([cash_doc(day='2026-02-01')],s)['reason'],'CASH_EXISTING_KEY_OUTSIDE_VERIFIED_ARCHIVE')
    def test_zero_and_negative_exact(self):
        p=self.plan([cash_doc(amount=D('-0.0100'),planned=D('-0'))]);self.assertEqual({x['cells']['Сумма'] for x in p['proposals']},{'-0.01','0'})
    def test_precision_review(self):
        p=self.plan([cash_doc(amount=D('123456789012345.6'))]);self.assertEqual(p['review_reasons'],{'SHEETS_NUMERIC_PRECISION_REVIEW':1});self.assertEqual(p['decisions'],{'ADD':1})
    def test_text_amount_in_existing_row_blocked(self):
        d=[cash_doc()];s=stored(self.plan(d));s[0][7]=str(s[0][7]);self.assertEqual(self.plan(d,s)['status'],'CASH_BALANCE_PLAN_BLOCKED')
    def test_existing_provenance_tampered(self):
        d=[cash_doc()];s=stored(self.plan(d));s[0][9]='a'*64;self.assertEqual(self.plan(d,s)['reason'],'CASH_EXISTING_PROVENANCE_UNVERIFIED')
    def test_aggregate_private(self):
        p=summarize_cash_plan(self.plan([cash_doc()]));self.assertNotIn('TEST-001',repr(p));self.assertNotIn('proposals',p);self.assertNotIn('review',p)
    def test_order_independent(self):
        a,b=cash_doc(1),cash_doc(2);self.assertEqual(self.plan([a,b]),self.plan([b,a]))

if __name__=='__main__':unittest.main()
