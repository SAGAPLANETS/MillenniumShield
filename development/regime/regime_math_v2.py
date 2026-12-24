"""P2 Regime Math Remediation V2 (MR-01, MR-02, MR-03).

Non-frozen research module that remedies the three mathematical defects audited
in the frozen W3-A baseline without modifying frozen core hashes:
- MR-01: Adaptive volatility-scaled 2-state local-linear Kalman filter with
  causal EWMA variance estimation and Joseph-form covariance updates.
- MR-02: Orthogonal decomposition of structural regime (R1..R4) from signed
  trend direction (BULL / BEAR / NEUTRAL).
- MR-03: Kendall / Marriott-Pope finite-sample bias-corrected OU AR(1)
  estimator with Dickey-Fuller t-statistic, 95% CI, and Lo-MacKinlay
  finite-sample bias-corrected Variance Ratio.

Safety boundaries remain locked: descriptive/research-only, PIT_VALID=0,
FORMAL_TRADE_PERMISSION='DENY', AUTO_TRADE='PROHIBITED'.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import statistics
from typing import Any

SCHEMA_VERSION = 'MILLENNIUMSHIELD_REGIME_MATH_V2'
SAFETY = dict(
    PIT_VALID=0,
    STEP05_REAL_FORECAST='ABSTAIN',
    STEP06_REAL_ROUTE='WAIT',
    FORMAL_TRADE_PERMISSION='DENY',
    AUTO_TRADE='PROHIBITED',
    REAL_ACCOUNT_VALIDATED='NO',
)

REGIME_LABELS = dict(
    R1='EQUILIBRIUM_RANGE',
    R2='DIRECTIONAL_DRIFT',
    R3='STRUCTURAL_BREAK_SHOCK',
    R4='TRANSITION_UNSTABLE',
)

VALID_DIRECTIONS = ('BULL', 'BEAR', 'NEUTRAL')


def _finite(x: Any, *, positive: bool = False, nonnegative: bool = False) -> float:
    if isinstance(x, bool):
        raise ValueError('BOOLEAN_NOT_NUMBER')
    v = float(x)
    if not math.isfinite(v) or (positive and v <= 0.0) or (nonnegative and v < 0.0):
        raise ValueError('NUMERIC_DOMAIN_ERROR')
    return v


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


@dataclass(frozen=True)
class RegimeV2Config:
    # MR-01: Adaptive 2-state local-linear Kalman filter
    ewma_lambda: float = 0.94
    vol_warmup: int = 20
    variance_floor: float = 1e-8
    kalman_r_scale: float = 1.00
    kalman_q_level_scale: float = 0.12
    kalman_q_vel_scale: float = 0.04
    velocity_damping: float = 0.98
    shock_z_threshold: float = 3.25
    cusum_k: float = 0.50
    cusum_h: float = 5.00
    transition_bars: int = 12
    # MR-02: Orthogonal direction thresholds
    direction_t_threshold: float = 1.65
    trend_vr_min: float = 1.12
    trend_t_min: float = 1.80
    # MR-03: Bias-corrected OU & Lo-MacKinlay VR
    analysis_window: int = 128
    ou_min_pairs: int = 32
    ou_phi_margin: float = 1e-4
    ou_df_critical_5pct: float = -2.86
    half_life_min_bars: float = 2.0
    half_life_max_bars: float = 36.0
    range_vr_max: float = 0.92
    vr_q: int = 4
    drift_lookback: int = 12

    def __post_init__(self) -> None:
        if not (0.5 < self.ewma_lambda < 0.999):
            raise ValueError('INVALID_EWMA_LAMBDA')
        if not (0.0 < self.velocity_damping < 1.0):
            raise ValueError('INVALID_VELOCITY_DAMPING')
        if self.ou_min_pairs < 12 or self.analysis_window < self.ou_min_pairs + 2:
            raise ValueError('INVALID_WINDOW_CONFIG')
        if self.range_vr_max >= self.trend_vr_min:
            raise ValueError('INVALID_VR_THRESHOLDS')


# ---------------------------------------------------------------------------
# MR-01: Causal EWMA Volatility + Adaptive 2-State Local-Linear Kalman Filter
# ---------------------------------------------------------------------------

def causal_ewma_variance_series(
    log_prices: list[float],
    *,
    ewma_lambda: float = 0.94,
    warmup: int = 20,
    variance_floor: float = 1e-8,
) -> list[float]:
    """Return causal one-step-ahead return variance estimates for each bar index.

    For bar index t, sigma2[t] uses ONLY returns up to t-1 (strictly causal).
    """
    n = len(log_prices)
    if n < 2:
        raise ValueError('AT_LEAST_TWO_PRICES_REQUIRED')
    rets = [log_prices[i] - log_prices[i - 1] for i in range(1, n)]
    floor = _finite(variance_floor, positive=True)
    lam = _finite(ewma_lambda, positive=True)

    # Strictly causal prior variance before observing any return (never uses future rets[0] at t=0,1)
    prior_var = max(floor, 1e-4)
    out = [prior_var]
    cur_var = prior_var
    for t in range(1, n):
        # Predict variance for step t BEFORE observing return r_{t-1} = y_t - y_{t-1}
        if t == 1:
            out.append(prior_var)
        else:
            prev_r = rets[t - 2]
            if t <= warmup:
                past = rets[: t - 1]
                cur_var = max(floor, math.fsum(r * r for r in past) / len(past))
            else:
                cur_var = max(floor, lam * cur_var + (1.0 - lam) * (prev_r * prev_r))
            out.append(cur_var)
    return out


def adaptive_kalman_filter(
    log_prices: list[float],
    cfg: RegimeV2Config = RegimeV2Config(),
) -> list[dict[str, Any]]:
    """Run causal 2-state local-linear Kalman filter with EWMA-scaled R_t and Q_t.

    State vector x_t = [level_t, velocity_t]^T
    Transition: F = [[1, 1], [0, gamma]], H = [1, 0]
    Observation noise R_t = c_R * sigma_hat_t^2 (causal)
    Process noise Q_t = diag(c_level * sigma_hat_t^2, c_vel * sigma_hat_t^2)
    """
    ys = [_finite(y) for y in log_prices]
    n = len(ys)
    if n < 3:
        raise ValueError('AT_LEAST_THREE_PRICES_REQUIRED')

    sig2_series = causal_ewma_variance_series(
        ys,
        ewma_lambda=cfg.ewma_lambda,
        warmup=cfg.vol_warmup,
        variance_floor=cfg.variance_floor,
    )
    gamma = cfg.velocity_damping

    # Initialize state at t=0
    mu = ys[0]
    vel = 0.0
    p00 = max(cfg.variance_floor, sig2_series[0])
    p01 = 0.0
    p11 = max(cfg.variance_floor, sig2_series[0] * 0.1)

    cusum_up = 0.0
    cusum_dn = 0.0
    states: list[dict[str, Any]] = []

    for t, y in enumerate(ys):
        s2 = sig2_series[t]
        r_t = max(cfg.variance_floor, cfg.kalman_r_scale * s2)
        q00 = max(cfg.variance_floor * 0.01, cfg.kalman_q_level_scale * s2)
        q11 = max(cfg.variance_floor * 0.001, cfg.kalman_q_vel_scale * s2)

        if t == 0:
            states.append(dict(
                index=0,
                level=mu,
                velocity=vel,
                predicted_level=mu,
                innovation=0.0,
                innovation_variance=r_t,
                innovation_z=0.0,
                causal_vol=math.sqrt(s2),
                kalman_gain_level=0.0,
                kalman_gain_velocity=0.0,
                cusum_up=0.0,
                cusum_down=0.0,
                cusum_alarm=None,
                shock=False,
            ))
            continue

        # 1. Predict: x_{t|t-1} = F x_{t-1}, P_{t|t-1} = F P_{t-1} F^T + Q_t
        pred_mu = mu + vel
        pred_vel = gamma * vel
        pp00 = p00 + 2.0 * p01 + p11 + q00
        pp01 = gamma * (p01 + p11)
        pp11 = (gamma * gamma) * p11 + q11

        # 2. Innovation
        innov = y - pred_mu
        s_innov = max(cfg.variance_floor, pp00 + r_t)
        innov_z = innov / math.sqrt(s_innov)

        # 3. Kalman gain K = P_{t|t-1} H^T / S
        k0 = pp00 / s_innov
        k1 = pp01 / s_innov

        # 4. State update
        mu = pred_mu + k0 * innov
        vel = pred_vel + k1 * innov

        # 5. Joseph-form covariance update: (I - K H) P_pred (I - K H)^T + K R K^T
        # Let A = I - K H = [[1 - k0, 0], [-k1, 1]]
        a00 = 1.0 - k0
        a10 = -k1
        # B = A P_pred
        b00 = a00 * pp00
        b01 = a00 * pp01
        b10 = a10 * pp00 + pp01
        b11 = a10 * pp01 + pp11
        # P_new = B A^T + K R K^T
        p00 = max(0.0, b00 * a00 + k0 * k0 * r_t)
        p01 = b00 * a10 + b01 + k0 * k1 * r_t
        p11 = max(0.0, b10 * a10 + b11 + k1 * k1 * r_t)

        # 6. Two-sided CUSUM on scale-invariant innovation_z (after vol warmup)
        alarm = None
        if t >= cfg.vol_warmup:
            cusum_up = max(0.0, cusum_up + innov_z - cfg.cusum_k)
            cusum_dn = max(0.0, cusum_dn - innov_z - cfg.cusum_k)
            if cusum_up >= cfg.cusum_h and cusum_dn >= cfg.cusum_h:
                alarm = 'BOTH'
            elif cusum_up >= cfg.cusum_h:
                alarm = 'UP'
            elif cusum_dn >= cfg.cusum_h:
                alarm = 'DOWN'
            shock = bool(alarm is not None or abs(innov_z) >= cfg.shock_z_threshold)
            cur_up, cur_dn = cusum_up, cusum_dn
            if alarm is not None:
                cusum_up = 0.0
                cusum_dn = 0.0
        else:
            shock = False
            cur_up, cur_dn = 0.0, 0.0

        states.append(dict(
            index=t,
            level=mu,
            velocity=vel,
            predicted_level=pred_mu,
            innovation=innov,
            innovation_variance=s_innov,
            innovation_z=innov_z,
            causal_vol=math.sqrt(s2),
            kalman_gain_level=k0,
            kalman_gain_velocity=k1,
            cusum_up=cur_up,
            cusum_down=cur_dn,
            cusum_alarm=alarm,
            shock=shock,
        ))
    return states


# ---------------------------------------------------------------------------
# MR-03: Kendall / Marriott-Pope Bias-Corrected OU & Lo-MacKinlay VR
# ---------------------------------------------------------------------------

def ou_fit_unbiased(
    residuals: list[float],
    *,
    min_pairs: int = 32,
    variance_floor: float = 1e-18,
    phi_margin: float = 1e-4,
    df_critical_5pct: float = -2.86,
    dt_bars: float = 1.0,
) -> dict[str, Any]:
    """AR(1)/OU estimator with Kendall-Marriott-Pope bias correction & DF t-test.

    OLS AR(1) on finite sample n suffers downward bias E[phi_hat - phi] ~= -(1 + 3*phi)/n,
    making pure random walks appear spuriously mean-reverting. We apply the first-order
    Kendall/Marriott-Pope correction and require Dickey-Fuller significance before
    declaring stationarity supported.
    """
    x = [_finite(z) for z in residuals]
    n = len(x) - 1
    if n < min_pairs:
        return dict(status='UNAVAILABLE', reason='INSUFFICIENT_PAIRS', pairs=max(0, n), required=min_pairs,
                    stationarity_supported=False)

    u = x[:-1]
    v = x[1:]
    um = statistics.fmean(u)
    vm = statistics.fmean(v)
    sxx = math.fsum((a - um) ** 2 for a in u)
    if sxx / n <= variance_floor:
        return dict(status='UNAVAILABLE', reason='DEGENERATE_REGRESSOR', pairs=n, stationarity_supported=False)

    phi_ols = math.fsum((a - um) * (b - vm) for a, b in zip(u, v)) / sxx
    alpha_ols = vm - phi_ols * um
    eps = [b - alpha_ols - phi_ols * a for a, b in zip(u, v)]
    dof = max(1, n - 2)
    eps_var = math.fsum(e * e for e in eps) / dof
    if eps_var <= variance_floor:
        return dict(status='UNAVAILABLE', reason='DEGENERATE_INNOVATIONS', pairs=n, stationarity_supported=False)

    se_phi = math.sqrt(eps_var / sxx)
    df_t_stat = (phi_ols - 1.0) / se_phi if se_phi > 0 else 0.0

    # Kendall (1954) / Marriott-Pope (1954) first-order bias correction for AR(1) with intercept
    bias_correction = (1.0 + 3.0 * phi_ols) / n
    phi_corrected = phi_ols + bias_correction

    # 95% CI around bias-corrected phi
    ci_low = phi_corrected - 1.96 * se_phi
    ci_high = phi_corrected + 1.96 * se_phi

    stationarity_supported = bool(
        df_t_stat < df_critical_5pct
        and phi_margin < phi_corrected < (1.0 - phi_margin)
        and ci_high < 1.0
    )

    base = dict(
        pairs=n,
        phi_ols=round(phi_ols, 8),
        bias_correction=round(bias_correction, 8),
        phi_corrected=round(phi_corrected, 8),
        se_phi=round(se_phi, 8),
        phi_ci_95=(round(ci_low, 8), round(ci_high, 8)),
        df_t_stat=round(df_t_stat, 6),
        df_critical_5pct=df_critical_5pct,
        stationarity_supported=stationarity_supported,
        epsilon_variance=eps_var,
    )

    if phi_corrected <= phi_margin:
        return dict(status='UNAVAILABLE', reason='NON_OU_NONPOSITIVE_PHI', **base)
    if phi_corrected >= 1.0 - phi_margin:
        return dict(status='NON_STATIONARY', reason='UNIT_ROOT_OR_EXPLOSIVE_AFTER_BIAS_CORRECTION', **base)

    theta = -math.log(phi_corrected) / dt_bars
    half_life = math.log(2.0) / theta
    mu_eq = alpha_ols / (1.0 - phi_corrected)
    sigma_diff = math.sqrt(eps_var * 2.0 * theta / max(1e-12, 1.0 - phi_corrected * phi_corrected))

    hl_low = math.log(2.0) / (-math.log(max(phi_margin, ci_low)) / dt_bars) if ci_low > phi_margin else None
    hl_high = math.log(2.0) / (-math.log(ci_high) / dt_bars) if 0.0 < ci_high < 1.0 else None

    return dict(
        status='STATIONARY_SUPPORTED' if stationarity_supported else 'WEAK_OR_UNPROVEN_STATIONARITY',
        reason='OK' if stationarity_supported else 'DF_TEST_OR_CI_NOT_SIGNIFICANT',
        kappa_per_bar=round(theta, 8),
        half_life_bars=round(half_life, 6),
        half_life_ci_95=(round(hl_low, 6) if hl_low is not None else None,
                         round(hl_high, 6) if hl_high is not None else None),
        equilibrium_level=round(mu_eq, 8),
        diffusion_sigma=round(sigma_diff, 8),
        **base,
    )


def variance_ratio_lo_mackinlay(
    log_prices: list[float],
    *,
    q: int = 4,
    variance_floor: float = 1e-18,
) -> dict[str, Any]:
    """Lo-MacKinlay (1988) finite-sample unbiased Variance Ratio with heteroskedasticity-robust z*(q)."""
    x = [_finite(z) for z in log_prices]
    nq = len(x) - 1
    if q < 2 or nq <= q + 2:
        return dict(status='UNAVAILABLE', reason='INSUFFICIENT_RETURNS', q=q, n_returns=max(0, nq))

    rets = [x[i] - x[i - 1] for i in range(1, len(x))]
    mu = statistics.fmean(rets)

    # Unbiased 1-step variance
    sigma_a2 = math.fsum((r - mu) ** 2 for r in rets) / (nq - 1)
    if sigma_a2 <= variance_floor:
        return dict(status='UNAVAILABLE', reason='ZERO_ONE_STEP_VARIANCE', q=q, n_returns=nq)

    # Unbiased overlapping q-step variance (Lo & MacKinlay Eq. 12)
    m = q * (nq - q + 1) * (1.0 - q / nq)
    q_rets = [x[i] - x[i - q] for i in range(q, len(x))]
    sigma_c2 = math.fsum((qr - q * mu) ** 2 for qr in q_rets) / m
    vr = sigma_c2 / sigma_a2

    # Heteroskedasticity-robust asymptotic variance theta*(q) of sqrt(nq)*(VR(q)-1) (Lo & MacKinlay Eq. 18)
    denom = math.fsum((r - mu) ** 2 for r in rets) ** 2
    theta_star = 0.0
    for j in range(1, q):
        num_j = math.fsum(((rets[k] - mu) ** 2) * ((rets[k - j] - mu) ** 2) for k in range(j, nq))
        delta_j = nq * num_j / denom if denom > 0 else 0.0
        w_j = 2.0 * (q - j) / q
        theta_star += (w_j ** 2) * delta_j

    # Standard error of VR(q) itself is sqrt(theta*(q) / nq)
    se_vr = math.sqrt(theta_star / nq) if (theta_star > 0 and nq > 0) else 0.0
    z_star = (vr - 1.0) / se_vr if se_vr > 1e-12 else 0.0
    p_two_sided = 2.0 * (1.0 - _norm_cdf(abs(z_star)))

    return dict(
        status='AVAILABLE',
        q=q,
        n_returns=nq,
        vr=round(vr, 6),
        se_vr_het=round(se_vr, 6),
        z_star=round(z_star, 6),
        pvalue_two_sided=round(p_two_sided, 6),
        finite_sample_bias_correction=True,
    )


# ---------------------------------------------------------------------------
# MR-02: Full Regime + Orthogonal Direction Analyzer
# ---------------------------------------------------------------------------

def analyze_regime_v2(
    closes: list[float],
    cfg: RegimeV2Config = RegimeV2Config(),
) -> dict[str, Any]:
    """Evaluate structural regime (R1..R4) orthogonally from trend direction (BULL/BEAR/NEUTRAL)."""
    prices = [_finite(p, positive=True) for p in closes]
    if len(prices) < max(cfg.vol_warmup + 4, cfg.ou_min_pairs + 2):
        return dict(
            schema=SCHEMA_VERSION,
            status='UNAVAILABLE',
            reason='INSUFFICIENT_BARS',
            observed_bars=len(prices),
            regime_code=None,
            regime_label=None,
            trend_direction='NEUTRAL',
            **SAFETY,
        )

    log_p = [math.log(p) for p in prices]
    k_states = adaptive_kalman_filter(log_p, cfg)
    latest_k = k_states[-1]

    # Locate bars since most recent shock (excluding current bar)
    bars_since_shock = None
    for idx in range(len(k_states) - 2, -1, -1):
        if k_states[idx]['shock']:
            bars_since_shock = (len(k_states) - 1) - idx
            break

    win_log = log_p[-cfg.analysis_window :]
    win_k = k_states[-cfg.analysis_window :]
    # Residuals relative to causal Kalman level
    residuals = [y - st['level'] for y, st in zip(win_log, win_k)]

    ou = ou_fit_unbiased(
        residuals,
        min_pairs=cfg.ou_min_pairs,
        variance_floor=1e-18,
        phi_margin=cfg.ou_phi_margin,
        df_critical_5pct=cfg.ou_df_critical_5pct,
    )
    vr = variance_ratio_lo_mackinlay(win_log, q=cfg.vr_q)

    # Orthogonal signed drift t-statistic over drift_lookback
    lb = min(cfg.drift_lookback, len(win_log) - 1)
    cum_ret = win_log[-1] - win_log[-1 - lb]
    local_vol = max(latest_k['causal_vol'], math.sqrt(cfg.variance_floor))
    drift_t_stat = cum_ret / (local_vol * math.sqrt(lb))
    vel_t_stat = latest_k['velocity'] / local_vol

    # Combined signed directional score (orthogonal to R1..R4!)
    signed_score = 0.65 * drift_t_stat + 0.35 * (vel_t_stat * math.sqrt(lb))
    if signed_score >= cfg.direction_t_threshold:
        trend_direction = 'BULL'
    elif signed_score <= -cfg.direction_t_threshold:
        trend_direction = 'BEAR'
    else:
        trend_direction = 'NEUTRAL'

    # Structural regime classification (strictly orthogonal to sign of trend)
    regime_code = None
    reason = 'AMBIGUOUS_PRICE_STRUCTURE'
    if latest_k['shock']:
        regime_code = 'R3'
        reason = 'ADAPTIVE_KALMAN_INNOVATION_OR_CUSUM_SHOCK'
    elif bars_since_shock is not None and 1 <= bars_since_shock <= cfg.transition_bars:
        regime_code = 'R4'
        reason = 'POST_SHOCK_TRANSITION_WINDOW'
    elif vr.get('status') == 'AVAILABLE':
        if (abs(drift_t_stat) >= cfg.trend_t_min and vr['vr'] >= cfg.range_vr_max) or (
            vr['vr'] >= cfg.trend_vr_min and abs(drift_t_stat) >= 1.5
        ):
            regime_code = 'R2'
            reason = 'UNBIASED_VR_AND_SIGNED_DRIFT_TREND'
        elif (
            ou.get('stationarity_supported') is True
            and cfg.half_life_min_bars <= ou['half_life_bars'] <= cfg.half_life_max_bars
            and vr['vr'] <= cfg.range_vr_max
            and abs(drift_t_stat) < cfg.direction_t_threshold
        ):
            regime_code = 'R1'
            reason = 'BIAS_CORRECTED_OU_STATIONARY_RANGE'

    return dict(
        schema=SCHEMA_VERSION,
        status='AVAILABLE' if regime_code is not None else 'AMBIGUOUS',
        regime_code=regime_code,
        regime_label=REGIME_LABELS.get(regime_code),
        trend_direction=trend_direction,
        orthogonal_state=f"{regime_code or 'AMBIGUOUS'}_{trend_direction}",
        reason=reason,
        bars_analyzed=len(prices),
        bars_since_shock=bars_since_shock,
        features=dict(
            kalman=latest_k,
            ou=ou,
            variance_ratio=vr,
            drift=dict(
                lookback_bars=lb,
                cumulative_log_return=round(cum_ret, 8),
                drift_t_stat=round(drift_t_stat, 6),
                velocity_t_stat=round(vel_t_stat, 6),
                signed_direction_score=round(signed_score, 6),
            ),
        ),
        config=asdict(cfg),
        **SAFETY,
    )
