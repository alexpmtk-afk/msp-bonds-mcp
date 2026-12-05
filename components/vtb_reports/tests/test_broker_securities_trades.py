import unittest
from decimal import Decimal
from datetime import date
from msp_bonds_vtb_reports import broker_securities as s, broker_trades as t
from msp_bonds_vtb_reports.broker_cash import Review

DAY=str((date(2026,1,1)-date(1899,12,30)).days)
LABEL='Synthetic security, REG, US0378331005'
LABEL2='Another synthetic security, REG2, US5949181045'
NOTICE=s.FOOTER+' '+s.MOVEMENT+', '+', '.join(t.TITLES)+'.'

def row(values,cols=None):
    return {c:v for c,v in zip(cols or range(2,len(values)+2),values) if v is not None}

def rows(entries):
    return [(i,r,dates) for i,(r,dates) in enumerate(entries,1)]

def entry(values,cols=None,dates=()):return row(values,cols),set(dates)

def prefix():
    return [entry(['Отчет Банка ВТБ (ПАО) за период с 01.01.2026 по 31.01.2026 о сделках, операциях и состоянии счетов Клиента в рамках Регламента оказания услуг на финансовых рынках']),entry(['№ и дата Соглашения','TEST-001']),entry(['№ субсчета:','TEST-SUB']),entry([s.BALANCE])]

BC=tuple(range(2,32,2));MC=tuple(range(2,14,2));TC=tuple(range(2,46,2))
def security(label=LABEL,venue='TEST-VENUE',incoming='1',change='2',outgoing='3',planned='4'):
    return entry([label,venue,incoming,change,outgoing,planned,'RUR','100','1000','0',None,None,'3000','3000','4000'],BC)

def move(label=LABEL,venue='TEST-VENUE',amount='2',day=DAY,styled=True):
    return entry([label,venue,day,amount,'Покупка','Synthetic movement'],MC,[MC[2]] if styled else [])

def sec_fixture():
    return prefix()+[entry(s.BALANCE_HEADER,BC),entry(['ОБЛИГАЦИЯ']),security(),({BC[0]:'ИТОГО:',BC[-2]:'3000',BC[-1]:'4000'},set()),entry([s.MOVEMENT]),entry(s.MOVEMENT_HEADER,MC),move(),entry([NOTICE])]

def trade(**kw):
    v=['Synthetic security, REG, US0378331005',DAY+'.123456789','Покупка','2','RUR','100.1','RUR','2010.2','8.2','0.1','0.2',DAY,DAY,'00001','B00000000001','00002',None,'Synthetic counterparty',None,'TEST-VENUE',None,None]
    for k,val in kw.items():v[t.FIELDS.index(k)]=val
    return entry(v,TC,[TC[1],TC[11],TC[12]])

def trade_fixture():
    return prefix()+[entry([list(t.TITLES)[0]]),entry(t.HEADER,TC),trade(),entry([list(t.TITLES)[1]]),entry(t.HEADER,TC),trade(),entry([NOTICE])]

class SecuritiesTests(unittest.TestCase):
    def parse(self,f):return s.parse_rows(rows(f),'a'*64)
    def error(self,f,code):
        with self.assertRaisesRegex(Review,'^'+code+'$'):self.parse(f)
    def test_exact(self):
        r=self.parse(sec_fixture());self.assertEqual(r['status'],'SECURITIES_QUANTITIES_RECONCILED');self.assertEqual(r['balances'][0]['planned'],Decimal('4'));self.assertEqual(r['movements'][0]['quantity'],Decimal('2'));self.assertIsNone(r['movements'][0]['operation_id']);self.assertFalse(r['write_authorized'])
    def test_balance_mismatch(self):
        f=sec_fixture();f[6]=security(outgoing='4');self.error(f,'BALANCE_QUANTITY_MISMATCH')
    def test_movement_mismatch(self):
        f=sec_fixture();f[-2]=move(amount='3');self.error(f,'MOVEMENT_QUANTITY_MISMATCH')
    def test_missing_balance(self):
        f=sec_fixture();f[-2]=move(label=LABEL2);self.error(f,'MOVEMENT_WITHOUT_BALANCE')
    def test_missing_balance_zero_net_preserved(self):
        f=sec_fixture();f[-2:-1]=[move(),move(label=LABEL2,amount='3'),move(label=LABEL2,amount='-3')]
        r=self.parse(f);self.assertEqual(r['status'],'SECURITIES_QUANTITIES_RECONCILED_WITH_SCOPE_REVIEW');self.assertEqual(r['zero_net_groups'],1);self.assertEqual(len(r['balances']),1);self.assertEqual(len(r['movements']),3);self.assertIsNone(r['movements'][1]['instrument_type']);self.assertFalse(r['write_authorized'])
    def test_missing_balance_nonzero_group_blocked(self):
        f=sec_fixture();f[-2:-1]=[move(),move(label=LABEL2,amount='3'),move(label=LABEL2,amount='-2')];self.error(f,'MOVEMENT_WITHOUT_BALANCE')
    def test_missing_balance_zero_only_blocked(self):
        f=sec_fixture();f[-2:-1]=[move(),move(label=LABEL2,amount='0')];self.error(f,'MOVEMENT_WITHOUT_BALANCE')
    def test_missing_balance_different_labels_blocked(self):
        f=sec_fixture();f[-2:-1]=[move(),move(label=LABEL2,amount='3'),move(label='Other '+LABEL2,amount='-3')];self.error(f,'MOVEMENT_WITHOUT_BALANCE')
    def conversion_fixture(self):
        f=sec_fixture();f[6]=security(incoming='100',change='-100',outgoing='0',planned='0');f.insert(7,security(label='New '+LABEL,incoming='0',change='2',outgoing='2',planned='2'))
        old=move(amount='-100');new=move(label='New '+LABEL,amount='2');old[0][MC[4]]=new[0][MC[4]]='Конвертация ЦБ';f[-2:-1]=[old,new];return f
    def test_conversion_preserves_two_labels(self):
        r=self.parse(self.conversion_fixture());self.assertEqual(r['conversion_groups'],1);self.assertEqual(len(r['balances']),2);self.assertEqual([x['outgoing'] for x in r['balances']],[Decimal('0'),Decimal('2')]);self.assertEqual(r['status'],'SECURITIES_QUANTITIES_RECONCILED_WITH_SCOPE_REVIEW');self.assertFalse(r['write_authorized'])
    def test_conversion_requires_operation_type(self):
        f=self.conversion_fixture();f[-2][0][MC[4]]='Покупка';self.error(f,'DUPLICATE_BALANCE_KEY')
    def test_conversion_requires_exact_label(self):
        f=self.conversion_fixture();f[-2][0][MC[0]]='Unknown '+LABEL;self.error(f,'DUPLICATE_BALANCE_KEY')
    def test_conversion_requires_exact_movement_quantity(self):
        f=self.conversion_fixture();f[-2][0][MC[3]]='3';self.error(f,'MOVEMENT_QUANTITY_MISMATCH')
    def test_duplicate_balance(self):
        f=sec_fixture();f.insert(7,security());self.error(f,'DUPLICATE_BALANCE_KEY')
    def test_unknown_header(self):
        f=sec_fixture();f[4][0][BC[3]]='Wrong';self.error(f,'UNKNOWN_HEADER')
    def test_bad_isin(self):
        f=sec_fixture();f[6]=security(label=LABEL[:-1]+'6');self.error(f,'INVALID_ISIN')
    def test_date_style(self):
        f=sec_fixture();f[-2]=move(styled=False);self.error(f,'UNKNOWN_MOVEMENT_ROW')
    def test_outside_period(self):
        f=sec_fixture();f[-2]=move(day=str(int(DAY)-1));self.error(f,'MOVEMENT_OUTSIDE_PERIOD')
    def test_duplicate_movement_retained(self):
        f=sec_fixture();f[-2:-1]=[move(amount='1'),move(amount='1')];r=self.parse(f);self.assertEqual(len(r['movements']),2)
    def test_no_movement_notice(self):
        f=sec_fixture()[:8]+[entry([NOTICE])];f[6]=security(change='0',outgoing='1');r=self.parse(f);self.assertEqual(r['movement_status'],'NOT_REPORTED_ZERO_NET_CHANGE')
    def test_no_movement_nonzero(self):self.error(sec_fixture()[:8]+[entry([NOTICE])],'MISSING_MOVEMENT_WITH_CHANGE')
    def test_no_movement_no_notice(self):self.error(sec_fixture()[:8],'MISSING_MOVEMENT_COVERAGE_NOTICE')
    def test_orphan_header(self):
        f=sec_fixture()[:8]+[entry(s.MOVEMENT_HEADER,MC),entry([NOTICE])];f[6]=security(change='0',outgoing='1');self.error(f,'UNKNOWN_ROW_AFTER_BALANCES')
    def test_non_bond_preserved(self):
        f=sec_fixture();f[5]=entry(['АКЦИЯ']);r=self.parse(f);self.assertEqual(r['balances'][0]['instrument_type'],'АКЦИЯ')
    def test_missing_total(self):
        f=sec_fixture();del f[7];self.error(f,'UNKNOWN_BALANCE_ROW')
    def test_truncated(self):self.error(sec_fixture()[:-1],'MISSING_MOVEMENT_END')
    def test_bad_bytes(self):
        r=s.parse_broker_securities(b'bad');self.assertEqual(r['status'],'NEEDS_REVIEW');self.assertEqual(r['balances'],[]);self.assertEqual(r['movements'],[]);self.assertFalse(r['write_authorized'])

class TradesTests(unittest.TestCase):
    def parse(self,f):return t.parse_rows(rows(f),'b'*64)
    def error(self,f,code):
        with self.assertRaisesRegex(Review,'^'+code+'$'):self.parse(f)
    def test_exact_pair(self):
        r=self.parse(trade_fixture());self.assertEqual(len(r['trades']),1);self.assertEqual(r['observations'],2);v=r['trades'][0];self.assertEqual(v['reported_states'],['COMPLETED','CONCLUDED']);self.assertEqual(v['order_id'],'00001');self.assertEqual(v['timestamp_serial'],Decimal(DAY+'.123456789'));self.assertEqual(v['planned_payment'],'2026-01-01');self.assertNotIn('actual_payment',v);self.assertFalse(r['write_authorized'])
    def test_conflict(self):
        f=trade_fixture();f[-2]=trade(price='99');self.error(f,'TRADE_PAYLOAD_CONFLICT')
    def test_duplicate_section_row(self):
        f=trade_fixture();f.insert(7,trade());self.error(f,'DUPLICATE_TRADE_WITHIN_SECTION')
    def test_distinct_ids_not_collapsed(self):
        f=trade_fixture();f.insert(7,trade(broker_trade_id='B00000000002'));r=self.parse(f);self.assertEqual(len(r['trades']),2)
    def test_bad_trade_id(self):
        f=trade_fixture();f[6]=trade(broker_trade_id='123');self.error(f,'INVALID_BROKER_TRADE_ID')
    def test_bad_order_id(self):
        f=trade_fixture();f[6]=trade(order_id='1.0');self.error(f,'INVALID_ORDER_OR_EXCHANGE_ID')
    def test_optional_fees_not_zero(self):
        f=trade_fixture();f[6]=f[-2]=trade(settlement_fee=None,trade_fee=None);r=self.parse(f);self.assertIsNone(r['trades'][0]['trade_fee'])
    def test_bad_currency(self):
        f=trade_fixture();f[6]=trade(price_currency='R');self.error(f,'INVALID_TRADE_CURRENCY')
    def test_date_style(self):
        f=trade_fixture();f[6]=(f[6][0],set());self.error(f,'INVALID_TRADE_DATE_STYLE')
    def test_bad_planned_date(self):
        f=trade_fixture();f[6]=trade(planned_payment=str(int(DAY)-1));self.error(f,'INVALID_PLANNED_DATE')
    def test_not_reported(self):self.assertEqual(self.parse(prefix()+[entry([NOTICE])])['status'],'TRADES_NOT_REPORTED')
    def test_no_notice(self):self.error(trade_fixture()[:-1],'MISSING_OR_DUPLICATE_COVERAGE_NOTICE')
    def test_orphan_header(self):self.error(prefix()+[entry(t.HEADER,TC),trade(),entry([NOTICE])],'ORPHAN_TRADE_HEADER')
    def test_bad_header(self):
        f=trade_fixture();f[5][0][TC[3]]='Unknown';self.error(f,'UNKNOWN_HEADER')
    def test_state_conflict(self):
        f=trade_fixture();f[-1:-1]=[entry([list(t.TITLES)[2]]),entry(t.HEADER,TC),trade()];self.error(f,'CONFLICTING_TRADE_STATE')
    def test_unknown_title(self):
        f=trade_fixture();f[4]=entry([list(t.TITLES)[0]+' modified']);self.error(f,'UNKNOWN_TRADE_SECTION_TITLE')
    def test_bad_bytes(self):self.assertEqual(t.parse_broker_trades(b'bad')['trades'],[])

if __name__=='__main__':unittest.main()
