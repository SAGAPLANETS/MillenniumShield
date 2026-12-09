"""MCSRE Section 6: Controlled Experiment Suite (M0..M8) & Econometric Validation.

Implements the exact 9-model controlled experiment grid:
- M0: Baseline model (intercept / naive AR baseline)
- M1: M0 + Political Cycle
- M2: M0 + Multiscale Economic Cycle
- M3: M0 + Monetary Policy & Global Liquidity
- M4: M0 + Gold & Cross-Asset Cycle
- M5: M0 + AI Investment & Credit Risk
- M6: M0 + Geopolitical Risk
- M7: M0 + BTC Supply / Halving Cycle
- M8: Multi-Factor Joint Model

Enforces strict scientific discipline:
1. Expanding-window rolling out-of-sample (OOS) Ridge regression with purge gap.
2. Ablation delta skill vs M0 + Diebold-Mariano HAC t-test (reusing `path_scoring_v2`).
3. Collinearity audit (pairwise |r| + VIF) with dedicated `US Presidential Cycle
   vs BTC Halving Cycle` collinearity audit.
4. Structural break test (Chow-style split-sample F-test).
5. Multiple-hypothesis correction (Bonferroni & Benjamini-Hochberg FDR).
6. Probability calibration check (ECE) — refuses to claim calibrated probability
   without verified OOS calibration.
7. Explicitly allows and emits `NO_PREDICTIVE_INCREMENT`,
   `UNIDENTIFIABLE_DUE_TO_COLLINEARITY`, or `INSUFFICIENT_EVIDENCE`.
"""
from __future__ import annotations

import math
import statistics
from typing import Any

from ..forecast import path_scoring_v2 as ps2
from . import MCSRE_SAFETY_GATES

SCHEMA_VERSION = 'MCSRE_M0_M8_EXPERIMENT_SUITE_V1'

EXPERIMENT_GROUPS: dict[str, tuple[str, ...]] = {
    'M0_BASELINE': (),
    'M1_POLITICAL': ('political_sin', 'political_cos', 'epu_z'),
    'M2_ECONOMIC_CYCLE': ('kitchin_proxy', 'juglar_credit_gap'),
    'M3_MONETARY_LIQUIDITY': ('fed_rate_chg', 'global_liquidity_chg'),
    'M4_GOLD_CROSS_ASSET': ('gold_real_ret', 'dxy_chg', 'real_yield_chg'),
    'M5_AI_CREDIT_RISK': ('ai_capex_divergence', 'hy_oas_chg'),
    'M6_GEOPOLITICAL': ('geopolitical_intensity',),
    'M7_BTC_SUPPLY_CYCLE': ('btc_halving_sin', 'btc_halving_cos'),
    'M8_MULTIFACTOR_JOINT': (
        'political_sin', 'political_cos', 'epu_z',
        'kitchin_proxy', 'juglar_credit_gap',
        'fed_rate_chg', 'global_liquidity_chg',
        'gold_real_ret', 'dxy_chg', 'real_yield_chg',
        'ai_capex_divergence', 'hy_oas_chg',
        'geopolitical_intensity',
        'btc_halving_sin', 'btc_halving_cos',
    ),
}


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _solve_linear(a: list[list[float]], b: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting (pure stdlib, deterministic)."""
    n = len(b)
    mat = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(mat[r][col]))
        if abs(mat[pivot][col]) < 1e-12:
            mat[pivot][col] = 1e-12
        mat[col], mat[pivot] = mat[pivot], mat[col]
        div = mat[col][col]
        for j in range(col, n + 1):
            mat[col][j] /= div
        for r in range(n):
            if r != col:
                factor = mat[r][col]
                if factor != 0.0:
                    for j in range(col, n + 1):
                        mat[r][j] -= factor * mat[col][j]
    return [mat[i][n] for i in range(n)]


def _fit_ridge(X: list[list[float]], y: list[float], ridge_lambda: float = 2.0) -> list[float]:
    """Fit Ridge regression with unpenalized intercept (column 0 = 1.0)."""
    n = len(y)
    p = len(X[0])
    xtx = [[0.0] * p for _ in range(p)]
    xty = [0.0] * p
    for row, target in zip(X, y):
        for i in range(p):
            ri = row[i]
            xty[i] += ri * target
            for j in range(i, p):
                xtx[i][j] += ri * row[j]
    for i in range(p):
        for j in range(i):
            xtx[i][j] = xtx[j][i]
        if i > 0:
            xtx[i][i] += ridge_lambda
        else:
            xtx[i][i] += 1e-9
    return _solve_linear(xtx, xty)


def _predict_row(beta: list[float], row: list[float]) -> float:
    return math.fsum(b * x for b, x in zip(beta, row))


def _pearson(xs: list[float], ys: list[float]) -> float:
    mx = statistics.fmean(xs)
    my = statistics.fmean(ys)
    sxx = math.fsum((x - mx) ** 2 for x in xs)
    syy = math.fsum((y - my) ** 2 for y in ys)
    if sxx <= 1e-15 or syy <= 1e-15:
        return 0.0
    return max(-1.0, min(1.0, math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(sxx * syy)))


def audit_presidential_vs_btc_halving_collinearity(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Dedicated collinearity audit between 4-year US Presidential cycle and ~4-year BTC Halving cycle."""
    if len(records) < 8:
        return dict(
            status='INSUFFICIENT_SAMPLES',
            n=len(records),
            verdict='UNIDENTIFIABLE_DUE_TO_SMALL_N',
        )
    p_sin = [float(r.get('political_sin', 0.0)) for r in records]
    p_cos = [float(r.get('political_cos', 0.0)) for r in records]
    b_sin = [float(r.get('btc_halving_sin', 0.0)) for r in records]
    b_cos = [float(r.get('btc_halving_cos', 0.0)) for r in records]

    # Fit b_sin ~ 1 + p_sin + p_cos to compute R^2 and VIF = 1 / (1 - R^2)
    X = [[1.0, ps, pc] for ps, pc in zip(p_sin, p_cos)]
    beta = _fit_ridge(X, b_sin, ridge_lambda=1e-6)
    preds = [_predict_row(beta, row) for row in X]
    mean_y = statistics.fmean(b_sin)
    sst = math.fsum((y - mean_y) ** 2 for y in b_sin)
    ssr = math.fsum((y - p) ** 2 for y, p in zip(b_sin, preds))
    r2 = max(0.0, min(0.9999, 1.0 - (ssr / sst))) if sst > 1e-12 else 0.0
    vif = (1.0 / (1.0 - r2)) if r2 < 0.9999 else 10000.0
    corr_sin = _pearson(p_sin, b_sin)
    corr_cos = _pearson(p_cos, b_cos)

    severe = bool(vif >= 5.0 or abs(corr_sin) >= 0.70 or abs(corr_cos) >= 0.70)
    return dict(
        status='COLLINEARITY_AUDITED',
        n=len(records),
        corr_sin=round(corr_sin, 6),
        corr_cos=round(corr_cos, 6),
        phase_projection_r2=round(r2, 6),
        vif=round(vif, 4),
        severe_collinearity_detected=severe,
        verdict=(
            'UNIDENTIFIABLE_COLLINEAR_EFFECT: US_PRESIDENTIAL_4Y_AND_BTC_HALVING_4Y_CONFOUNDED'
            if severe
            else 'SEPARABLE_IN_PROVIDED_SAMPLE'
        ),
    )


def chow_structural_break_test(y: list[float], X: list[list[float]]) -> dict[str, Any]:
    """Split-sample Chow F-statistic testing parameter stability across the sample midpoint."""
    n = len(y)
    k = len(X[0])
    split = n // 2
    if split <= k + 2 or (n - split) <= k + 2:
        return dict(status='INSUFFICIENT_DOF', f_stat=None, break_detected=False)

    def _rss(Xm: list[list[float]], ym: list[float]) -> float:
        b = _fit_ridge(Xm, ym, ridge_lambda=0.5)
        return math.fsum((yi - _predict_row(b, xi)) ** 2 for xi, yi in zip(Xm, ym))

    rss_p = _rss(X, y)
    rss_1 = _rss(X[:split], y[:split])
    rss_2 = _rss(X[split:], y[split:])
    denom = (rss_1 + rss_2) / max(1, n - 2 * k)
    if denom <= 1e-15:
        return dict(status='DEGENERATE_RESIDUALS', f_stat=0.0, break_detected=False)
    f_stat = max(0.0, ((rss_p - (rss_1 + rss_2)) / k) / denom)
    # Conservative F critical proxy (~3.0 for df1>=2, df2>=20)
    return dict(
        status='COMPUTED',
        split_index=split,
        f_stat=round(f_stat, 6),
        break_detected=bool(f_stat >= 3.0),
    )


def benjamini_hochberg_fdr(pvalues: dict[str, float], alpha: float = 0.05) -> dict[str, dict[str, Any]]:
    """Apply both Bonferroni and Benjamini-Hochberg FDR multiple-hypothesis corrections."""
    m = len(pvalues)
    if m == 0:
        return {}
    ordered = sorted(pvalues.items(), key=lambda kv: kv[1])
    bonf_alpha = alpha / m
    bh_passed_rank = 0
    for rank, (_, p) in enumerate(ordered, start=1):
        if p <= (rank / m) * alpha:
            bh_passed_rank = rank
    out: dict[str, dict[str, Any]] = {}
    for rank, (name, p) in enumerate(ordered, start=1):
        bh_thresh = (rank / m) * alpha
        out[name] = dict(
            raw_pvalue=round(p, 6),
            bonferroni_alpha=round(bonf_alpha, 6),
            bonferroni_pass=bool(p <= bonf_alpha),
            bh_threshold=round(bh_thresh, 6),
            bh_fdr_pass=bool(rank <= bh_passed_rank),
        )
    return out


def compute_ece(probs: list[float], outcomes: list[int], bins: int = 5) -> float:
    """Expected Calibration Error across equal-width probability bins."""
    n = len(probs)
    if n == 0:
        return 1.0
    ece = 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        idx = [i for i, p in enumerate(probs) if (lo <= p < hi) or (b == bins - 1 and p == 1.0)]
        if not idx:
            continue
        avg_p = statistics.fmean(probs[i] for i in idx)
        avg_y = statistics.fmean(outcomes[i] for i in idx)
        ece += (len(idx) / n) * abs(avg_p - avg_y)
    return round(ece, 6)


def run_m0_m8_controlled_experiments(
    dataset: list[dict[str, Any]],
    *,
    data_origin: str = 'SYNTHETIC_TEST_ONLY',
    min_train: int = 24,
    embargo_steps: int = 1,
    min_oos_for_claim: int = 30,
    effective_macro_cycles_n: int | None = None,
    ridge_lambda: float = 4.0,
) -> dict[str, Any]:
    """Run expanding rolling OOS evaluation across M0..M8 with strict ablation & multiple-testing guards."""
    n = len(dataset)
    if n < min_train + embargo_steps + 6:
        return dict(
            schema=SCHEMA_VERSION,
            data_origin=data_origin,
            status='INSUFFICIENT_EVIDENCE',
            reason=f'INSUFFICIENT_OBSERVATIONS:{n}',
            overall_verdict='INSUFFICIENT_EVIDENCE',
            calibrated_probability_claimed=False,
            **MCSRE_SAFETY_GATES,
        )

    collinearity = audit_presidential_vs_btc_halving_collinearity(dataset)

    def _run_model(feature_names: tuple[str, ...]) -> dict[str, Any]:
        sq_errors: list[float] = []
        briers: list[float] = []
        probs: list[float] = []
        ups: list[int] = []
        all_X: list[list[float]] = []
        all_y: list[float] = []

        for t in range(min_train + embargo_steps, n):
            train_slice = dataset[: t - embargo_steps]
            X_tr = [[1.0] + [float(r.get(f, 0.0)) for f in feature_names] for r in train_slice]
            y_tr = [float(r['target_return']) for r in train_slice]

            beta = _fit_ridge(X_tr, y_tr, ridge_lambda=ridge_lambda)
            x_te = [1.0] + [float(dataset[t].get(f, 0.0)) for f in feature_names]
            y_te = float(dataset[t]['target_return'])
            y_hat = _predict_row(beta, x_te)

            tr_res = [yi - _predict_row(beta, xi) for xi, yi in zip(X_tr, y_tr)]
            tr_std = max(1e-4, math.sqrt(math.fsum(e * e for e in tr_res) / max(1, len(tr_res) - len(beta))))
            p_up = min(0.95, max(0.05, _norm_cdf(y_hat / tr_std)))
            up = 1 if y_te > 0.0 else 0

            sq_errors.append((y_te - y_hat) ** 2)
            briers.append((p_up - up) ** 2)
            probs.append(p_up)
            ups.append(up)
            all_X.append(x_te)
            all_y.append(y_te)

        chow = chow_structural_break_test(all_y, all_X)
        return dict(
            oos_count=len(sq_errors),
            mse=round(statistics.fmean(sq_errors), 8),
            brier=round(statistics.fmean(briers), 6),
            ece=compute_ece(probs, ups),
            sq_errors=sq_errors,
            briers=briers,
            structural_break=chow,
        )

    raw_results = {name: _run_model(feats) for name, feats in EXPERIMENT_GROUPS.items()}
    m0 = raw_results['M0_BASELINE']

    # Compare M1..M8 vs M0 via Diebold-Mariano + multiple-testing correction
    pvals_mse: dict[str, float] = {}
    ablation: dict[str, dict[str, Any]] = {}
    for name, res in raw_results.items():
        if name == 'M0_BASELINE':
            continue
        dm_mse = ps2.diebold_mariano_test(res['sq_errors'], m0['sq_errors'], max_lag=1)
        dm_brier = ps2.diebold_mariano_test(res['briers'], m0['briers'], max_lag=1)
        mse_skill = round(1.0 - (res['mse'] / m0['mse']), 6) if m0['mse'] > 1e-12 else 0.0
        brier_skill = round(1.0 - (res['brier'] / m0['brier']), 6) if m0['brier'] > 1e-12 else 0.0
        # One-sided p-value for improvement (only count positive dm_t_stat as candidate win!)
        raw_p = float(dm_mse['pvalue_two_sided']) if (dm_mse['dm_t_stat'] is not None and dm_mse['dm_t_stat'] > 0) else 1.0
        pvals_mse[name] = raw_p
        ablation[name] = dict(
            oos_count=res['oos_count'],
            mse=res['mse'],
            brier=res['brier'],
            ece=res['ece'],
            mse_skill_vs_m0=mse_skill,
            brier_skill_vs_m0=brier_skill,
            dm_mse=dm_mse,
            dm_brier=dm_brier,
            structural_break=res['structural_break'],
        )

    mtc = benjamini_hochberg_fdr(pvals_mse, alpha=0.05)
    winners: list[str] = []
    for name, ab in ablation.items():
        corr = mtc[name]
        ab['multiple_testing'] = corr
        eff_ok = (effective_macro_cycles_n is None) or (effective_macro_cycles_n >= 10)
        if (
            data_origin != 'SYNTHETIC_TEST_ONLY'
            and ab['oos_count'] >= min_oos_for_claim
            and eff_ok
            and ab['mse_skill_vs_m0'] > 0.0
            and ab['brier_skill_vs_m0'] > 0.0
            and corr['bh_fdr_pass']
        ):
            ab['verdict'] = 'CANDIDATE_INCREMENTAL_SKILL_DETECTED_RESEARCH_ONLY'
            winners.append(name)
        elif data_origin == 'SYNTHETIC_TEST_ONLY':
            ab['verdict'] = 'SYNTHETIC_TEST_ONLY_NEVER_REAL_PREDICTIVE_CLAIM'
        elif ab['oos_count'] < min_oos_for_claim or not eff_ok:
            ab['verdict'] = 'INSUFFICIENT_EVIDENCE'
        elif name in ('M1_POLITICAL', 'M7_BTC_SUPPLY_CYCLE') and collinearity.get('severe_collinearity_detected'):
            ab['verdict'] = 'UNIDENTIFIABLE_DUE_TO_COLLINEARITY'
        else:
            ab['verdict'] = 'NO_PREDICTIVE_INCREMENT'

    if data_origin == 'SYNTHETIC_TEST_ONLY':
        overall = 'SYNTHETIC_EXPERIMENT_HARNESS_VERIFIED_NO_REAL_EDGE_CLAIMED'
    elif winners:
        overall = 'CANDIDATE_INCREMENTAL_SIGNAL_FOR_AUDIT_ONLY'
    elif m0['oos_count'] < min_oos_for_claim or (effective_macro_cycles_n is not None and effective_macro_cycles_n < 10):
        overall = 'INSUFFICIENT_EVIDENCE'
    else:
        overall = 'NO_PREDICTIVE_INCREMENT_OVER_M0_BASELINE'

    return dict(
        schema=SCHEMA_VERSION,
        data_origin=data_origin,
        effective_macro_cycles_n=effective_macro_cycles_n,
        high_freq_bars_not_independent_macro_n=True,
        m0_baseline=dict(
            oos_count=m0['oos_count'],
            mse=m0['mse'],
            brier=m0['brier'],
            ece=m0['ece'],
            structural_break=m0['structural_break'],
        ),
        ablation_m1_m8=ablation,
        presidential_vs_btc_halving_collinearity=collinearity,
        calibrated_probability_claimed=False,
        overall_verdict=overall,
        **MCSRE_SAFETY_GATES,
    )
