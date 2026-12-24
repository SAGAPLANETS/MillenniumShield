"""Step 05 Multi-Factor Flow/Derivatives Candidate Forecaster V3 (`SLIM_STEP05_FLOW_V3`).

Extends `slim_step05_v2` (pure K-line Regime V2) by incorporating the three
microstructure signals ALREADY captured in `step02.sqlite` (zero extra OKX GETs):
1. Volume conviction ratio (recent 4H volume vs trailing 48H median volume) —
   distinguishes high-conviction moves from low-volume dead-cat bounces.
2. Open Interest (OI) buildup / flush rate (`derivatives.kind='OI'`) —
   detects leverage crowding (elevated squeeze/whipsaw risk -> wider P10-P90,
   damped directional drift) and short-covering rallies (price up + OI down).
3. Funding rate crowding (`PREDICTED_FUNDING`, fallback `SETTLED_FUNDING`) —
   detects one-sided perp crowding and elevates two-sided liquidation risk.

Strictly causal (`bus.as_of_causal`), gracefully degrades to V2 when derivatives
history is unavailable, and competes head-to-head against naive baselines and
`SLIM_STEP05_REGIME_V2` inside the append-only `ShadowForwardLedger`.

Safety gates remain locked: PIT_VALID=0, STEP05_REAL_FORECAST='ABSTAIN',
STEP06_REAL_ROUTE='WAIT', FORMAL_TRADE_PERMISSION='DENY', AUTO_TRADE='PROHIBITED'.
"""
from __future__ import annotations

from hashlib import sha256
import json
import math
import statistics
from typing import Any

from ..bus import schema as bus
from ..regime import regime_math_v2 as rm2
from . import shadow_forward_ledger as sfl
from . import slim_step05_v2 as s5v2

SCHEMA_VERSION = 'MILLENNIUMSHIELD_SLIM_STEP05_FLOW_V3'
MODEL_ID = 'SLIM_STEP05_FLOW_V3'
SLIM_HORIZONS_SECONDS = s5v2.SLIM_HORIZONS_SECONDS  # Strictly 4H (14400) and 24H (86400)
Z_80 = s5v2.Z_80

COUNTERTREND_ISOLATED = True
COUNTERTREND_LIVE_ENABLED = False

SAFETY = dict(
    PIT_VALID=0,
    STEP05_REAL_FORECAST='ABSTAIN',
    STEP06_REAL_ROUTE='WAIT',
    FORMAL_TRADE_PERMISSION='DENY',
    AUTO_TRADE='PROHIBITED',
    REAL_ACCOUNT_VALIDATED='NO',
    COUNTERTREND_ISOLATED=COUNTERTREND_ISOLATED,
    COUNTERTREND_LIVE_ENABLED=COUNTERTREND_LIVE_ENABLED,
)


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def extract_microstructure_features(
    closes: list[float],
    volumes: list[float],
    oi_values: list[float],
    funding_values: list[float],
) -> dict[str, Any]:
    """Compute strictly causal Volume + OI + Funding microstructure diagnostics."""
    if len(closes) < 6 or len(closes) != len(volumes):
        raise ValueError('CLOSES_AND_VOLUMES_SHAPE_ERROR')

    ret_4h = math.log(closes[-1] / closes[-5]) if closes[-5] > 0 else 0.0

    # 1. Volume conviction ratio: recent 4H mean vs trailing 48H median
    recent_vol = statistics.fmean(volumes[-4:])
    hist_slice = volumes[-52:-4] if len(volumes) >= 16 else volumes[:-4]
    base_vol = statistics.median(hist_slice) if hist_slice else 0.0
    vol_ratio = (recent_vol / base_vol) if base_vol > 1e-12 else 1.0

    # 2. OI change percentage across available causal OI observations
    oi_available = len(oi_values) >= 2 and oi_values[0] > 0
    if oi_available:
        # Compare latest OI against earliest OI in the recent lookback window (up to ~12h)
        ref_oi = oi_values[max(0, len(oi_values) - 12)]
        oi_change_pct = ((oi_values[-1] - ref_oi) / ref_oi * 100.0) if ref_oi > 0 else 0.0
    else:
        oi_change_pct = None

    # 3. Latest funding rate (per 8h decimal, e.g. 0.0001 = 0.01%)
    funding_available = len(funding_values) >= 1
    latest_funding = float(funding_values[-1]) if funding_available else None

    # Classify microstructure flow state
    tags: list[str] = []
    vol_mult = 1.0
    drift_damp = 1.0

    low_vol_bounce = bool(ret_4h > 0.01 and vol_ratio < 0.72)
    high_vol_climax = bool(vol_ratio >= 2.20)
    if low_vol_bounce:
        tags.append('LOW_VOLUME_BOUNCE')
        drift_damp *= 0.60
        vol_mult *= 1.08
    if high_vol_climax:
        tags.append('HIGH_VOLUME_CLIMAX')
        vol_mult *= 1.15

    if oi_available and oi_change_pct is not None:
        if oi_change_pct >= 3.0 and abs(ret_4h) < 0.025:
            # Leverage piling up during chop/weak bounce -> whipsaw/liquidation sweep risk!
            tags.append('LEVERAGE_BUILDUP_WHIPSAW_RISK')
            drift_damp *= 0.65
            vol_mult *= 1.18
        elif ret_4h > 0.015 and oi_change_pct <= -2.0:
            # Rally driven by short covering / OI flush rather than fresh longs
            tags.append('SHORT_COVERING_RALLY')
            drift_damp *= 0.50
            vol_mult *= 1.05
        elif ret_4h < -0.015 and oi_change_pct <= -3.0:
            # Long liquidation flush
            tags.append('LONG_LIQUIDATION_FLUSH')
            vol_mult *= 1.15
    else:
        tags.append('OI_HISTORY_UNAVAILABLE')

    if funding_available and latest_funding is not None:
        if latest_funding >= 0.0005:
            tags.append('CROWDED_LONGS_FUNDING')
            if ret_4h > 0:
                drift_damp *= 0.70
            vol_mult *= 1.08
        elif latest_funding <= -0.0003:
            tags.append('CROWDED_SHORTS_SQUEEZE_RISK')
            if ret_4h < 0:
                drift_damp *= 0.70
            vol_mult *= 1.10
    else:
        tags.append('FUNDING_UNAVAILABLE')

    # Cap total volatility inflation conservatively at 1.40x
    vol_mult = min(1.40, max(0.95, vol_mult))
    drift_damp = min(1.00, max(0.25, drift_damp))

    flow_regime = (
        'DERIVATIVES_UNAVAILABLE_FALLBACK_V2'
        if (not oi_available and not funding_available and not low_vol_bounce and not high_vol_climax)
        else (tags[0] if tags else 'BALANCED_FLOW')
    )

    return dict(
        ret_4h=round(ret_4h, 8),
        volume_ratio=round(vol_ratio, 6),
        oi_available=oi_available,
        oi_change_pct=round(oi_change_pct, 6) if oi_change_pct is not None else None,
        funding_available=funding_available,
        latest_funding_8h=round(latest_funding, 8) if latest_funding is not None else None,
        flow_regime=flow_regime,
        flow_tags=tags,
        drift_damp=round(drift_damp, 6),
        vol_mult=round(vol_mult, 6),
    )


def compute_flow_v3_forecast(
    closes: list[float],
    volumes: list[float],
    oi_values: list[float],
    funding_values: list[float],
    horizon_steps: int,
    cfg: rm2.RegimeV2Config = rm2.RegimeV2Config(),
) -> dict[str, Any]:
    """Compute SLIM_STEP05_FLOW_V3 forecast by modulating Regime V2 with Volume+OI+Funding."""
    v2_fc = s5v2.compute_slim_regime_forecast(closes, horizon_steps, cfg=cfg)
    flow = extract_microstructure_features(closes, volumes, oi_values, funding_values)

    ref_price = v2_fc['reference_price']
    adj_log_ret = float(v2_fc['expected_log_return']) * float(flow['drift_damp'])
    adj_sigma = float(v2_fc['horizon_sigma']) * float(flow['vol_mult'])

    # Bound drift within +/- 1 sigma
    adj_log_ret = max(-adj_sigma, min(adj_sigma, adj_log_ret))
    prob_up = min(0.95, max(0.05, _norm_cdf(adj_log_ret / max(adj_sigma, 1e-6))))
    p10 = ref_price * math.exp(adj_log_ret - Z_80 * adj_sigma)
    p50 = ref_price * math.exp(adj_log_ret)
    p90 = ref_price * math.exp(adj_log_ret + Z_80 * adj_sigma)

    whipsaw_caution = (
        v2_fc['abstain_recommended']
        or 'LEVERAGE_BUILDUP_WHIPSAW_RISK' in flow['flow_tags']
        or 'HIGH_VOLUME_CLIMAX' in flow['flow_tags']
    )

    return dict(
        schema=SCHEMA_VERSION,
        model_id=MODEL_ID,
        reference_price=ref_price,
        horizon_steps=horizon_steps,
        prob_up=round(prob_up, 6),
        p10_price=round(p10, 6),
        p50_price=round(p50, 6),
        p90_price=round(p90, 6),
        expected_log_return=round(adj_log_ret, 8),
        horizon_sigma=round(adj_sigma, 8),
        regime_code=v2_fc['regime_code'],
        trend_direction=v2_fc['trend_direction'],
        orthogonal_state=v2_fc['orthogonal_state'],
        flow_features=flow,
        abstain_recommended=whipsaw_caution,
        **SAFETY,
    )


def issue_flow_v3_from_bus(
    ledger: sfl.ShadowForwardLedger,
    bus_db: bus.Bus,
    instrument: str,
    issued_at: str,
    *,
    horizon_seconds: int = 14400,
    bar_interval: str = '1H',
    require_causal: bool = False,
    issuance_mode: str = 'UNSPECIFIED',
    reference_bar_close_at: str | None = None,
    max_oi_age_seconds: float = 3600.0,
    max_predicted_funding_age_seconds: float = 3600.0,
    max_settled_funding_age_seconds: float = 28800.0,
    cfg: rm2.RegimeV2Config = rm2.RegimeV2Config(),
) -> dict[str, Any]:
    """Issue a strictly causal SLIM_STEP05_FLOW_V3 vintage from Bus V5 into ShadowForwardLedger."""
    from datetime import datetime
    if horizon_seconds not in SLIM_HORIZONS_SECONDS:
        raise ValueError(f'SLIM_HORIZON_ONLY_4H_OR_24H:{horizon_seconds}')
    bar_sec = sfl.BAR_SECONDS.get(bar_interval)
    if bar_sec is None or horizon_seconds % bar_sec != 0:
        raise ValueError('INCOMPATIBLE_BAR_INTERVAL_AND_HORIZON')
    horizon_steps = horizon_seconds // bar_sec
    cutoff_iso = bus.stamp(issued_at)
    cutoff_dt = datetime.fromisoformat(cutoff_iso)

    with bus_db.read() as rd:
        bar_rows = bus.as_of_causal(rd, 'market_bars', cutoff_iso, closed_only=True, require_causal=require_causal)
        deriv_rows = bus.as_of_causal(rd, 'derivatives', cutoff_iso, require_causal=require_causal)

    bars = sorted(
        [r for r in bar_rows if r['exchange'] == 'OKX' and r['instrument'] == instrument
         and r['interval'] == bar_interval and r['price_basis'] == 'TRADE' and r['close_at'] <= cutoff_iso],
        key=lambda r: r['close_at'],
    )
    closes = [float(r['close']) for r in bars]
    volumes = [float(r['volume']) for r in bars]
    if len(closes) < max(cfg.vol_warmup + 4, cfg.ou_min_pairs + 2):
        raise ValueError(f'INSUFFICIENT_CAUSAL_BARS:{len(closes)}')
    if reference_bar_close_at is not None and bus.stamp(reference_bar_close_at) != bars[-1]['close_at']:
        raise ValueError('REFERENCE_BAR_CLOSE_MISMATCH')

    def _age_sec(ev_iso: str) -> float:
        return (cutoff_dt - datetime.fromisoformat(ev_iso)).total_seconds()

    oi_rows = sorted(
        [r for r in deriv_rows if r['exchange'] == 'OKX' and r['instrument'] == instrument
         and r['kind'] == 'OI' and r['event_time'] <= cutoff_iso],
        key=lambda r: r['event_time'],
    )
    # Enforce freshness on latest OI observation; drop stale series rather than feeding outdated leverage
    if oi_rows and _age_sec(oi_rows[-1]['event_time']) > max_oi_age_seconds:
        oi_used = []
    else:
        oi_used = oi_rows[-48:]
    oi_values = [float(r['value']) for r in oi_used]

    pf_candidates = sorted(
        [r for r in deriv_rows if r['exchange'] == 'OKX' and r['instrument'] == instrument
         and r['kind'] == 'PREDICTED_FUNDING' and r['event_time'] <= cutoff_iso],
        key=lambda r: r['event_time'],
    )
    sf_candidates = sorted(
        [r for r in deriv_rows if r['exchange'] == 'OKX' and r['instrument'] == instrument
         and r['kind'] == 'SETTLED_FUNDING' and r['event_time'] <= cutoff_iso],
        key=lambda r: r['event_time'],
    )
    pf_fresh = bool(pf_candidates) and _age_sec(pf_candidates[-1]['event_time']) <= max_predicted_funding_age_seconds
    sf_fresh = bool(sf_candidates) and _age_sec(sf_candidates[-1]['event_time']) <= max_settled_funding_age_seconds
    if pf_fresh and (not sf_fresh or pf_candidates[-1]['event_time'] >= sf_candidates[-1]['event_time']):
        funding_used = pf_candidates[-16:]
    elif sf_fresh:
        funding_used = sf_candidates[-16:]
    else:
        funding_used = []
    funding_values = [float(r['value']) for r in funding_used]

    # Hash the EXACT slices actually consumed by compute_flow_v3_forecast (bars + full oi_used + full funding_used)
    input_sha = sha256(
        json.dumps(
            dict(
                bars=[(r['record_key'], r['revision'], r['close_at'], r['close'], r['volume']) for r in bars],
                oi=[(r['record_key'], r['revision'], r['event_time'], r['value']) for r in oi_used],
                funding=[(r['record_key'], r['revision'], r['kind'], r['event_time'], r['value']) for r in funding_used],
            ),
            sort_keys=True,
            separators=(',', ':'),
        ).encode('utf-8')
    ).hexdigest()

    fc = compute_flow_v3_forecast(closes, volumes, oi_values, funding_values, horizon_steps, cfg=cfg)
    vintage = ledger.issue(
        model_id=MODEL_ID,
        instrument=instrument,
        issued_at=cutoff_iso,
        reference_bar_close_at=reference_bar_close_at,
        horizon_seconds=horizon_seconds,
        reference_price=fc['reference_price'],
        p_up=fc['prob_up'],
        q10=fc['p10_price'],
        q50=fc['p50_price'],
        q90=fc['p90_price'],
        input_bars_sha256=input_sha,
        issuance_mode=issuance_mode,
        exchange='OKX',
        bar_interval=bar_interval,
        price_basis='TRADE',
    )
    return dict(vintage=vintage, forecast=fc)
