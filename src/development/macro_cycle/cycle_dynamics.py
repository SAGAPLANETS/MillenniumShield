"""MCSRE Supplemental Directives #2, #4, #5, #7, #8:
Multi-Cycle Nesting, Phase Resonance/Conflict, Cross-Asset Contagion,
Perez/BIS/Minsky Evaluators & Historical Crisis Retrospective Early-Warning Engine.

Strict methodological safeguards:
- Uses ONLY causal one-sided filters (`causal_one_sided_detrend`); two-sided HP
  and centered bandpass filters are explicitly rejected.
- Strictly separates `THEORY`, `OBSERVED_FACT`, `STATISTICAL_CORRELATION`,
  `CAUSAL_INFERENCE`, and `PREDICTIVE_CAPABILITY`.
- Never fabricates missing macro PIT data and never claims real predictive
  capability from `SYNTHETIC_TEST_ONLY` crisis benchmarks.
"""
from __future__ import annotations

import math
from statistics import median
from typing import Any

from . import MCSRE_SAFETY_GATES
from .data_governance import (
    PITStore,
    VALID_DATA_ORIGINS,
    assert_causal_filter_method,
    causal_one_sided_detrend,
)
from .experiments import RealDatasetProvenance, chow_structural_break_test, _pearson


# ---------------------------------------------------------------------------
# Supplemental Theory Evaluators: Perez, BIS Financial Cycle, Minsky FIH
# ---------------------------------------------------------------------------
def evaluate_perez_tech_cycle(
    as_of_utc: str,
    pit_store: PITStore,
    *,
    allow_synthetic: bool = False,
) -> dict[str, Any]:
    """Evaluate Carlota Perez Technological Revolution phase indicators (structural only, zero calendar mapping)."""
    capex = pit_store.latest_as_of('AI_HYPERSCALER_CAPEX_YOY_PCT', as_of_utc, allow_synthetic=allow_synthetic)
    fcf = pit_store.latest_as_of('AI_FREE_CASH_FLOW_MARGIN_PCT', as_of_utc, allow_synthetic=allow_synthetic)
    debt = pit_store.latest_as_of('AI_DEBT_ISSUANCE_YOY_PCT', as_of_utc, allow_synthetic=allow_synthetic)
    circ = pit_store.latest_as_of('AI_CIRCULAR_FINANCING_EXPOSURE_SCORE', as_of_utc, allow_synthetic=allow_synthetic)
    priv = pit_store.latest_as_of('PRIVATE_CREDIT_STRESS_INDEX', as_of_utc, allow_synthetic=allow_synthetic)

    present = {
        k: (None if v is None else v.value)
        for k, v in (
            ('capex_yoy_pct', capex),
            ('fcf_margin_pct', fcf),
            ('debt_issuance_yoy_pct', debt),
            ('circular_financing_score', circ),
            ('private_credit_stress', priv),
        )
    }
    present_cnt = sum(1 for v in present.values() if v is not None)
    signals: list[str] = []
    if present_cnt < 2:
        phase = 'INSUFFICIENT_EVIDENCE'
    else:
        frenzy_flags = 0
        turning_flags = 0
        if capex is not None and capex.value >= 35.0:
            frenzy_flags += 1
            signals.append('RAPID_INFRA_CAPEX_INSTALLATION')
        if debt is not None and debt.value >= 25.0:
            frenzy_flags += 1
            signals.append('DEBT_FUNDED_INSTALLATION_EXPANSION')
        if circ is not None and circ.value >= 0.7:
            frenzy_flags += 1
            signals.append('FINANCIAL_CAPITAL_CIRCULAR_FINANCING_DECOUPLING')
        if fcf is not None and fcf.value <= 5.0:
            turning_flags += 1
            signals.append('FCF_COMPRESSION_PRESSURE')
        if priv is not None and priv.value >= 2.0:
            turning_flags += 1
            signals.append('PRIVATE_CREDIT_FUNDING_STRESS')

        if frenzy_flags >= 2 and turning_flags >= 2:
            phase = 'TURNING_POINT_STRESS_CANDIDATE'
        elif frenzy_flags >= 2:
            phase = 'FRENZY_INSTALLATION_CANDIDATE'
        elif capex is not None and capex.value >= 15.0 and (fcf is None or fcf.value > 10.0):
            phase = 'SYNERGY_OR_HEALTHY_DEPLOYMENT_CANDIDATE'
        else:
            phase = 'IRRUPTION_OR_UNCLASSIFIED'

    return dict(
        theory_id='PEREZ_TECH_REVOLUTION',
        epistemic_level='THEORY',
        empirically_verified=False,
        calendar_year_analogy_prohibited=True,
        as_of_utc=as_of_utc,
        phase_candidate=phase,
        indicators_present_count=present_cnt,
        observations=present,
        structural_signals=signals,
        status='EVALUATED_OFFLINE_CANDIDATE' if present_cnt >= 2 else 'INSUFFICIENT_EVIDENCE',
    )


def evaluate_bis_financial_cycle(
    as_of_utc: str,
    pit_store: PITStore,
    *,
    allow_synthetic: bool = False,
) -> dict[str, Any]:
    """Evaluate BIS Financial Cycle indicators (credit-to-GDP gap & DSR) using causal PIT rules only."""
    gap_rows = pit_store.query_as_of('BIS_CREDIT_TO_GDP_GAP', as_of_utc, allow_synthetic=allow_synthetic)
    dsr_rows = pit_store.query_as_of('BIS_DEBT_SERVICE_RATIO', as_of_utc, allow_synthetic=allow_synthetic)
    ofr_rows = pit_store.query_as_of('OFR_FINANCIAL_STRESS_INDEX', as_of_utc, allow_synthetic=allow_synthetic)

    gap_latest = gap_rows[-1].value if gap_rows else None
    dsr_latest = dsr_rows[-1].value if dsr_rows else None
    ofr_latest = ofr_rows[-1].value if ofr_rows else None

    causal_gap_detrend = None
    if len(gap_rows) >= 8:
        dt = causal_one_sided_detrend([r.value for r in gap_rows], window=4, method='ONE_SIDED_TRAILING_MA')
        causal_gap_detrend = dt[-1]

    triggers: list[str] = []
    if gap_latest is None and dsr_latest is None:
        state = 'INSUFFICIENT_EVIDENCE'
    else:
        if gap_latest is not None and gap_latest >= 10.0:
            triggers.append('BIS_CREDIT_TO_GDP_GAP_EXCEEDS_10PP_EARLY_WARNING')
        if dsr_latest is not None and dsr_latest >= 18.0:
            triggers.append('BIS_DSR_ELEVATED_REFINANCING_BURDEN')
        if ofr_latest is not None and ofr_latest >= 2.0:
            triggers.append('OFR_FSI_ELEVATED_STRESS')

        if len(triggers) >= 2 and ofr_latest is not None and ofr_latest >= 2.0:
            state = 'FINANCIAL_PEAK_STRESS_CANDIDATE'
        elif (gap_latest is not None and gap_latest >= 10.0) or (dsr_latest is not None and dsr_latest >= 18.0):
            state = 'LATE_BOOM_VULNERABILITY_CANDIDATE'
        elif gap_latest is not None and gap_latest < -2.0:
            state = 'BALANCE_SHEET_REPAIR_CANDIDATE'
        else:
            state = 'NORMAL_OR_EARLY_EXPANSION_CANDIDATE'

    return dict(
        theory_id='BIS_FINANCIAL_CYCLE',
        epistemic_level='THEORY',
        empirically_verified=False,
        one_sided_causal_filter_enforced=True,
        as_of_utc=as_of_utc,
        financial_cycle_state=state,
        latest_observations=dict(
            bis_credit_to_gdp_gap=gap_latest,
            bis_debt_service_ratio=dsr_latest,
            ofr_financial_stress_index=ofr_latest,
            causal_gap_trailing_deviation=causal_gap_detrend,
        ),
        triggers=triggers,
        status='EVALUATED_OFFLINE_CANDIDATE' if state != 'INSUFFICIENT_EVIDENCE' else 'INSUFFICIENT_EVIDENCE',
    )


def evaluate_minsky_instability(
    as_of_utc: str,
    pit_store: PITStore,
    *,
    allow_synthetic: bool = False,
) -> dict[str, Any]:
    """Evaluate Hyman Minsky FIH fragility taxonomy (Hedge -> Speculative -> Ponzi -> Minsky Moment)."""
    hy = pit_store.latest_as_of('HY_OAS_BPS', as_of_utc, allow_synthetic=allow_synthetic)
    ofr = pit_store.latest_as_of('OFR_FINANCIAL_STRESS_INDEX', as_of_utc, allow_synthetic=allow_synthetic)
    priv = pit_store.latest_as_of('PRIVATE_CREDIT_STRESS_INDEX', as_of_utc, allow_synthetic=allow_synthetic)
    bank = pit_store.latest_as_of('BANK_LIQUIDITY_STRESS_INDEX', as_of_utc, allow_synthetic=allow_synthetic)
    debt = pit_store.latest_as_of('AI_DEBT_ISSUANCE_YOY_PCT', as_of_utc, allow_synthetic=allow_synthetic)
    fcf = pit_store.latest_as_of('AI_FREE_CASH_FLOW_MARGIN_PCT', as_of_utc, allow_synthetic=allow_synthetic)

    obs = {
        'hy_oas_bps': None if hy is None else hy.value,
        'ofr_fsi': None if ofr is None else ofr.value,
        'private_credit_stress': None if priv is None else priv.value,
        'bank_liquidity_stress': None if bank is None else bank.value,
        'debt_issuance_yoy_pct': None if debt is None else debt.value,
        'fcf_margin_pct': None if fcf is None else fcf.value,
    }
    present_cnt = sum(1 for v in obs.values() if v is not None)
    reasons: list[str] = []
    if present_cnt < 2:
        stage = 'INSUFFICIENT_EVIDENCE'
    else:
        acute_stress = 0
        fragility_buildup = 0
        if hy is not None and hy.value >= 650.0:
            acute_stress += 1
            reasons.append('HY_OAS_ACUTE_REFINANCING_STRESS')
        if ofr is not None and ofr.value >= 3.0:
            acute_stress += 1
            reasons.append('OFR_FSI_SYSTEMIC_STRESS')
        if bank is not None and bank.value >= 2.0:
            acute_stress += 1
            reasons.append('BANK_LIQUIDITY_FREEZE_SIGNAL')
        if priv is not None and priv.value >= 1.8:
            fragility_buildup += 1
            reasons.append('SHADOW_PRIVATE_CREDIT_FRAGILITY')
        if debt is not None and debt.value >= 25.0 and fcf is not None and fcf.value <= 5.0:
            fragility_buildup += 1
            reasons.append('DEBT_EXPANSION_WITH_NEGATIVE_OR_THIN_FCF_PONZI_LIKE')
        if hy is not None and 420.0 <= hy.value < 650.0:
            fragility_buildup += 1
            reasons.append('ELEVATED_REFINANCING_SPREADS')

        if acute_stress >= 2:
            stage = 'MINSKY_MOMENT_DELEVERAGING_ALERT'
        elif fragility_buildup >= 2:
            stage = 'PONZI_FINANCE_VULNERABILITY_CANDIDATE'
        elif fragility_buildup == 1 or acute_stress == 1:
            stage = 'SPECULATIVE_FINANCE_CANDIDATE'
        else:
            stage = 'HEDGE_FINANCE_BASELINE_CANDIDATE'

    return dict(
        theory_id='MINSKY_FIH',
        epistemic_level='THEORY',
        empirically_verified=False,
        subjective_composite_score_used=False,
        exact_trigger_timing_predictable=False,
        as_of_utc=as_of_utc,
        minsky_stage=stage,
        observations=obs,
        triggered_diagnostics=reasons,
        status='EVALUATED_OFFLINE_CANDIDATE' if present_cnt >= 2 else 'INSUFFICIENT_EVIDENCE',
    )


# ---------------------------------------------------------------------------
# Supplemental Directive #4: Multi-Cycle Nesting, Phase Resonance & Conflict
# ---------------------------------------------------------------------------
def analyze_multi_cycle_nesting(
    cycle_series: dict[str, list[float]],
    *,
    scale_tiers: dict[str, str] | None = None,
    time_indices: dict[str, list[str]] | None = None,
    effective_cycle_counts: dict[str, float] | None = None,
    filter_method: str = 'ONE_SIDED_TRAILING_MA',
    window: int = 6,
    data_origin: str = 'SYNTHETIC_TEST_ONLY',
    real_provenance: RealDatasetProvenance | None = None,
) -> dict[str, Any]:
    """Causal cycle nesting / cross-asset synchronization audit (R2 P1-04-R2 #10 bypass-hardened)."""
    assert_causal_filter_method(filter_method)
    if data_origin not in VALID_DATA_ORIGINS:
        raise ValueError(f'INVALID_DATA_ORIGIN:{data_origin}')
    if data_origin != 'SYNTHETIC_TEST_ONLY':
        if real_provenance is None:
            raise ValueError('UNVERIFIED_REAL_DATA_PROVENANCE:REAL_PROVENANCE_REQUIRED_FOR_CYCLE_NESTING')
        real_provenance.verify_against(cycle_series)

    tiers = dict(scale_tiers or {})
    t_maps = dict(time_indices or {})
    eff_maps = dict(effective_cycle_counts or {})

    per_cycle: dict[str, dict[str, Any]] = {}
    pos_scales: list[str] = []
    neg_scales: list[str] = []
    neutral_scales: list[str] = []
    active_scale_tiers: set[str] = set()

    for name, vals in sorted(cycle_series.items()):
        tier = tiers.get(name, 'UNSPECIFIED_SINGLE_SCALE')
        t_idx_list = t_maps.get(name)
        eff_n = eff_maps.get(name)
        if len(vals) < max(window + 2, 8):
            per_cycle[name] = dict(
                status='INSUFFICIENT_LENGTH',
                n=len(vals),
                scale_tier=tier,
                effective_independent_samples_n=eff_n,
                phase_direction='UNKNOWN',
                uncertainty_grade='HIGH_INSUFFICIENT_SAMPLE',
            )
            continue
        detrended = causal_one_sided_detrend(vals, window=window, method=filter_method)
        valid_dt = [x for x in detrended if x is not None]
        latest = valid_dt[-1]
        prev = valid_dt[-2] if len(valid_dt) >= 2 else latest
        slope = latest - prev
        scale_sd = math.sqrt(sum(x * x for x in valid_dt) / max(len(valid_dt), 1))
        thresh = max(0.1 * scale_sd, 1e-9)
        if latest > thresh:
            direction = 'EXPANSION'
            pos_scales.append(name)
            active_scale_tiers.add(tier)
        elif latest < -thresh:
            direction = 'CONTRACTION'
            neg_scales.append(name)
            active_scale_tiers.add(tier)
        else:
            direction = 'NEUTRAL'
            neutral_scales.append(name)

        t_idx = [[1.0, float(i)] for i in range(len(vals))]
        chow = chow_structural_break_test(vals, t_idx) if len(vals) >= 12 else dict(status='TOO_SHORT_FOR_CHOW')
        half = len(vals) // 2
        v1 = sum((x - sum(vals[:half]) / half) ** 2 for x in vals[:half]) / max(half - 1, 1)
        v2 = sum((x - sum(vals[half:]) / (len(vals) - half)) ** 2 for x in vals[half:]) / max(len(vals) - half - 1, 1)
        var_ratio = round(v2 / v1, 4) if v1 > 1e-12 else None

        unc_grade = (
            'MODERATE_DESCRIPTIVE_ONLY'
            if (eff_n is not None and eff_n >= 10.0)
            else 'HIGH_SMALL_EFFECTIVE_CYCLE_N_OR_UNVERIFIED_SPAN'
        )
        per_cycle[name] = dict(
            status='CAUSAL_DECOMPOSED',
            scale_tier=tier,
            n_observations=len(vals),
            time_index_start_utc=(t_idx_list[0] if t_idx_list else None),
            time_index_end_utc=(t_idx_list[-1] if t_idx_list else None),
            effective_independent_samples_n=eff_n,
            uncertainty_grade=unc_grade,
            filter_method=filter_method,
            latest_causal_deviation=round(latest, 6),
            causal_slope=round(slope, 6),
            phase_direction=direction,
            chow_break=chow,
            split_variance_ratio=var_ratio,
        )

    active_total = len(pos_scales) + len(neg_scales)
    distinct_tier_count = len(active_scale_tiers)
    is_true_multiscale = distinct_tier_count >= 2

    if active_total < 2:
        nesting_state = 'INSUFFICIENT_ACTIVE_CYCLES'
        alignment_ratio = None
        classification_scope = 'INSUFFICIENT_ACTIVE_SERIES'
    else:
        alignment_ratio = round(max(len(pos_scales), len(neg_scales)) / active_total, 4)
        if not is_true_multiscale:
            # P2-3: NEVER label same-scale BTC/ETH co-movement as "multiscale cycle resonance"!
            classification_scope = 'SAME_SCALE_CROSS_ASSET_SYNCHRONIZATION'
            if alignment_ratio >= 0.75 and len(pos_scales) > len(neg_scales):
                nesting_state = 'SAME_SCALE_SYNCHRONIZED_UPSWING_NOT_MULTISCALE_RESONANCE'
            elif alignment_ratio >= 0.75 and len(neg_scales) > len(pos_scales):
                nesting_state = 'SAME_SCALE_SYNCHRONIZED_DOWNSWING_NOT_MULTISCALE_RESONANCE'
            else:
                nesting_state = 'SAME_SCALE_CROSS_ASSET_DIVERGENCE'
        else:
            classification_scope = 'TRUE_MULTISCALE_CYCLE_ANALYSIS'
            if alignment_ratio >= 0.75 and len(pos_scales) > len(neg_scales):
                nesting_state = 'TRUE_MULTISCALE_PHASE_RESONANCE_EXPANSION'
            elif alignment_ratio >= 0.75 and len(neg_scales) > len(pos_scales):
                nesting_state = 'TRUE_MULTISCALE_PHASE_RESONANCE_CONTRACTION'
            else:
                nesting_state = 'TRUE_MULTISCALE_CYCLE_CONFLICT'

    return dict(
        schema='MCSRE_MULTI_CYCLE_NESTING_V2_R1',
        data_origin=data_origin,
        epistemic_level='STATISTICAL_CORRELATION' if data_origin != 'SYNTHETIC_TEST_ONLY' else 'THEORY',
        one_sided_causal_filter_verified=True,
        filter_method=filter_method,
        classification_scope=classification_scope,
        is_true_multiscale=is_true_multiscale,
        distinct_active_scale_tiers=sorted(active_scale_tiers),
        nesting_state=nesting_state,
        phase_alignment_ratio=alignment_ratio,
        expansion_scales=pos_scales,
        contraction_scales=neg_scales,
        neutral_scales=neutral_scales,
        per_cycle_diagnostics=per_cycle,
        **MCSRE_SAFETY_GATES,
    )


def analyze_cross_asset_contagion(
    source_stress: list[float],
    target_returns: list[float],
    *,
    source_name: str,
    target_name: str,
    max_lag: int = 3,
    data_origin: str = 'SYNTHETIC_TEST_ONLY',
    real_provenance: RealDatasetProvenance | None = None,
) -> dict[str, Any]:
    """Causal lead-lag cross-asset contagion & tail-stress correlation amplification audit (R2 bypass-hardened)."""
    if data_origin not in VALID_DATA_ORIGINS:
        raise ValueError(f'INVALID_DATA_ORIGIN:{data_origin}')
    if data_origin != 'SYNTHETIC_TEST_ONLY':
        if real_provenance is None:
            raise ValueError('UNVERIFIED_REAL_DATA_PROVENANCE:REAL_PROVENANCE_REQUIRED_FOR_CONTAGION')
        real_provenance.verify_against({'source_stress': source_stress, 'target_returns': target_returns})
    n = min(len(source_stress), len(target_returns))
    if n < max_lag + 8:
        return dict(
            source_name=source_name,
            target_name=target_name,
            data_origin=data_origin,
            epistemic_level='STATISTICAL_CORRELATION',
            causal_proof_established=False,
            status='INSUFFICIENT_OBSERVATIONS',
            n=n,
        )
    s = source_stress[:n]
    y = target_returns[:n]
    lag_corrs: dict[str, float | None] = {}
    for lag in range(0, max_lag + 1):
        xs = s[: n - lag] if lag > 0 else s
        ys = y[lag:] if lag > 0 else y
        c = _pearson(xs, ys)
        lag_corrs[f'lag_{lag}'] = None if c is None else round(c, 6)

    # Causal expanding-quantile tail regime check (t >= 10, strictly using s[:t+1]!)
    stress_xs: list[float] = []
    stress_ys: list[float] = []
    calm_xs: list[float] = []
    calm_ys: list[float] = []
    for t in range(8, n):
        hist = sorted(s[: t + 1])
        q80 = hist[int(0.8 * (len(hist) - 1))]
        if s[t] >= q80:
            stress_xs.append(s[t])
            stress_ys.append(y[t])
        else:
            calm_xs.append(s[t])
            calm_ys.append(y[t])

    stress_corr = _pearson(stress_xs, stress_ys) if len(stress_xs) >= 4 else None
    calm_corr = _pearson(calm_xs, calm_ys) if len(calm_xs) >= 4 else None
    valid_lags = [(k, v) for k, v in lag_corrs.items() if v is not None]
    strongest_lag = max(valid_lags, key=lambda kv: abs(kv[1])) if valid_lags else (None, None)

    return dict(
        source_name=source_name,
        target_name=target_name,
        data_origin=data_origin,
        epistemic_level='STATISTICAL_CORRELATION',
        causal_proof_established=False,
        status='EVALUATED',
        n=n,
        causal_lag_correlations=lag_corrs,
        strongest_lag=strongest_lag[0],
        strongest_lag_corr=strongest_lag[1],
        tail_stress_corr=None if stress_corr is None else round(stress_corr, 6),
        calm_regime_corr=None if calm_corr is None else round(calm_corr, 6),
        tail_amplification_observed=bool(
            stress_corr is not None and calm_corr is not None and abs(stress_corr) > abs(calm_corr) + 0.15
        ),
    )


# ---------------------------------------------------------------------------
# Supplemental Directive #5: Historical Crisis Retrospective Early-Warning Engine
# ---------------------------------------------------------------------------
def _compute_auroc(y_true: list[int], y_score: list[float]) -> float | None:
    pos = [s for y, s in zip(y_true, y_score) if y == 1]
    neg = [s for y, s in zip(y_true, y_score) if y == 0]
    if not pos or not neg:
        return None
    wins = 0.0
    for p in pos:
        for ng in neg:
            if p > ng:
                wins += 1.0
            elif p == ng:
                wins += 0.5
    return round(wins / (len(pos) * len(neg)), 6)


def evaluate_crisis_early_warning(
    indicator_values: list[float],
    crisis_onset_flags: list[int],
    *,
    indicator_name: str,
    lead_window: int = 6,
    causal_quantile: float = 0.80,
    min_warmup: int = 12,
    data_origin: str = 'SYNTHETIC_TEST_ONLY',
    real_provenance: RealDatasetProvenance | None = None,
) -> dict[str, Any]:
    """Retrospective crisis early-warning evaluation (R2 P1-04-R2 #10 bypass-hardened)."""
    if data_origin not in VALID_DATA_ORIGINS:
        raise ValueError(f'INVALID_DATA_ORIGIN:{data_origin}')
    if data_origin != 'SYNTHETIC_TEST_ONLY':
        if real_provenance is None:
            raise ValueError('UNVERIFIED_REAL_DATA_PROVENANCE:REAL_PROVENANCE_REQUIRED_FOR_CRISIS_EARLY_WARNING')
        real_provenance.verify_against({'indicator_values': indicator_values, 'crisis_onset_flags': crisis_onset_flags})
    n = len(indicator_values)
    if n != len(crisis_onset_flags):
        raise ValueError('INDICATOR_AND_CRISIS_LENGTH_MISMATCH')
    if n < min_warmup + lead_window + 2:
        return dict(
            indicator_name=indicator_name,
            data_origin=data_origin,
            status='INSUFFICIENT_OBSERVATIONS',
            n=n,
        )

    # Strictly causal expanding quantile warning signals (NO full-sample threshold!)
    warnings: list[int] = [0] * n
    causal_scores: list[float] = [0.0] * n
    for t in range(min_warmup, n):
        hist = sorted(indicator_values[: t + 1])
        idx = min(len(hist) - 1, max(0, int(causal_quantile * (len(hist) - 1))))
        thresh = hist[idx]
        warnings[t] = 1 if indicator_values[t] >= thresh else 0
        # Causal empirical CDF rank score in [0, 1] using ONLY history <= t
        rank = sum(1 for x in hist if x <= indicator_values[t]) / len(hist)
        causal_scores[t] = rank

    # Identify crisis episodes occurring after warmup
    onset_indices = [t for t in range(min_warmup + 1, n) if int(crisis_onset_flags[t]) == 1]
    pre_crisis_mask = [False] * n
    lead_times: list[int] = []
    crises_detected = 0
    crises_missed = 0

    for onset in onset_indices:
        start = max(min_warmup, onset - lead_window)
        for j in range(start, onset):
            pre_crisis_mask[j] = True
        fired_at = [j for j in range(start, onset) if warnings[j] == 1]
        if fired_at:
            crises_detected += 1
            lead_times.append(onset - fired_at[0])
        else:
            crises_missed += 1

    # Period-level pre-crisis label y_pre[t] = 1 iff a crisis onset occurs in (t, t + lead_window]
    eval_end = n - lead_window
    y_pre: list[int] = []
    m0_probs: list[float] = []
    ind_probs: list[float] = []
    tranquil_periods = 0
    false_alarms = 0
    pre_crisis_periods = 0
    pre_crisis_hits = 0

    for t in range(min_warmup, eval_end):
        future_onset = 1 if any(int(crisis_onset_flags[j]) == 1 for j in range(t + 1, t + lead_window + 1)) else 0
        y_pre.append(future_onset)
        if future_onset == 0:
            tranquil_periods += 1
            if warnings[t] == 1:
                false_alarms += 1
        else:
            pre_crisis_periods += 1
            if warnings[t] == 1:
                pre_crisis_hits += 1

        # Strictly causal M0 base rate computed ONLY from resolved past labels (s <= t - lead_window)
        resolved_end = t - lead_window
        if resolved_end >= min_warmup:
            past_labels = [
                1 if any(int(crisis_onset_flags[j]) == 1 for j in range(s + 1, s + lead_window + 1)) else 0
                for s in range(0, resolved_end + 1)
            ]
            base_rate = sum(past_labels) / max(len(past_labels), 1)
            past_warn_pos = [
                past_labels[s] for s in range(min_warmup, resolved_end + 1) if warnings[s] == 1
            ]
            past_warn_neg = [
                past_labels[s] for s in range(min_warmup, resolved_end + 1) if warnings[s] == 0
            ]
            if warnings[t] == 1:
                p_ind = (sum(past_warn_pos) + 1.0) / (len(past_warn_pos) + 2.0)
            else:
                p_ind = (sum(past_warn_neg) + 1.0) / (len(past_warn_neg) + 2.0)
        else:
            base_rate = 0.1
            p_ind = base_rate
        m0_probs.append(base_rate)
        ind_probs.append(p_ind)

    total_crises = len(onset_indices)
    ep_tpr = (crises_detected / total_crises) if total_crises > 0 else None
    ep_fnr = (crises_missed / total_crises) if total_crises > 0 else None
    per_tpr = (pre_crisis_hits / pre_crisis_periods) if pre_crisis_periods > 0 else None
    per_fpr = (false_alarms / tranquil_periods) if tranquil_periods > 0 else None
    # Kaminsky-Lizondo-Reinhart (1998) strictly matched-granularity period-level NSR = FPR_period / TPR_period
    nsr = (round(per_fpr / per_tpr, 6) if (per_fpr is not None and per_tpr is not None and per_tpr > 0) else None)

    m0_brier = round(sum((p - y) ** 2 for p, y in zip(m0_probs, y_pre)) / max(len(y_pre), 1), 6)
    ind_brier = round(sum((p - y) ** 2 for p, y in zip(ind_probs, y_pre)) / max(len(y_pre), 1), 6)
    delta_brier = round(m0_brier - ind_brier, 6)  # > 0 means improvement over M0
    oos_auroc = _compute_auroc(y_pre, causal_scores[min_warmup:eval_end])

    if data_origin == 'SYNTHETIC_TEST_ONLY':
        verdict = 'SYNTHETIC_CRISIS_HARNESS_ONLY_NO_REAL_PREDICTIVE_CLAIM'
        epistemic_level = 'THEORY'
    elif (
        total_crises >= 5
        and nsr is not None
        and nsr < 0.70
        and delta_brier > 0.005
        and (oos_auroc or 0.5) > 0.60
    ):
        verdict = 'CANDIDATE_EARLY_WARNING_INCREMENT_REQUIRES_INDEPENDENT_AUDIT'
        epistemic_level = 'STATISTICAL_CORRELATION'
    else:
        verdict = 'NO_OOS_EARLY_WARNING_INCREMENT_OVER_M0'
        epistemic_level = 'STATISTICAL_CORRELATION'

    return dict(
        schema='MCSRE_CRISIS_EARLY_WARNING_V1',
        indicator_name=indicator_name,
        data_origin=data_origin,
        epistemic_level=epistemic_level,
        causal_expanding_threshold_enforced=True,
        lead_window=lead_window,
        total_crises_evaluated=total_crises,
        crises_detected=crises_detected,
        crises_missed=crises_missed,
        recall_tpr=None if ep_tpr is None else round(ep_tpr, 6),
        miss_rate_fnr=None if ep_fnr is None else round(ep_fnr, 6),
        period_recall_tpr=None if per_tpr is None else round(per_tpr, 6),
        false_alarm_rate_fpr=None if per_fpr is None else round(per_fpr, 6),
        klr_noise_to_signal_ratio=nsr,
        lead_times=lead_times,
        lead_time_summary=dict(
            min=min(lead_times) if lead_times else None,
            median=median(lead_times) if lead_times else None,
            max=max(lead_times) if lead_times else None,
        ),
        oos_incremental_vs_m0=dict(
            m0_brier=m0_brier,
            indicator_brier=ind_brier,
            delta_brier_positive_is_better=delta_brier,
            oos_auroc=oos_auroc,
            calibrated_probability_available=False,
        ),
        verdict=verdict,
        **MCSRE_SAFETY_GATES,
    )
