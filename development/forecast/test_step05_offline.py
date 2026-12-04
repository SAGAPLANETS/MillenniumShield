"""Step05 offline negative/positive unit tests, without collectors or network."""
import copy
import hashlib
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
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
                reference_price=1800.0,reference_price_basis='TRADE',model_version='S05_DIAGNOSTIC_0',
                up_pct=.02,down_pct=.02,
                feature_asof=S(T-timedelta(hours=1)),source_received_at=S(T),
                feature_sha256=H,source_receipt_sha256=H,calibration_receipt_sha256=H,
                model_sha256=H,config_sha256=H,upstream_gate='READY',
                source_grade='DIRECT_REAL_UNVERIFIED',calibration_status='CALIBRATED_EVIDENCE_PRESENT',
                probabilities={'up_first': .7},return_quantiles={'0.5': .01},mae_quantiles={'0.5': .02})

def synthetic_spec(horizon='1H'):
    x = spec(horizon)
    x.update(mode='SYNTHETIC_TEST_ONLY', source_grade='SYNTHETIC_TEST_ONLY',
             calibration_status='SYNTHETIC_TEST_ONLY')
    return x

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
        x=synthetic_spec(); x['probabilities']['up_first']=float('nan')
        with self.assertRaises(ValueError): self.ledger.issue(x)
        x=synthetic_spec(); x['return_quantiles']={'0.1':.2,'0.9':-.1}
        with self.assertRaisesRegex(ValueError,'QUANTILE_CROSSING'): self.ledger.issue(x)

    def test_natural_maturity_and_future_truth(self):
        i=self.ledger.issue(synthetic_spec())
        bs=bars(T+timedelta(hours=1))
        with self.assertRaisesRegex(ValueError,'NOT_NATURALLY_MATURE'):
            self.ledger.mature(i,bs,S(T+timedelta(hours=1,minutes=30)),'SYNTHETIC_TEST_ONLY')
        bs[0]['received_at']=S(T+timedelta(hours=4))
        with self.assertRaisesRegex(ValueError,'TRUTH_FUTURE_OR_EARLY_RECEIPT'):
            self.ledger.mature(i,bs,S(T+timedelta(hours=3)),'SYNTHETIC_TEST_ONLY')
        with self.assertRaisesRegex(ValueError,'UNMATURED_OR_UNKNOWN_VINTAGE'):
            self.ledger.score(i)

    def test_truth_contiguity_and_receipts_required(self):
        i=self.ledger.issue(synthetic_spec('3H'))
        bs=bars(T+timedelta(hours=1),3)
        bs.pop(1)
        with self.assertRaisesRegex(ValueError,'TRUTH_GAP_OR_OVERRUN'):
            self.ledger.mature(i,bs,S(T+timedelta(hours=5)),'SYNTHETIC_TEST_ONLY')
        bs=bars(T+timedelta(hours=1),3); bs[1]['receipt_sha256']=None
        with self.assertRaisesRegex(ValueError,'TRUTH_RECEIPT_MISSING'):
            self.ledger.mature(i,bs,S(T+timedelta(hours=5)),'SYNTHETIC_TEST_ONLY')

    def test_first_touch_up_brier_and_pinball(self):
        i=self.ledger.issue(synthetic_spec('3H'))
        bs=bars(T+timedelta(hours=1),3,[(1780,1810),(1790,1840),(1790,1810)])
        t=self.ledger.mature(i,bs,S(T+timedelta(hours=5)),'SYNTHETIC_TEST_ONLY')
        self.assertEqual(t['first_touch'],'UP')
        s=self.ledger.score(i)
        self.assertAlmostEqual(s['brier_up_first'],.09)
        self.assertAlmostEqual(s['mean_pinball_return'],abs(1805/1800-1-.01)/2)
        self.assertEqual(s['status'],'SYNTHETIC_SCORED_TEST_ONLY')

    def test_same_bar_double_touch_order_unresolved(self):
        i=self.ledger.issue(synthetic_spec())
        t=self.ledger.mature(i,bars(T+timedelta(hours=1),1,[(1750,1850)]),
                             S(T+timedelta(hours=3)),'SYNTHETIC_TEST_ONLY')
        self.assertEqual(t['first_touch'],'ORDER_UNRESOLVED')
        score=self.ledger.score(i)
        self.assertIsNone(score['brier_up_first'])
        self.assertIsNotNone(score['mean_pinball_return'])
        self.assertEqual(score['status'],'SYNTHETIC_PARTIAL_ORDER_UNRESOLVED')

    def test_maturity_idempotent_no_rewrite(self):
        i=self.ledger.issue(synthetic_spec())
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
        self.ledger.mature(i,bars(T+timedelta(hours=1)),S(T+timedelta(hours=3)),'OBSERVED_RECEIPT_UNVERIFIED')
        s=self.ledger.score(i)
        self.assertEqual(s['status'],'ABSTAIN_UNSCORED')
        self.assertIsNone(s['brier_up_first'])
        self.assertIsNone(s['mean_pinball_return'])


    def test_fake_ready_sha_and_calibration_never_release_numeric(self):
        x=spec()
        # Format-correct but invented hashes and self-attested status must fail.
        x.update(feature_sha256='1'*64,source_receipt_sha256='2'*64,
                 calibration_receipt_sha256='3'*64,model_sha256='4'*64,
                 config_sha256='5'*64)
        ident=self.ledger.issue(x)
        f=self.ledger.forecast(ident)
        self.assertEqual(f['status'],'ABSTAIN')
        self.assertIsNone(f['probabilities'])
        self.assertIsNone(f['return_quantiles'])
        self.assertIsNone(f['mae_quantiles'])
        self.assertIn('PROVENANCE_AND_CALIBRATION_NOT_INDEPENDENTLY_VERIFIED',
                      f['abstain_reasons'])
        self.ledger.mature(ident,bars(T+timedelta(hours=1)),
                           S(T+timedelta(hours=3)),'OBSERVED_RECEIPT_UNVERIFIED')
        result=self.ledger.score(ident)
        self.assertEqual(result['status'],'ABSTAIN_UNSCORED')
        self.assertIsNone(result['brier_up_first'])

    def test_synthetic_source_never_promoted_to_real(self):
        x=synthetic_spec()
        ident=self.ledger.issue(x)
        f=self.ledger.forecast(ident)
        self.assertEqual(f['status'],'SYNTHETIC_ESTIMATE_TEST_ONLY')
        self.assertEqual(f['PIT_VALID'],0)
        self.assertEqual(f['FORMAL_TRADE_PERMISSION'],'DENY')
        with self.assertRaisesRegex(ValueError,'SYNTHETIC_TRUTH_REQUIRED'):
            self.ledger.mature(ident,bars(T+timedelta(hours=1)),
                               S(T+timedelta(hours=3)),'OBSERVED_RECEIPT_UNVERIFIED')
        real=self.ledger.issue(spec())
        with self.assertRaisesRegex(ValueError,'REAL_SYNTHETIC_ROLE_MIX'):
            self.ledger.mature(real,bars(T+timedelta(hours=1)),
                               S(T+timedelta(hours=3)),'SYNTHETIC_TEST_ONLY')

    def test_mae_quantiles_and_scoring(self):
        x=synthetic_spec()
        ident=self.ledger.issue(x)
        f=self.ledger.forecast(ident)
        self.assertEqual(f['mae_quantiles'],{'0.5':.02})
        t=self.ledger.mature(ident,bars(T+timedelta(hours=1),1,[(1782,1808)]),
                             S(T+timedelta(hours=3)),'SYNTHETIC_TEST_ONLY')
        result=self.ledger.score(ident)
        expected=abs((1800-1782)/1800-.02)/2
        self.assertAlmostEqual(result['mean_pinball_mae'],expected)
        self.assertEqual(t['truth_receipt_status'],'UNVERIFIED_CALLER_ATTESTATION')
        self.assertEqual(result['evaluation_scope'],'SYNTHETIC_TEST_ONLY')

    def test_mae_negative_rejected_and_price_basis_frozen(self):
        x=synthetic_spec(); x['mae_quantiles']={'0.5':-.01}
        with self.assertRaisesRegex(ValueError,'NEGATIVE_MAE_QUANTILE'):
            self.ledger.issue(x)
        x=spec(); x['reference_price_basis']='MID'
        with self.assertRaisesRegex(ValueError,'REFERENCE_PRICE_BASIS_REQUIRED'):
            self.ledger.issue(x)
        x=spec(); x['model_version']=''
        with self.assertRaisesRegex(ValueError,'MODEL_VERSION_REQUIRED'):
            self.ledger.issue(x)

    def test_none_first_touch_is_zero_binary_event(self):
        x=synthetic_spec()
        i=self.ledger.issue(x)
        t=self.ledger.mature(i,bars(T+timedelta(hours=1)),
                             S(T+timedelta(hours=3)),'SYNTHETIC_TEST_ONLY')
        self.assertEqual(t['first_touch'],'NONE')
        self.assertAlmostEqual(self.ledger.score(i)['brier_up_first'],.7**2)

    def test_existing_bus_id_refused_without_any_changes(self):
        p=Path(self.tmp.name)/'millennium_shield.sqlite'
        with closing(sqlite3.connect(p)) as conn, conn:
            conn.execute('PRAGMA application_id=1297302101')  # bus-looking existing DB
            conn.execute('CREATE TABLE sentinel (x TEXT)')
            conn.execute("INSERT INTO sentinel VALUES ('kept')")
        original=p.read_bytes()
        with self.assertRaisesRegex(ValueError,'LEDGER_ALREADY_EXISTS'):
            ForecastLedger(p,create=True)
        self.assertEqual(p.read_bytes(),original)
        with self.assertRaisesRegex(ValueError,'LEDGER_APPLICATION_ID_MISMATCH'):
            ForecastLedger(p,create=False)
        self.assertEqual(p.read_bytes(),original)
        with closing(sqlite3.connect(p)) as conn:
            self.assertEqual(conn.execute("SELECT x FROM sentinel").fetchone()[0],'kept')
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='forecasts'").fetchone())

    def test_existing_unknown_empty_db_refused_and_reopen_valid(self):
        p=Path(self.tmp.name)/'untouched.sqlite'
        with closing(sqlite3.connect(p)): pass
        with self.assertRaisesRegex(ValueError,'LEDGER_ALREADY_EXISTS'):
            ForecastLedger(p,create=True)
        with self.assertRaisesRegex(ValueError,'LEDGER_APPLICATION_ID_MISMATCH'):
            ForecastLedger(p,create=False)
        self.ledger.close()
        with ForecastLedger(self.path,create=False) as store:
            i=store.issue(spec())
            self.assertEqual(store.forecast(i)['status'],'ABSTAIN')
        # tearDown calls close again; sqlite3 close is idempotent.

    def test_schema_drift_and_trigger_deletion_rejected(self):
        self.ledger.close()
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute('DROP TRIGGER forecasts_no_update')
        with self.assertRaisesRegex(ValueError,'LEDGER_SCHEMA_DRIFT'):
            ForecastLedger(self.path,create=False)

    def test_sidecar_path_symlink_refused(self):
        alias=Path(self.tmp.name)/'alias.sqlite'
        try:
            alias.symlink_to(self.path)
        except (OSError, NotImplementedError):
            self.skipTest('symlinks unavailable on this filesystem')
        with self.assertRaisesRegex(ValueError,'LEDGER_SYMLINK_FORBIDDEN'):
            ForecastLedger(alias,create=False)
        with self.assertRaisesRegex(ValueError,'LEDGER_SYMLINK_FORBIDDEN'):
            ForecastLedger(alias,create=True)

    def test_test_fixture_missing_mae_quantile_refused(self):
        x=synthetic_spec(); x.pop('mae_quantiles')
        with self.assertRaisesRegex(ValueError,'QUANTILES_REQUIRED'):
            self.ledger.issue(x)

if __name__ == '__main__':
    unittest.main()
