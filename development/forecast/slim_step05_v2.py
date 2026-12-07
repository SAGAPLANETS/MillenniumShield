"""P2 Slim Step 05 Forecaster V2 (Q-12: 4H & 24H Only, Wired to Shadow Forward Ledger).

Replaces the 9-horizon speculative surface with a lean, strictly causal 2-horizon
(4H, 24H) distributional forecaster driven by P2 `regime_math_v2` (MR-01/02/03),
writing append-only shadow vintages into `ShadowForwardLedger` head-to-head
against the 3 naive baselines (`BASELINE_RANDOM_WALK_V1`,
`BASELINE_HISTORICAL_QUANTILE_V1`, `BASELINE_EWMA_VOL_V1`), and scored via
`path_scoring_v2` (MR-04: CRPS, Brier, Pinball, Winkler, HAC Diebold-Mariano).

MR-06 Countertrend Isolation:
- `countertrend.py` is strictly quarantined (`COUNTERTREND_ISOLATED = True`,
  `COUNTERTREND_LIVE_ENABLED = False`) and is NEVER imported or blended here.

Safety gates remain locked: PIT_VALID=0, STEP05_REAL_FORECAST='ABSTAIN',
STEP06_REAL_ROUTE='WAIT', FORMAL_TRADE_PERMISSION='DENY', AUTO_TRADE='PROHIBITED'.
"""
from __future__ import annotations

from hashlib import sha256
import json
import math
from typing import Any

from ..bus import schema as bus
from ..regime import regime_math_v2 as rm2
from . import path_scoring_v2 as ps2
from . import shadow_forward_ledger as sfl

SCHEMA_VERSION = 'MILLENNIUMSHIELD_SLIM_STEP05_V2'
MODEL_ID = 'SLIM_STEP05_REGIME_V2'
SLIM_HORIZONS_SECONDS = (14400, 86400)  # Strictly 4H and 24H only!
Z_80 = 1.2815515655446004  # Central 80% interval [P10, P90]

# MR-06 explicit quarantine flags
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


def compute_slim_regime_forecast(
    closes: list[float],
    horizon_steps: int,
    cfg: rm2.RegimeV2Config = rm2.RegimeV2Config(),
) -> dict[str, Any]:
    """Produce a shrinkage-regularized distributional forecast from `regime_math_v2`."""
    if horizon_steps < 1:
        raise ValueError('HORIZON_STEPS_MUST_BE_POSITIVE')
    regime = rm2.analyze_regime_v2(closes, cfg)
    ref_price = float(closes[-1])
    if regime['status'] == 'UNAVAILABLE':
        raise ValueError(f"REGIME_UNAVAILABLE:{regime.get('reason')}")

    k = regime['features']['kalman']
    ou = regime['features']['ou']
    code = regime['regime_code']
    direction = regime['trend_direction']
    sigma_1 = max(float(k['causal_vol']), 1e-4)

    abstain_recommended = code in ('R3', 'R4', None)
    vol_mult = 1.25 if code in ('R3', 'R4') else 1.00

    # Conservative damped drift / mean-reversion signal
    if code == 'R1' and ou.get('stationarity_supported'):
        # Mean reversion toward Kalman level equilibrium (shrunk by 0.35)
        kappa = float(ou['kappa_per_bar'])
        residual_now = math.log(ref_price) - float(k['level'])
        expected_log_ret = -0.35 * residual_now * (1.0 - math.exp(-kappa * horizon_steps))
    elif code == 'R2':
        # Geometric sum of damped local-linear velocity (shrunk by 0.30)
        gamma = cfg.velocity_damping
        geom = gamma * (1.0 - (gamma ** horizon_steps)) / (1.0 - gamma)
        expected_log_ret = 0.30 * float(k['velocity']) * geom
    else:
        # R3 / R4 / AMBIGUOUS -> zero directional drift (shrink to neutral RW)
        expected_log_ret = 0.0

    # Cap expected drift to +/- 1.0 * horizon_sigma to prevent extreme tail extrapolation
    h_sigma = sigma_1 * math.sqrt(horizon_steps) * vol_mult
    expected_log_ret = max(-h_sigma, min(h_sigma, expected_log_ret))

    prob_up = min(0.95, max(0.05, _norm_cdf(expected_log_ret / max(h_sigma, 1e-6))))
    p10 = ref_price * math.exp(expected_log_ret - Z_80 * h_sigma)
    p50 = ref_price * math.exp(expected_log_ret)
    p90 = ref_price * math.exp(expected_log_ret + Z_80 * h_sigma)

    return dict(
        schema=SCHEMA_VERSION,
        model_id=MODEL_ID,
        reference_price=ref_price,
        horizon_steps=horizon_steps,
        prob_up=round(prob_up, 6),
        p10_price=round(p10, 6),
        p50_price=round(p50, 6),
        p90_price=round(p90, 6),
        expected_log_return=round(expected_log_ret, 8),
        horizon_sigma=round(h_sigma, 8),
        regime_code=code,
        regime_label=regime['regime_label'],
        trend_direction=direction,
        orthogonal_state=regime['orthogonal_state'],
        abstain_recommended=abstain_recommended,
        **SAFETY,
    )


def issue_slim_step05_from_bus(
    ledger: sfl.ShadowForwardLedger,
    bus_db: bus.Bus,
    instrument: str,
    issued_at: str,
    *,
    horizon_seconds: int = 14400,
    bar_interval: str = '1H',
    require_causal: bool = False,
    cfg: rm2.RegimeV2Config = rm2.RegimeV2Config(),
) -> dict[str, Any]:
    """Issue a strictly causal SLIM_STEP05_REGIME_V2 vintage from Bus V5 into ShadowForwardLedger."""
    if horizon_seconds not in SLIM_HORIZONS_SECONDS:
        raise ValueError(f'SLIM_HORIZON_ONLY_4H_OR_24H:{horizon_seconds}')
    bar_sec = sfl.BAR_SECONDS.get(bar_interval)
    if bar_sec is None or horizon_seconds % bar_sec != 0:
        raise ValueError('INCOMPATIBLE_BAR_INTERVAL_AND_HORIZON')
    horizon_steps = horizon_seconds // bar_sec

    cutoff_iso = bus.stamp(issued_at)
    with bus_db.read() as rd:
        rows = bus.as_of_causal(rd, 'market_bars', cutoff_iso, closed_only=True, require_causal=require_causal)
    bars = [
        r for r in rows
        if r['exchange'] == 'OKX' and r['instrument'] == instrument
        and r['interval'] == bar_interval and r['price_basis'] == 'TRADE'
        and r['close_at'] <= cutoff_iso
    ]
    bars.sort(key=lambda r: r['close_at'])
    closes = [float(r['close']) for r in bars]
    if len(closes) < max(cfg.vol_warmup + 4, cfg.ou_min_pairs + 2):
        raise ValueError(f'INSUFFICIENT_CAUSAL_BARS:{len(closes)}')

    input_sha = sha256(
        json.dumps([(r['record_key'], r['revision'], r['close_at'], r['close']) for r in bars], separators=(',', ':')).encode('utf-8')
    ).hexdigest()

    fc = compute_slim_regime_forecast(closes, horizon_steps, cfg=cfg)
    vintage = ledger.issue(
        model_id=MODEL_ID,
        instrument=instrument,
        issued_at=cutoff_iso,
        horizon_seconds=horizon_seconds,
        reference_price=fc['reference_price'],
        p_up=fc['prob_up'],
        q10=fc['p10_price'],
        q50=fc['p50_price'],
        q90=fc['p90_price'],
        input_bars_sha256=input_sha,
    )
    return dict(vintage=vintage, forecast=fc)


def evaluate_slim_vs_random_walk(
    ledger: sfl.ShadowForwardLedger,
    *,
    instrument: str,
    horizon_seconds: int,
    candidate_model: str = MODEL_ID,
    min_samples: int = 30,
    hac_lag: int = 0,
) -> dict[str, Any]:
    """Run MR-04 proper-scoring comparison of a slim candidate model vs BASELINE_RANDOM_WALK_V1."""
    if horizon_seconds not in SLIM_HORIZONS_SECONDS:
        raise ValueError(f'SLIM_HORIZON_ONLY_4H_OR_24H:{horizon_seconds}')

    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(f'file:{ledger.path.as_posix()}?mode=ro', uri=True)) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            """SELECT v.model_id, v.issued_at, v.reference_price, v.p_up,
                      v.q10, v.q50, v.q90,
                      s.realized_price, s.realized_up
               FROM shadow_vintages v
               JOIN shadow_settlements s ON s.vintage_id = v.vintage_id
               WHERE v.instrument=? AND v.horizon_seconds=?
                 AND v.model_id IN (?, 'BASELINE_RANDOM_WALK_V1')
               ORDER BY v.issued_at ASC""",
            (instrument, horizon_seconds, candidate_model),
        ).fetchall()

    by_ts: dict[str, dict[str, dict[str, Any]]] = {}
    for r in rows:
        ref = float(r['reference_price'])
        realized_ret = (float(r['realized_price']) - ref) / ref
        p10 = (float(r['q10']) - ref) / ref
        p50 = (float(r['q50']) - ref) / ref
        p90 = (float(r['q90']) - ref) / ref
        est_std = max(1e-6, (p90 - p10) / (2.0 * Z_80))
        rec = dict(
            prob_up=float(r['p_up']),
            p10=p10,
            p50=p50,
            p90=p90,
            mean_return=p50,
            std_return=est_std,
            realized_return=realized_ret,
            realized_up=int(r['realized_up']),
        )
        by_ts.setdefault(r['issued_at'], {})[r['model_id']] = rec

    cand_recs: list[dict[str, Any]] = []
    base_recs: list[dict[str, Any]] = []
    for ts in sorted(by_ts.keys()):
        pair = by_ts[ts]
        if candidate_model in pair and 'BASELINE_RANDOM_WALK_V1' in pair:
            cand_recs.append(pair[candidate_model])
            base_recs.append(pair['BASELINE_RANDOM_WALK_V1'])

    report = ps2.evaluate_vs_baseline(cand_recs, base_recs, min_samples=min_samples, hac_lag=hac_lag)
    return dict(
        schema=SCHEMA_VERSION,
        instrument=instrument,
        horizon_seconds=horizon_seconds,
        candidate_model=candidate_model,
        baseline_model='BASELINE_RANDOM_WALK_V1',
        evaluation=report,
        **SAFETY,
    )
