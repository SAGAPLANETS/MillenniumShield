"""Deterministic Step08 tests; no real data or network access."""
import copy
import unittest
from ..a6 import grid
from decimal import Decimal
from . import equity


def event(kind, ident, moment, **extra):
    return dict(id=ident, type=kind, at='2026-11-16T'+moment+':00Z',
                instrument='ETH-USDT-SWAP', side='SHORT', currency='USDT', **extra)


def ledger(spread='10', extra_open=False, extra_margin=False, omit_fee=False):
    buy = str(1800-int(spread))
    events=[
        event('BOT_START','s0','09:00',initial='100',actual_margin='80',
              reserved_margin='20',multiplier='1',order_qty='0.01',price='1800'),
        event('GRID_ORDER_FILLED','popen','09:01',order='O1',group='g1',group_qty='0.01',
              leg='OPEN',qty='0.01',price='1800',order_qty='0.01'),
        event('FEE','fopen','09:02',fill='popen',amount='-0.01'),
        event('GRID_ORDER_FILLED','pclose','09:03',order='O2',group='g1',group_qty='0.01',
              leg='CLOSE',qty='0.01',price=buy,order_qty='0.01'),
        event('FEE','fclose','09:04',fill='pclose',amount='-0.01'),
    ]
    if extra_open:
        events += [event('GRID_ORDER_FILLED','xopen','09:05',order='O3',group='g2',
                         group_qty='0.01',leg='OPEN',qty='0.01',price='1770',order_qty='0.01'),
                   event('FEE','fx','09:06',fill='xopen',amount='-0.01')]
    if extra_margin:
        events.append(event('ADD_MARGIN_ONLY','add','09:07',amount='10'))
    if omit_fee:
        events=[e for e in events if e['id']!='fopen']
    events.append(event('PRICE_MARK','mark','10:00',price='1800'))
    return dict(schema='A6_GRID_EVENTS_V1', source='SYNTHETIC_REPLAY',
                as_of='2026-11-16T10:00:00Z',events=events)


def candidate(name, grids, spread='10', extra_open=False, **kwargs):
    c=dict(id=name,grids=grids,requested_order_qty='0.0199',lot_size='0.01',
           exit_fee_rate='0.001',exit_slippage_rate='0.001',
           ledger=ledger(spread,extra_open))
    c.update(kwargs)
    return c


def scenario():
    return dict(schema='STEP08_GRID_EQUITY_COMPARE_V1',source='SYNTHETIC_REPLAY',
                as_of='2026-11-16T10:00:00Z',
                constraints=dict(minimum_completed_groups=1,
                                 minimum_final_equity='1',
                                 max_sampled_notional_over_equity='20'),
                candidates=[candidate('A',25,'10'),candidate('B',27,'20',True)])


def run(doc):
    raw=grid.encoded(doc)
    return equity.compare(raw,grid.sha(raw))


class OfflineEquityTest(unittest.TestCase):
    def test_objective_rejects_paired_profit_trap(self):
        out=run(scenario())
        a,b=out['candidates']
        self.assertGreater(float(b['completed_grid_net']),float(a['completed_grid_net']))
        self.assertLess(float(b['total_marked_pnl']),float(a['total_marked_pnl']))
        self.assertEqual(out['synthetic_winner'],'A')
        self.assertEqual(out['true_optimum'],'NOT_IDENTIFIED')
        self.assertEqual(a['total_marked_pnl'],'0.08')
        self.assertEqual(Decimal(a['exit_adjusted_pnl']),Decimal('0.08'))
        self.assertEqual(b['total_marked_pnl'],'-0.13')
        self.assertEqual(Decimal(b['estimated_unwind_cost']),Decimal('0.036'))
        self.assertEqual(Decimal(b['exit_adjusted_pnl']),Decimal('-0.166'))
    def test_lot_floor_never_round_nearest(self):
        self.assertEqual(equity.quantity_floor('0.0199','0.01'),grid.num('0.01'))
        with self.assertRaisesRegex(ValueError,'LOT_SIZE_ROUNDED_TO_ZERO'):
            equity.quantity_floor('0.0099','0.01')
    def test_bad_lot_on_filled_order(self):
        d=scenario()
        d['candidates'][1]['ledger']['events'][1]['qty']='0.009'
        with self.assertRaisesRegex(ValueError,'FILL_QTY_NOT_LOT_MULTIPLE'):
            run(d)
    def test_missing_execution_fee_rejected(self):
        d=scenario()
        d['candidates'][0]['ledger']=ledger(omit_fee=True)
        with self.assertRaisesRegex(ValueError,'MISSING_EXECUTED_FEES'):
            run(d)
    def test_incomplete_order_size_unverified(self):
        d=scenario();d['candidates'][0]['ledger']['events'][1].pop('order_qty')
        with self.assertRaisesRegex(ValueError,'EXPLICIT_FROZEN_ORDER_QTY_REQUIRED'):
            run(d)
    def test_cashflow_not_counted_as_profit(self):
        d=scenario();d['candidates'][0]['ledger']=ledger(extra_margin=True)
        out=run(d)
        a=out['candidates'][0]
        self.assertEqual(a['external_flows'],'110')
        self.assertEqual(a['marked_equity'],'110.08')
        self.assertEqual(a['total_marked_pnl'],'0.08')
    def test_same_mark_and_initial_required(self):
        d=scenario()
        d['candidates'][1]['ledger']['events'][-1]['price']='1801'
        with self.assertRaisesRegex(ValueError,'NONCOMPARABLE_MARK_OR_CAPITAL'):
            run(d)
    def test_same_mark_clock_required(self):
        d=scenario()
        d['candidates'][1]['ledger']['events'][-1]['at']='2026-11-16T09:50:00Z'
        with self.assertRaisesRegex(ValueError,'FINAL_MARK_REQUIRED'):
            run(d)
    def test_risk_gate_all_candidates_blocked(self):
        d=scenario();d['constraints']['max_sampled_notional_over_equity']='0.00001'
        out=run(d)
        self.assertEqual(out['status'],'NO_ELIGIBLE_SYNTHETIC_CANDIDATE')
        self.assertIsNone(out['synthetic_winner'])
    def test_no_market_data_fail_closed(self):
        d=scenario();d.update(source='NO_MARKET_DATA',candidates=[])
        out=run(d)
        self.assertEqual(out['status'],equity.BLOCKED)
        self.assertIsNone(out['synthetic_winner'])
    def test_source_and_hash_scope(self):
        d=scenario();d['source']='REAL'
        with self.assertRaisesRegex(ValueError,'SOURCE_NOT_ADMITTED'):
            run(d)
        d=scenario();raw=grid.encoded(d)
        with self.assertRaisesRegex(ValueError,'INPUT_SHA'):
            equity.compare(raw,'0'*64)
    def test_duplicate_candidate_refused(self):
        d=scenario();d['candidates'][1]['id']='A'
        with self.assertRaisesRegex(ValueError,'DUPLICATE_OR_INVALID_CANDIDATE'):
            run(d)


if __name__=='__main__':
    unittest.main()
