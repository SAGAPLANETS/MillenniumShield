"""Adversarial deterministic offline Step07 tests. No network or account reads."""
import copy
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from ..forecast import step05_offline as s05
from ..step06 import test_router as fixture
from . import survival as s07

T, iso = fixture.T, fixture.iso


def policy():
    return dict(instrument='ETH-USDT-SWAP',reference_price=1800.,
                lower=1600.,upper=2000.,grid_spacing=10.,
                buffer_pct=.04,move_trigger_pct=.01,move_distance=250.,
                cooldown_seconds=60,confirm_ticks=2,max_moves=2,
                cancel_cost=1.,rebuild_cost=2.,slippage_cost=1.,
                rebuild_budget=9.,risk_budget=15.,lot_size=.01,min_qty=.01,
                contract_multiplier=.01,contract_spec_grade='SYNTHETIC_TEST_ONLY')


def tick(name, seconds, trade, mark=None):
    at=T+timedelta(seconds=seconds)
    return dict(event_id=name,kind='TICK',at=iso(at),
                received_at=iso(at+timedelta(seconds=1)),
                trade_price=float(trade),
                mark_price=float(mark if mark is not None else trade),
                source_grade='SYNTHETIC_TEST_ONLY')


def bar(name, seconds, low, high):
    at=T+timedelta(seconds=seconds)
    return dict(event_id=name,kind='OHLC',at=iso(at),
                received_at=iso(at+timedelta(seconds=1)),
                open=1800.,high=float(high),low=float(low),
                close=1800.,mark_close=1800.,
                source_grade='SYNTHETIC_TEST_ONLY')


class OfflineSurvival(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger=s05.ForecastLedger(Path(self.tmp.name)/'vintages.sqlite',create=True)
        self.addCleanup(self.ledger.close)
        self.ids=self.issue(.8)
    def issue(self,prob=.8,*,synthetic=True):
        ids=[]
        for h in s05.HORIZONS:
            ids.append(self.ledger.issue(fixture.spec(h,prob,synthetic=synthetic)))
        return ids
    def evaluate(self,events=None,config=None,ids=None,allow_synthetic=True):
        return s07.research(self.ledger, self.ids if ids is None else ids,
                            iso(T), policy() if config is None else config,
                            [] if events is None else events,
                            allow_synthetic=allow_synthetic)
    def test_real_route_refuses_range_even_with_config(self):
        ids=self.issue(.8,synthetic=False)
        r=self.evaluate(ids=ids)
        self.assertEqual((r['phase'],r['status']),('WAIT','ABSTAIN'))
        self.assertIsNone(r['candidate'])
        self.assertEqual(r['FORMAL_TRADE_PERMISSION'],'DENY')
    def test_explicit_synthetic_opt_in_required(self):
        r=self.evaluate(allow_synthetic=False)
        self.assertEqual((r['phase'],r['candidate']),('WAIT',None))
    def test_synthetic_initial_range_no_execution_claim(self):
        r=self.evaluate()
        self.assertEqual((r['status'],r['phase']),('SYNTHETIC_TEST_ONLY','ACTIVE'))
        self.assertFalse(r['executable'])
        self.assertEqual(r['trade_action'],'NO_TRADE')
        self.assertEqual(r['candidate']['executability'],'UNVERIFIED')
        self.assertEqual((r['candidate']['lower'],r['candidate']['upper']),(1600.,2000.))
        self.assertEqual(r['PIT_VALID'],0)
    def test_long_two_confirmed_ticks_then_move_with_cost(self):
        r=self.evaluate([tick('a',61,2020),tick('b',62,2030)])
        self.assertEqual(r['phase'],'ACTIVE')
        c=r['candidate']
        self.assertEqual((c['lower'],c['upper']),(1850.,2250.))
        self.assertEqual(c['spent_synthetic'],4.)
        self.assertEqual(c['move_count'],1)
        self.assertEqual([v['kind'] for v in r['journal']],['MOVE_CANDIDATE'])
    def test_short_direction_migrates_opposite_side(self):
        ids=self.issue(.2)
        r=self.evaluate([tick('a',61,1570),tick('b',62,1560)],ids=ids)
        self.assertEqual(r['direction'],'SHORT_GRID')
        self.assertEqual((r['candidate']['lower'],r['candidate']['upper']),(1350.,1750.))
    def test_neutral_never_migrates(self):
        ids=self.issue(.5)
        r=self.evaluate([tick('a',61,1910,1940),tick('b',62,1900,1950)],ids=ids)
        self.assertEqual(r['direction'],'NEUTRAL_GRID')
        self.assertEqual(r['candidate']['move_count'],0)
        self.assertEqual(r['phase'],'FROZEN_ADD')
    def test_mark_adverse_freeze_and_no_unfreeze(self):
        r=self.evaluate([tick('a',2,1800,1660),tick('b',200,1900,1900)])
        self.assertEqual(r['phase'],'FROZEN_ADD')
        self.assertTrue(r['candidate']['add_frozen'])
        self.assertEqual(r['candidate']['move_count'],0)
    def test_mark_breach_terminal_and_no_fake_stop_fills(self):
        r=self.evaluate([tick('a',2,1800,1590),tick('b',200,2200,2200)])
        self.assertEqual(r['phase'],'BREACHED')
        self.assertEqual(r['trade_action'],'NO_TRADE')
        self.assertEqual(len(r['journal']),1)
    def test_historical_ohlc_high_low_double_touch_abstains_from_order(self):
        r=self.evaluate([bar('k',120,1550,2050)])
        self.assertEqual(r['phase'],'AMBIGUOUS_ORDER')
        self.assertEqual(r['candidate']['move_count'],0)
        self.assertTrue(r['candidate']['add_frozen'])
    def test_ohlc_one_sided_intrabar_trigger_also_ambiguous(self):
        r=self.evaluate([bar('k',120,1750,2050)])
        self.assertEqual(r['phase'],'AMBIGUOUS_ORDER')
    def test_ohlc_safe_bars_do_not_create_fills(self):
        r=self.evaluate([bar('k',120,1750,1850)])
        self.assertEqual(r['phase'],'ACTIVE')
        self.assertEqual(r['candidate']['spent_synthetic'],0.)
    def test_cooldown_prevents_early_recenter(self):
        r=self.evaluate([tick('a',2,2020),tick('b',3,2030)])
        self.assertEqual(r['candidate']['move_count'],0)
        self.assertEqual(r['journal'][-1]['kind'],'COOLDOWN')
    def test_cooldown_then_new_trigger_required(self):
        r=self.evaluate([tick('a',61,2020),tick('b',62,2030),
                    tick('c',63,2300),tick('d',64,2310)])
        self.assertEqual(r['candidate']['move_count'],1)
    def test_unfunded_cancel_rebuild_slippage_freezes(self):
        p=policy();p['rebuild_budget']=2.
        r=self.evaluate([tick('a',61,2020),tick('b',62,2030)],config=p)
        self.assertEqual(r['phase'],'FROZEN_ADD')
        self.assertEqual(r['journal'][-1]['reason'],'CANCEL_REBUILD_SLIPPAGE_UNFUNDED')
        self.assertEqual(r['candidate']['spent_synthetic'],0.)
    def test_large_gap_not_recentered_into_invalid_range(self):
        r=self.evaluate([tick('a',61,2700),tick('b',62,2750)])
        self.assertEqual(r['phase'],'FROZEN_ADD')
        self.assertEqual(r['journal'][-1]['reason'],'GAP_OR_UNSAFE_RECENTER')
    def test_duplicate_event_is_idempotent(self):
        events=[tick('a',61,2020),tick('b',62,2030)]
        a=self.evaluate(events)
        b=self.evaluate([events[0],events[0]]+events[1:])
        self.assertEqual(a,b)
        self.assertEqual(a['observed_unique'],2)
    def test_conflicting_duplicate_rejects_all_numeric(self):
        a=tick('a',61,2020)
        b=tick('a',61,2030)
        r=self.evaluate([a,b])
        self.assertEqual((r['phase'],r['candidate']),('WAIT',None))
    def test_event_out_of_order_or_hidden_receipt_abstains(self):
        a=tick('a',61,1800);b=tick('b',60,1800)
        for events in ([a,b],[tick('a',-1,1800)]):
            self.assertEqual(self.evaluate(events)['phase'],'WAIT')
        e=tick('a',61,1800)
        e['received_at']=iso(T+timedelta(seconds=60))
        self.assertEqual(self.evaluate([e])['phase'],'WAIT')
    def test_future_receipt_processed_only_at_received_clock(self):
        a=tick('a',61,2020)
        b=tick('b',62,2030)
        b['received_at']=iso(T+timedelta(seconds=200))
        r=self.evaluate([a,b])
        self.assertEqual(r['candidate']['move_count'],1)
        self.assertEqual(r['journal'][0]['at'],s05.iso(s05.stamp(b['received_at'])))
    def test_reject_zero_missing_or_unknown_costs(self):
        for change in ('zero','missing','unknown'):
            p=policy()
            if change=='zero':p['cancel_cost']=0
            elif change=='missing':p.pop('slippage_cost')
            else:p['mystery']=123
            r=self.evaluate(config=p)
            self.assertEqual(r['phase'],'WAIT')
            self.assertIsNone(r['candidate'])
    def test_policy_reference_source_and_contract_grade_pinned(self):
        for key,value in [('reference_price',1801.),('instrument','BTC-USDT-SWAP'),
                          ('contract_spec_grade','DIRECT_REAL'),
                          ('lot_size',0.),('min_qty',0.),('risk_budget',0.),
                          ('lower',2500.),('upper',1500.),
                          ('buffer_pct',.8),('move_distance',500.)]:
            with self.subTest(key=key):
                p=policy();p[key]=value
                self.assertEqual(self.evaluate(config=p)['phase'],'WAIT')
    def test_tail_buffer_guard(self):
        p=policy();p['buffer_pct']=.01
        self.assertEqual(self.evaluate(config=p)['phase'],'WAIT')
    def test_mixed_nine_horizons_not_accepted(self):
        self.assertEqual(self.evaluate(ids=self.ids[:8])['phase'],'WAIT')
    def test_nan_inf_and_negative_event_never_executable(self):
        for value in (float('nan'),float('inf'),-1.,0.):
            with self.subTest(value=value):
                r=self.evaluate([tick('a',61,value)])
                self.assertEqual(r['phase'],'WAIT')
                self.assertIsNone(r['candidate'])
    def test_non_synthetic_receipt_never_accepted(self):
        e=tick('a',61,1800);e['source_grade']='UNVERIFIED_REAL'
        self.assertEqual(self.evaluate([e])['phase'],'WAIT')
    def test_repeated_price_oscillation_no_migration(self):
        events=[tick(str(i),60+i,2020 if i%2 else 1800)
                for i in range(10)]
        r=self.evaluate(events)
        self.assertEqual(r['candidate']['move_count'],0)
    def test_output_is_deterministic_and_replay_is_offline(self):
        e=[tick('a',61,2020),tick('b',62,2030)]
        self.assertEqual(self.evaluate(e)['output_sha256'],self.evaluate(copy.deepcopy(e))['output_sha256'])
        self.assertEqual(self.evaluate(e)['REAL_ACCOUNT_VALIDATED'],'NO')
        self.assertEqual(self.evaluate(e)['AUTO_TRADE'],'PROHIBITED')
    def test_time_and_flag_types_are_strict(self):
        with self.assertRaisesRegex(ValueError,'SYNTHETIC_FLAG_TYPE'):
            self.evaluate(allow_synthetic=1)
        p=policy();p['confirm_ticks']=True
        self.assertEqual(self.evaluate(config=p)['phase'],'WAIT')

if __name__=='__main__':
    unittest.main()
