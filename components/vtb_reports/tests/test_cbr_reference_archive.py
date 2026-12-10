from datetime import date
from io import BytesIO
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import Workbook
from msp_bonds_vtb_reports import cbr_reference_archive as cbr

URL='https://www.cbr.ru/vfs/registers/rcb/list_reestrcb_20251001.zip'
ROW=['123','US0378331005','SYNTHETIC','DBFUFB','RUB','0123456789','0123456789012','TEST ISSUER','RUS']


def archive(rows=None,header=None,member='reference.xlsx',extra=None):
    book=Workbook()
    sheet=book.active
    sheet.append(list(cbr.HEADERS) if header is None else header)
    for row in ([ROW] if rows is None else rows):
        sheet.append(row)
    data=BytesIO()
    book.save(data)
    book.close()
    output=BytesIO()
    with ZipFile(output,'w') as z:
        z.writestr(member,data.getvalue())
        if extra:
            z.writestr(extra,b'bad')
    return output.getvalue()


class CbrArchiveTests(unittest.TestCase):
    def test_index_fixed_urls_and_no_future(self):
        html=b'<a href="/vfs/registers/rcb/list_reestrcb_20251001.zip">date</a><a href="https://evil.invalid/vfs/registers/rcb/list_reestrcb_20251001.zip">bad</a><a href="/vfs/registers/rcb/list_reestrcb_20270101.zip">future</a>'
        self.assertEqual(cbr.discover_publications(html,today=date(2026,1,1)),
                         [{'publication_date':'2025-10-01','url':URL}])

    def test_no_search_queries_or_redirect_hosts(self):
        for url in (URL+'?isin=TEST',URL.replace('www.cbr.ru','www.cbr.ru.invalid'),
                    URL.replace('https','http'),URL.replace('20251001','20251301')):
            with self.assertRaises(ValueError):
                cbr._archive_date(url)

    def test_reported_evidence_and_no_class_claim(self):
        p=cbr.parse_publication(archive(),url=URL)
        self.assertEqual(p['counts']['reported_rows'],1)
        self.assertEqual(p['records'][0]['inn'],'0123456789')
        self.assertEqual(p['records'][0]['publication_date'],'2025-10-01')
        self.assertNotIn('valid_from',p['records'][0])
        self.assertNotIn('instrument_class',p['records'][0])
        self.assertFalse(p['corporate_scope_verified'])
        self.assertFalse(p['historical_validity_verified'])
        self.assertFalse(p['write_authorized'])

    def test_numbered_header_and_invalid_isin(self):
        bad=ROW.copy()
        bad[1]=None
        p=cbr.parse_publication(archive([[1]+ROW,[2]+bad],['№']+list(cbr.HEADERS)),url=URL)
        self.assertEqual(p['counts']['missing_or_invalid_isin'],1)
        self.assertEqual(len(p['records']),1)

    def test_wrong_schema_blocks(self):
        with self.assertRaisesRegex(ValueError,'CBR_HEADER_MISMATCH'):
            cbr.parse_publication(archive(header=['ISIN']),url=URL)

    def test_archive_path_and_extra_members_block(self):
        for raw in (archive(member='../reference.xlsx'),archive(extra='other.xlsx')):
            with self.assertRaises(ValueError):
                cbr.parse_publication(raw,url=URL)

    def test_formula_blocks(self):
        row=ROW.copy()
        row[7]='=1+1'
        with self.assertRaisesRegex(ValueError,'CBR_FORMULA_OR_ERROR'):
            cbr.parse_publication(archive([row]),url=URL)

    def test_missing_isin_not_negative_class(self):
        r=ROW.copy()
        r[1]='INVALID'
        p=cbr.parse_publication(archive([ROW,r]),url=URL)
        self.assertEqual(p['counts']['missing_or_invalid_isin'],1)
        self.assertNotIn('excluded',p)

    def test_reference_summary_does_not_expose_rows(self):
        s=cbr.summarize_publication(cbr.parse_publication(archive(),url=URL))
        self.assertNotIn('records',s)
        self.assertNotIn(ROW[1],repr(s))

    def test_fetch_pinned_url_no_portfolio_parameters(self):
        with patch.object(cbr,'_fetch',return_value=archive()) as fetch:
            p=cbr.fetch_publication({'publication_date':'2025-10-01','url':URL},today=date(2026,1,1))
            self.assertEqual(p['status'],'CBR_PUBLICATION_REPORTED_ONLY')
            fetch.assert_called_once_with(URL,cbr.MAX_ARCHIVE_BYTES)

    def test_mismatched_date_stops_before_network(self):
        with patch.object(cbr,'_fetch') as fetch:
            with self.assertRaisesRegex(ValueError,'CBR_PUBLICATION_DATE'):
                cbr.fetch_publication({'publication_date':'2025-10-02','url':URL},today=date(2026,1,1))
            fetch.assert_not_called()


if __name__=='__main__':
    unittest.main()
