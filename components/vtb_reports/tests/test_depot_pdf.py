"""Synthetic grid/metadata fixtures; no archived report data."""
from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

from msp_bonds_vtb_reports.depot_pdf import HEADER, TITLE, parse_depot_pdf, _table_row
from msp_bonds_vtb_reports.depot_statement import parse_depot_statement
from msp_bonds_vtb_reports.depot_xlsx import ReviewRequired

PDF_BYTES = b'%PDF-1.7\nsynthetic mock'
ISIN1='US0378331005'
ISIN2='US5949181045'


def position(isin=ISIN1,qty='2',code='0001'):
    return [code,'Synthetic issuer','Synthetic security','TEST','Облигации',isin,'1 000,00','RUB',qty]


def subtotal(label,qty='5'):
    return [label]+[None]*7+[qty]


class Grid:
    def __init__(self,y0,values,x0=10,x1=190):
        self.values=values;self.bbox=(x0,y0,x1,y0+10*len(values))
        self.rows=[]
        for i,v in enumerate(values):
            top=y0+10*i
            cells=[(x0+20*j,top,x0+20*(j+1),top+10) for j in range(len(v))]
            if v[0] and v[0].startswith('Итого по '):cells[1:8]=[None]*7
            self.rows.append(SimpleNamespace(cells=cells,bbox=(x0,top,x1,top+10)))
    def extract(self):return self.values


class Page:
    width=200;height=100;rotation=0
    def __init__(self,grids,gaps):self.grids=grids;self.gaps=gaps;self.chars=[];self.edges=[]
    def find_tables(self):return self.grids
    def crop(self,bbox):return SimpleNamespace(extract_text=lambda:self.gaps.get((bbox[1],bbox[3]),''))


def fixture():
    pre='\n'.join([TITLE,'за 01.01.2026г. (на конец операционного дня)','Номер счета депо: TEST-001','ФИО/Наименование Депонента: PRIVATE-IGNORED','Раздел счета депо: TEST-SECTION','Место хранения: TEST-STORAGE'])
    hdr=list(HEADER);hdr[6]='Номинальна\nя стоимость\nодной ЦБ (3)'
    p1=Page([Grid(20,[hdr,position()])],{(0,20):pre,(40,100):'страница 1 из 3'})
    p2=Page([Grid(10,[position(ISIN2,'3','0002'),subtotal('Итого по разделу (шт.):')]),Grid(40,[list(HEADER),position()])],{(30,40):'Итого на счете депо:',(60,100):'страница 2 из 3'})
    p3=Page([Grid(10,[position(ISIN2,'3','0002'),subtotal('Итого по счету (шт.):')])],{(30,100):'Исполнитель: PRIVATE-IGNORED\nстраница 3 из 3'})
    return [p1,p2,p3]


class PDFTests(TestCase):
    def parse(self,pages,encrypted=False):
        class Doc:
            doc=SimpleNamespace(encryption=encrypted)
            def __init__(self):self.pages=pages
            def __enter__(self):return self
            def __exit__(self,*args):pass
        with patch('pdfplumber.open',return_value=Doc()):return parse_depot_pdf(PDF_BYTES)
    def review(self,pages,reason):
        r=self.parse(pages);self.assertEqual(r['status'],'NEEDS_REVIEW');self.assertEqual(r['reason'],reason);self.assertEqual(r['positions'],[]);self.assertFalse(r['write_authorized'])
    def test_valid_continuation_and_coordinates(self):
        r=self.parse(fixture());self.assertEqual(r['status'],'PARSED_RECONCILED');self.assertEqual(len(r['positions']),2);self.assertEqual(r['summary_rows'],2);self.assertEqual(r['page_count'],3);self.assertEqual(r['positions'][0]['source_page'],1);self.assertEqual(r['positions'][1]['source_page'],2);self.assertEqual(r['positions'][0]['source_bbox_pt'],(10,30,190,40));self.assertEqual(r['positions'][0]['nominal'],Decimal('1000'));self.assertEqual(r['positions'][0]['broker_code'],'0001');self.assertFalse(r['write_authorized']);self.assertNotIn('PRIVATE-IGNORED',repr(r))
    def test_total_mismatch(self):
        p=fixture();p[2].grids[0].values[-1][-1]='4';self.review(p,'QUANTITY_TOTAL_MISMATCH')
    def test_equal_totals_different_positions(self):
        p=fixture();p[1].grids[1].values[1][-1]='3';p[2].grids[0].values[0][-1]='2';self.review(p,'ACCOUNT_DETAIL_MISMATCH')
    def test_identity_conflict(self):
        p=fixture();p[1].grids[1].values[1][1]='Another issuer';self.review(p,'ACCOUNT_DETAIL_MISMATCH')
    def test_section_mismatch(self):
        p=fixture();p[1].grids[0].values[-1][-1]='6';self.review(p,'QUANTITY_TOTAL_MISMATCH')
    def test_duplicate_isin(self):
        p=fixture();p[1].grids[0].values[0][5]=ISIN1;self.review(p,'DUPLICATE_INSTRUMENT_IN_BLOCK')
    def test_bad_isin(self):
        p=fixture();p[0].grids[0].values[1][5]='US0378331006';self.review(p,'INVALID_ISIN')
    def test_invalid_decimal(self):
        p=fixture();p[0].grids[0].values[1][-1]='NaN';self.review(p,'INVALID_DECIMAL')
    def test_unknown_header(self):
        p=fixture();p[0].grids[0].values[0][6]='Unknown';self.review(p,'PDF_UNKNOWN_HEADERS')
    def test_missing_cell(self):
        p=fixture();p[0].grids[0].rows[1].cells[3]=None;self.review(p,'PDF_MISSING_CELL_BOUNDARY')
    def test_missing_quantity(self):
        p=fixture();p[0].grids[0].values[1][-1]='';self.review(p,'PDF_MISSING_REQUIRED_CELL')
    def test_unknown_outside_text(self):
        p=fixture();p[1].gaps[(0,10)]='Unexpected detail';self.review(p,'PDF_UNKNOWN_OUTSIDE_TEXT')
    def test_text_beside_grid(self):
        p=fixture();p[0].chars=[dict(top=30,bottom=31,x0=1,x1=2,text='X')];self.review(p,'PDF_TEXT_BESIDE_GRID')
    def test_wrong_page_number(self):
        p=fixture();p[1].gaps[(60,100)]='страница 3 из 3';self.review(p,'PDF_UNKNOWN_OUTSIDE_TEXT')
    def test_missing_footer(self):
        p=fixture();p[1].gaps[(60,100)]='';self.review(p,'PDF_MISSING_OR_DUPLICATE_FOOTER')
    def test_missing_page_grid(self):
        p=fixture();p[1]=Page([],{(0,100):'страница 2 из 3'});self.review(p,'PDF_MISSING_PAGE_GRID')
    def test_missing_account_total(self):
        p=fixture();p[2].grids[0].values[-1][-1]='';self.review(p,'PDF_INVALID_SUBTOTAL')
    def test_encrypted(self):
        r=self.parse(fixture(),encrypted=True);self.assertEqual(r['reason'],'PDF_ENCRYPTED');self.assertFalse(r['positions'])
    def test_unsupported_rotation(self):
        p=fixture();p[0].rotation=90;self.review(p,'PDF_UNSUPPORTED_PAGE_LAYOUT')
    def test_clipped_empty_border(self):
        p=fixture();p[1].grids.insert(0,Grid(-5,[['']*9]));self.assertEqual(self.parse(p)['status'],'PARSED_RECONCILED')
    def test_clipped_nonempty_grid(self):
        p=fixture();p[1].grids.insert(0,Grid(-5,[position()]));self.review(p,'PDF_UNSUPPORTED_CLIPPED_GRID')
    def test_unknown_signature(self):self.assertEqual(parse_depot_statement(b'bad')['reason'],'UNSUPPORTED_FORMAT')
    def test_dispatch_pdf(self):
        with patch('msp_bonds_vtb_reports.depot_statement.parse_depot_pdf',return_value={'status':'MOCK'}) as f:
            self.assertEqual(parse_depot_statement(PDF_BYTES)['status'],'MOCK');f.assert_called_once_with(PDF_BYTES)
    def test_dispatch_xlsx(self):
        with patch('msp_bonds_vtb_reports.depot_statement.parse_depot_xlsx',return_value={'status':'MOCK'}) as f:
            self.assertEqual(parse_depot_statement(b'PKdummy')['source_format'],'XLSX');f.assert_called_once_with(b'PKdummy')
    def test_unsupported_columns(self):
        with self.assertRaisesRegex(ReviewRequired,'PDF_COLUMN_COUNT'):_table_row(['x']*8,[None]*8)
    def test_invalid_pdf(self):self.assertEqual(parse_depot_pdf(PDF_BYTES)['status'],'NEEDS_REVIEW')

if __name__=='__main__':main()
