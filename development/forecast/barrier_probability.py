"""MillenniumShield 1.0 — Conditional Barrier Probability, Volatility Distribution & Macro Risk Window Library.

Strictly read-only, zero-network, purely causal quantitative analytics module
designed for MillenniumShield 1.0 (and read-only consumption by MillenniumHeart).

Capabilities:
  1. Causal Volatility Distribution & Day-of-Week / Price-Percentile Profile:
     - Close-to-close, Parkinson high-low, and EWMA realized volatility;
     - Empirical bar-range quantiles (p10/p25/p50/p75/p90/p95/p99);
     - UTC+8 day-of-week volatility multipliers (Mon..Sun);
     - 24H / 72H / 168H range percentile (`Pos`) & anti-chase zone flags.
  2. Macro Event Risk Window Integration:
     - Native read-only integration with `development.collectors.step03_public_calendar`
       detecting both currently active windows and high-impact releases (CPI/PCE/FOMC/NFP)
       falling within `[as_of, as_of + horizon_hours]`.
  3. One-Touch Barrier Probability Engine (First-Passage Probability):
     - Empirical non-overlapping block AND rolling window first-passage frequency
       with exact 95% Wilson Score confidence intervals;
     - Analytical reflection-principle GBM one-touch probability scaled by causal
       realized volatility, day-of-week factor, and macro event multiplier;
     - Zero fabricated directional drift by default (`drift_annual = 0.0`).
  4. Range Survival, Risk-Budget Safe Range Solver & Breakout Mean-Reversion:
     - Dual-barrier (`[lower, upper]`) survival & breakout probabilities;
     - Safe range solver for a target breakout risk budget `alpha`;
     - Strict risk-bounded breakout reversion probability (recovery inside the box
       within `reversion_hours` AND strictly BEFORE breaching `hard_stop_pct`).

Safety gates remain unconditionally locked:
  PIT_VALID=0 | STEP05_REAL_FORECAST=ABSTAIN | STEP06_REAL_ROUTE=WAIT |
  FORMAL_TRADE_PERMISSION=DENY | AUTO_TRADE=PROHIBITED.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import sys
from typing import Any, Sequence

from development.collectors import step03_advisory_v2 as s3v2
from development.collectors import step03_public_calendar as s3cal

SCHEMA_VERSION = 'MILLENNIUMSHIELD_BARRIER_PROBABILITY_V1'

SAFETY_GATES: dict[str, Any] = {
    'PIT_VALID': 0,
    'STEP05_REAL_FORECAST': 'ABSTAIN',
    'STEP06_REAL_ROUTE': 'WAIT',
    'FORMAL_TRADE_PERMISSION': 'DENY',
    'AUTO_TRADE': 'PROHIBITED',
    'NEW_GETS': 0,
}

HOURS_PER_YEAR = 24.0 * 365.0
TZ_BJT = timezone(timedelta(hours=8))
DOW_NAMES = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')

MACRO_VOL_MULT = {
    'CLEAR': 1.00,
    'HORIZON_EVENT': 1.20,
    'PRE_EVENT_CAUTION': 1.35,
    'LIVE_EVENT_WINDOW': 1.60,
    'POST_EVENT_COOLDOWN': 1.25,
}


@dataclass(frozen=True)
class OHLCBar:
    """Immutable strictly timestamped OHLC bar (UTC)."""
    open_at_utc: datetime
    close_at_utc: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    def __post_init__(self) -> None:
        if self.open_at_utc.tzinfo is None or self.close_at_utc.tzinfo is None:
            raise ValueError('BAR_TIMESTAMP_MUST_BE_TZ_AWARE')
        if self.close_at_utc <= self.open_at_utc:
            raise ValueError('BAR_CLOSE_MUST_EXCEED_OPEN')
        if min(self.open, self.high, self.low, self.close) <= 0.0:
            raise ValueError('BAR_PRICES_MUST_BE_POSITIVE')
        if self.high < max(self.open, self.close) - 1e-12 or self.low > min(self.open, self.close) + 1e-12:
            raise ValueError('BAR_OHLC_INCONSISTENT')
        if self.low > self.high:
            raise ValueError('BAR_LOW_EXCEEDS_HIGH')

    @property
    def duration_hours(self) -> float:
        return (self.close_at_utc - self.open_at_utc).total_seconds() / 3600.0


def _forbid_network(event: str, _args: tuple[Any, ...]) -> None:
    if event.startswith('socket.'):
        raise PermissionError('BARRIER_PROBABILITY_READ_ONLY_NO_NETWORK')


def parse_utc(ts: str | datetime) -> datetime:
    if isinstance(ts, datetime):
        if ts.tzinfo is None:
            raise ValueError('TIMESTAMP_MISSING_TZ')
        return ts.astimezone(timezone.utc)
    text = str(ts).strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        raise ValueError('TIMESTAMP_MISSING_TZ')
    return dt.astimezone(timezone.utc)


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_ppf(p: float) -> float:
    """Rational approximation (Acklam) to standard normal inverse CDF."""
    if not (0.0 < p < 1.0):
        raise ValueError('PROBABILITY_OUT_OF_OPEN_UNIT_INTERVAL')
    a = (
        -3.969683028665376e+01,
        2.209460984245205e+02,
        -2.759285104469687e+02,
        1.383577518672690e+02,
        -3.066479806614716e+01,
        2.506628277459239e+00,
    )
    b = (
        -5.447609879822406e+01,
        1.615858368580409e+02,
        -1.556989798598866e+02,
        6.680131188771972e+01,
        -1.328068155288572e+01,
    )
    c = (
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e+00,
        -2.549732539343734e+00,
        4.374664141464968e+00,
        2.938163982698783e+00,
    )
    d = (
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e+00,
        3.754408661907416e+00,
    )
    plow = 0.02425
    phigh = 1.0 - plow
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (
            ((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0
        )
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
        (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
    )


def wilson_interval(hits: int, total: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Exact 95% Wilson Score confidence interval for binomial proportion."""
    if total <= 0:
        return (0.0, 1.0)
    p = hits / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    margin = (z / denom) * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)
    return (max(0.0, center - margin), min(1.0, center + margin))


def quantile(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if q <= 0.0:
        return float(sorted_vals[0])
    if q >= 1.0:
        return float(sorted_vals[-1])
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_vals[lo])
    frac = pos - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def _filter_causal_bars(bars: Sequence[OHLCBar], as_of: datetime) -> list[OHLCBar]:
    """Strictly retain only closed bars with close_at_utc <= as_of, verified monotonic."""
    causal = [b for b in bars if b.close_at_utc <= as_of]
    causal.sort(key=lambda b: b.open_at_utc)
    if not causal:
        raise ValueError('NO_CAUSAL_BARS_AVAILABLE')
    return causal


def _infer_bar_hours(bars: Sequence[OHLCBar]) -> float:
    durs = sorted(b.duration_hours for b in bars)
    med = quantile(durs, 0.5)
    if med <= 0.0:
        raise ValueError('INVALID_BAR_DURATION')
    return med


def analytical_one_touch_gbm(
    current_price: float,
    barrier_price: float,
    horizon_hours: float,
    sigma_hourly: float,
    drift_hourly: float = 0.0,
) -> float:
    """Exact first-passage reflection-principle probability for Geometric Brownian Motion.

    Returns P(sup_{0<=t<=T} S_t >= B) for B > S_0, or P(inf_{0<=t<=T} S_t <= B) for B < S_0.
    Conservative default sets drift_hourly = 0.0 (zero fabricated trend drift).
    """
    if current_price <= 0.0 or barrier_price <= 0.0:
        raise ValueError('PRICES_MUST_BE_POSITIVE')
    if horizon_hours <= 0.0:
        raise ValueError('HORIZON_MUST_BE_POSITIVE')
    if sigma_hourly <= 0.0:
        return 1.0 if abs(barrier_price - current_price) < 1e-12 else 0.0

    is_up = barrier_price >= current_price
    dist = abs(math.log(barrier_price / current_price))
    if dist < 1e-12:
        return 1.0

    vol_t = sigma_hourly * math.sqrt(horizon_hours)
    if vol_t < 1e-12:
        return 0.0

    # Effective log-space drift: mu_eff = drift - 0.5 * sigma^2 for upside, negated for downside
    mu_log = drift_hourly - 0.5 * sigma_hourly * sigma_hourly
    mu_dir = mu_log if is_up else -mu_log

    term1 = norm_cdf((-dist + mu_dir * horizon_hours) / vol_t)
    exponent = (2.0 * mu_dir * dist) / (sigma_hourly * sigma_hourly)
    # Guard overflow in extreme exponent regimes
    if exponent > 500.0:
        term2 = 1.0 if (-dist - mu_dir * horizon_hours) / vol_t > 0.0 else 0.0
    elif exponent < -500.0:
        term2 = 0.0
    else:
        term2 = math.exp(exponent) * norm_cdf((-dist - mu_dir * horizon_hours) / vol_t)
    return max(0.0, min(1.0, term1 + term2))


def assess_macro_event_horizon(
    as_of_utc: str | datetime,
    horizon_hours: float,
    *,
    override_json: Path | str | None = None,
) -> dict[str, Any]:
    """Assess Step 03 macro event risk both right now AND across `[as_of, as_of + horizon]`."""
    as_of = parse_utc(as_of_utc)
    if horizon_hours <= 0.0:
        raise ValueError('HORIZON_MUST_BE_POSITIVE')
    end_dt = as_of + timedelta(hours=horizon_hours)

    now_rep = s3cal.evaluate_default_calendar_window(as_of.isoformat(), override_json=override_json)
    events = s3cal.load_calendar_events(override_json)
    in_horizon: list[dict[str, Any]] = []
    for ev in events:
        ev_dt = s3v2._parse_utc(ev.scheduled_at_utc)
        pre_start = ev_dt - timedelta(minutes=ev.pre_window_minutes)
        post_end = ev_dt + timedelta(minutes=ev.post_window_minutes)
        if post_end >= as_of and pre_start <= end_dt:
            in_horizon.append({
                'event_id': ev.event_id,
                'event_type': ev.event_type,
                'scheduled_at_utc': ev_dt.isoformat(),
                'hours_until': round((ev_dt - as_of).total_seconds() / 3600.0, 2),
                'source': ev.source,
            })

    active_state = str(now_rep.get('risk_window_state', 'CLEAR'))
    if active_state in ('LIVE_EVENT_WINDOW', 'PRE_EVENT_CAUTION', 'POST_EVENT_COOLDOWN'):
        effective_state = active_state
    elif in_horizon:
        effective_state = 'HORIZON_EVENT'
    else:
        effective_state = 'CLEAR'

    return {
        'as_of_utc': as_of.isoformat(),
        'horizon_hours': horizon_hours,
        'active_window_state': active_state,
        'effective_risk_state': effective_state,
        'macro_vol_multiplier': MACRO_VOL_MULT.get(effective_state, 1.0),
        'events_in_horizon': in_horizon,
        'next_scheduled_event': now_rep.get('next_scheduled_event'),
        'calendar_coverage': now_rep.get('calendar_coverage'),
    }


def analyze_volatility_distribution(
    bars: Sequence[OHLCBar],
    as_of_utc: str | datetime,
    *,
    ewma_lambda: float = 0.94,
    recent_window_hours: float = 168.0,
) -> dict[str, Any]:
    """Compute strictly causal volatility distribution, day-of-week profile, and price percentiles."""
    as_of = parse_utc(as_of_utc)
    causal = _filter_causal_bars(bars, as_of)
    bar_hours = _infer_bar_hours(causal)
    n = len(causal)

    # 1. Per-bar range % & log returns
    ranges_pct = sorted((b.high - b.low) / b.open * 100.0 for b in causal)
    log_rets: list[float] = []
    parkinson_vars: list[float] = []
    parkinson_denom = 4.0 * math.log(2.0)

    for idx, b in enumerate(causal):
        hl = math.log(b.high / b.low)
        parkinson_vars.append((hl * hl) / parkinson_denom)
        if idx > 0:
            log_rets.append(math.log(b.close / causal[idx - 1].close))

    # Recent slice for current realized volatility (avoid diluting regime with 1-year-old vol)
    recent_bars = max(12, int(round(recent_window_hours / bar_hours)))
    rec_park = parkinson_vars[-recent_bars:]
    rec_rets = log_rets[-recent_bars:] if log_rets else [0.0]

    var_park_bar = sum(rec_park) / len(rec_park)
    sigma_park_hourly = math.sqrt(max(var_park_bar, 1e-12) / bar_hours)

    if len(rec_rets) >= 2:
        mean_r = sum(rec_rets) / len(rec_rets)
        var_cc_bar = sum((r - mean_r) ** 2 for r in rec_rets) / (len(rec_rets) - 1)
    else:
        var_cc_bar = var_park_bar
    sigma_cc_hourly = math.sqrt(max(var_cc_bar, 1e-12) / bar_hours)

    # EWMA variance over close-to-close log returns
    ewma_var = var_cc_bar
    for r in log_rets[-max(recent_bars * 2, 48):]:
        ewma_var = ewma_lambda * ewma_var + (1.0 - ewma_lambda) * (r * r)
    sigma_ewma_hourly = math.sqrt(max(ewma_var, 1e-12) / bar_hours)

    # Robust blended hourly sigma: 50% Parkinson (captures intrabar wicks) + 50% EWMA
    sigma_blended_hourly = 0.5 * sigma_park_hourly + 0.5 * sigma_ewma_hourly

    # 2. Day-of-week volatility profile (Beijing Time UTC+8)
    dow_buckets: dict[int, list[float]] = {i: [] for i in range(7)}
    for b in causal:
        dow = b.open_at_utc.astimezone(TZ_BJT).weekday()
        dow_buckets[dow].append((b.high - b.low) / b.open)
    overall_mean_rng = sum((b.high - b.low) / b.open for b in causal) / n
    dow_multipliers: dict[str, float] = {}
    for i, name in enumerate(DOW_NAMES):
        arr = dow_buckets[i]
        if len(arr) >= 6 and overall_mean_rng > 1e-12:
            raw_mult = (sum(arr) / len(arr)) / overall_mean_rng
            # Clamp to sensible physical bounds [0.65, 1.45]
            dow_multipliers[name] = round(max(0.65, min(1.45, raw_mult)), 3)
        else:
            dow_multipliers[name] = 1.0

    current_dow_name = DOW_NAMES[as_of.astimezone(TZ_BJT).weekday()]
    current_dow_mult = dow_multipliers[current_dow_name]

    # 3. Price percentile (Pos) over 24H / 72H / 168H strictly before as_of
    last_close = causal[-1].close
    percentiles: dict[str, Any] = {}
    for hrs in (24, 72, 168):
        cutoff = as_of - timedelta(hours=hrs)
        win = [b for b in causal if b.close_at_utc >= cutoff]
        if win:
            hi = max(b.high for b in win)
            lo = min(b.low for b in win)
            pos = (last_close - lo) / max(hi - lo, 1e-12) * 100.0
            drop_from_hi = (last_close / hi - 1.0) * 100.0
            zone = 'FLOOR_ZONE' if pos < 25.0 else ('CEILING_ZONE' if pos > 75.0 else 'MID_ZONE')
            percentiles[f'{hrs}h'] = {
                'low': round(lo, 4),
                'high': round(hi, 4),
                'pos_pct': round(pos, 1),
                'from_high_pct': round(drop_from_hi, 2),
                'zone': zone,
            }

    return {
        'schema': SCHEMA_VERSION,
        'safety_gates': dict(SAFETY_GATES),
        'as_of_utc': as_of.isoformat(),
        'bars_used': n,
        'bar_duration_hours': round(bar_hours, 4),
        'last_close': round(last_close, 6),
        'last_bar_close_utc': causal[-1].close_at_utc.isoformat(),
        'realized_volatility': {
            'sigma_parkinson_hourly_pct': round(sigma_park_hourly * 100.0, 4),
            'sigma_close_hourly_pct': round(sigma_cc_hourly * 100.0, 4),
            'sigma_ewma_hourly_pct': round(sigma_ewma_hourly * 100.0, 4),
            'sigma_blended_hourly_pct': round(sigma_blended_hourly * 100.0, 4),
            'sigma_daily_equiv_pct': round(sigma_blended_hourly * math.sqrt(24.0) * 100.0, 2),
            'sigma_annualized_pct': round(sigma_blended_hourly * math.sqrt(HOURS_PER_YEAR) * 100.0, 2),
        },
        'bar_range_quantiles_pct': {
            'p10': round(quantile(ranges_pct, 0.10), 4),
            'p25': round(quantile(ranges_pct, 0.25), 4),
            'p50': round(quantile(ranges_pct, 0.50), 4),
            'p75': round(quantile(ranges_pct, 0.75), 4),
            'p90': round(quantile(ranges_pct, 0.90), 4),
            'p95': round(quantile(ranges_pct, 0.95), 4),
            'p99': round(quantile(ranges_pct, 0.99), 4),
        },
        'day_of_week_bjt': {
            'current_day': current_dow_name,
            'current_multiplier': current_dow_mult,
            'multipliers': dow_multipliers,
        },
        'price_percentiles': percentiles,
    }


def estimate_one_touch_probability(
    bars: Sequence[OHLCBar],
    as_of_utc: str | datetime,
    *,
    current_price: float,
    barrier_price: float,
    horizon_hours: float,
    drift_hourly: float = 0.0,
    use_macro_calendar: bool = True,
    override_calendar_json: Path | str | None = None,
) -> dict[str, Any]:
    """Dual-method causal One-Touch Barrier Probability estimator (Empirical + Analytical)."""
    if current_price <= 0.0 or barrier_price <= 0.0:
        raise ValueError('PRICES_MUST_BE_POSITIVE')
    if horizon_hours <= 0.0:
        raise ValueError('HORIZON_MUST_BE_POSITIVE')

    as_of = parse_utc(as_of_utc)
    causal = _filter_causal_bars(bars, as_of)
    vol_prof = analyze_volatility_distribution(causal, as_of)
    bar_hours = _infer_bar_hours(causal)
    horizon_bars = max(1, int(round(horizon_hours / bar_hours)))

    direction = 'UP' if barrier_price >= current_price else 'DOWN'
    target_ratio = barrier_price / current_price
    move_pct = (target_ratio - 1.0) * 100.0

    # 1. Empirical first-passage touch frequency: BOTH non-overlapping independent blocks & rolling
    n = len(causal)
    rolling_hits = 0
    rolling_total = 0
    for i in range(0, n - horizon_bars + 1):
        p0 = causal[i].open
        if direction == 'UP':
            ext = max(b.high for b in causal[i:i + horizon_bars])
            touched = (ext / p0) >= target_ratio
        else:
            ext = min(b.low for b in causal[i:i + horizon_bars])
            touched = (ext / p0) <= target_ratio
        rolling_total += 1
        if touched:
            rolling_hits += 1

    block_hits = 0
    block_total = 0
    for i in range(0, n - horizon_bars + 1, horizon_bars):
        p0 = causal[i].open
        if direction == 'UP':
            ext = max(b.high for b in causal[i:i + horizon_bars])
            touched = (ext / p0) >= target_ratio
        else:
            ext = min(b.low for b in causal[i:i + horizon_bars])
            touched = (ext / p0) <= target_ratio
        block_total += 1
        if touched:
            block_hits += 1

    emp_roll_p = (rolling_hits / rolling_total) if rolling_total > 0 else None
    emp_block_p = (block_hits / block_total) if block_total > 0 else None
    # Use independent non-overlapping blocks for honest Wilson CI (no autocorrelation inflation!)
    ci_lo, ci_hi = wilson_interval(block_hits, block_total) if block_total > 0 else (0.0, 1.0)

    # 2. Macro event window & day-of-week adjusted analytical reflection-principle probability
    macro_rep = (
        assess_macro_event_horizon(as_of, horizon_hours, override_json=override_calendar_json)
        if use_macro_calendar
        else {'effective_risk_state': 'DISABLED', 'macro_vol_multiplier': 1.0, 'events_in_horizon': []}
    )
    sigma_base_h = vol_prof['realized_volatility']['sigma_blended_hourly_pct'] / 100.0
    # Only apply single-day DOW factor for short horizons (<= 24h); multi-day spans average across weekdays
    dow_mult = vol_prof['day_of_week_bjt']['current_multiplier'] if horizon_hours <= 24.0 else 1.0
    macro_mult = float(macro_rep['macro_vol_multiplier'])
    sigma_eff_h = sigma_base_h * dow_mult * macro_mult

    prob_analytical_base = analytical_one_touch_gbm(
        current_price, barrier_price, horizon_hours, sigma_base_h, drift_hourly=drift_hourly
    )
    prob_analytical_adj = analytical_one_touch_gbm(
        current_price, barrier_price, horizon_hours, sigma_eff_h, drift_hourly=drift_hourly
    )

    # 3. Calibrated blend: weight empirical frequency by independent sample adequacy
    # When block_total >= 30, 50/50 blend; fewer independent blocks -> lean on analytical model
    emp_weight = min(0.50, (block_total / 60.0)) if emp_roll_p is not None else 0.0
    prob_blended = (
        emp_weight * emp_roll_p + (1.0 - emp_weight) * prob_analytical_adj
        if emp_roll_p is not None
        else prob_analytical_adj
    )

    return {
        'schema': SCHEMA_VERSION,
        'safety_gates': dict(SAFETY_GATES),
        'as_of_utc': as_of.isoformat(),
        'query': {
            'current_price': round(current_price, 6),
            'barrier_price': round(barrier_price, 6),
            'direction': direction,
            'move_required_pct': round(move_pct, 3),
            'horizon_hours': horizon_hours,
            'horizon_bars': horizon_bars,
            'drift_hourly': drift_hourly,
        },
        'empirical': {
            'rolling_hits': rolling_hits,
            'rolling_windows': rolling_total,
            'rolling_prob': round(emp_roll_p, 4) if emp_roll_p is not None else None,
            'independent_block_hits': block_hits,
            'independent_blocks': block_total,
            'independent_block_prob': round(emp_block_p, 4) if emp_block_p is not None else None,
            'wilson_95_ci_blocks': [round(ci_lo, 4), round(ci_hi, 4)],
            'sample_adequate': block_total >= 30,
        },
        'analytical_reflection_gbm': {
            'sigma_base_hourly_pct': round(sigma_base_h * 100.0, 4),
            'dow_multiplier': dow_mult,
            'macro_multiplier': macro_mult,
            'sigma_effective_hourly_pct': round(sigma_eff_h * 100.0, 4),
            'prob_unadjusted': round(prob_analytical_base, 4),
            'prob_adjusted': round(prob_analytical_adj, 4),
        },
        'calibrated_one_touch_prob': round(prob_blended, 4),
        'empirical_blend_weight': round(emp_weight, 3),
        'macro_risk_window': macro_rep,
        'volatility_summary': {
            'sigma_daily_equiv_pct': vol_prof['realized_volatility']['sigma_daily_equiv_pct'],
            'price_percentiles': vol_prof['price_percentiles'],
        },
    }


def analyze_range_survival(
    bars: Sequence[OHLCBar],
    as_of_utc: str | datetime,
    *,
    current_price: float,
    lower_price: float,
    upper_price: float,
    horizon_hours: float,
    use_macro_calendar: bool = True,
    override_calendar_json: Path | str | None = None,
) -> dict[str, Any]:
    """Dual-barrier `[lower, upper]` survival and breakout probability for grid range sizing."""
    if not (0.0 < lower_price < current_price < upper_price):
        raise ValueError('REQUIRE_0_LT_LOWER_LT_CURRENT_LT_UPPER')

    as_of = parse_utc(as_of_utc)
    causal = _filter_causal_bars(bars, as_of)
    bar_hours = _infer_bar_hours(causal)
    horizon_bars = max(1, int(round(horizon_hours / bar_hours)))

    up_rep = estimate_one_touch_probability(
        causal, as_of, current_price=current_price, barrier_price=upper_price,
        horizon_hours=horizon_hours, use_macro_calendar=use_macro_calendar,
        override_calendar_json=override_calendar_json,
    )
    dn_rep = estimate_one_touch_probability(
        causal, as_of, current_price=current_price, barrier_price=lower_price,
        horizon_hours=horizon_hours, use_macro_calendar=use_macro_calendar,
        override_calendar_json=override_calendar_json,
    )

    up_ratio = upper_price / current_price
    dn_ratio = lower_price / current_price

    # Joint empirical breakout (hits upper OR lower) on non-overlapping blocks & rolling windows
    n = len(causal)
    roll_break = 0
    roll_total = 0
    for i in range(0, n - horizon_bars + 1):
        p0 = causal[i].open
        hi = max(b.high for b in causal[i:i + horizon_bars])
        lo = min(b.low for b in causal[i:i + horizon_bars])
        roll_total += 1
        if (hi / p0) >= up_ratio or (lo / p0) <= dn_ratio:
            roll_break += 1

    blk_break = 0
    blk_total = 0
    for i in range(0, n - horizon_bars + 1, horizon_bars):
        p0 = causal[i].open
        hi = max(b.high for b in causal[i:i + horizon_bars])
        lo = min(b.low for b in causal[i:i + horizon_bars])
        blk_total += 1
        if (hi / p0) >= up_ratio or (lo / p0) <= dn_ratio:
            blk_break += 1

    ci_lo, ci_hi = wilson_interval(blk_break, blk_total) if blk_total > 0 else (0.0, 1.0)
    emp_break = (roll_break / roll_total) if roll_total > 0 else None

    # Analytical union bound (capped at 1.0, minus small overlap approx p_up * p_dn)
    p_up_a = up_rep['analytical_reflection_gbm']['prob_adjusted']
    p_dn_a = dn_rep['analytical_reflection_gbm']['prob_adjusted']
    p_break_analytical = min(1.0, p_up_a + p_dn_a - p_up_a * p_dn_a)

    w = min(0.50, blk_total / 60.0) if emp_break is not None else 0.0
    p_break_cal = (w * emp_break + (1.0 - w) * p_break_analytical) if emp_break is not None else p_break_analytical

    return {
        'schema': SCHEMA_VERSION,
        'safety_gates': dict(SAFETY_GATES),
        'as_of_utc': as_of.isoformat(),
        'range': {
            'current_price': round(current_price, 6),
            'lower_price': round(lower_price, 6),
            'upper_price': round(upper_price, 6),
            'total_width_pct': round((upper_price - lower_price) / current_price * 100.0, 2),
            'downside_buffer_pct': round((1.0 - dn_ratio) * 100.0, 2),
            'upside_buffer_pct': round((up_ratio - 1.0) * 100.0, 2),
            'horizon_hours': horizon_hours,
        },
        'prob_touch_upper': up_rep['calibrated_one_touch_prob'],
        'prob_touch_lower': dn_rep['calibrated_one_touch_prob'],
        'prob_break_either_empirical': round(emp_break, 4) if emp_break is not None else None,
        'prob_break_either_wilson_95_ci': [round(ci_lo, 4), round(ci_hi, 4)],
        'prob_break_either_analytical': round(p_break_analytical, 4),
        'prob_break_either_calibrated': round(p_break_cal, 4),
        'prob_stay_inside_calibrated': round(max(0.0, 1.0 - p_break_cal), 4),
        'independent_blocks': blk_total,
        'macro_risk_window': up_rep['macro_risk_window'],
    }


def solve_safe_range(
    bars: Sequence[OHLCBar],
    as_of_utc: str | datetime,
    *,
    current_price: float,
    horizon_hours: float,
    target_breakout_prob: float = 0.25,
    skew_up_ratio: float = 0.50,
    use_macro_calendar: bool = True,
    override_calendar_json: Path | str | None = None,
) -> dict[str, Any]:
    """Solve for `[lower, upper]` whose analytical breakout probability matches `target_breakout_prob`.

    `skew_up_ratio` controls asymmetry (0.50 = symmetric neutral; 0.40 = short-skewed with more
    room below; 0.60 = long-skewed with more room above).
    """
    if not (0.02 <= target_breakout_prob <= 0.90):
        raise ValueError('TARGET_BREAKOUT_PROB_OUT_OF_BOUNDS')
    if not (0.20 <= skew_up_ratio <= 0.80):
        raise ValueError('SKEW_UP_RATIO_OUT_OF_BOUNDS')

    as_of = parse_utc(as_of_utc)
    causal = _filter_causal_bars(bars, as_of)
    vol_prof = analyze_volatility_distribution(causal, as_of)
    macro_rep = (
        assess_macro_event_horizon(as_of, horizon_hours, override_json=override_calendar_json)
        if use_macro_calendar
        else {'effective_risk_state': 'DISABLED', 'macro_vol_multiplier': 1.0, 'events_in_horizon': []}
    )
    sigma_base_h = vol_prof['realized_volatility']['sigma_blended_hourly_pct'] / 100.0
    dow_mult = vol_prof['day_of_week_bjt']['current_multiplier'] if horizon_hours <= 24.0 else 1.0
    sigma_eff_h = sigma_base_h * dow_mult * float(macro_rep['macro_vol_multiplier'])

    # Allocate tail risk budget between upper and lower barriers
    # Under zero drift, 2 * Phi(-d / (sigma * sqrt(T))) = alpha_side -> d = -sigma*sqrt(T) * Phi^-1(alpha_side / 2)
    alpha_up = target_breakout_prob * (1.0 - skew_up_ratio)
    alpha_dn = target_breakout_prob * skew_up_ratio
    vol_t = sigma_eff_h * math.sqrt(horizon_hours)
    d_up = -vol_t * norm_ppf(max(1e-6, min(0.4999, alpha_up / 2.0)))
    d_dn = -vol_t * norm_ppf(max(1e-6, min(0.4999, alpha_dn / 2.0)))

    upper_price = current_price * math.exp(d_up)
    lower_price = current_price * math.exp(-d_dn)

    verification = analyze_range_survival(
        causal, as_of, current_price=current_price,
        lower_price=lower_price, upper_price=upper_price,
        horizon_hours=horizon_hours, use_macro_calendar=use_macro_calendar,
        override_calendar_json=override_calendar_json,
    )
    return {
        'schema': SCHEMA_VERSION,
        'safety_gates': dict(SAFETY_GATES),
        'target_breakout_prob': target_breakout_prob,
        'skew_up_ratio': skew_up_ratio,
        'solved_lower': round(lower_price, 4),
        'solved_upper': round(upper_price, 4),
        'solved_total_width_pct': round((upper_price - lower_price) / current_price * 100.0, 2),
        'verification': verification,
    }


def estimate_breakout_reversion(
    bars: Sequence[OHLCBar],
    as_of_utc: str | datetime,
    *,
    breakout_direction: str,
    breakout_move_pct: float,
    reversion_target_pct: float,
    hard_stop_extra_pct: float,
    reversion_horizon_hours: float = 12.0,
    lookback_hours: float = 24.0,
) -> dict[str, Any]:
    """Strict risk-bounded breakout reversion probability (honors Codex P0 label discipline).

    Finds historical causal breakout events where price moved >= `breakout_move_pct` over
    `lookback_hours` in `breakout_direction` ('UP' or 'DOWN'), then measures:
      - `reverted_before_stop`: price retraced >= `reversion_target_pct` within
        `reversion_horizon_hours` STRICTLY BEFORE adverse continuation hit `hard_stop_extra_pct`.
      - `stopped_first`: adverse continuation hit `hard_stop_extra_pct` first (or same bar ambiguity
        conservatively counted as stop-first!).
      - `timed_out`: neither occurred within `reversion_horizon_hours`.
    """
    direction = breakout_direction.upper()
    if direction not in ('UP', 'DOWN'):
        raise ValueError('BREAKOUT_DIRECTION_MUST_BE_UP_OR_DOWN')
    if min(breakout_move_pct, reversion_target_pct, hard_stop_extra_pct, reversion_horizon_hours) <= 0.0:
        raise ValueError('PARAMETERS_MUST_BE_POSITIVE')

    as_of = parse_utc(as_of_utc)
    causal = _filter_causal_bars(bars, as_of)
    bar_hours = _infer_bar_hours(causal)
    lb_bars = max(1, int(round(lookback_hours / bar_hours)))
    rev_bars = max(1, int(round(reversion_horizon_hours / bar_hours)))

    reverted = 0
    stopped = 0
    timed_out = 0
    n = len(causal)

    # Non-overlapping event scan (cooldown = rev_bars after each matched breakout event)
    i = lb_bars
    while i < n - rev_bars:
        base_px = causal[i - lb_bars].open
        trig_px = causal[i].close
        ret_pct = (trig_px / base_px - 1.0) * 100.0
        matched = (ret_pct >= breakout_move_pct) if direction == 'UP' else (ret_pct <= -breakout_move_pct)
        if not matched:
            i += 1
            continue

        if direction == 'UP':
            rev_px = trig_px * (1.0 - reversion_target_pct / 100.0)
            stop_px = trig_px * (1.0 + hard_stop_extra_pct / 100.0)
        else:
            rev_px = trig_px * (1.0 + reversion_target_pct / 100.0)
            stop_px = trig_px * (1.0 - hard_stop_extra_pct / 100.0)

        outcome = 'TIMEOUT'
        for j in range(i + 1, i + 1 + rev_bars):
            b = causal[j]
            if direction == 'UP':
                hit_stop = b.high >= stop_px
                hit_rev = b.low <= rev_px
            else:
                hit_stop = b.low <= stop_px
                hit_rev = b.high >= rev_px
            # Conservative tie-break: if same bar hits both stop and reversion, count as STOP_FIRST!
            if hit_stop:
                outcome = 'STOP_FIRST'
                break
            if hit_rev:
                outcome = 'REVERTED_BEFORE_STOP'
                break

        if outcome == 'REVERTED_BEFORE_STOP':
            reverted += 1
        elif outcome == 'STOP_FIRST':
            stopped += 1
        else:
            timed_out += 1
        i += rev_bars

    total = reverted + stopped + timed_out
    ci_lo, ci_hi = wilson_interval(reverted, total) if total > 0 else (0.0, 1.0)
    return {
        'schema': SCHEMA_VERSION,
        'safety_gates': dict(SAFETY_GATES),
        'as_of_utc': as_of.isoformat(),
        'query': {
            'breakout_direction': direction,
            'breakout_move_pct': breakout_move_pct,
            'reversion_target_pct': reversion_target_pct,
            'hard_stop_extra_pct': hard_stop_extra_pct,
            'reversion_horizon_hours': reversion_horizon_hours,
            'lookback_hours': lookback_hours,
        },
        'events_matched': total,
        'reverted_before_stop': reverted,
        'stopped_first': stopped,
        'timed_out': timed_out,
        'prob_revert_before_stop': round(reverted / total, 4) if total > 0 else None,
        'prob_stop_first': round(stopped / total, 4) if total > 0 else None,
        'wilson_95_ci_reversion': [round(ci_lo, 4), round(ci_hi, 4)],
        'sample_adequate': total >= 25,
    }


def load_bars_from_sqlite(
    db_path: Path | str,
    *,
    instrument: str = 'ETH-USDT-SWAP',
    interval: str = '1H',
) -> list[OHLCBar]:
    """Read-only SQLite loader supporting Shield `step02.sqlite` and historical research DBs."""
    p = Path(db_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f'SQLITE_NOT_FOUND:{p}')
    con = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        bars: list[OHLCBar] = []
        if 'market_bars' in tables:
            rows = con.execute(
                """
                SELECT open_at, close_at, open, high, low, close, volume
                FROM market_bars
                WHERE instrument = ? AND interval = ? AND closed = 1
                ORDER BY open_at ASC
                """,
                (instrument, interval),
            ).fetchall()
            for oa, ca, o, h, l, c, v in rows:
                bars.append(OHLCBar(parse_utc(oa), parse_utc(ca), float(o), float(h), float(l), float(c), float(v or 0.0)))
        elif 'candles' in tables:
            dur_s = {'1m': 60, '5m': 300, '15m': 900, '1H': 3600, '4H': 14400, '1D': 86400}.get(interval, 3600)
            rows = con.execute(
                """
                SELECT ts_ms, open, high, low, close, vol
                FROM candles
                WHERE instrument = ? AND bar = ?
                ORDER BY ts_ms ASC
                """,
                (instrument, interval),
            ).fetchall()
            for ts_ms, o, h, l, c, v in rows:
                oa = datetime.fromtimestamp(int(ts_ms) / 1000.0, timezone.utc)
                bars.append(OHLCBar(oa, oa + timedelta(seconds=dur_s), float(o), float(h), float(l), float(c), float(v or 0.0)))
        elif 'eth_15m' in tables:
            rows = con.execute(
                "SELECT ts_ms, open, high, low, close, vol FROM eth_15m ORDER BY ts_ms ASC"
            ).fetchall()
            for ts_ms, o, h, l, c, v in rows:
                oa = datetime.fromtimestamp(int(ts_ms) / 1000.0, timezone.utc)
                bars.append(OHLCBar(oa, oa + timedelta(minutes=15), float(o), float(h), float(l), float(c), float(v or 0.0)))
        else:
            raise ValueError(f'UNSUPPORTED_SQLITE_SCHEMA:{sorted(tables)}')
        return bars
    finally:
        con.close()


def main(argv: Sequence[str] | None = None) -> int:
    sys.addaudithook(_forbid_network)
    ap = argparse.ArgumentParser(description='MillenniumShield 1.0 Read-Only Barrier Probability & Volatility CLI')
    ap.add_argument('--db', required=True, help='Path to local read-only SQLite database')
    ap.add_argument('--instrument', default='ETH-USDT-SWAP')
    ap.add_argument('--interval', default='1H')
    ap.add_argument('--as-of', default=None, help='UTC ISO timestamp (defaults to last bar close)')
    ap.add_argument('--horizon-hours', type=float, default=24.0)
    ap.add_argument('--barrier', type=float, default=None, help='Single barrier price for One-Touch query')
    ap.add_argument('--lower', type=float, default=None, help='Lower range bound for survival query')
    ap.add_argument('--upper', type=float, default=None, help='Upper range bound for survival query')
    ap.add_argument('--solve-alpha', type=float, default=None, help='Solve safe range for target breakout prob')
    args = ap.parse_args(argv)

    bars = load_bars_from_sqlite(args.db, instrument=args.instrument, interval=args.interval)
    as_of = parse_utc(args.as_of) if args.as_of else bars[-1].close_at_utc
    causal = _filter_causal_bars(bars, as_of)
    cur_px = causal[-1].close

    if args.barrier is not None:
        res = estimate_one_touch_probability(
            causal, as_of, current_price=cur_px, barrier_price=args.barrier, horizon_hours=args.horizon_hours
        )
    elif args.lower is not None and args.upper is not None:
        res = analyze_range_survival(
            causal, as_of, current_price=cur_px, lower_price=args.lower, upper_price=args.upper,
            horizon_hours=args.horizon_hours,
        )
    elif args.solve_alpha is not None:
        res = solve_safe_range(
            causal, as_of, current_price=cur_px, horizon_hours=args.horizon_hours,
            target_breakout_prob=args.solve_alpha,
        )
    else:
        res = {
            'volatility': analyze_volatility_distribution(causal, as_of),
            'macro_risk_window': assess_macro_event_horizon(as_of, args.horizon_hours),
        }
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
