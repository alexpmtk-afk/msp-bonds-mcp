import unittest
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile
from xml.sax.saxutils import escape
from msp_bonds_vtb_reports.broker_cash import parse_broker_cash, parse_rows, Review, CASH_HEADER, MOVEMENT_HEADER, MARKETS, BALANCE, MOVEMENT, NEXT


def fixture():
    rows=[{4:'Отчет Банка ВТБ (ПАО) за период с 01.01.2026 по 31.01.2026 о сделках, операциях и состоянии счетов Клиента в рамках Регламента оказания услуг на финансовых рынках'}, {2:'№ и дата Соглашения',9:'TEST-AGREEMENT'},{2:'№ субсчета:',9:'TEST-SUB'}, {2:BALANCE},dict(zip((2,3,7,8,12),CASH_HEADER)),dict(zip((3,4,5,6,8,9,10,11),MARKETS+('Итого',)+MARKETS+('Итого',))),dict(zip(range(2,13),('RUR','100','20','0','120','-10','90','20','0','110','110'))),dict(zip(range(2,13),('Сумма денежных средств (в рублях РФ по Курсу)','100','20','0','120','-10','90','20','0','110','110'))),{2:MOVEMENT},dict(zip((2,3,5,8,12),MOVEMENT_HEADER)),{2:MARKETS[0]},{2:'46023',3:'-5',5:'RUR',8:'TEST OP'},{2:'46023',3:'-5',5:'RUR',8:'TEST OP'},{2:NEXT}]
    return [(i,r,{2} if i in (12,13) else set()) for i,r in enumerate(rows,1)]


def workbook(rows, formula=False):
    def letters(n):
        s=''
        while n:n,r=divmod(n-1,26);s=chr(65+r)+s
        return s
    body=[]
    for i,r,d in rows:
        cells=[]
        for k,v in sorted(r.items()):
            c=letters(k)+str(i)
            if k in d:cells.append(f'<c r="{c}" s="1"><v>{escape(v)}</v></c>')
            else:cells.append(f'<c r="{c}" t="inlineStr">'+('<f>1</f>' if formula and i==12 and k==3 else '')+f'<is><t>{escape(v)}</t></is></c>')
        body.append(f'<row r="{i}">'+''.join(cells)+'</row>')
    b=BytesIO()
    with ZipFile(b,'w') as z:
        z.writestr('xl/workbook.xml','<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="brokerage_report" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr('xl/styles.xml','<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>')
        z.writestr('xl/worksheets/sheet1.xml','<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'+''.join(body)+'</sheetData></worksheet>')
    return b.getvalue()


class CashTests(unittest.TestCase):
    def parse(self,rows):return parse_broker_cash(workbook(rows))
    def review(self,rows,reason):
        r=self.parse(rows);self.assertEqual(r['status'],'NEEDS_REVIEW');self.assertEqual(r['reason'],reason);self.assertEqual(r['movements'],[]);self.assertEqual(r['balances'],[]);self.assertFalse(r['write_authorized'])
    def test_valid(self):
        r=self.parse(fixture());self.assertEqual(r['status'],'CASH_SECTIONS_RECONCILED');self.assertEqual(r['balances'][0]['outgoing_total'],Decimal('110'));self.assertEqual(len(r['movements']),2);self.assertIsNone(r['movements'][0]['operation_id']);self.assertFalse(r['write_authorized'])
    def test_repeated_equal_movements_preserved(self):
        r=self.parse(fixture());self.assertEqual([x['amount'] for x in r['movements']],[Decimal('-5')]*2);self.assertNotEqual(r['movements'][0]['source_row'],r['movements'][1]['source_row'])
    def test_wrong_movement_total(self):
        rows=fixture();rows[11][1][3]='-6';self.review(rows,'MOVEMENT_TOTAL_MISMATCH')
    def test_wrong_market(self):
        rows=fixture();rows[10][1][2]=MARKETS[1];self.review(rows,'MOVEMENT_MARKET_MISMATCH')
    def test_exact_precision(self):
        rows=fixture();rows[11][1][3]='-5.000000000001';r=self.parse(rows);self.assertEqual(r['status'],'CASH_RECONCILED_AT_CENT_WITH_RAW_REVIEW');self.assertEqual(r['movements'][0]['amount'],Decimal('-5.000000000001'));self.assertEqual(r['representation_review_rows'],1);self.assertFalse(r['write_authorized'])
    def test_material_subcent_blocked(self):
        rows=fixture();rows[11][1][3]='-5.000001';self.review(rows,'MOVEMENT_TOTAL_MISMATCH')
    def test_subcent_other_currency_blocked(self):
        rows=fixture();rows[6][1][2]='USD';rows[11][1][5]=rows[12][1][5]='USD';rows[11][1][3]='-5.000000000001';self.review(rows,'MOVEMENT_TOTAL_MISMATCH')
    def test_subcent_cannot_hide_market_error(self):
        rows=fixture();rows[11][1][3]='-5.000000000001';rows[10][1][2]=MARKETS[1];self.review(rows,'MOVEMENT_TOTAL_MISMATCH')
    def repo_fixture(self,with_note=True,op='Вознаграждение брокера'):
        from msp_bonds_vtb_reports.broker_cash import REPO_INFO_COMMENT
        rows=fixture();rows.insert(13,(14,{2:'46023',3:'-7',5:'RUR',8:op,12:REPO_INFO_COMMENT},{2}));rows[-1]=(15,rows[-1][1],set())
        if with_note:rows.append((16,{2:'SYNTHETIC INFORMATION NOTE'},set()))
        return rows
    def test_repo_information_excluded_only_with_note(self):
        from unittest.mock import patch
        from hashlib import sha256
        with patch('msp_bonds_vtb_reports.broker_cash.REPO_INFO_NOTE_SHA256',sha256(b'SYNTHETIC INFORMATION NOTE').hexdigest()):
            r=self.parse(self.repo_fixture())
        self.assertEqual(r['status'],'CASH_SECTIONS_RECONCILED');self.assertEqual(len(r['movements']),2);self.assertEqual(len(r['informational_movements']),1);self.assertEqual(r['informational_movements'][0]['amount'],Decimal('-7'));self.assertEqual(r['informational_movements'][0]['source_note_row'],16)
    def test_repo_missing_note_blocked(self):self.review(self.repo_fixture(False),'REPO_INFORMATION_NOTE_OR_TYPE_UNVERIFIED')
    def test_repo_wrong_operation_blocked(self):
        from unittest.mock import patch
        from hashlib import sha256
        with patch('msp_bonds_vtb_reports.broker_cash.REPO_INFO_NOTE_SHA256',sha256(b'SYNTHETIC INFORMATION NOTE').hexdigest()):self.review(self.repo_fixture(op='OTHER'),'REPO_INFORMATION_NOTE_OR_TYPE_UNVERIFIED')
    def test_repo_exclusion_must_reconcile(self):
        from unittest.mock import patch
        from hashlib import sha256
        rows=self.repo_fixture();rows[11][1][3]='-6'
        with patch('msp_bonds_vtb_reports.broker_cash.REPO_INFO_NOTE_SHA256',sha256(b'SYNTHETIC INFORMATION NOTE').hexdigest()):self.review(rows,'MOVEMENT_TOTAL_MISMATCH')
    def test_bad_balance(self):
        rows=fixture();rows[6][1][11]='109';self.review(rows,'BALANCE_ARITHMETIC_MISMATCH')
    def test_date_outside_period(self):
        rows=fixture();rows[11][1][2]='45000';self.review(rows,'MOVEMENT_OUTSIDE_PERIOD')
    def test_missing_date_style(self):
        rows=fixture();rows[11][2].clear();self.review(rows,'UNKNOWN_MOVEMENT_ROW')
    def test_unknown_header(self):
        rows=fixture();rows[9][1][8]='Other';self.review(rows,'UNKNOWN_HEADER')
    def test_unknown_currency(self):
        rows=fixture();rows[11][1][5]='USD';self.review(rows,'MOVEMENT_CURRENCY_UNKNOWN')
    def test_duplicate_section(self):
        rows=fixture();rows.append((15,{2:MOVEMENT},set()));self.review(rows,'DUPLICATE_SECTION')
    def test_missing_section(self):self.review(fixture()[:-1],'MISSING_SECTION')
    def test_formula(self):self.assertEqual(parse_broker_cash(workbook(fixture(),True))['reason'],'FORMULA_CELL')
    def test_bad_archive(self):self.assertEqual(parse_broker_cash(b'bad')['status'],'NEEDS_REVIEW')
    def test_optional_iis_metadata(self):
        rows=fixture();rows[2][1].update({15:'Доступно к зачислению на ИИС, руб (на 01.01.2026)',26:'100'});self.assertEqual(self.parse(rows)['status'],'CASH_SECTIONS_RECONCILED')
    def test_unrecognized_metadata(self):
        rows=fixture();rows[2][1].update({15:'Other',26:'100'});self.review(rows,'UNKNOWN_ACCOUNT_METADATA')
    def test_decimal_invalid(self):
        rows=fixture();rows[11][1][3]='NaN';self.review(rows,'INVALID_DECIMAL')
    def test_column_variation(self):
        rows=[(i,{k+2:v for k,v in r.items()},{k+2 for k in d}) for i,r,d in fixture()];self.assertEqual(self.parse(rows)['status'],'CASH_SECTIONS_RECONCILED')

if __name__=='__main__':unittest.main()
