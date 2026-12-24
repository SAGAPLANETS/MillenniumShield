"""Work independent adversarial audit. Synthetic ledgers, no market claims."""
import copy
from decimal import Decimal as D
import unittest
from .test_equity import scenario, candidate, ledger, event, run
from . import equity


class IndependentAudit(unittest.TestCase):
    def test_p1_contract_multiplier_must_be_comparable(self):
        doc=scenario()
        doc['candidates'][1]['ledger']['events'][0]['multiplier']='10'
        with self.assertRaisesRegex(ValueError,'NONCOMPARABLE_MARK_OR_CAPITAL'):
            run(doc)

    def test_p1_different_observed_mark_paths_cannot_be_ranked_together(self):
        doc=scenario()
        ev=doc['candidates'][1]['ledger']['events']
        ev.insert(-1,event('PRICE_MARK','different_path','09:59',price='2400'))
        with self.assertRaisesRegex(ValueError,'NONCOMPARABLE_MARK_OR_CAPITAL'):
            run(doc)

    def test_p1_exit_cost_cannot_bypass_minimum_final_equity(self):
        doc=scenario();doc['candidates']=doc['candidates'][1:]
        doc['constraints']['minimum_final_equity']='99.85'
        out=run(doc)
        self.assertFalse(out['candidates'][0]['eligible'])
        self.assertIn('MIN_EXIT_ADJUSTED_EQUITY',out['candidates'][0]['rejection_reasons'])

    def test_order_cumulative_partial_fill_cannot_overfill(self):
        doc=scenario(); ev=doc['candidates'][0]['ledger']['events']
        repeated=copy.deepcopy(ev[1]);repeated.update(id='overfill',at='2026-11-16T09:02:00Z')
        ev.insert(2,repeated)
        with self.assertRaisesRegex(ValueError,'ORDER_OVERFILL'):run(doc)

    def test_duplicate_fee_and_positive_fee_rejected(self):
        for repeated in (False,True):
            doc=scenario();ev=doc['candidates'][0]['ledger']['events']
            if repeated:
                fee=copy.deepcopy(ev[2]);fee['id']='fee_dup';ev.insert(3,fee)
                error='FEE_FILL_LINK'
            else:ev[2]['amount']='0.01';error='FEE_SIGN'
            with self.subTest(repeated=repeated),self.assertRaisesRegex(ValueError,error):run(doc)

    def test_paired_positive_negative_total_stays_negative_after_deposit(self):
        doc=scenario();doc['candidates'][1]['ledger']=ledger('20',True,extra_margin=True)
        out=run(doc);bad=out['candidates'][1]
        self.assertGreater(D(bad['completed_grid_net']),0)
        self.assertLess(D(bad['total_marked_pnl']),0)
        self.assertLess(D(bad['exit_adjusted_pnl']),0)
        self.assertEqual(out['synthetic_winner'],'A')
        self.assertEqual(D(bad['marked_equity'])-D(bad['external_flows']),D(bad['total_marked_pnl']))

    def test_long_short_partial_fifo_independent_equity_and_funding(self):
        for side in ('LONG','SHORT'):
            sign=D(1 if side=='LONG' else -1)
            ev=[event('BOT_START','start','09:00',initial='100',actual_margin='80',reserved_margin='20',
                      multiplier='1',order_qty='0.02',price='1800')]
            for ident,minute,qty,price in [('o1','09:01','0.01','1800'),('o2','09:03','0.01','1820')]:
                ev.extend([event('GRID_ORDER_FILLED',ident,minute,order='open',group='g',group_qty='0.02',
                                 leg='OPEN',qty=qty,price=price,order_qty='0.02'),
                           event('FEE','fee_'+ident,minute,fill=ident,amount='-0.01')])
            ev.extend([event('FUNDING','fund_before','09:04',amount='-0.03'),
                       event('GRID_ORDER_FILLED','close','09:05',order='close',group='g',group_qty='0.02',
                             leg='CLOSE',qty='0.01',price='1810',order_qty='0.02'),
                       event('FEE','fee_close','09:05',fill='close',amount='-0.01'),
                       event('FUNDING','fund_after','09:06',amount='0.01'),
                       event('ADD_MARGIN_ONLY','in','09:07',amount='20'),
                       event('REDUCE_MARGIN','out','09:08',amount='5'),
                       event('PRICE_MARK','end','10:00',price='1840')])
            for item in ev:item['side']=side
            doc=scenario();doc['constraints']['minimum_completed_groups']=0
            doc['candidates']=[candidate('mirror',25,requested_order_qty='0.029',
                                         ledger=dict(schema='A6_GRID_EVENTS_V1',source='SYNTHETIC_REPLAY',
                                                     as_of=doc['as_of'],events=ev))]
            out=run(doc)['candidates'][0]
            gross=(D('1810')-D('1800'))*D('.01')*sign
            upl=(D('1840')-D('1820'))*D('.01')*sign
            total=gross+upl-D('.03')-D('.03')+D('.01')
            self.assertEqual(D(out['realized_gross']),gross)
            self.assertEqual(D(out['open_unrealized']),upl)
            self.assertEqual(D(out['total_marked_pnl']),total)
            self.assertEqual(D(out['marked_equity']),D(115)+total)
            self.assertEqual(D(out['estimated_unwind_cost']),D('.0368'))
            self.assertEqual(D(out['exit_adjusted_pnl']),total-D('.0368'))

    def test_strategy_investment_is_cashflow_not_profit(self):
        doc=scenario();ev=doc['candidates'][0]['ledger']['events']
        ev.insert(-1,event('ADD_STRATEGY_INVESTMENT','strategy','09:07',amount='20',order_qty='0.01',
                           actual_margin_delta='15',reserved_margin_delta='5',revision='add1'))
        row=run(doc)['candidates'][0]
        self.assertEqual(D(row['total_marked_pnl']),D('.08'))
        self.assertEqual(D(row['marked_equity']),D('120.08'))

    def test_signed_funding_changes_equity_once(self):
        for amount in ('-2','2'):
            doc=scenario();ev=doc['candidates'][0]['ledger']['events']
            ev.insert(-1,event('FUNDING','funding','09:08',amount=amount))
            row=run(doc)['candidates'][0]
            self.assertEqual(D(row['total_marked_pnl']),D('.08')+D(amount))
            self.assertEqual(D(row['marked_equity']),D('100.08')+D(amount))

    def test_fill_cannot_declare_larger_order_than_floored_configuration(self):
        doc=scenario();doc['candidates'][0]['ledger']['events'][1]['order_qty']='0.02'
        with self.assertRaisesRegex(ValueError,'EXPLICIT_FROZEN_ORDER_QTY_REQUIRED'):run(doc)

    def test_margin_only_does_not_increase_order_quantity(self):
        doc=scenario();doc['candidates'][0]['ledger']=ledger(extra_margin=True)
        doc['candidates'][0]['ledger']['events'][1]['order_qty']='0.02'
        with self.assertRaisesRegex(ValueError,'EXPLICIT_FROZEN_ORDER_QTY_REQUIRED'):run(doc)


if __name__=='__main__':unittest.main()
