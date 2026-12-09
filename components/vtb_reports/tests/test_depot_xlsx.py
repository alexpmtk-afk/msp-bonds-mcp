import unittest
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile
from xml.sax.saxutils import escape
from msp_bonds_vtb_reports.depot_xlsx import parse_depot_xlsx, HEADERS

ISIN1='US0378331005'
ISIN2='US5949181045'
COLS=('A','C','D','E','F','G','I','J','K')
HEADER=dict(zip(COLS,HEADERS))

def position(isin=ISIN1,qty='2',code='0001'):
    return dict(zip(COLS,(code,'Synthetic issuer','Synthetic security','TEST','Облигации',isin,'1 000,00','RUB',qty)))

def fixture():
    return [{'A':'ВЫПИСКА О СОСТОЯНИИ СЧЕТА ДЕПО'},{'A':'за 01.01.2026г. (на конец операционного дня)'},{'A':'Номер счета депо: TEST-001'},{'A':'Раздел счета депо:','D':'TEST-SECTION'},{'A':'Место хранения:','D':'TEST-STORAGE'},dict(HEADER),position(),position(ISIN2,'3','0002'),{'A':'Итого по разделу (шт.):','K':'5'},{'A':'Итого на счете депо:'},dict(HEADER),position(),position(ISIN2,'3','0002'),{'A':'Итого по счету (шт.):','K':'5'}]

def workbook(rows,*,formula=False):
    parts=[]
    for i,r in enumerate(rows,1):
        parts.append(f'<row r="{i}">'+''.join(f'<c r="{col}{i}" t="inlineStr">'+('<f>1+1</f>' if formula and i==7 and col=='K' else '')+f'<is><t>{escape(v)}</t></is></c>' for col,v in r.items())+'</row>')
    b=BytesIO()
    with ZipFile(b,'w') as z:
        z.writestr('xl/workbook.xml','<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Synthetic" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr('xl/worksheets/sheet1.xml','<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'+''.join(parts)+'</sheetData></worksheet>')
    return b.getvalue()

class DepotTests(unittest.TestCase):
    def parse(self, rows):return parse_depot_xlsx(workbook(rows))
    def review(self,rows,reason):
        r=self.parse(rows);self.assertEqual(r['status'],'NEEDS_REVIEW');self.assertEqual(r['reason'],reason);self.assertEqual(r['positions'],[]);self.assertFalse(r['write_authorized'])
    def test_valid(self):
        r=self.parse(fixture());self.assertEqual(r['status'],'PARSED_RECONCILED');self.assertEqual(len(r['positions']),2);self.assertEqual(r['summary_rows'],2);self.assertEqual(r['positions'][0]['nominal'],Decimal('1000'));self.assertEqual(r['positions'][0]['broker_code'],'0001');self.assertEqual(r['positions'][0]['source_row'],7);self.assertEqual(r['as_of_kind'],'END_OF_OPERATIONAL_DAY');self.assertFalse(r['write_authorized'])
    def test_reordered_columns(self):
        rows=fixture()
        for i in [5,6,7,10,11,12]:rows[i]['H']=rows[i].pop('G')
        self.assertEqual(self.parse(rows)['status'],'PARSED_RECONCILED')
    def test_sections(self):
        rows=fixture();rows[9:9]=[{'A':'Раздел счета депо:','D':'SECTION-2'},{'A':'Место хранения:','D':'TEST-STORAGE'},dict(HEADER),position(qty='4'),{'A':'Итого по разделу (шт.):','K':'4'}];rows[-3]['K']='6';rows[-1]['K']='9';r=self.parse(rows);self.assertEqual(r['status'],'PARSED_RECONCILED');self.assertEqual(r['sections'],2);self.assertEqual(len(r['positions']),3)
    def test_subtotal(self):
        rows=fixture();rows[8]['K']='4';self.review(rows,'QUANTITY_TOTAL_MISMATCH')
    def test_same_grand_total_different_positions(self):
        rows=fixture();rows[11]['K']='3';rows[12]['K']='2';self.review(rows,'ACCOUNT_DETAIL_MISMATCH')
    def test_mismatch_identity(self):
        rows=fixture();rows[11]['C']='Other';self.review(rows,'ACCOUNT_DETAIL_MISMATCH')
    def test_duplicate(self):
        rows=fixture();rows[7]['G']=ISIN1;self.review(rows,'DUPLICATE_INSTRUMENT_IN_BLOCK')
    def test_bad_isin(self):
        rows=fixture();rows[6]['G']='US0378331006';self.review(rows,'INVALID_ISIN')
    def test_missing_header(self):
        rows=fixture();rows[5].pop('I');self.review(rows,'UNKNOWN_HEADERS')
    def test_missing_total(self):self.review(fixture()[:-1],'INCOMPLETE_REPORT')
    def test_missing_quantity(self):
        rows=fixture();rows[6].pop('K');self.review(rows,'MISSING_REQUIRED_FIELD')
    def test_bad_quantity(self):
        rows=fixture();rows[6]['K']='NaN';self.review(rows,'INVALID_DECIMAL')
    def test_unrecognized_row(self):
        rows=fixture();rows.insert(9,{'A':'Unknown extra row'});self.review(rows,'UNKNOWN_ROW_BETWEEN_BLOCKS')
    def test_unknown_trailing(self):self.review(fixture()+[{'A':'Unknown extra row'}],'UNKNOWN_TRAILING_ROW')
    def test_formula(self):
        r=parse_depot_xlsx(workbook(fixture(),formula=True));self.assertEqual(r['reason'],'FORMULA_CELL');self.assertEqual(r['positions'],[])
    def test_invalid_archive(self):self.assertEqual(parse_depot_xlsx(b'bad')['status'],'NEEDS_REVIEW')
    def test_non_bond_retained(self):
        rows=fixture();rows[6]['F']=rows[11]['F']='Акции';r=self.parse(rows);self.assertEqual(r['positions'][0]['instrument_type'],'Акции')
    def test_empty_document(self):self.assertEqual(self.parse([])['status'],'NEEDS_REVIEW')

if __name__=='__main__':unittest.main()
