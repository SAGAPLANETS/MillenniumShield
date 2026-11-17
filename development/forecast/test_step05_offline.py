"""Step05 offline negative/positive unit tests, without collectors or network."""
import copy
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from development.forecast.step05_offline import ForecastLedger, HORIZONS, issue_payload

T = datetime(2026, 11, 17, 12, tzinfo=timezone.utc)
S = lambda d: d.isoformat().replace('+00:00', 'Z')
H = 'a'*64

def spec(horizon='1H'):
    return dict(instrument='ETH-USDT-SWAP',horizon=horizon,
                issued_at=S(T),target_start=S(T+timedelta(hours=1)),
                target_end=S(T+timedelta(hours=1)+HORIZONS[horizon]),
                reference_price=1800.0,up_pct=.02,down_pct=.02,
                feature_asof=S(T-timedelta(hours=1)),source_received_at=S(T),
                feature_sha256=H,source_receipt_sha256=H,calibration_receipt_sha256=H,
                model_sha256=H,config_sha256=H,upstream_gate='READY',
                source_grade='DIRECT_REAL_UNVERIFIED',calibration_status='CALIBRATED_EVIDENCE_PRESENT',
                probabilities={'up_first': .7},return_quantiles={'0.5': .01})

def bars(start, n=1, extremes=None):
    o=[]
    for i in range(n):
        a=start+timedelta(hours=i); b=a+timedelta(hours=1)
        lo,hi=extremes[i] if extremes else (1795,1810)
        o.append(dict(instrument='ETH-USDT-SWAP',open_at=S(a),close_at=S(b),
                      received_at=S(b+timedelta(minutes=1)),receipt_sha256=H,
                      open=1800,high=hi,low=lo,close=1805))
    return o

class OfflineTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/'step05.sqlite'
        self.ledger=ForecastLedger(self.path,create=True)

    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()

    def test_all_nine_horizons_and_vintage_immutable(self):
        ids=[]
        for h in HORIZONS:
            ids.append(self.ledger.issue(spec(h)))
        self.assertEqual(len(set(ids)),9)
        for i in ids:
            self.assertEqual(self.ledger.forecast(i)['PIT_VALID'],0)
        with self.assertRaises(sqlite3.IntegrityError):
            self.ledger.db.execute('UPDATE forecasts SET payload=? WHERE id=?',('{}',ids[0]))
        with self.assertRaises(sqlite3.IntegrityError):
            self.ledger.db.execute('DELETE FROM forecasts WHERE id=?',(ids[0],))

    def test_repeated_issue_is_idempotent(self):
        x=spec(); a=self.ledger.issue(x); b=self.ledger.issue(x)
        self.assertEqual(a,b)
        self.assertEqual(self.ledger.db.execute('SELECT COUNT(*) FROM forecasts').fetchone()[0],1)

    def test_future_source_poison_rejected(self):
        x=spec(); x['source_received_at']=S(T+timedelta(seconds=1))
        with self.assertRaisesRegex(ValueError,'FUTURE_SOURCE_VISIBLE_AT_ISSUE'):
            self.ledger.issue(x)
        x=spec(); x['feature_asof']=S(T+timedelta(days=1))
        with self.assertRaisesRegex(ValueError,'FUTURE_SOURCE_VISIBLE_AT_ISSUE'):
            self.ledger.issue(x)

    def test_bad_horizon_and_early_target_rejected(self):
        x=spec(); x['target_end']=S(T+timedelta(hours=3))
        with self.assertRaisesRegex(ValueError,'TARGET_CLOCK_OR_DURATION'):
            self.ledger.issue(x)
        x=spec(); x['target_start']=S(T)
        with self.assertRaisesRegex(ValueError,'TARGET_CLOCK_OR_DURATION'):
            self.ledger.issue(x)

    def test_blocked_blind_unqualified_and_missing_calibration_abstain(self):
        for k,v in [('upstream_gate','BLOCKED'),('upstream_gate','BLIND'),
                    ('source_grade','RESEARCH_IMPORT_UNVERIFIED'),
                    ('calibration_status','UNVERIFIED'),('calibration_receipt_sha256',None)]:
            x=spec(); x[k]=v; i=self.ledger.issue(x); p=self.ledger.forecast(i)
            self.assertEqual(p['status'],'ABSTAIN')
            self.assertIsNone(p['probabilities'])
            self.assertIsNone(p['return_quantiles'])
            self.assertTrue(p['abstain_reasons'])

    def test_nonfinite_and_crossed_quantiles_rejected(self):
        x=spec(); x['probabilities']['up_first']=float('nan')
        with self.assertRaises(ValueError): self.ledger.issue(x)
        x=spec(); x['return_quantiles']={'0.1':.2,'0.9':-.1}
        with self.assertRaisesRegex(ValueError,'QUANTILE_CROSSING'): self.ledger.issue(x)

    def test_natural_maturity_and_future_truth(self):
        i=self.ledger.issue(spec())
        bs=bars(T+timedelta(hours=1))
        with self.assertRaisesRegex(ValueError,'NOT_NATURALLY_MATURE'):
            self.ledger.mature(i,bs,S(T+timedelta(hours=1,minutes=30)),'SYNTHETIC_TEST_ONLY')
        bs[0]['received_at']=S(T+timedelta(hours=4))
        with self.assertRaisesRegex(ValueError,'TRUTH_FUTURE_OR_EARLY_RECEIPT'):
            self.ledger.mature(i,bs,S(T+timedelta(hours=3)),'SYNTHETIC_TEST_ONLY')
        with self.assertRaisesRegex(ValueError,'UNMATURED_OR_UNKNOWN_VINTAGE'):
            self.ledger.score(i)

    def test_truth_contiguity_and_receipts_required(self):
        i=self.ledger.issue(spec('3H'))
        bs=bars(T+timedelta(hours=1),3)
        bs.pop(1)
        with self.assertRaisesRegex(ValueError,'TRUTH_GAP_OR_OVERRUN'):
            self.ledger.mature(i,bs,S(T+timedelta(hours=5)),'SYNTHETIC_TEST_ONLY')
        bs=bars(T+timedelta(hours=1),3); bs[1]['receipt_sha256']=None
        with self.assertRaisesRegex(ValueError,'TRUTH_RECEIPT_MISSING'):
            self.ledger.mature(i,bs,S(T+timedelta(hours=5)),'SYNTHETIC_TEST_ONLY')

    def test_first_touch_up_brier_and_pinball(self):
        i=self.ledger.issue(spec('3H'))
        bs=bars(T+timedelta(hours=1),3,[(1780,1810),(1790,1840),(1790,1810)])
        t=self.ledger.mature(i,bs,S(T+timedelta(hours=5)),'SYNTHETIC_TEST_ONLY')
        self.assertEqual(t['first_touch'],'UP')
        s=self.ledger.score(i)
        self.assertAlmostEqual(s['brier_up_first'],.09)
        self.assertAlmostEqual(s['mean_pinball_return'],abs(1805/1800-1-.01)/2)
        self.assertEqual(s['status'],'SCORED')

    def test_same_bar_double_touch_order_unresolved(self):
        i=self.ledger.issue(spec())
        t=self.ledger.mature(i,bars(T+timedelta(hours=1),1,[(1750,1850)]),
                             S(T+timedelta(hours=3)),'SYNTHETIC_TEST_ONLY')
        self.assertEqual(t['first_touch'],'ORDER_UNRESOLVED')
        score=self.ledger.score(i)
        self.assertIsNone(score['brier_up_first'])
        self.assertIsNotNone(score['mean_pinball_return'])
        self.assertEqual(score['status'],'PARTIAL_ORDER_UNRESOLVED')

    def test_maturity_idempotent_no_rewrite(self):
        i=self.ledger.issue(spec())
        bs=bars(T+timedelta(hours=1)); now=S(T+timedelta(hours=3))
        t=self.ledger.mature(i,bs,now,'SYNTHETIC_TEST_ONLY')
        self.assertEqual(t,self.ledger.mature(i,bs,now,'SYNTHETIC_TEST_ONLY'))
        bs[0]['high']=1820
        with self.assertRaisesRegex(ValueError,'APPEND_CONFLICT'):
            self.ledger.mature(i,bs,now,'SYNTHETIC_TEST_ONLY')
        s=self.ledger.score(i)
        self.assertEqual(s,self.ledger.score(i))
        with self.assertRaises(sqlite3.IntegrityError):
            self.ledger.db.execute('DELETE FROM truths WHERE id=?',(i,))

    def test_abstain_scores_none(self):
        x=spec(); x['upstream_gate']='BLIND'
        i=self.ledger.issue(x)
        self.ledger.mature(i,bars(T+timedelta(hours=1)),S(T+timedelta(hours=3)),'SYNTHETIC_TEST_ONLY')
        s=self.ledger.score(i)
        self.assertEqual(s['status'],'ABSTAIN_UNSCORED')
        self.assertIsNone(s['brier_up_first'])
        self.assertIsNone(s['mean_pinball_return'])

if __name__ == '__main__':
    unittest.main()