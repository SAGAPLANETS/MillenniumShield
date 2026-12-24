"""Comprehensive offline unit tests for P2 Math Remediation (Q-07..Q-12 / MR-01..MR-06)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest

from ..bus import schema as bus
from ..collectors import crypto_collector as crypto
from ..collectors import step03_advisory_v2 as s3v2
from ..regime import regime_math_v2 as rm2
from . import external_event_quantifier as eeq
from . import path_scoring_v2 as ps2
from . import shadow_forward_ledger as sfl
from . import slim_step05_v2 as s5v2
from .test_external_event_quantifier import _base_event_payload


class P2MathRemediationTests(unittest.TestCase):
    def test_01_mr01_adaptive_kalman_is_scale_invariant_across_volatility_regimes(self):
        """MR-01: Innovation z-score std stays ~1 across 50x different volatility scales."""
        z_stds = []
        for vol in (0.001, 0.010, 0.050):
            rng = random.Random(42)
            log_p = [math.log(50000.0)]
            for _ in range(300):
                log_p.append(log_p[-1] + rng.gauss(0.0, vol))
            states = rm2.adaptive_kalman_filter(log_p)
            post_warmup_z = [st['innovation_z'] for st in states[40:]]
            mean_z = sum(post_warmup_z) / len(post_warmup_z)
            std_z = math.sqrt(sum((z - mean_z) ** 2 for z in post_warmup_z) / len(post_warmup_z))
            z_stds.append(std_z)
            # Scale-invariant: std_z must be well-calibrated near 1.0 regardless of 50x vol jump
            self.assertGreater(std_z, 0.65, f'vol={vol} std_z={std_z}')
            self.assertLess(std_z, 1.35, f'vol={vol} std_z={std_z}')
        # All three regimes should have nearly identical innovation_z calibration
        self.assertLess(max(z_stds) - min(z_stds), 0.15)

    def test_02_mr02_orthogonal_regime_separates_r2_bull_from_r2_bear(self):
        """MR-02: Strong uptrend -> R2 + BULL; strong downtrend -> R2 + BEAR."""
        rng = random.Random(7)
        # Smooth upward trend with mild noise -> R2_BULL
        up_prices = [50000.0]
        for _ in range(140):
            up_prices.append(up_prices[-1] * math.exp(0.0045 + rng.gauss(0.0, 0.0015)))
        res_up = rm2.analyze_regime_v2(up_prices)
        self.assertEqual(res_up['regime_code'], 'R2', res_up)
        self.assertEqual(res_up['trend_direction'], 'BULL', res_up)
        self.assertEqual(res_up['orthogonal_state'], 'R2_BULL')

        # Smooth downward trend with mild noise -> R2_BEAR
        rng2 = random.Random(7)
        dn_prices = [50000.0]
        for _ in range(140):
            dn_prices.append(dn_prices[-1] * math.exp(-0.0045 + rng2.gauss(0.0, 0.0015)))
        res_dn = rm2.analyze_regime_v2(dn_prices)
        self.assertEqual(res_dn['regime_code'], 'R2', res_dn)
        self.assertEqual(res_dn['trend_direction'], 'BEAR', res_dn)
        self.assertEqual(res_dn['orthogonal_state'], 'R2_BEAR')

        # Sudden 12-sigma jump -> R3 shock
        shock_prices = list(up_prices)
        shock_prices.append(shock_prices[-1] * math.exp(-0.08))
        res_shock = rm2.analyze_regime_v2(shock_prices)
        self.assertEqual(res_shock['regime_code'], 'R3', res_shock)

    def test_03_mr03_kendall_bias_corrected_ou_rejects_random_walk_and_detects_true_ou(self):
        """MR-03: Pure random walk is NOT misclassified as stationary OU; true OU IS detected."""
        # 1. Pure random walk across 20 seeds -> stationarity_supported rate must stay very low (<= 15%)
        false_positives = 0
        for seed in range(20):
            rng = random.Random(100 + seed)
            rw = [0.0]
            for _ in range(100):
                rw.append(rw[-1] + rng.gauss(0.0, 0.01))
            ou_rw = rm2.ou_fit_unbiased(rw)
            self.assertGreater(ou_rw['phi_corrected'], ou_rw['phi_ols'])
            if ou_rw['stationarity_supported']:
                false_positives += 1
        self.assertLessEqual(false_positives, 3, f'Too many RW false positives: {false_positives}/20')

        # 2. Genuine stationary OU process (phi = 0.65, half-life ~ 1.61 bars) -> detected!
        rng_ou = random.Random(999)
        ou_series = [0.0]
        for _ in range(120):
            ou_series.append(0.65 * ou_series[-1] + rng_ou.gauss(0.0, 0.01))
        ou_true = rm2.ou_fit_unbiased(ou_series)
        self.assertTrue(ou_true['stationarity_supported'], ou_true)
        self.assertEqual(ou_true['status'], 'STATIONARY_SUPPORTED')
        self.assertLess(ou_true['df_t_stat'], -2.86)

        # 3. Lo-MacKinlay VR reports finite_sample_bias_correction=True
        vr = rm2.variance_ratio_lo_mackinlay(ou_series, q=4)
        self.assertEqual(vr['status'], 'AVAILABLE')
        self.assertTrue(vr['finite_sample_bias_correction'])
        self.assertLess(vr['vr'], 0.85)

    def test_04_mr04_proper_scoring_crps_and_diebold_mariano_skill_gates(self):
        """MR-04: Exact CRPS matches Gaussian analytic CRPS; DM test gates edge properly."""
        # 1. Discrete empirical CRPS converges tightly to analytic Gaussian CRPS
        rng = random.Random(123)
        samples = [rng.gauss(0.02, 0.05) for _ in range(400)]
        weights = [1.0 / len(samples)] * len(samples)
        c_emp = ps2.empirical_crps(samples, weights, 0.03)
        c_ana = ps2.gaussian_crps(0.02, 0.05, 0.03)
        self.assertAlmostEqual(c_emp, c_ana, delta=0.003)

        # 2. Linear weighted quantiles are strictly monotonic without step-function jumps
        qs = ps2.weighted_quantiles_linear([1.0, 2.0, 3.0, 4.0], [0.25, 0.25, 0.25, 0.25], (0.1, 0.5, 0.9))
        self.assertLess(qs['0.1'], qs['0.5'])
        self.assertLess(qs['0.5'], qs['0.9'])
        self.assertAlmostEqual(qs['0.5'], 2.5, places=6)

        # 3. Small sample (N=10 < 30) MUST fail closed to INSUFFICIENT_EVIDENCE even if candidate wins
        cand = [dict(prob_up=0.75, p10=-0.01, p50=0.02, p90=0.05, realized_return=0.02, realized_up=1,
                     mean_return=0.02, std_return=0.02)] * 10
        base = [dict(prob_up=0.50, p10=-0.04, p50=0.00, p90=0.04, realized_return=0.02, realized_up=1,
                     mean_return=0.00, std_return=0.04)] * 10
        rep_small = ps2.evaluate_vs_baseline(cand, base, min_samples=30)
        self.assertEqual(rep_small['edge_verdict'], 'INSUFFICIENT_EVIDENCE')

        # 4. Large sample (N=40 >= 30) with genuine skill beats baseline with positive DM t-stat
        rng_ev = random.Random(55)
        cand_big, base_big = [], []
        for _ in range(40):
            true_sig = rng_ev.choice((-0.02, 0.02))
            y = true_sig + rng_ev.gauss(0.0, 0.012)
            up = 1 if y > 0 else 0
            cand_big.append(dict(
                prob_up=0.80 if true_sig > 0 else 0.20,
                p10=true_sig - 0.015, p50=true_sig, p90=true_sig + 0.015,
                realized_return=y, realized_up=up, mean_return=true_sig, std_return=0.012,
            ))
            base_big.append(dict(
                prob_up=0.50, p10=-0.03, p50=0.0, p90=0.03,
                realized_return=y, realized_up=up, mean_return=0.0, std_return=0.025,
            ))
        rep_big = ps2.evaluate_vs_baseline(cand_big, base_big, min_samples=30)
        self.assertEqual(rep_big['edge_verdict'], 'CANDIDATE_OUTPERFORMS_BASELINE_RESEARCH_ONLY', rep_big)
        self.assertGreater(rep_big['skill_scores']['crps_skill'], 0.0)
        self.assertGreater(rep_big['dm_crps']['dm_t_stat'], 1.96)
        self.assertEqual(rep_big['FORMAL_TRADE_PERMISSION'], 'DENY')

    def test_05_mr05_zero_shock_invariance_and_step03_two_layer_decoupling(self):
        """MR-05: Zero surprise shock leaves non-Gaussian baseline prob & interval EXACTLY invariant."""
        p = _base_event_payload()
        p['event']['surprise_z_score'] = '0.0'
        p['post_event_market_reaction']['current_price_at_observation'] = '60000.0'  # unchanged price
        # Skewed non-Gaussian baseline where up_probability != Phi(expected_return / std)
        p['pre_event_baseline_forecast']['horizons']['1D'] = dict(
            up_probability='0.61',
            expected_return_pct='0.00',
            return_std_pct='2.20',
            price_interval_low='57900.0',
            price_interval_high='62500.0',
        )
        res = eeq.quantify_external_event_incremental_impact(p)
        h1d = res['horizons']['1D']['residual_incremental_impact']
        self.assertEqual(h1d['delta_up_probability'], 0.0)
        self.assertEqual(h1d['adjusted_up_probability'], 0.61)
        self.assertEqual(h1d['delta_expected_return_pct'], 0.0)
        self.assertEqual(h1d['adjusted_price_interval_low'], 57900.0)
        self.assertEqual(h1d['adjusted_price_interval_high'], 62500.0)

        # Step 03 Layer 1 + Layer 2 decoupling checks
        ev = s3v2.CalendarEvent(
            event_id='FOMC-2026-12', event_type='FOMC',
            scheduled_at_utc='2026-12-16T19:00:00Z', source='FED_OFFICIAL_CALENDAR',
        )
        l1_pre = s3v2.evaluate_calendar_risk_window('2026-12-16T18:00:00Z', [ev])
        self.assertEqual(l1_pre['risk_window_state'], 'PRE_EVENT_CAUTION')
        self.assertFalse(l1_pre['BLOCKS_TRACK_A'])

        l1_live = s3v2.evaluate_calendar_risk_window('2026-12-16T19:05:00Z', [ev])
        self.assertEqual(l1_live['risk_window_state'], 'LIVE_EVENT_WINDOW')

        l2 = s3v2.build_macro_incremental_feature_pack(
            '2026-12-16T18:00:00Z',
            [
                dict(series='US10Y', value=4.25, source='TREASURY_GOV', source_type='REAL_OBSERVED_UNVERIFIED',
                     first_published_at_utc='2026-12-16T17:00:00Z', system_received_at_utc='2026-12-16T17:01:00Z'),
                # Future leak MUST be rejected
                dict(series='CPI', value=3.1, source='BLS', source_type='REAL_OBSERVED_UNVERIFIED',
                     first_published_at_utc='2026-12-16T19:00:00Z', system_received_at_utc='2026-12-16T19:01:00Z'),
            ],
        )
        self.assertEqual(l2['status'], 'ADVISORY_FEATURES_READY')
        self.assertIn('US10Y', l2['features'])
        self.assertNotIn('CPI', l2['features'])
        self.assertEqual(l2['rejected_count'], 1)
        self.assertFalse(l2['BLOCKS_TRACK_A'])

    def test_06_q12_slim_step05_4h_24h_ledger_integration_and_mr06_countertrend_isolation(self):
        """Q-12 + MR-06: Slim Step 05 only allows 4H/24H, isolates countertrend, and settles in ShadowForwardLedger."""
        self.assertTrue(s5v2.COUNTERTREND_ISOLATED)
        self.assertFalse(s5v2.COUNTERTREND_LIVE_ENABLED)
        self.assertEqual(s5v2.SLIM_HORIZONS_SECONDS, (14400, 86400))

        with TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            market_bus = bus.Bus(tmp_p / 'bus.sqlite')
            market_bus.initialize()
            ledger = sfl.ShadowForwardLedger(tmp_p / 'shadow.sqlite')
            ledger.initialize()

            t0 = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
            rng = random.Random(2026)
            px = 50000.0
            with market_bus.submit() as w:
                for i in range(120):
                    op = t0 + timedelta(hours=i)
                    cl = op + timedelta(hours=1)
                    rx = cl
                    px_next = px * math.exp(0.001 + rng.gauss(0.0, 0.005))
                    rid = w.raw(
                        receipt_key=f'bar-{i}', source='OKX', source_type=crypto.MOCK,
                        request={'path': '/candles'}, http_status=200, system_received_at=crypto.iso(rx),
                        sha256=bus.digest(b'{}'), body=b'{}',
                    )
                    w.append(
                        'market_bars', record_key=f'OKX|BTC-USDT-SWAP|1H|{i}', revision=1, raw_id=rid,
                        event_time=crypto.iso(cl), first_published_at=None, system_received_at=crypto.iso(rx),
                        exchange='OKX', instrument='BTC-USDT-SWAP', interval='1H',
                        open_at=crypto.iso(op), close_at=crypto.iso(cl), closed=1, price_basis='TRADE',
                        open=f'{px:.2f}', high=f'{max(px, px_next) * 1.002:.2f}',
                        low=f'{min(px, px_next) * 0.998:.2f}', close=f'{px_next:.2f}', volume='100',
                    )
                    px = px_next

            # Non-slim horizon (e.g. 1H = 3600s) MUST be rejected
            issue_ts = crypto.iso(t0 + timedelta(hours=80))
            with self.assertRaisesRegex(ValueError, 'SLIM_HORIZON_ONLY_4H_OR_24H'):
                s5v2.issue_slim_step05_from_bus(ledger, market_bus, 'BTC-USDT-SWAP', issue_ts, horizon_seconds=3600)

            # Issue both SLIM_STEP05_REGIME_V2 and naive baselines across 5 4H windows
            for step in range(5):
                ts = crypto.iso(t0 + timedelta(hours=80 + 4 * step))
                sfl.issue_baselines_from_bus(ledger, market_bus, 'BTC-USDT-SWAP', ts, horizon_seconds=14400)
                out = s5v2.issue_slim_step05_from_bus(ledger, market_bus, 'BTC-USDT-SWAP', ts, horizon_seconds=14400)
                fc = out['forecast']
                self.assertLessEqual(fc['p10_price'], fc['p50_price'])
                self.assertLessEqual(fc['p50_price'], fc['p90_price'])
                self.assertEqual(fc['FORMAL_TRADE_PERMISSION'], 'DENY')

            settled = sfl.settle_mature_from_bus(ledger, market_bus, crypto.iso(t0 + timedelta(hours=119)))
            self.assertEqual(len(settled), 20)  # 5 windows * (3 baselines + 1 slim_step05)

            comp = s5v2.evaluate_slim_vs_random_walk(
                ledger, instrument='BTC-USDT-SWAP', horizon_seconds=14400, min_samples=30
            )
            self.assertEqual(comp['evaluation']['count'], 5)
            self.assertEqual(comp['evaluation']['edge_verdict'], 'INSUFFICIENT_EVIDENCE')
            self.assertEqual(comp['FORMAL_TRADE_PERMISSION'], 'DENY')


if __name__ == '__main__':
    unittest.main(verbosity=2)
