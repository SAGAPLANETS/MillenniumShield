"""Unit tests for MillenniumShield 1.0 Barrier Probability, Volatility Distribution & Macro Risk Window library."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest

from development.forecast import barrier_probability as bp


def _synthetic_bars(
    count: int = 400,
    start_price: float = 1500.0,
    bar_minutes: int = 60,
    step_amp: float = 0.008,
    start_utc: datetime | None = None,
) -> list[bp.OHLCBar]:
    t0 = start_utc or datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    px = start_price
    bars: list[bp.OHLCBar] = []
    for i in range(count):
        oa = t0 + timedelta(minutes=i * bar_minutes)
        ca = oa + timedelta(minutes=bar_minutes)
        # Deterministic alternating oscillation with mild weekday/weekend amplitude shift
        dow = oa.weekday()
        mult = 0.65 if dow >= 5 else (1.25 if dow == 3 else 1.0)
        delta = step_amp * mult * (1.0 if (i % 2 == 0) else -1.0)
        op = px
        cl = op * (1.0 + delta * 0.5)
        hi = max(op, cl) * (1.0 + abs(delta) * 0.8)
        lo = min(op, cl) * (1.0 - abs(delta) * 0.8)
        bars.append(bp.OHLCBar(oa, ca, op, hi, lo, cl, volume=1000.0))
        px = cl
    return bars


class BarrierProbabilityMathTests(unittest.TestCase):
    def test_analytical_one_touch_symmetry_and_monotonicity(self) -> None:
        # At zero drift, reflection principle is strictly decreasing in distance and increasing in horizon
        p_near = bp.analytical_one_touch_gbm(1500.0, 1530.0, horizon_hours=24.0, sigma_hourly=0.006)
        p_far = bp.analytical_one_touch_gbm(1500.0, 1650.0, horizon_hours=24.0, sigma_hourly=0.006)
        p_long = bp.analytical_one_touch_gbm(1500.0, 1650.0, horizon_hours=72.0, sigma_hourly=0.006)
        self.assertGreater(p_near, p_far)
        self.assertGreater(p_long, p_far)
        self.assertTrue(0.0 < p_far < p_near < 1.0)
        # Boundary: barrier == current_price -> 1.0
        self.assertEqual(bp.analytical_one_touch_gbm(1500.0, 1500.0, 8.0, 0.005), 1.0)
        # Downside barrier works symmetrically in log-distance
        p_up = bp.analytical_one_touch_gbm(100.0, 100.0 * math.exp(0.05), 24.0, 0.005, drift_hourly=0.0)
        p_dn = bp.analytical_one_touch_gbm(100.0, 100.0 * math.exp(-0.05), 24.0, 0.005, drift_hourly=0.0)
        # Under mu_log = -0.5*sigma^2, downside log-barrier is slightly more likely than upside
        self.assertGreaterEqual(p_dn, p_up)
        self.assertLess(abs(p_dn - p_up), 0.05)

    def test_norm_ppf_roundtrip_and_wilson_bounds(self) -> None:
        for p in (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99):
            z = bp.norm_ppf(p)
            self.assertAlmostEqual(bp.norm_cdf(z), p, places=5)
        lo, hi = bp.wilson_interval(7, 8)
        self.assertGreater(lo, 0.50)
        self.assertLess(hi, 0.99)
        self.assertLess(lo, 7 / 8)
        self.assertGreater(hi, 7 / 8)


class CausalAndMacroIntegrationTests(unittest.TestCase):
    def test_strict_causal_filter_blocks_future_bars(self) -> None:
        bars = _synthetic_bars(count=120)
        # Inject an extreme future bar after as_of that would distort high/vol if leaked
        as_of = bars[99].close_at_utc
        future_start = as_of + timedelta(hours=1)
        bars_with_future = list(bars[:100]) + [
            bp.OHLCBar(future_start, future_start + timedelta(hours=1), 1500.0, 9999.0, 100.0, 5000.0, 99999.0)
        ]
        rep_clean = bp.analyze_volatility_distribution(bars[:100], as_of)
        rep_with_future = bp.analyze_volatility_distribution(bars_with_future, as_of)
        self.assertEqual(rep_clean['bars_used'], 100)
        self.assertEqual(rep_with_future['bars_used'], 100)
        self.assertEqual(rep_clean['realized_volatility'], rep_with_future['realized_volatility'])
        self.assertEqual(rep_clean['price_percentiles'], rep_with_future['price_percentiles'])

    def test_macro_calendar_detects_upcoming_pce_event_and_scales_vol(self) -> None:
        bars = _synthetic_bars(count=240, start_utc=datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc))
        # 2026-12-23T13:30:00Z is built-in PCE-2026-12 in step03_public_calendar
        as_of_pce = datetime(2026, 12, 23, 12, 30, tzinfo=timezone.utc)  # inside 120m PRE_EVENT window
        as_of_quiet = datetime(2026, 12, 20, 12, 30, tzinfo=timezone.utc)  # no event in 12h
        macro_pre = bp.assess_macro_event_horizon(as_of_pce, horizon_hours=12.0)
        macro_quiet = bp.assess_macro_event_horizon(as_of_quiet, horizon_hours=12.0)
        self.assertEqual(macro_pre['effective_risk_state'], 'PRE_EVENT_CAUTION')
        self.assertGreater(macro_pre['macro_vol_multiplier'], macro_quiet['macro_vol_multiplier'])
        self.assertEqual(macro_quiet['effective_risk_state'], 'CLEAR')
        self.assertTrue(any(e['event_id'] == 'PCE-2026-12' for e in macro_pre['events_in_horizon']))

        # Same relative barrier must have higher adjusted one-touch prob during PCE PRE_EVENT
        # Build bars ending right at each timestamp
        b_pce = _synthetic_bars(count=120, start_utc=as_of_pce - timedelta(hours=120))
        b_quiet = _synthetic_bars(count=120, start_utc=as_of_quiet - timedelta(hours=120))
        ot_pce = bp.estimate_one_touch_probability(
            b_pce, as_of_pce, current_price=1500.0, barrier_price=1575.0, horizon_hours=12.0
        )
        ot_quiet = bp.estimate_one_touch_probability(
            b_quiet, as_of_quiet, current_price=1500.0, barrier_price=1575.0, horizon_hours=12.0
        )
        self.assertGreater(
            ot_pce['analytical_reflection_gbm']['prob_adjusted'],
            ot_quiet['analytical_reflection_gbm']['prob_adjusted'],
        )
        self.assertEqual(ot_pce['safety_gates']['FORMAL_TRADE_PERMISSION'], 'DENY')
        self.assertEqual(ot_pce['safety_gates']['AUTO_TRADE'], 'PROHIBITED')

    def test_range_survival_safe_solver_and_breakout_reversion_stop_first(self) -> None:
        bars = _synthetic_bars(count=300)
        as_of = bars[-1].close_at_utc
        cur = bars[-1].close

        # Safe range solver hits target breakout probability consistently
        solved = bp.solve_safe_range(
            bars, as_of, current_price=cur, horizon_hours=24.0, target_breakout_prob=0.25, skew_up_ratio=0.40
        )
        self.assertLess(solved['solved_lower'], cur)
        self.assertGreater(solved['solved_upper'], cur)
        # Short-skewed (skew_up_ratio=0.40 -> alpha_up=0.15, alpha_dn=0.10) gives wider downside buffer
        dn_buf = cur - solved['solved_lower']
        up_buf = solved['solved_upper'] - cur
        self.assertGreater(dn_buf, up_buf)
        self.assertAlmostEqual(
            solved['verification']['prob_break_either_analytical'], 0.25, delta=0.05
        )

        # Breakout reversion test with conservative same-bar stop-first tie-breaking
        t0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
        # Flat 24 bars at 100, then +5% breakout to 105, then next bar spikes to 108 (stop) AND 102 (revert)
        seq = [
            bp.OHLCBar(t0 + timedelta(hours=i), t0 + timedelta(hours=i + 1), 100.0, 100.2, 99.8, 100.0)
            for i in range(24)
        ]
        # Breakout bar i=24 -> close 105 (+5%)
        seq.append(bp.OHLCBar(t0 + timedelta(hours=24), t0 + timedelta(hours=25), 100.0, 105.0, 100.0, 105.0))
        # Ambiguous bar hitting BOTH stop (+2% -> 107.1) and reversion (-2% -> 102.9) -> MUST count as STOP_FIRST
        seq.append(bp.OHLCBar(t0 + timedelta(hours=25), t0 + timedelta(hours=26), 105.0, 108.0, 102.0, 103.0))
        for k in range(26, 40):
            seq.append(bp.OHLCBar(t0 + timedelta(hours=k), t0 + timedelta(hours=k + 1), 103.0, 103.2, 102.8, 103.0))

        rev = bp.estimate_breakout_reversion(
            seq, seq[-1].close_at_utc,
            breakout_direction='UP', breakout_move_pct=4.0,
            reversion_target_pct=2.0, hard_stop_extra_pct=2.0,
            reversion_horizon_hours=6.0, lookback_hours=24.0,
        )
        self.assertEqual(rev['events_matched'], 1)
        self.assertEqual(rev['stopped_first'], 1)
        self.assertEqual(rev['reverted_before_stop'], 0)

    def test_sqlite_loader_and_readonly_sealed_schema(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 'step02.sqlite'
            con = sqlite3.connect(db)
            con.execute(
                """
                CREATE TABLE market_bars (
                    instrument TEXT, interval TEXT, open_at TEXT, close_at TEXT,
                    open TEXT, high TEXT, low TEXT, close TEXT, volume TEXT, closed INTEGER
                )
                """
            )
            t0 = datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc)
            for i in range(48):
                oa = (t0 + timedelta(hours=i)).isoformat()
                ca = (t0 + timedelta(hours=i + 1)).isoformat()
                con.execute(
                    "INSERT INTO market_bars VALUES (?,?,?,?,?,?,?,?,?,?)",
                    ('ETH-USDT-SWAP', '1H', oa, ca, '1500', '1515', '1490', '1505', '1000', 1),
                )
            con.commit()
            con.close()

            loaded = bp.load_bars_from_sqlite(db, instrument='ETH-USDT-SWAP', interval='1H')
            self.assertEqual(len(loaded), 48)
            ot = bp.estimate_one_touch_probability(
                loaded, loaded[-1].close_at_utc, current_price=1505.0, barrier_price=1550.0, horizon_hours=12.0
            )
            self.assertTrue(0.0 <= ot['calibrated_one_touch_prob'] <= 1.0)


if __name__ == '__main__':
    unittest.main()
