import unittest
from decimal import Decimal as D
from msp_bonds_vtb_reports.historical_review import compare_history,compare_snapshot_quantities

def report(section,rows,*,n=1,account='a',start='2026-01-01',end='2026-01-31',**kw):
    statuses={'cash':('CASH_SECTIONS_RECONCILED','movements'),'securities':('SECURITIES_QUANTITIES_RECONCILED','movements'),'ordinary_trades':('TRADE_OBSERVATIONS_RECONCILED','trades'),'payout':('PAYOUT_TOTALS_RECONCILED','payments')}
    status,field=statuses[section]
    return section,dict(status=status,write_authorized=False,source_sha256=f'{n:064x}',period_start=start,period_end=end,broker_agreement=account,broker_subaccount='sub',depot_account=account,movement_status='PRESENT_RECONCILED',**{field:rows},**kw)

def move(amount='1',day='2026-01-15',row=1):return dict(date=day,amount=D(amount),source_row=row,operation_id=None)
def trade(id='B1',amount='1'):return dict(broker_trade_id=id,trade_time='2026-01-15 12:00:00',quantity=D(amount),source_observations=[{'row':1}],reported_states=['CONCLUDED'])
def payout(id='1',amount='1'):return dict(corporate_action_id=id,isin='TEST',payment_type='COUPON',record_date='2026-01-10',payment_date='2026-01-15',gross_amount=D(amount),source_row=1,sequence=1)
class HistoricalReviewTest(unittest.TestCase):
    def stats(self,section,a,b,**kw):return compare_history([report(section,a),report(section,b,n=2,**kw)])['sections'][section]
    def test_equal_cash(self):self.assertEqual(self.stats('cash',[move()],[move(row=2)])['matching_observations'],1)
    def test_multiplicity(self):self.assertEqual(self.stats('cash',[move(),move()],[move()])['unmatched_observations'],1)
    def commission(self,comment,amount='-1',**kw):
        return dict(move(amount),comment=comment,operation_type='Вознаграждение брокера',market='Основной рынок',currency='RUR')|kw
    def test_exact_observed_comment_variant(self):
        from msp_bonds_vtb_reports.historical_review import COMMISSION_COMMENTS
        a,b=sorted(COMMISSION_COMMENTS);r=self.stats('cash',[self.commission(a)],[self.commission(b)])
        self.assertEqual(r['matching_observations'],0);self.assertEqual(r['unmatched_observations'],2);self.assertEqual(r['comment_variant_matches'],1);self.assertEqual(r['unmatched_after_comment_review'],0)
    def test_comment_variant_preserves_multiplicity(self):
        from msp_bonds_vtb_reports.historical_review import COMMISSION_COMMENTS
        a,b=sorted(COMMISSION_COMMENTS);r=self.stats('cash',[self.commission(a)]*2,[self.commission(b)])
        self.assertEqual(r['comment_variant_matches'],1);self.assertEqual(r['unmatched_after_comment_review'],1)
    def test_comment_variant_different_amount_not_match(self):
        from msp_bonds_vtb_reports.historical_review import COMMISSION_COMMENTS
        a,b=sorted(COMMISSION_COMMENTS);r=self.stats('cash',[self.commission(a)],[self.commission(b,amount='-2')]);self.assertEqual(r['comment_variant_matches'],0)
    def test_comment_variant_other_operation_not_match(self):
        from msp_bonds_vtb_reports.historical_review import COMMISSION_COMMENTS
        a,b=sorted(COMMISSION_COMMENTS);r=self.stats('cash',[self.commission(a,operation_type='OTHER')],[self.commission(b,operation_type='OTHER')]);self.assertEqual(r['comment_variant_matches'],0)
    def test_outside_overlap(self):self.assertEqual(self.stats('cash',[move(day='2026-01-01')],[],start='2026-01-10')['unmatched_observations'],0)
    def test_cash_value_difference(self):self.assertEqual(self.stats('cash',[move()],[move('2')])['unmatched_observations'],2)
    def test_same_bytes(self):self.assertEqual(compare_history([report('cash',[move()])]*2)['sections'],{})
    def test_other_account(self):self.assertEqual(compare_history([report('cash',[move()]),report('cash',[move()],n=2,account='b')])['sections'],{})
    def test_nonoverlap(self):self.assertEqual(compare_history([report('cash',[move()]),report('cash',[],n=2,start='2026-02-01',end='2026-02-28')])['sections'],{})
    def test_trade_match(self):self.assertEqual(self.stats('ordinary_trades',[trade()],[trade()])['matching_candidate_keys'],1)
    def test_trade_conflict(self):self.assertEqual(self.stats('ordinary_trades',[trade()],[trade(amount='2')])['conflicting_candidate_keys'],1)
    def test_trade_state_not_payload(self):self.assertEqual(self.stats('ordinary_trades',[trade()],[dict(trade(),reported_states=['COMPLETED'])])['matching_candidate_keys'],1)
    def test_payout_match(self):self.assertEqual(self.stats('payout',[payout()],[dict(payout(),sequence=9,source_row=7)])['matching_candidate_keys'],1)
    def test_payout_multiplicity(self):self.assertEqual(self.stats('payout',[payout(),payout()],[payout(),payout()])['ambiguous_multiplicity_keys'],1)
    def test_review_excluded(self):
        s,r=report('cash',[move()]);r['status']='NEEDS_REVIEW';self.assertEqual(compare_history([(s,r)])['excluded_sections'],{'cash':1})
    def test_no_write(self):self.assertFalse(compare_history([report('cash',[move()])])['import_ready'])
    def test_bad_scope(self):self.assertEqual(compare_history([report('cash',[move()],account='')])['status'],'HISTORY_REVIEW_BLOCKED')
    def test_snapshot(self):
        a=dict(status='SECURITIES_QUANTITIES_RECONCILED',period_end='2026-01-31',balances=[dict(isin='TEST',outgoing=D('3'))],write_authorized=False)
        b=dict(status='PARSED_RECONCILED',as_of_date='2026-01-31',positions=[dict(isin='TEST',quantity=D('1')),dict(isin='TEST',quantity=D('2'))],write_authorized=False)
        r=compare_snapshot_quantities(a,b);self.assertTrue(r['exact_nonempty_match']);self.assertFalse(r['alias_approved']);b['as_of_date']='2026-01-30';self.assertEqual(compare_snapshot_quantities(a,b)['status'],'SNAPSHOT_COMPARISON_BLOCKED')
if __name__=='__main__':unittest.main()
