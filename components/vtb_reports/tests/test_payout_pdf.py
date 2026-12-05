import unittest
from decimal import Decimal
from msp_bonds_vtb_reports import payout_pdf as p
from msp_bonds_vtb_reports.broker_cash import Review

def row(values):
    r=['']*26
    for k,v in values.items():r[k]=v
    return r

def payment(**updates):
    d={0:'1',1:'НРД',2:'Synthetic issuer',3:'Купон/001_1',4:'31.12.2025',5:'Обл.',6:'REG/US0378331005',7:'2',8:'10.00',9:'20.00',10:'RUB',20:'20.00',21:'RUB',24:'01.01.2026',25:'TEST-DESTINATION'}
    d.update({int(k[1:]):v for k,v in updates.items()});return row(d)

def fixture():
    rows=[row({0:p.META_LABELS[0],19:'01.02.2026 10:00:00'}),row({0:'ОГРН TEST'}),row({0:'Почтовый адрес: TEST'}),row({0:'Адрес местонахождения: TEST'}),row({0:'Телефон: TEST'}),row({0:'Отчет о выплатах по ценным бумагам за период с 01.01.2026 по 31.01.2026'}),row({0:'Клиент: Synthetic'}),row({0:'Номер счета депо: TEST-001',6:'Валюта номинала: RUB'}),list(p.HEADER),payment(),row({0:'ИТОГО',9:'20.00',20:'20.00'}),row({0:'Исполнитель:',4:'Synthetic employee'})]
    return [{'page':1,'outside':'','parts':[{'cols':26,'rows':rows,'boxes':[(0,i*10,100,(i+1)*10) for i in range(len(rows))]}]},{'page':2,'outside':'М.П.','parts':[]}]

def records(f):return f[0]['parts'][0]['rows']

class PayoutTests(unittest.TestCase):
    def parse(self,f):return p.parse_pages(f,'a'*64)
    def error(self,f,code):
        with self.assertRaisesRegex(Review,'^'+code+'$'):self.parse(f)
    def test_exact(self):
        r=self.parse(fixture());self.assertEqual(r['status'],'PAYOUT_TOTALS_RECONCILED');v=r['payments'][0];self.assertEqual(v['gross_amount'],Decimal('20'));self.assertEqual(v['corporate_action_id'],'001_1');self.assertIsNone(v['payment_id']);self.assertIsNone(v['bank_tax_withheld_rub']);self.assertNotIn('credit_date',v);self.assertNotIn('destination_account',v);self.assertFalse(r['write_authorized'])
    def test_wrapped_cells(self):
        f=fixture();v=records(f)[9];v[6]='REG/US0378\n331005';v[24]='01.01.202\n6';self.assertEqual(self.parse(f)['payments'][0]['isin'],'US0378331005')
    def test_unit_rounding_review(self):
        f=fixture();records(f)[9]=payment(c8='9.999');r=self.parse(f);self.assertEqual(r['status'],'PAYOUT_TOTALS_RECONCILED_WITH_UNIT_REVIEW');self.assertEqual(r['payments'][0]['gross_amount'],Decimal('20'));self.assertEqual(r['payments'][0]['unit_product_delta'],Decimal('.002'))
    def test_unit_material(self):
        f=fixture();records(f)[9]=payment(c8='9');self.error(f,'UNIT_PRODUCT_MATERIAL_MISMATCH')
    def test_net_tax(self):
        f=fixture();records(f)[9]=payment(c11='20',c12='13',c13='2.6',c15='3',c20='17');records(f)[10][20]='17';r=self.parse(f);self.assertEqual(r['payments'][0]['bank_tax_withheld_rub'],Decimal('3'))
    def test_missing_tax(self):
        f=fixture();records(f)[9]=payment(c11='20',c20='17');self.error(f,'PAYMENT_NET_MISMATCH')
    def test_wrong_net(self):
        f=fixture();records(f)[9]=payment(c20='17');self.error(f,'PAYMENT_NET_MISMATCH')
    def test_wrong_total(self):
        f=fixture();records(f)[10][9]='21';self.error(f,'PAYMENT_TOTAL_MISMATCH')
    def test_sequence_gap(self):
        f=fixture();records(f)[9][0]='2';self.error(f,'PAYMENT_SEQUENCE_OR_MISSING_FIELD')
    def test_bad_isin(self):
        f=fixture();records(f)[9][6]='REG/US0378331006';self.error(f,'INVALID_ISIN')
    def test_unknown_header(self):
        f=fixture();records(f)[8][7]='Wrong';self.error(f,'UNKNOWN_PAYMENT_HEADERS')
    def test_currency(self):
        f=fixture();records(f)[9][21]='USD';self.error(f,'UNSUPPORTED_TAX_COMMISSION_OR_CURRENCY_LAYOUT')
    def test_unknown_agent_tax(self):
        f=fixture();records(f)[9][17]='1';self.error(f,'UNSUPPORTED_TAX_COMMISSION_OR_CURRENCY_LAYOUT')
    def test_payment_date(self):
        f=fixture();records(f)[9][24]='01.02.2026';self.error(f,'PAYMENT_OUTSIDE_PERIOD_OR_DATE_ORDER')
    def test_date_order(self):
        f=fixture();records(f)[9][4]='02.01.2026';self.error(f,'PAYMENT_OUTSIDE_PERIOD_OR_DATE_ORDER')
    def test_missing_seal(self):self.error(fixture()[:-1],'INCOMPLETE_PAYMENT_REPORT')
    def test_unknown_outside(self):
        f=fixture();f[0]['outside']='unknown';self.error(f,'UNEXPECTED_TEXT_OUTSIDE_GRID')
    def test_after_signature(self):
        f=fixture();records(f).append(payment());f[0]['parts'][0]['boxes'].append((0,120,100,130));self.error(f,'UNEXPECTED_ROW_AFTER_SIGNATURE')
    def test_missing_column(self):
        f=fixture();records(f)[9][25]='';self.error(f,'PAYMENT_SEQUENCE_OR_MISSING_FIELD')
    def test_duplicate_payment_observations_retained(self):
        f=fixture();records(f).insert(10,payment(c0='2'));f[0]['parts'][0]['boxes'].append((0,120,100,130));records(f)[11][9]=records(f)[11][20]='40';r=self.parse(f);self.assertEqual(len(r['payments']),2)
    def test_dividend(self):
        f=fixture();records(f)[9]=payment(c3='Дивиденды/123',c5='Акц.');self.assertEqual(self.parse(f)['payments'][0]['payment_type'],'DIVIDEND')
    def test_redemption_not_assumed_full(self):
        f=fixture();records(f)[9]=payment(c3='ПогашениеЦБ/123');self.assertEqual(self.parse(f)['payments'][0]['payment_type'],'REDEMPTION_REPORTED')
    def test_bad_bytes(self):
        r=p.parse_payout_pdf(b'bad');self.assertEqual(r['status'],'NEEDS_REVIEW');self.assertEqual(r['payments'],[]);self.assertFalse(r['write_authorized'])

if __name__=='__main__':unittest.main()
