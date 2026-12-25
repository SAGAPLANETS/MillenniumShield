"""V3 acceptance: exercises frozen A6 calculation and actual FIFO inventory."""
import copy
import unittest
from decimal import Decimal as D
from ..a6 import grid as a6
from ..step08 import optimizer as opt
from . import sandbox as sim

ASOF='2026-11-16T10:00:00Z'
def e(kind,identity,time,side='SHORT',**extra):
    return dict(id=identity,type=kind,at='2026-11-16T'+time+':00Z',
                instrument='ETH-USDT-SWAP',side=side,currency='USDT',**extra)
def fixture(*,mark='1780',qty='3.77',side='SHORT',with_fee=True,
            funding='-0.02', extra_complete=False, initial='168'):
    events=[e('BOT_START','start','09:00',side,initial=initial,actual_margin=initial,
              reserved_margin='0',multiplier='0.01',order_qty=qty,price='1780')]
    for index,entry in enumerate(('1720','1740','1760'),1):
        ev_id='open'+str(index)
        events.append(e('GRID_ORDER_FILLED',ev_id,'09:%02d'%(index*2),side,
                        order='ord'+str(index),group='gr'+str(index),
                        group_qty=qty,leg='OPEN',qty=qty,price=entry,order_qty=qty))
        if with_fee:events.append(e('FEE','fee'+str(index),'09:%02d'%(index*2+1),side,
                                    fill=ev_id,amount='-0.01'))
    if extra_complete:
        events += [e('GRID_ORDER_FILLED','popen','09:10',side,order='O4',group='g4',
                     group_qty=qty,leg='OPEN',qty=qty,price='1800',order_qty=qty),
                   e('FEE','fopen','09:11',side,fill='popen',amount='-0.01'),
                   e('GRID_ORDER_FILLED','pclose','09:12',side,order='O5',group='g4',
                     group_qty=qty,leg='CLOSE',qty=qty,price='1792',order_qty=qty),
                   e('FEE','fclose','09:13',side,fill='pclose',amount='-0.01')]
    events += [e('FUNDING','fund','09:20',side,amount=funding),
               e('PRICE_MARK','mark','10:00',side,price=mark)]
    return dict(schema='A6_GRID_EVENTS_V1',source='SYNTHETIC_REPLAY',
                as_of=ASOF,events=events)
def spec(**override):
    d=dict(instrument='ETH-USDT-SWAP',ct_val='0.01',lot_sz='0.01',min_sz='0.01',
           source_grade='SYNTHETIC_TEST_ONLY',version='FIXTURE-1',
           issued_at='2026-11-16T08:00:00Z',
           received_at='2026-11-16T08:01:00Z',as_of=ASOF)
    d.update(override);return d
def args(doc=None,**changes):
    doc=fixture() if doc is None else doc
    obj=dict(ledger_raw=a6.encoded(doc),ledger_sha256=a6.sha(a6.encoded(doc)),
             contract_spec=spec())
    obj.update(changes);return obj

def run_sim(doc=None,**changes):
    kw=dict(args(doc),target_mark='1880',exit_fee_rate='0.0005',
            exit_slippage_rate='0.001')
    kw.update(changes)
    return sim.simulate_five_actions(**kw)

class V3A6IntegrationTests(unittest.TestCase):
    def test_a6_cashflows_funding_and_fees_match(self):
        cfg=args(); result=opt.evaluate_net_equity(**cfg)
        a6_result=a6.calculate(cfg['ledger_raw'],cfg['ledger_sha256'])['rows'][-1]
        self.assertEqual(result['marked_equity'],D(a6_result['scenario_equity']))
        self.assertEqual(result['realized_including_fees_funding'],D('-0.05'))
        self.assertEqual(result['open_contracts'],D('11.31'))
        self.assertIsNone(result['exit_adjusted_equity'])
        self.assertEqual(result['FORMAL_TRADE_PERMISSION'],'DENY')
    def test_a6_exact_quantity_across_stress_marks(self):
        c=args();a=opt.evaluate_net_equity(**c,stress_mark='1880')
        b=opt.evaluate_net_equity(**c,stress_mark='3200')
        self.assertEqual(a['open_contracts'],b['open_contracts'])
        self.assertEqual(a['open_contracts'],D('11.31'))
        self.assertLess(b['marked_equity'],a['marked_equity'])
    def test_step09_current_mark_cannot_requantize_inventory(self):
        a=run_sim();b=run_sim(fixture(mark='3200'))
        self.assertEqual(a['existing_open_contracts'],b['existing_open_contracts'])
        self.assertEqual(a['existing_lots'],b['existing_lots'])
        self.assertNotEqual(a['source_current_mark'],b['source_current_mark'])
    def test_no_arbitrary_realized_pnl_in_either_api(self):
        with self.assertRaises(TypeError):
            opt.evaluate_net_equity(**args(),verified_realized_pnl='999999999')
        with self.assertRaises(TypeError):
            run_sim(realized_pnl='1000000')
    def test_rehashing_bad_faux_income_fails(self):
        d=fixture();d['events'].insert(-1,e('REALIZED_PROFIT','payout','09:30',amount='999999999'))
        with self.assertRaises(ValueError):opt.evaluate_net_equity(**args(d))
    def test_reject_hash_mismatch(self):
        with self.assertRaisesRegex(ValueError,'A6_SHA_MISMATCH'):
            opt.evaluate_net_equity(**args(ledger_sha256='0'*64))
    def test_reject_unknown_real_source(self):
        d=fixture();d['source']='REAL_ACCOUNT'
        with self.assertRaisesRegex(ValueError,'NO_REAL_LEDGER_ADMISSION'):
            opt.evaluate_net_equity(**args(d))
    def test_reject_missing_fee(self):
        with self.assertRaises(ValueError):opt.evaluate_net_equity(**args(fixture(with_fee=False)))
    def test_reject_event_after_cutoff(self):
        d=fixture();d['events'].insert(-1,e('FUNDING','future','10:05',amount='1'))
        with self.assertRaises(ValueError):opt.evaluate_net_equity(**args(d))
    def test_minimum_order_size_enforced(self):
        with self.assertRaisesRegex(ValueError,'OPEN_BELOW_MIN_SIZE'):
            opt.evaluate_net_equity(**args(contract_spec=spec(min_sz='4')))
    def test_contract_multiplier_pinned(self):
        with self.assertRaisesRegex(ValueError,'MULTIPLIER_MISMATCH'):
            opt.evaluate_net_equity(**args(contract_spec=spec(ct_val='0.1')))
    def test_spec_time_fail_closed(self):
        with self.assertRaisesRegex(ValueError,'SPEC_TIME_ORDER'):
            opt.evaluate_net_equity(**args(contract_spec=spec(received_at='2026-11-17T10:00:00Z')))
    def test_spec_instrument_mixed(self):
        with self.assertRaisesRegex(ValueError,'SPEC_LEDGER_IDENTITY'):
            opt.evaluate_net_equity(**args(contract_spec=spec(instrument='BTC-USDT-SWAP')))
    def test_reduce_floor_by_actual_filled_lot(self):
        o=run_sim();r=o['actions']['REDUCE']
        self.assertEqual(o['existing_open_contracts'],D('11.31'))
        self.assertEqual(r['closed_contracts'],D('5.64'))
        self.assertEqual(r['open_contracts'],D('5.67'))
        self.assertEqual(r['open_contracts']%D('0.01'),D('0'))
        self.assertEqual(r['closed_contracts']+r['open_contracts'],D('11.31'))
    def test_no_bogus_liquidation_boolean(self):
        o=run_sim();self.assertNotIn('liquidated',o['actions']['STOP_ADD'])
        self.assertEqual(o['liquidation_status'],'UNVERIFIED')
        self.assertEqual(o['actions']['EXIT_NOW']['liquidation_status'],'UNVERIFIED')
    def test_rearm_negative_preserves_deficit_and_blocks(self):
        o=run_sim(fixture(mark='5500'))
        now=o['actions']['EXIT_NOW'];arm=o['actions']['EXIT_REARM']
        self.assertLess(now['marked_equity'],D(0))
        self.assertEqual(arm['rearm_budget'],now['marked_equity'])
        self.assertFalse(arm['rearm_eligible'])
        self.assertEqual(arm['reason'],'NEGATIVE_OR_ZERO_EQUITY')
    def test_rearm_positive_still_not_real_action(self):
        o=run_sim();arm=o['actions']['EXIT_REARM']
        self.assertGreater(arm['rearm_budget'],D(0))
        self.assertFalse(arm['rearm_eligible'])
        self.assertEqual(arm['reason'],'REAL_ACCOUNT_AND_REOPEN_COST_UNVERIFIED')
        self.assertFalse(arm['executable'])
    def test_continue_cannot_invent_fill_history(self):
        o=run_sim()
        self.assertEqual(o['actions']['CONTINUE']['new_fill_assumption'],'ZERO_NO_ORDER_EVIDENCE')
        self.assertEqual(o['actions']['CONTINUE']['open_contracts'],o['actions']['STOP_ADD']['open_contracts'])
        self.assertEqual(o['actions']['CONTINUE']['marked_equity'],o['actions']['STOP_ADD']['marked_equity'])
    def test_exit_now_realizes_at_snapshot_mark_and_cost(self):
        o=run_sim();ex=o['actions']['EXIT_NOW']
        self.assertEqual(ex['open_contracts'],D(0))
        self.assertEqual(ex['unrealized_pnl'],D(0))
        self.assertGreater(ex['incurred_close_cost'],D(0))
        current=opt.evaluate_net_equity(**args())['marked_equity']
        self.assertEqual(ex['marked_equity'],current-ex['incurred_close_cost'])
    def test_toy_exit_cost_separately_reported(self):
        o=opt.evaluate_net_equity(**args(),exit_fee_rate='0.0005',exit_slippage_rate='0.001')
        self.assertEqual(o['exit_adjusted_equity'],o['marked_equity']-o['estimated_exit_cost'])
        self.assertGreater(o['estimated_exit_cost'],D(0))
    def test_missing_exit_cost_does_not_default_zero(self):
        o=opt.evaluate_net_equity(**args(),exit_fee_rate='0.0005')
        self.assertIsNone(o['estimated_exit_cost'])
    def test_closed_group_realized_has_a6_proof(self):
        o=opt.evaluate_net_equity(**args(fixture(extra_complete=True)))
        self.assertEqual(o['open_contracts'],D('11.31'))
        self.assertGreater(o['realized_including_fees_funding'],D('-0.05'))
    def test_lot_too_small_for_half_reduction_blocks(self):
        x=run_sim(fixture(qty='0.01'))['actions']['REDUCE']
        self.assertEqual(x['status'],'BLOCKED_MIN_SIZE')
    def test_fee_and_funding_not_reset_by_stress(self):
        a=opt.evaluate_net_equity(**args(),stress_mark='2000')
        b=opt.evaluate_net_equity(**args(),stress_mark='5000')
        self.assertEqual(a['realized_including_fees_funding'],b['realized_including_fees_funding'])
    def test_invalid_rates_fail_closed(self):
        with self.assertRaises(ValueError):run_sim(exit_fee_rate='nan')
        with self.assertRaises(ValueError):run_sim(reduce_fraction='1.5')
        with self.assertRaises(ValueError):run_sim(exit_fee_rate='0',exit_slippage_rate='0')
    def test_explicit_exits_never_authorize_trades(self):
        o=run_sim()
        self.assertEqual(o['AUTO_TRADE'],'PROHIBITED')
        self.assertEqual(o['FORMAL_TRADE_PERMISSION'],'DENY')
        self.assertTrue(all(x['executable'] is False for x in o['actions'].values()))

if __name__=='__main__':unittest.main()
