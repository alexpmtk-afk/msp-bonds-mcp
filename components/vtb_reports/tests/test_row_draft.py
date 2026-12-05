import unittest
from decimal import Decimal as D
from hashlib import sha256
from unittest.mock import patch
from msp_bonds_vtb_reports import row_draft as p
DATA=b'synthetic document'; SHA=sha256(DATA).hexdigest()
META=dict(broker_agreement='TEST-AGREEMENT',broker_subaccount='TEST-SUB',period_start='2026-01-01',period_end='2026-01-31',source_sha256=SHA,write_authorized=False)

def ok(status,**kw):return dict(META,status=status,**kw)
def cash():return ok('CASH_SECTIONS_RECONCILED',balances=[dict(currency='RUR',outgoing_total=D('10'),planned_total=D('11'),source_row=1)],movements=[dict(date='2026-01-01',currency='RUR',operation_type='TEST',amount=D('1.000000000001'),comment=None,source_row=2,market='TEST-MARKET')])
def securities():return ok('SECURITIES_QUANTITIES_RECONCILED',balances=[dict(isin='TEST',outgoing=D('3'),planned=D('4'),source_row=3)],movements=[dict(isin='TEST',date='2026-01-01',operation_type='TEST',quantity=D('2'),comment=None,source_row=4)])
def trade():return dict(broker_trade_id='B001',order_id='001',isin='TEST',trade_time='2026-01-01 01:02:03',side='Покупка',quantity=D('1'),price=D('100'),price_currency='RUR',settlement_currency='RUR',accrued=D('1'),planned_delivery='2026-01-02',planned_payment='2026-01-02',amount_including_accrued=D('101'),trade_fee=D('1'),settlement_fee=None,source_observations=[dict(section='CONCLUDED',row=5),dict(section='COMPLETED',row=6)])
class DraftTests(unittest.TestCase):
    def broker(self,c=None,s=None,t=None):
        with patch.object(p,'parse_broker_cash',return_value=c or cash()),patch.object(p,'parse_broker_securities',return_value=s or securities()),patch.object(p,'parse_broker_trades',return_value=t or ok('TRADE_OBSERVATIONS_RECONCILED',trades=[trade()])):return p.draft_document('broker',DATA)
    def test_broker_mapping(self):
        r=self.broker();self.assertEqual(r['status'],'DRAFT_REVIEW_ONLY');self.assertEqual(r['counts'],{'Остатки денег':2,'Движение денег':1,'Остатки бумаг':2,'Движение бумаг':1,'Сделки':1,'Счета':1});self.assertTrue(all(x['cells']['Ключ записи'] is None for x in r['rows']));self.assertFalse(r['import_ready'])
    def test_actual_vs_planned(self):
        rows=self.broker()['rows'];t=next(x for x in rows if x['table']=='Сделки');self.assertIsNone(t['cells']['Дата расчётов']);self.assertIsNone(t['cells']['Сумма расчёта']);self.assertIsNone(t['cells']['Комиссия']);self.assertEqual(t['evidence']['planned_payment'],'2026-01-02');self.assertEqual(t['cells']['ID поручения'],'001')
    def test_raw_money_not_rounded(self):
        x=next(x for x in self.broker()['rows'] if x['table']=='Движение денег');self.assertEqual(x['cells']['Сумма со знаком'],D('1.000000000001'));self.assertIsNone(x['cells']['ID операции']);self.assertEqual(x['evidence']['market'],'TEST-MARKET')
    def test_review_section_retained(self):
        c=cash();c['status']='CASH_RECONCILED_AT_CENT_WITH_RAW_REVIEW';r=self.broker(c=c);self.assertEqual(r['counts']['Движение денег'],1);self.assertIn('cash:SOURCE_SECTION_REVIEW',r['issues'])
    def test_informational_cash_stays_out_of_rows(self):
        c=cash();c['informational_movements']=[dict(c['movements'][0],source_row=9,cash_effect='INFORMATIONAL_NOT_SEPARATE_CASH_POSTING')];r=self.broker(c=c)
        self.assertEqual(r['counts']['Движение денег'],1);self.assertEqual(len(r['informational_evidence']),1);self.assertEqual(p.summarize_drafts([r],p.SCHEMA)['informational_observations'],1)
    def test_rejected_section_no_rows(self):
        r=self.broker(c=dict(status='NEEDS_REVIEW',write_authorized=False));self.assertNotIn('Движение денег',r['counts']);self.assertIn('cash:SECTION_BLOCKED',r['issues'])
    def test_identity_conflict(self):
        s=securities();s['broker_subaccount']='OTHER';self.assertEqual(self.broker(s=s)['reason'],'INCONSISTENT_NATIVE_ACCOUNT_OR_PERIOD')
    def test_duplicate_occurrence_blocked(self):
        c=cash();c['movements']*=2;self.assertEqual(self.broker(c=c)['reason'],'DUPLICATE_SOURCE_OCCURRENCE')
    def test_equal_values_distinct_coordinates_preserved(self):
        c=cash();c['movements'].append(dict(c['movements'][0],source_row=8));self.assertEqual(self.broker(c=c)['counts']['Движение денег'],2)
    def test_depot_nominal_not_assumed_current(self):
        x=dict(isin='TEST',section='TEST',storage='STORAGE',quantity=D('1'),instrument_type='Облигации',broker_code='001',name='TEST',issuer='TEST',registration='REG',currency='RUB',nominal=D('1000'),source_row=1)
        with patch.object(p,'parse_depot_statement',return_value=dict(status='PARSED_RECONCILED',source_sha256=SHA,write_authorized=False,depot_account='TEST',as_of_date='2026-01-31',positions=[x,dict(x,instrument_type='Акции',source_row=2)])):r=p.draft_document('depot',DATA)
        self.assertEqual(r['counts']['Облигации'],1);self.assertEqual(r['counts']['Остатки бумаг'],2);v=next(x for x in r['rows'] if x['table']=='Облигации');self.assertIsNone(v['cells']['Номинал']);self.assertEqual(v['evidence']['nominal'],D('1000'))
    def test_payout_not_credit(self):
        x=dict(corporate_action_id='001',isin='TEST',payment_type='COUPON',payment_date='2026-01-01',quantity=D('2'),gross_currency='RUB',gross_amount=D('20'),bank_tax_withheld_rub=None,paid_amount=D('20'),source_page=1,source_table=1,source_row=1)
        with patch.object(p,'parse_payout_pdf',return_value=dict(status='PAYOUT_TOTALS_RECONCILED',source_sha256=SHA,write_authorized=False,depot_account='TEST',period_start='2026-01-01',period_end='2026-01-31',payments=[x])):r=p.draft_document('payout',DATA)
        v=next(x for x in r['rows'] if x['table']=='Выплаты');self.assertIsNone(v['cells']['Сумма зачисления']);self.assertIsNone(v['cells']['Дата зачисления']);self.assertIsNone(v['cells']['Налог']);self.assertEqual(v['evidence']['paid_amount'],D('20'))
    def test_summary_no_financial_values(self):
        r=p.summarize_drafts([self.broker()],p.SCHEMA);self.assertEqual(r['total_rows'],8);self.assertEqual(r['business_records_approved'],0);self.assertNotIn('TEST-AGREEMENT',repr(r));self.assertFalse(r['write_authorized'])
    def test_summary_rejects_schema_change(self):
        self.assertEqual(p.summarize_drafts([self.broker()],dict(p.SCHEMA,**{'Сделки':('wrong',)}))['reason'],'SCHEMA_MISMATCH')
    def test_summary_rejects_existing_business_key(self):
        r=self.broker();r['rows'][0]['cells']['Ключ записи']='guessed';self.assertEqual(p.summarize_drafts([r],p.SCHEMA)['reason'],'INVALID_DRAFT_ROW')
    def test_summary_rejects_duplicate_document(self):
        r=self.broker();self.assertEqual(p.summarize_drafts([r,r],p.SCHEMA)['reason'],'DUPLICATE_DOCUMENT_DRAFT')
    def test_wrong_digest(self):
        c=cash();c['source_sha256']='bad';self.assertEqual(self.broker(c=c)['reason'],'PARSER_CONTRACT')
if __name__=='__main__':unittest.main()
