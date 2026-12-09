import json
import unittest
from hashlib import sha256
from unittest.mock import patch
from msp_bonds_vtb_reports import structured_preview as p

DATA=b'synthetic document'
DIGEST=sha256(DATA).hexdigest()
META={'broker_agreement':'private agreement','broker_subaccount':'private subaccount','period_start':'2026-01-01','period_end':'2026-12-31'}

def ok(status, **fields):
    return {'status':status,'source_sha256':DIGEST,'write_authorized':False,**META,**fields}

class PreviewTests(unittest.TestCase):
    def test_broker(self):
        with patch.object(p,'parse_broker_cash',return_value=ok('CASH_SECTIONS_RECONCILED',balances=[{}],movements=[{}]*3)),patch.object(p,'parse_broker_securities',return_value=ok('SECURITIES_QUANTITIES_RECONCILED',balances=[{}]*2,movements=[])),patch.object(p,'parse_broker_trades',return_value=ok('TRADE_OBSERVATIONS_RECONCILED',trades=[{}]*4)):
            r=p.preview_document('broker',DATA)
        self.assertEqual(r['status'],'PREVIEW_SECTIONS_VALIDATED');self.assertEqual(r['sections']['ordinary_trades']['counts']['trades'],4);self.assertFalse(r['import_ready']);self.assertFalse(r['write_authorized']);self.assertNotIn('private',json.dumps(r))
    def test_blocked_cash(self):
        with patch.object(p,'parse_broker_cash',return_value={'status':'NEEDS_REVIEW','reason':'MOVEMENT_TOTAL_MISMATCH','write_authorized':False}),patch.object(p,'parse_broker_securities',return_value=ok('SECURITIES_QUANTITIES_RECONCILED',balances=[],movements=[])),patch.object(p,'parse_broker_trades',return_value=ok('TRADES_NOT_REPORTED',trades=[])):
            r=p.preview_document('broker',DATA)
        self.assertEqual(r['status'],'PREVIEW_REVIEW_REQUIRED');self.assertIn('cash:MOVEMENT_TOTAL_MISMATCH',r['issues']);self.assertEqual(r['sections']['ordinary_trades']['status'],'TRADES_NOT_REPORTED')
    def test_mismatch_identity(self):
        with patch.object(p,'parse_broker_cash',return_value=ok('CASH_SECTIONS_RECONCILED',balances=[{}],movements=[])),patch.object(p,'parse_broker_securities',return_value=ok('SECURITIES_QUANTITIES_RECONCILED',balances=[{}],movements=[],broker_subaccount='different')),patch.object(p,'parse_broker_trades',return_value=ok('TRADES_NOT_REPORTED',trades=[])):
            r=p.preview_document('broker',DATA)
        self.assertIn('BROKER_SECTION_IDENTITY_MISMATCH',r['issues']);self.assertEqual(r['sections']['cash']['counts']['balances'],0)
    def test_cash_informational_not_posting(self):
        with patch.object(p,'parse_broker_cash',return_value=ok('CASH_SECTIONS_RECONCILED',balances=[{}],movements=[{}],informational_movements=[{'cash_effect':'INFORMATIONAL_NOT_SEPARATE_CASH_POSTING'}])),patch.object(p,'parse_broker_securities',return_value=ok('SECURITIES_QUANTITIES_RECONCILED',balances=[],movements=[])),patch.object(p,'parse_broker_trades',return_value=ok('TRADES_NOT_REPORTED',trades=[])):
            r=p.preview_document('broker',DATA)
        self.assertEqual(r['status'],'PREVIEW_SECTIONS_VALIDATED');self.assertEqual(r['sections']['cash']['counts']['movements'],1);self.assertEqual(r['sections']['cash']['informational_movement_count'],1)
    def test_cash_cent_review_retains_counts(self):
        with patch.object(p,'parse_broker_cash',return_value=ok('CASH_RECONCILED_AT_CENT_WITH_RAW_REVIEW',balances=[{}],movements=[{}],representation_review_rows=1,raw_mismatch_groups=1)),patch.object(p,'parse_broker_securities',return_value=ok('SECURITIES_QUANTITIES_RECONCILED',balances=[],movements=[])),patch.object(p,'parse_broker_trades',return_value=ok('TRADES_NOT_REPORTED',trades=[])):
            r=p.preview_document('broker',DATA)
        self.assertEqual(r['status'],'PREVIEW_REVIEW_REQUIRED');self.assertIn('cash:RAW_SUBCENT_REPRESENTATION_REVIEW',r['issues']);self.assertEqual(r['sections']['cash']['counts']['movements'],1);self.assertFalse(r['write_authorized'])
    def test_securities_scope_review_retains_counts(self):
        with patch.object(p,'parse_broker_cash',return_value=ok('CASH_SECTIONS_RECONCILED',balances=[],movements=[])),patch.object(p,'parse_broker_securities',return_value=ok('SECURITIES_QUANTITIES_RECONCILED_WITH_SCOPE_REVIEW',balances=[{}],movements=[{}]*4,zero_net_groups=1,conversion_groups=1)),patch.object(p,'parse_broker_trades',return_value=ok('TRADES_NOT_REPORTED',trades=[])):
            r=p.preview_document('broker',DATA)
        self.assertEqual(r['status'],'PREVIEW_REVIEW_REQUIRED');self.assertEqual(r['sections']['securities']['counts']['movements'],4);self.assertIn('securities:ZERO_NET_GROUP_SCOPE_REVIEW',r['issues']);self.assertIn('securities:CONVERSION_IDENTITY_REVIEW',r['issues']);self.assertFalse(r['import_ready'])
    def test_securities_scope_invalid_count(self):
        with patch.object(p,'parse_broker_cash',return_value=ok('CASH_SECTIONS_RECONCILED',balances=[],movements=[])),patch.object(p,'parse_broker_securities',return_value=ok('SECURITIES_QUANTITIES_RECONCILED_WITH_SCOPE_REVIEW',balances=[{}],movements=[{}],zero_net_groups=1,conversion_groups=0)),patch.object(p,'parse_broker_trades',return_value=ok('TRADES_NOT_REPORTED',trades=[])):
            r=p.preview_document('broker',DATA)
        self.assertEqual(r['sections']['securities']['counts']['movements'],0);self.assertEqual(r['status'],'PREVIEW_REVIEW_REQUIRED')
    def test_payout_review(self):
        with patch.object(p,'parse_payout_pdf',return_value=ok('PAYOUT_TOTALS_RECONCILED_WITH_UNIT_REVIEW',payments=[{}]*3,unit_review_rows=2)):
            r=p.preview_document('payout',DATA)
        self.assertEqual(r['status'],'PREVIEW_REVIEW_REQUIRED');self.assertEqual(r['sections']['payout']['unit_review_count'],2)
    def test_payout_ok(self):
        with patch.object(p,'parse_payout_pdf',return_value=ok('PAYOUT_TOTALS_RECONCILED',payments=[{}])):
            self.assertEqual(p.preview_document('payout',DATA)['status'],'PREVIEW_SECTIONS_VALIDATED')
    def test_payout_invalid_count(self):
        with patch.object(p,'parse_payout_pdf',return_value=ok('PAYOUT_TOTALS_RECONCILED_WITH_UNIT_REVIEW',payments=[{}],unit_review_rows=2)):
            self.assertEqual(p.preview_document('payout',DATA)['sections']['payout']['counts']['payments'],0)
    def test_depot(self):
        with patch.object(p,'parse_depot_statement',return_value=ok('PARSED_RECONCILED',positions=[{}]*5)):
            self.assertEqual(p.preview_document('depot',DATA)['sections']['depot']['counts']['positions'],5)
    def test_wrong_digest(self):
        with patch.object(p,'parse_depot_statement',return_value=ok('PARSED_RECONCILED',positions=[{}],source_sha256='0'*64)):
            self.assertEqual(p.preview_document('depot',DATA)['status'],'PREVIEW_REVIEW_REQUIRED')
    def test_unauthorized_contract(self):
        with patch.object(p,'parse_depot_statement',return_value=ok('PARSED_RECONCILED',positions=[{}],write_authorized=True)):
            self.assertEqual(p.preview_document('depot',DATA)['sections']['depot']['counts']['positions'],0)
    def test_unknown_status(self):
        with patch.object(p,'parse_depot_statement',return_value=ok('UNRECOGNIZED',positions=[{}])):
            self.assertEqual(p.preview_document('depot',DATA)['status'],'PREVIEW_REVIEW_REQUIRED')
    def test_bad_rows(self):
        for rows in (None, {}, [5]):
            with patch.object(p,'parse_depot_statement',return_value=ok('PARSED_RECONCILED',positions=rows)):
                self.assertEqual(p.preview_document('depot',DATA)['status'],'PREVIEW_REVIEW_REQUIRED')
    def test_exception_private(self):
        with patch.object(p,'parse_depot_statement',side_effect=RuntimeError('private account 12345')):
            r=p.preview_document('depot',DATA)
        self.assertEqual(r['status'],'PREVIEW_REVIEW_REQUIRED');self.assertNotIn('12345',json.dumps(r))
    def test_reason_private(self):
        with patch.object(p,'parse_depot_statement',return_value={'status':'NEEDS_REVIEW','write_authorized':False,'reason':'private account 12345'}):
            r=p.preview_document('depot',DATA)
        self.assertEqual(r['issues'],['depot:PARSER_REVIEW'])
    def test_invalid_input(self):
        self.assertEqual(p.preview_document('unknown',DATA)['issues'],['UNKNOWN_REPORT_FAMILY']);self.assertEqual(p.preview_document('depot',b'')['issues'],['INVALID_DOCUMENT_BYTES'])
    def test_duplicate_bytes(self):
        with patch.object(p,'parse_depot_statement',return_value=ok('PARSED_RECONCILED',positions=[])) as parser:
            r=p.preview_archive([('depot',DATA),('depot',DATA)])
        self.assertEqual(parser.call_count,1);self.assertEqual(r['duplicate_byte_entries'],1);self.assertEqual(r['unique_documents'],1);self.assertFalse(r['import_ready'])
    def test_conflicting_registry(self):
        with patch.object(p,'parse_depot_statement') as parser:
            r=p.preview_archive([('depot',DATA),('broker',DATA)])
        parser.assert_not_called();self.assertEqual(r['documents'][0]['issues'],['CONFLICTING_REGISTRY_FAMILY'])
    def test_bad_archive(self):
        for v in ([], [('bad',DATA)], [('depot',None)], [('depot',)]):
            self.assertEqual(p.preview_archive(v)['status'],'ARCHIVE_PREVIEW_BLOCKED')
    def test_limits(self):
        with patch.object(p,'MAX_ARCHIVE_BYTES',len(DATA)):
            self.assertEqual(p.preview_archive([('depot',DATA),('depot',DATA)])['issues'],['ARCHIVE_BYTE_LIMIT'])
        with patch.object(p,'MAX_DOCUMENT_BYTES',1):
            self.assertEqual(p.preview_document('depot',DATA)['issues'],['INVALID_DOCUMENT_BYTES'])
    def test_absence_is_not_zero_coverage(self):
        with patch.object(p,'parse_broker_cash',return_value=ok('CASH_SECTIONS_RECONCILED',balances=[],movements=[])),patch.object(p,'parse_broker_securities',return_value=ok('SECURITIES_QUANTITIES_RECONCILED',balances=[],movements=[])),patch.object(p,'parse_broker_trades',return_value=ok('TRADES_NOT_REPORTED',trades=[{}])):
            r=p.preview_document('broker',DATA)
        self.assertEqual(r['status'],'PREVIEW_REVIEW_REQUIRED')

if __name__=='__main__':unittest.main()
