"""Step06 historical PIT non-admission and synthetic router tests."""
import copy
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from ..forecast import step05_offline as s05
from . import router

T=datetime(2026,11,10,10,tzinfo=timezone.utc)
H='a'*64
def iso(d):return d.isoformat().replace('+00:00','Z')

def spec(h,prob=0.7,*,synthetic=True):
    d=dict(instrument='ETH-USDT-SWAP',horizon=h,issued_at=iso(T),
           target_start=iso(T+timedelta(hours=1)),
           target_end=iso(T+timedelta(hours=1)+s05.HORIZONS[h]),
           reference_price=1800.,reference_price_basis='TRADE',
           model_version='S06_TEST_MODEL',up_pct=.02,down_pct=.02,
           feature_asof=iso(T-timedelta(hours=1)),source_received_at=iso(T),
           feature_sha256=H,source_receipt_sha256=H,calibration_receipt_sha256=H,
           model_sha256=H,config_sha256=H,upstream_gate='READY',
           source_grade='SYNTHETIC_TEST_ONLY' if synthetic else 'DIRECT_REAL_UNVERIFIED',
           calibration_status='SYNTHETIC_TEST_ONLY' if synthetic else 'CALIBRATED_EVIDENCE_PRESENT',
           probabilities={'up_first':prob},return_quantiles={'0.5':.01},
           mae_quantiles={'0.5':.01,'0.9':.03})
    if synthetic:d['mode']='SYNTHETIC_TEST_ONLY'
    return d

class TestStep06(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.ledger=s05.ForecastLedger(Path(self.tmp.name)/'vintages.sqlite',create=True)
        self.addCleanup(self.ledger.close)
    def build(self,prob=.7,*,synthetic=True,mutate=None):
        ids=[]
        for h in s05.HORIZONS:
            p=spec(h,prob,synthetic=synthetic)
            if mutate:mutate(h,p)
            ids.append(self.ledger.issue(p))
        return ids
    def route(self,ids,**kw):
        return router.route(self.ledger,ids,iso(T),**kw)
    def test_real_unverified_always_wait(self):
        ids=self.build(synthetic=False)
        r=self.route(ids,allow_synthetic=True)
        self.assertEqual(r['decision'],'WAIT')
        self.assertEqual(r['status'],'ABSTAIN')
        self.assertEqual(r['PIT_VALID'],0)
        self.assertFalse(r['numeric_direction_admitted'])
    def test_synthetic_opt_in_required(self):
        ids=self.build()
        self.assertEqual(self.route(ids)['decision'],'WAIT')
    def test_synthetic_long(self):
        x=self.route(self.build(.8),allow_synthetic=True)
        self.assertEqual((x['decision'],x['status']),('LONG_GRID','SYNTHETIC_TEST_ONLY'))
        self.assertEqual(x['FORMAL_TRADE_PERMISSION'],'DENY')
        self.assertFalse(x['numeric_direction_admitted'])
    def test_synthetic_short(self):
        self.assertEqual(self.route(self.build(.2),allow_synthetic=True)['decision'],'SHORT_GRID')
    def test_synthetic_neutral(self):
        self.assertEqual(self.route(self.build(.50),allow_synthetic=True)['decision'],'NEUTRAL_GRID')
    def test_synthetic_conflict_wait(self):
        ids=self.build(.7,mutate=lambda h,p:p['probabilities'].update(up_first=.2) if h=='3H' else None)
        self.assertEqual(self.route(ids,allow_synthetic=True)['decision'],'WAIT')
    def test_synthetic_tail_risk_wait(self):
        ids=self.build(mutate=lambda h,p:p['mae_quantiles'].update({'0.9':.15}) if h=='20D' else None)
        self.assertEqual(self.route(ids,allow_synthetic=True)['decision'],'WAIT')
    def test_missing_mae_p90_wait(self):
        ids=self.build(mutate=lambda h,p:p['mae_quantiles'].pop('0.9') if h=='1H' else None)
        self.assertEqual(self.route(ids,allow_synthetic=True)['decision'],'WAIT')
    def test_asymmetric_barriers_wait(self):
        ids=self.build(mutate=lambda h,p:p.update(down_pct=.03))
        self.assertEqual(self.route(ids,allow_synthetic=True)['decision'],'WAIT')
    def test_missing_and_duplicate_horizon_wait(self):
        ids=self.build()
        self.assertEqual(self.route(ids[:8],allow_synthetic=True)['decision'],'WAIT')
        self.assertEqual(self.route(ids[:-1]+[ids[0]],allow_synthetic=True)['decision'],'WAIT')
    def test_mixed_reference_or_model_wait(self):
        ids=self.build(mutate=lambda h,p:p.update(reference_price=1900.) if h=='24H' else None)
        self.assertEqual(self.route(ids,allow_synthetic=True)['decision'],'WAIT')
    def test_future_issue_cannot_be_used(self):
        ids=self.build()
        r=router.route(self.ledger,ids,iso(T-timedelta(minutes=1)),allow_synthetic=True)
        self.assertEqual(r['decision'],'WAIT')
        self.assertEqual(r['status'],'ABSTAIN')
    def test_stale_decision_and_future_source(self):
        ids=self.build()
        self.assertEqual(router.route(self.ledger,ids,iso(T+timedelta(hours=2)),
                                      allow_synthetic=True)['decision'],'WAIT')
        def poisoned(h,p):p['source_received_at']=iso(T+timedelta(seconds=1))
        with self.assertRaisesRegex(ValueError,'FUTURE_SOURCE_VISIBLE_AT_ISSUE'):
            self.build(mutate=poisoned)
    def test_vintage_tamper_detected_even_after_ledger_look_up(self):
        ids=self.build()
        stored=self.ledger.forecast(ids[0])
        stored['probabilities']['up_first']=.01
        original=self.ledger.forecast
        self.ledger.forecast=lambda ident:stored if ident==ids[0] else original(ident)
        self.assertEqual(self.route(ids,allow_synthetic=True)['decision'],'WAIT')
    def test_no_numeric_from_real_unverified_ready(self):
        ids=self.build(synthetic=False)
        self.assertTrue(all(self.ledger.forecast(i)['probabilities'] is None for i in ids))
        r=self.route(ids,allow_synthetic=True)
        self.assertEqual(r['direction_source'],'NO_ADMITTED_REAL_DIRECTION')
    def test_15_day_historical_no_pit_replay(self):
        dates=[{'decision_at':f'2026-11-{d:02d}T12:00:00Z','vintage_ids':[]}
               for d in range(1,16)]
        r=router.retrospective_no_pit_replay(self.ledger,dates)
        self.assertEqual(r['observed'],15)
        self.assertEqual(r['real_admitted'],0)
        self.assertTrue(all(d['decision']=='WAIT' for d in r['decisions']))
        self.assertEqual(r['STEP07'],'NOT_AUTHORIZED')
    def test_unsorted_historical_replay_rejected(self):
        dates=[{'decision_at':'2026-11-02T12:00:00Z','vintage_ids':[]},
               {'decision_at':'2026-11-01T12:00:00Z','vintage_ids':[]}]
        with self.assertRaisesRegex(ValueError,'REPLAY_ORDER_OR_RANGE'):
            router.retrospective_no_pit_replay(self.ledger,dates)
    def test_future_historical_vintage_is_not_admitted(self):
        ids=self.build(.8)
        dates=[{'decision_at':'2026-11-01T12:00:00Z','vintage_ids':ids}]
        r=router.retrospective_no_pit_replay(self.ledger,dates)
        self.assertEqual(r['decisions'][0]['decision'],'WAIT')
    def test_synthetic_historical_vintage_never_upgrades_replay(self):
        ids=self.build(.8)
        dates=[{'decision_at':iso(T),'vintage_ids':ids}]
        r=router.retrospective_no_pit_replay(self.ledger,dates)
        self.assertEqual(r['decisions'][0]['status'],'ABSTAIN')

if __name__=='__main__':unittest.main()
