"""P2 Path Scoring V2 (MR-04): Proper Scoring Rules & Statistical Skill Tests.

Remedies the scoring defects in `path_research.py` (summed redundant Brier
scores, step-function quantiles, no CRPS, no baseline skill / DM test):
- Exact Empirical CRPS for weighted discrete forecast distributions (strictly proper).
- Linearly interpolated weighted quantiles (eliminating small-sample step bias).
- Brier Score, clipped Log Loss, Pinball Loss (P10/P50/P90), and Winkler 80% Interval Score.
- Skill Scores + Newey-West HAC Diebold-Mariano test vs Naive Random Walk baseline.
- Strict EDGE_VERDICT failing closed to INSUFFICIENT_EVIDENCE unless N >= min_samples
  and statistically significant positive out-of-sample skill is proven.
"""
from __future__ import annotations

import math
import statistics
from typing import Any

SCHEMA_VERSION = 'MILLENNIUMSHIELD_PATH_SCORING_V2'
SAFETY = dict(
    PIT_VALID=0,
    STEP05_REAL_FORECAST='ABSTAIN',
    STEP06_REAL_ROUTE='WAIT',
    FORMAL_TRADE_PERMISSION='DENY',
    AUTO_TRADE='PROHIBITED',
    REAL_ACCOUNT_VALIDATED='NO',
)


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _check_weights(values: list[float], weights: list[float]) -> tuple[list[float], list[float]]:
    if not values or len(values) != len(weights):
        raise ValueError('VALUES_AND_WEIGHTS_MISMATCH')
    vs = [float(v) for v in values]
    ws = [float(w) for w in weights]
    if any(not math.isfinite(v) for v in vs) or any(not math.isfinite(w) or w < 0.0 for w in ws):
        raise ValueError('NON_FINITE_OR_NEGATIVE_WEIGHT')
    total = math.fsum(ws)
    if total <= 0.0:
        raise ValueError('ZERO_TOTAL_WEIGHT')
    return vs, [w / total for w in ws]


def weighted_quantiles_linear(
    values: list[float],
    weights: list[float],
    levels: tuple[float, ...] = (0.1, 0.5, 0.9),
) -> dict[str, float]:
    """Compute linearly interpolated weighted quantiles (strictly monotonic, no step bias)."""
    vs, ws = _check_weights(values, weights)
    paired = sorted(zip(vs, ws), key=lambda pair: pair[0])
    # Merge identical support points BEFORE computing midpoint CDF so permutation of ties is invariant
    merged: list[tuple[float, float]] = []
    for val, w in paired:
        if merged and val == merged[-1][0]:
            merged[-1] = (val, merged[-1][1] + w)
        else:
            merged.append((val, w))
    # Midpoint cumulative probabilities (Hyndman & Fan type-5 style for weighted samples)
    xs: list[float] = []
    cdfs: list[float] = []
    cum = 0.0
    for val, w in merged:
        mid = cum + 0.5 * w
        cum += w
        xs.append(val)
        cdfs.append(mid)

    out: dict[str, float] = {}
    for q in levels:
        if not (0.0 < q < 1.0):
            raise ValueError('QUANTILE_LEVEL_OUT_OF_RANGE')
        if q <= cdfs[0]:
            out[str(q)] = xs[0]
        elif q >= cdfs[-1]:
            out[str(q)] = xs[-1]
        else:
            # Binary search
            lo, hi = 0, len(cdfs) - 1
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if cdfs[mid] <= q:
                    lo = mid
                else:
                    hi = mid
            span = cdfs[hi] - cdfs[lo]
            frac = (q - cdfs[lo]) / span if span > 0 else 0.0
            out[str(q)] = xs[lo] + frac * (xs[hi] - xs[lo])
    return out


def empirical_crps(values: list[float], weights: list[float], realized: float) -> float:
    """Exact Continuous Ranked Probability Score (strictly proper) for a discrete weighted CDF.

    CRPS(F, y) = E_F|X - y| - 0.5 * E_F|X - X'|
    Uses O(M log M) sorted formulation to avoid O(M^2) cost.
    """
    y = float(realized)
    if not math.isfinite(y):
        raise ValueError('REALIZED_MUST_BE_FINITE')
    vs, ws = _check_weights(values, weights)
    paired = sorted(zip(vs, ws), key=lambda pair: pair[0])

    # Term 1: sum_i w_i |x_i - y|
    term1 = math.fsum(w * abs(x - y) for x, w in paired)

    # Term 2: 0.5 * E|X - X'| = sum_{i=0}^{M-2} F(x_i) * (1 - F(x_i)) * (x_{i+1} - x_i)
    # Using exact integral identity: E|X - X'| = 2 * integral F(t)(1 - F(t)) dt
    term2 = 0.0
    cum_w = 0.0
    for i in range(len(paired) - 1):
        x_i, w_i = paired[i]
        x_next, _ = paired[i + 1]
        cum_w += w_i
        term2 += cum_w * (1.0 - cum_w) * (x_next - x_i)

    return max(0.0, term1 - term2)


def gaussian_crps(mean: float, std: float, realized: float) -> float:
    """Closed-form exact CRPS for N(mean, std^2) (Gneiting & Raftery 2007)."""
    if std <= 0.0 or not (math.isfinite(mean) and math.isfinite(std) and math.isfinite(realized)):
        raise ValueError('INVALID_GAUSSIAN_CRPS_INPUT')
    z = (realized - mean) / std
    pdf = math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)
    cdf = _norm_cdf(z)
    return max(0.0, std * (z * (2.0 * cdf - 1.0) + 2.0 * pdf - 1.0 / math.sqrt(math.pi)))


def pinball_loss(quantile_val: float, realized: float, alpha: float) -> float:
    diff = realized - quantile_val
    return alpha * diff if diff >= 0.0 else (alpha - 1.0) * diff


def winkler_interval_score(lower: float, upper: float, realized: float, alpha: float = 0.20) -> float:
    """Strictly proper Winkler interval score for central (1 - alpha) interval (e.g. 80% [P10, P90])."""
    if lower > upper or not (0.0 < alpha < 1.0):
        raise ValueError('INVALID_WINKLER_INPUT')
    width = upper - lower
    if realized < lower:
        return width + (2.0 / alpha) * (lower - realized)
    if realized > upper:
        return width + (2.0 / alpha) * (realized - upper)
    return width


def clipped_log_loss(prob: float, outcome: int, eps: float = 1e-6) -> float:
    p = min(1.0 - eps, max(eps, float(prob)))
    y = 1 if outcome else 0
    return -(y * math.log(p) + (1 - y) * math.log(1.0 - p))


def diebold_mariano_test(
    candidate_losses: list[float],
    baseline_losses: list[float],
    *,
    max_lag: int = 0,
) -> dict[str, Any]:
    """Diebold-Mariano test on loss differential d_t = baseline_t - candidate_t.

    Positive dm_t_stat means candidate has LOWER loss than baseline (candidate wins).
    Uses Newey-West Bartlett kernel HAC variance when max_lag > 0 for overlapping horizons.
    """
    if len(candidate_losses) != len(baseline_losses):
        raise ValueError('LOSS_SERIES_LENGTH_MISMATCH')
    n = len(candidate_losses)
    if n < 2:
        return dict(n=n, mean_diff=None, se_hac=None, dm_t_stat=None, pvalue_two_sided=None)

    d = [float(b) - float(c) for c, b in zip(candidate_losses, baseline_losses)]
    mean_d = statistics.fmean(d)
    centered = [x - mean_d for x in d]
    gamma0 = math.fsum(x * x for x in centered) / n
    lrv = gamma0
    lag_cap = min(max(0, int(max_lag)), n - 1)
    for k in range(1, lag_cap + 1):
        weight = 1.0 - k / (lag_cap + 1.0)
        cov_k = math.fsum(centered[t] * centered[t - k] for t in range(k, n)) / n
        lrv += 2.0 * weight * cov_k

    # Variance of sample mean; protect against numerical negative LRV
    lrv = max(0.0, lrv)
    se = math.sqrt(lrv / n) if lrv > 0 else 0.0
    if se <= 1e-15:
        t_stat = 0.0 if abs(mean_d) <= 1e-15 else math.copysign(float('inf'), mean_d)
        pval = 1.0 if abs(mean_d) <= 1e-15 else 0.0
    else:
        t_stat = mean_d / se
        pval = 2.0 * (1.0 - _norm_cdf(abs(t_stat)))

    return dict(
        n=n,
        mean_diff=round(mean_d, 8),
        se_hac=round(se, 8),
        dm_t_stat=round(t_stat, 6) if math.isfinite(t_stat) else t_stat,
        pvalue_two_sided=round(pval, 6),
        hac_max_lag=lag_cap,
    )


def evaluate_vs_baseline(
    candidate_records: list[dict[str, Any]],
    baseline_records: list[dict[str, Any]],
    *,
    min_samples: int = 30,
    hac_lag: int = 0,
) -> dict[str, Any]:
    """Compare candidate forecasts head-to-head against naive baseline on matched vintages.

    Each record requires: prob_up, p10, p50, p90, realized_return, realized_up,
    and optionally (support_values, support_weights) or (mean_return, std_return) for CRPS.
    """
    if len(candidate_records) != len(baseline_records):
        raise ValueError('MATCHED_VINTAGES_REQUIRED')
    n = len(candidate_records)
    if n == 0:
        return dict(
            schema=SCHEMA_VERSION,
            count=0,
            edge_verdict='INSUFFICIENT_EVIDENCE',
            reason='NO_SETTLED_VINTAGES',
            **SAFETY,
        )

    def _row_scores(rec: dict[str, Any]) -> dict[str, float]:
        y = float(rec['realized_return'])
        up = 1 if rec['realized_up'] else 0
        p_up = float(rec['prob_up'])
        p10, p50, p90 = float(rec['p10']), float(rec['p50']), float(rec['p90'])
        brier = (p_up - up) ** 2
        logloss = clipped_log_loss(p_up, up)
        pinball = (
            pinball_loss(p10, y, 0.1) + pinball_loss(p50, y, 0.5) + pinball_loss(p90, y, 0.9)
        ) / 3.0
        winkler = winkler_interval_score(p10, p90, y, alpha=0.20)
        cov80 = 1.0 if (p10 <= y <= p90) else 0.0
        if 'support_values' in rec and 'support_weights' in rec:
            crps = empirical_crps(rec['support_values'], rec['support_weights'], y)
        elif 'mean_return' in rec and 'std_return' in rec and float(rec['std_return']) > 0:
            crps = gaussian_crps(float(rec['mean_return']), float(rec['std_return']), y)
        else:
            # 3-point discrete approximation from P10/P50/P90
            crps = empirical_crps([p10, p50, p90], [0.25, 0.50, 0.25], y)
        return dict(crps=crps, brier=brier, logloss=logloss, pinball=pinball, winkler=winkler, cov80=cov80)

    cand_s = [_row_scores(r) for r in candidate_records]
    base_s = [_row_scores(r) for r in baseline_records]

    def _agg(rows: list[dict[str, float]]) -> dict[str, float]:
        return {k: round(statistics.fmean(r[k] for r in rows), 8) for k in rows[0]}

    c_agg = _agg(cand_s)
    b_agg = _agg(base_s)

    def _skill(c_val: float, b_val: float) -> float:
        return round(1.0 - (c_val / b_val), 6) if b_val > 1e-12 else 0.0

    skills = dict(
        crps_skill=_skill(c_agg['crps'], b_agg['crps']),
        brier_skill=_skill(c_agg['brier'], b_agg['brier']),
        pinball_skill=_skill(c_agg['pinball'], b_agg['pinball']),
        winkler_skill=_skill(c_agg['winkler'], b_agg['winkler']),
    )

    dm_crps = diebold_mariano_test([r['crps'] for r in cand_s], [r['crps'] for r in base_s], max_lag=hac_lag)
    dm_brier = diebold_mariano_test([r['brier'] for r in cand_s], [r['brier'] for r in base_s], max_lag=hac_lag)

    statistically_beating = bool(
        n >= min_samples
        and skills['crps_skill'] > 0.0
        and skills['brier_skill'] > 0.0
        and dm_crps['dm_t_stat'] is not None
        and math.isfinite(dm_crps['dm_t_stat'])
        and dm_crps['dm_t_stat'] > 1.96
    )

    if n < min_samples:
        verdict = 'INSUFFICIENT_EVIDENCE'
        reason = f'SAMPLE_SIZE_BELOW_MINIMUM:{n}<{min_samples}'
    elif statistically_beating:
        verdict = 'CANDIDATE_OUTPERFORMS_BASELINE_RESEARCH_ONLY'
        reason = 'POSITIVE_CRPS_AND_BRIER_SKILL_WITH_SIGNIFICANT_DM'
    else:
        verdict = 'NO_PROVEN_EDGE_OVER_BASELINE'
        reason = 'FAILED_SKILL_OR_DM_SIGNIFICANCE_GATE'

    return dict(
        schema=SCHEMA_VERSION,
        count=n,
        min_samples=min_samples,
        candidate_metrics=c_agg,
        baseline_metrics=b_agg,
        skill_scores=skills,
        dm_crps=dm_crps,
        dm_brier=dm_brier,
        edge_verdict=verdict,
        reason=reason,
        **SAFETY,
    )
