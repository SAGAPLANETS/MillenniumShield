"""Formal Capability B: External Event Incremental Impact Quantification & Joint Research Synthesis (Step 03 -> Step 05 -> Step 06).

Architectural Ownership & Scope:
- Step 03 (External Market & Event Data Layer): Responsible for raw ingestion and causal receipt verification
  of external market indicators and events with strict `first_published_at_utc` and trusted primary sources.
- Step 05 (This Module: External Factor Incremental Value Verification & Quantification): Evaluates how an
  external event shifts BTC/ETH baseline up/down probability, expected return, price interval, and risk across
  explicit horizons (`15m`, `1H`, `4H`, `1D`, `2D`, `3D`, `7D`, `14D`, `30D`), strictly separating the impact
  already absorbed in K-lines (`already_priced_in_impact`) from the remaining unabsorbed impact
  (`residual_incremental_impact`).
- Step 06 (Joint Research Synthesis Node: `synthesize_internal_and_external_research`): Combines
  `03 内部市场与策略研判` (Step 04 regime + Formal Capability A internal capital flow) and `外部因素模块`
  (Formal Capability B external event impact) into the `综合研判节点`, producing candidate research diagnosis
  for the 4 structural scenarios while keeping formal trade execution locked (`WAIT`, `ABSTAIN`, `DENY`).

Hard Engineering Rules (Sections IV & V):
1. No Naive News Scoring or Fixed Cross-Market Beta: Never assume "US equities +1% = BTC +fixed %". Any
   cross-market or event sensitivity must come from explicit out-of-sample (OOS) calibration evidence.
2. Strict Anti-Double-Counting: Never add external news impact directly onto current K-line forecasts.
   Decompose total OOS-calibrated event impulse into `already_priced_in_impact` (absorbed by realized K-line
   return between `first_published_at_utc` and `observation_asof_utc`) and `residual_incremental_impact`.
3. Insufficient Evidence Gate: When out-of-sample sample size `< min_required_samples` (default 30), or OOS
   Brier/CRPS improvement is unverified or non-positive, return `INSUFFICIENT_EVIDENCE` with zero fabricated
   impact percentage adjustments.
4. Causal PIT Discipline: Reject any event where `first_published_at_utc` is missing or after `observation_asof_utc`.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import math

SCHEMA_VERSION = 'STEP05_EXTERNAL_EVENT_INCREMENTAL_QUANTIFIER_V1'
SYNTHESIS_SCHEMA_VERSION = 'STEP06_INTERNAL_EXTERNAL_JOINT_SYNTHESIS_V1'
COMPONENT_MATURITY = 'RESEARCH_INTERFACE_AND_OFFLINE_CONTRACT_ONLY_PENDING_REAL_DATA_VALIDATION'

CANONICAL_FIVE_EXTERNAL_FACTOR_CATEGORIES = (
    dict(
        category_id='GLOBAL_MARKET_LINKAGE',
        chinese_name='全球市场联动',
        scope='美股指数(SPX/NDX)、半导体与科技龙头(NVDA/SOX)、亚盘/欧盘/美盘跨市场风险偏好与交易时段联动',
        legacy_aliases=('US_EQUITIES_AND_SEMICONDUCTORS', 'EXTERNAL_LIQUIDITY_AND_SESSION'),
    ),
    dict(
        category_id='MACRO_AND_POLICY',
        chinese_name='宏观与政策',
        scope='CPI/PCE/非农就业/GDP、美联储FOMC与央行货币政策决议、监管政策与主权加密法案',
        legacy_aliases=('MACRO_FOMC_CPI_PCE_EMPLOYMENT',),
    ),
    dict(
        category_id='RATES_AND_LIQUIDITY',
        chinese_name='利率与流动性',
        scope='美债收益率曲线(2Y/10Y/30Y)、实际利率(TIPS)、SOFR/TGA/RRP美元宏观流动性与ETF资金申赎流',
        legacy_aliases=('UST_YIELDS_USD_LIQUIDITY',),
    ),
    dict(
        category_id='USD_AND_COMMODITIES',
        chinese_name='美元与大宗商品',
        scope='美元指数(DXY)、离岸汇率、黄金(XAU)、原油(WTI/Brent)等跨资产通胀与避险锚定指标',
        legacy_aliases=(),
    ),
    dict(
        category_id='MAJOR_EVENTS_AND_RISKS',
        chinese_name='重大事件与风险',
        scope='地缘政治冲突、交易所/稳定币/托管机构异常、大型机构持仓异动、链上大额异常划转与突发黑天鹅风险',
        legacy_aliases=('CORPORATE_AND_BREAKING_EVENTS',),
    ),
)

VALID_EVENT_CATEGORIES = (
    # Canonical 5 external factor categories defined in the 12-Step Master Architecture:
    'GLOBAL_MARKET_LINKAGE',
    'MACRO_AND_POLICY',
    'RATES_AND_LIQUIDITY',
    'USD_AND_COMMODITIES',
    'MAJOR_EVENTS_AND_RISKS',
    # Backward-compatible sub-category identifiers:
    'US_EQUITIES_AND_SEMICONDUCTORS',
    'UST_YIELDS_USD_LIQUIDITY',
    'MACRO_FOMC_CPI_PCE_EMPLOYMENT',
    'CORPORATE_AND_BREAKING_EVENTS',
    'EXTERNAL_LIQUIDITY_AND_SESSION',
)

SUPPORTED_IMPACT_HORIZONS = {
    '15m': 900,
    '1H': 3600,
    '4H': 14400,
    '1D': 86400,
    '2D': 172800,
    '3D': 259200,
    '7D': 604800,
    '14D': 1209600,
    '30D': 2592000,
}

VALID_RELIABILITY_TIERS = (
    'OFFICIAL_PRIMARY_RELEASE',
    'VERIFIED_EXCHANGE_OR_REGULATORY_FILING',
    'VERIFIED_INSTITUTIONAL_FEED',
    'UNVERIFIED_MEDIA_OR_RUMOR',
)

TRUSTED_SOURCE_TYPES = ('REAL_OBSERVED_UNVERIFIED', 'RESEARCH_IMPORT_UNVERIFIED')
MIN_OOS_SAMPLE_SIZE = 30

SAFETY_GATES = dict(
    PIT_VALID=0,
    REAL_ACCOUNT_VALIDATED='NO',
    PREDICTIVE_EDGE='INSUFFICIENT_EVIDENCE',
    STEP05_REAL_FORECAST='ABSTAIN',
    REAL_DIRECTION='WAIT',
    FORMAL_TRADE_PERMISSION='DENY',
    AUTO_TRADE='PROHIBITED',
)


def _parse_utc(ts_str):
    if not isinstance(ts_str, str) or not ts_str.strip():
        raise ValueError('INVALID_TIMESTAMP_STRING')
    dt = datetime.fromisoformat(ts_str.replace('Z', '+00:00'))
    if dt.tzinfo is None or dt.utcoffset() != timezone.utc.utcoffset(dt):
        raise ValueError('TIMESTAMP_MUST_BE_UTC')
    return dt


def _dec(val, *, non_negative=False, positive=False):
    if isinstance(val, bool) or val is None:
        raise ValueError('NUMERIC_VALUE_REQUIRED')
    try:
        d = Decimal(str(val))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError('INVALID_DECIMAL_NUMBER') from exc
    if not d.is_finite():
        raise ValueError('NON_FINITE_DECIMAL_FORBIDDEN')
    if positive and d <= 0:
        raise ValueError('POSITIVE_DECIMAL_REQUIRED')
    if non_negative and d < 0:
        raise ValueError('NON_NEGATIVE_DECIMAL_REQUIRED')
    return d


def _norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_ppf(p):
    """Accurate inverse standard normal CDF via bisection (exact to 1e-12, zero external deps)."""
    p = min(1.0 - 1e-12, max(1e-12, float(p)))
    lo, hi = -8.0, 8.0
    for _ in range(70):
        mid = 0.5 * (lo + hi)
        if _norm_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def quantify_external_event_incremental_impact(payload, *, enabled=True, allow_synthetic_for_test=False):
    """Quantify incremental post-event impact on BTC/ETH baseline forecast after discounting K-line absorption.

    Never fabricates event impact percentages when OOS sample size or calibration is insufficient, and never
    adds raw event shock directly to K-line forecasts without discounting `already_priced_in_impact`.
    """
    if not enabled:
        return dict(
            schema=SCHEMA_VERSION,
            component_maturity=COMPONENT_MATURITY,
            enabled=False,
            status='DISABLED_ABSTAIN',
            direct_kline_addition_forbidden=True,
            fixed_cross_market_beta_forbidden=True,
            abstain_reasons=['COMPONENT_DISABLED'],
            **SAFETY_GATES,
        )

    if not isinstance(payload, dict):
        return dict(
            schema=SCHEMA_VERSION,
            component_maturity=COMPONENT_MATURITY,
            enabled=True,
            status='ABSTAIN',
            direct_kline_addition_forbidden=True,
            fixed_cross_market_beta_forbidden=True,
            abstain_reasons=['INVALID_PAYLOAD_TYPE'],
            **SAFETY_GATES,
        )

    abstain_reasons = []
    inst = payload.get('instrument')
    if inst not in ('BTC-USDT-SWAP', 'ETH-USDT-SWAP'):
        abstain_reasons.append('UNSUPPORTED_INSTRUMENT')

    source_type = payload.get('source_type')
    if source_type == 'SYNTHETIC_REPLAY' and not allow_synthetic_for_test:
        abstain_reasons.append('UNTRUSTED_SOURCE_SYNTHETIC_REJECTED')
    elif source_type not in TRUSTED_SOURCE_TYPES and not (
        allow_synthetic_for_test and source_type == 'SYNTHETIC_REPLAY'
    ):
        abstain_reasons.append('UNTRUSTED_OR_UNKNOWN_SOURCE_TYPE')

    if payload.get('assume_fixed_cross_market_ratio') is True:
        abstain_reasons.append('FIXED_CROSS_MARKET_BETA_ASSUMPTION_FORBIDDEN')

    event = payload.get('event') if isinstance(payload.get('event'), dict) else None
    baseline = payload.get('pre_event_baseline_forecast') if isinstance(payload.get('pre_event_baseline_forecast'), dict) else None
    reaction = payload.get('post_event_market_reaction') if isinstance(payload.get('post_event_market_reaction'), dict) else None
    oos = payload.get('oos_calibration') if isinstance(payload.get('oos_calibration'), dict) else None

    for name, sec in (
        ('EVENT', event),
        ('PRE_EVENT_BASELINE_FORECAST', baseline),
        ('POST_EVENT_MARKET_REACTION', reaction),
        ('OOS_CALIBRATION', oos),
    ):
        if sec is None:
            abstain_reasons.append(f'MISSING_REQUIRED_SECTION:{name}')

    pub_dt = None
    obs_dt = None
    base_dt = None
    if event is not None:
        if event.get('category') not in VALID_EVENT_CATEGORIES:
            abstain_reasons.append('INVALID_EVENT_CATEGORY')
        if not event.get('trusted_source') or not isinstance(event.get('trusted_source'), str):
            abstain_reasons.append('MISSING_EVENT_TRUSTED_SOURCE')
        rel = event.get('information_reliability')
        if rel not in VALID_RELIABILITY_TIERS:
            abstain_reasons.append('INVALID_INFORMATION_RELIABILITY_TIER')
        elif rel == 'UNVERIFIED_MEDIA_OR_RUMOR':
            abstain_reasons.append('UNVERIFIED_RUMOR_CANNOT_MODIFY_FORECAST')
        try:
            pub_dt = _parse_utc(event.get('first_published_at_utc'))
        except ValueError:
            abstain_reasons.append('INVALID_OR_MISSING_FIRST_PUBLISHED_AT_UTC')

    if baseline is not None:
        try:
            base_dt = _parse_utc(baseline.get('baseline_asof_utc'))
        except ValueError:
            abstain_reasons.append('INVALID_BASELINE_ASOF_UTC')

    if reaction is not None:
        try:
            obs_dt = _parse_utc(reaction.get('observation_asof_utc'))
        except ValueError:
            abstain_reasons.append('INVALID_OBSERVATION_ASOF_UTC')

    if pub_dt is not None and obs_dt is not None:
        if pub_dt > obs_dt:
            abstain_reasons.append('CAUSAL_VIOLATION_EVENT_PUBLISHED_AFTER_OBSERVATION_ASOF')
    if base_dt is not None and pub_dt is not None:
        if base_dt > pub_dt:
            abstain_reasons.append('CAUSAL_VIOLATION_PRE_EVENT_BASELINE_AFTER_EVENT_PUBLICATION')

    if abstain_reasons:
        return dict(
            schema=SCHEMA_VERSION,
            component_maturity=COMPONENT_MATURITY,
            enabled=True,
            status='ABSTAIN',
            instrument=inst,
            direct_kline_addition_forbidden=True,
            fixed_cross_market_beta_forbidden=True,
            abstain_reasons=abstain_reasons,
            **SAFETY_GATES,
        )

    try:
        surprise_z = float(_dec(event.get('surprise_z_score')))
        ref_price_before = float(_dec(baseline.get('reference_price_before_event'), positive=True))
        obs_price_after = float(_dec(reaction.get('current_price_at_observation'), positive=True))
        realized_ret_pct = (obs_price_after - ref_price_before) / ref_price_before * 100.0
        elapsed_sec = (obs_dt - pub_dt).total_seconds()

        sample_count = int(oos.get('oos_sample_count', 0))
        min_samples = max(int(oos.get('min_required_samples', MIN_OOS_SAMPLE_SIZE)), MIN_OOS_SAMPLE_SIZE)
        raw_verified = oos.get('verified_out_of_sample', False)
        verified_oos = raw_verified is True
        brier_delta = float(_dec(oos.get('oos_brier_skill_delta', '0')))
        crps_delta = float(_dec(oos.get('oos_crps_improvement_pct', '0')))
        beta_return_per_z = float(_dec(oos.get('calibrated_return_pct_per_surprise_z', '0')))
        beta_std_err = float(_dec(oos.get('calibrated_return_std_error_pct', '0'), non_negative=True))
        half_life_sec = float(_dec(oos.get('impact_half_life_seconds', '14400'), positive=True))
    except (ValueError, TypeError) as exc:
        return dict(
            schema=SCHEMA_VERSION,
            component_maturity=COMPONENT_MATURITY,
            enabled=True,
            status='ABSTAIN',
            instrument=inst,
            direct_kline_addition_forbidden=True,
            fixed_cross_market_beta_forbidden=True,
            abstain_reasons=[f'NUMERIC_FIELD_ERROR:{exc}'],
            **SAFETY_GATES,
        )

    oos_sufficient = (
        verified_oos
        and sample_count >= max(MIN_OOS_SAMPLE_SIZE, min_samples)
        and brier_delta > 0.0
        and crps_delta > 0.0
        and abs(beta_return_per_z) > 1.5 * beta_std_err
    )

    horizons_in = baseline.get('horizons')
    if not isinstance(horizons_in, dict) or not horizons_in:
        return dict(
            schema=SCHEMA_VERSION,
            component_maturity=COMPONENT_MATURITY,
            enabled=True,
            status='ABSTAIN',
            instrument=inst,
            direct_kline_addition_forbidden=True,
            fixed_cross_market_beta_forbidden=True,
            abstain_reasons=['MISSING_BASELINE_HORIZONS'],
            **SAFETY_GATES,
        )

    horizon_results = {}
    for h_key, h_base in horizons_in.items():
        if h_key not in SUPPORTED_IMPACT_HORIZONS:
            continue
        h_sec = SUPPORTED_IMPACT_HORIZONS[h_key]
        base_prob = float(_dec(h_base.get('up_probability'), non_negative=True))
        base_ret = float(_dec(h_base.get('expected_return_pct')))
        base_std = float(_dec(h_base.get('return_std_pct'), positive=True))
        base_low = float(_dec(h_base.get('price_interval_low'), positive=True))
        base_high = float(_dec(h_base.get('price_interval_high'), positive=True))
        # Input shape checks are independent of whether calibration evidence was supplied.
        if not (0.0 <= base_prob <= 1.0) or base_low > base_high:
            return dict(
                schema=SCHEMA_VERSION, component_maturity=COMPONENT_MATURITY,
                enabled=True, status='ABSTAIN', instrument=inst,
                direct_kline_addition_forbidden=True, fixed_cross_market_beta_forbidden=True,
                abstain_reasons=[f'INVALID_BASELINE_PROBABILITY_OR_INTERVAL:{h_key}'],
                **SAFETY_GATES,
            )

        if not oos_sufficient:
            horizon_results[h_key] = dict(
                horizon=h_key,
                horizon_seconds=h_sec,
                status='INSUFFICIENT_EVIDENCE',
                pre_event_baseline=dict(
                    up_probability=round(base_prob, 6),
                    expected_return_pct=round(base_ret, 6),
                    return_std_pct=round(base_std, 6),
                    price_interval_low=round(base_low, 4),
                    price_interval_high=round(base_high, 4),
                ),
                total_calibrated_event_impulse_pct=None,
                already_priced_in_impact=dict(
                    realized_return_since_event_pct=round(realized_ret_pct, 6),
                    absorbed_impulse_pct=None,
                    absorbed_fraction=None,
                ),
                residual_incremental_impact=dict(
                    delta_up_probability=0.0,
                    delta_expected_return_pct=0.0,
                    delta_return_std_pct=0.0,
                    adjusted_up_probability=round(base_prob, 6),
                    adjusted_expected_return_pct=round(base_ret, 6),
                    adjusted_return_std_pct=round(base_std, 6),
                    adjusted_price_interval_low=round(base_low, 4),
                    adjusted_price_interval_high=round(base_high, 4),
                ),
                reason='INSUFFICIENT_EVIDENCE: OOS sample count or Brier/CRPS validation below threshold; 0 adjustment applied',
            )
            continue

        # Horizon scaling & time-decay factor
        horizon_scale = math.sqrt(min(h_sec, half_life_sec * 4.0) / max(3600.0, half_life_sec))
        total_impulse_pct = surprise_z * beta_return_per_z * min(1.5, max(0.35, horizon_scale))

        # 1. Price-absorption discounting: how much of total_impulse_pct has ALREADY occurred in K-lines?
        if abs(total_impulse_pct) < 1e-9:
            price_absorbed_pct = 0.0
            price_absorbed_frac = 1.0
        else:
            same_sign_realized = max(0.0, math.copysign(1.0, total_impulse_pct) * realized_ret_pct)
            price_absorbed_mag = min(abs(total_impulse_pct), same_sign_realized)
            price_absorbed_pct = math.copysign(price_absorbed_mag, total_impulse_pct)
            price_absorbed_frac = price_absorbed_mag / abs(total_impulse_pct)

        # 2. Elapsed time decay since event publication
        time_decay_remaining = math.exp(-math.log(2.0) * max(0.0, elapsed_sec) / half_life_sec)
        if elapsed_sec >= h_sec:
            time_decay_remaining = 0.0

        unabsorbed_by_price_pct = total_impulse_pct - price_absorbed_pct
        residual_ret_delta_pct = unabsorbed_by_price_pct * time_decay_remaining
        effective_absorbed_frac = (
            1.0 - abs(residual_ret_delta_pct) / abs(total_impulse_pct)
            if abs(total_impulse_pct) >= 1e-9
            else 1.0
        )

        # Uncertainty propagation: parameter estimation variance adds to forecast variance
        extra_std_pct = abs(surprise_z) * beta_std_err * time_decay_remaining
        adj_std_pct = math.sqrt(base_std ** 2 + extra_std_pct ** 2)
        adj_ret_pct = base_ret + residual_ret_delta_pct

        # MR-05 Zero-Shock Invariance: anchor probit shift directly to `base_prob` so that
        # when residual_ret_delta_pct == 0 and extra_std_pct == 0, adj_prob == base_prob identically.
        if abs(residual_ret_delta_pct) < 1e-12 and abs(extra_std_pct) < 1e-12:
            adj_prob = base_prob
            delta_prob = 0.0
        else:
            clamped_base = min(0.995, max(0.005, base_prob))
            z_base = _norm_ppf(clamped_base)
            z_adj = (z_base * base_std + residual_ret_delta_pct) / max(adj_std_pct, 1e-6)
            adj_prob = min(0.995, max(0.005, _norm_cdf(z_adj)))
            delta_prob = adj_prob - base_prob

        # MR-05 Zero-Shock Invariance for price interval: anchor to baseline interval scaled by
        # realized price ratio, shifted by residual return, and widened only by incremental std.
        z_90 = 1.6448536
        price_ratio = obs_price_after / ref_price_before
        delta_std_pct = adj_std_pct - base_std
        adj_low = base_low * price_ratio * (1.0 + (residual_ret_delta_pct - z_90 * delta_std_pct) / 100.0)
        adj_high = base_high * price_ratio * (1.0 + (residual_ret_delta_pct + z_90 * delta_std_pct) / 100.0)
        if adj_low > adj_high:
            mid = 0.5 * (adj_low + adj_high)
            adj_low, adj_high = mid, mid

        horizon_results[h_key] = dict(
            horizon=h_key,
            horizon_seconds=h_sec,
            status='QUANTIFIED_RESIDUAL_ONLY',
            pre_event_baseline=dict(
                up_probability=round(base_prob, 6),
                expected_return_pct=round(base_ret, 6),
                return_std_pct=round(base_std, 6),
                price_interval_low=round(base_low, 4),
                price_interval_high=round(base_high, 4),
            ),
            total_calibrated_event_impulse_pct=round(total_impulse_pct, 6),
            already_priced_in_impact=dict(
                realized_return_since_event_pct=round(realized_ret_pct, 6),
                price_absorbed_impulse_pct=round(price_absorbed_pct, 6),
                price_absorbed_fraction=round(price_absorbed_frac, 6),
                time_decay_remaining_factor=round(time_decay_remaining, 6),
                effective_absorbed_fraction=round(effective_absorbed_frac, 6),
            ),
            residual_incremental_impact=dict(
                delta_up_probability=round(delta_prob, 6),
                delta_expected_return_pct=round(residual_ret_delta_pct, 6),
                delta_return_std_pct=round(adj_std_pct - base_std, 6),
                adjusted_up_probability=round(adj_prob, 6),
                adjusted_expected_return_pct=round(adj_ret_pct, 6),
                adjusted_return_std_pct=round(adj_std_pct, 6),
                adjusted_price_interval_low=round(max(0.01, adj_low), 4),
                adjusted_price_interval_high=round(max(0.01, adj_high), 4),
            ),
            reason='Residual incremental impact computed after subtracting K-line realized absorption and time decay',
        )

    return dict(
        schema=SCHEMA_VERSION,
        component_maturity=COMPONENT_MATURITY,
        enabled=True,
        status='QUANTIFIED_RESEARCH_ONLY' if oos_sufficient else 'INSUFFICIENT_EVIDENCE',
        instrument=inst,
        source_type=source_type,
        direct_kline_addition_forbidden=True,
        fixed_cross_market_beta_forbidden=True,
        event_metadata=dict(
            event_id=event.get('event_id'),
            category=event.get('category'),
            title=event.get('title'),
            first_published_at_utc=event.get('first_published_at_utc'),
            trusted_source=event.get('trusted_source'),
            information_reliability=event.get('information_reliability'),
            surprise_z_score=round(surprise_z, 6),
        ),
        post_event_market_reaction=dict(
            observation_asof_utc=reaction.get('observation_asof_utc'),
            elapsed_seconds_since_publish=round(elapsed_sec, 3),
            reference_price_before_event=round(ref_price_before, 4),
            current_price_at_observation=round(obs_price_after, 4),
            realized_return_since_event_pct=round(realized_ret_pct, 6),
        ),
        uncertainty_and_oos_validation=dict(
            status='SELF_REPORTED_CALIBRATION_NOT_INDEPENDENTLY_VERIFIED' if oos_sufficient else 'INSUFFICIENT_EVIDENCE',
            receipt_authentication='NOT_PERFORMED_IN_PURE_FUNCTION',
            oos_sample_count=sample_count,
            min_required_samples=max(MIN_OOS_SAMPLE_SIZE, min_samples),
            verified_out_of_sample=verified_oos,
            oos_brier_skill_delta=round(brier_delta, 6),
            oos_crps_improvement_pct=round(crps_delta, 6),
            calibrated_return_pct_per_surprise_z=round(beta_return_per_z, 6),
            calibrated_return_std_error_pct=round(beta_std_err, 6),
            impact_half_life_seconds=round(half_life_sec, 3),
        ),
        horizons=horizon_results,
        abstain_reasons=[] if oos_sufficient else ['INSUFFICIENT_EVIDENCE_OOS_VALIDATION_NOT_MET'],
        **SAFETY_GATES,
    )


def synthesize_internal_and_external_research(
    *,
    step04_regime_result,
    capital_flow_result,
    external_event_result,
    primary_horizon='3D',
):
    """Joint Research Synthesis Node (Section V Architecture).

    Conceptual Topology:
      [01 系统基础] -> [02 市场理解] -> [03 内部市场与策略研判 (Step04 Regime + Capability A Capital Flow)]
                                                     |
      [下方独立输入: 外部因素模块 (Capability B)] ------+--> [综合研判节点 (Joint Synthesis Node)]
                                                                     |
                                                                     v
                                           [04 方向、区间、LONG/SHORT/NEUTRAL/WAIT (Research Candidate)]

    Distinguishes the 4 required structural market scenarios without adding raw external news impact directly
    onto K-line predictions, while locking formal execution to WAIT / ABSTAIN / DENY.
    """
    cap_ok = isinstance(capital_flow_result, dict) and capital_flow_result.get('status') == 'COMPUTED_RESEARCH_ONLY'
    ext_ok = isinstance(external_event_result, dict) and external_event_result.get('status') in (
        'QUANTIFIED_RESEARCH_ONLY', 'INSUFFICIENT_EVIDENCE'
    )

    spot_state = capital_flow_result.get('SPOT_CONFIRMATION', {}).get('state') if cap_ok else 'UNAVAILABLE'
    poi_pattern = capital_flow_result.get('PRICE_OI_DIVERGENCE', {}).get('pattern') if cap_ok else 'UNAVAILABLE'
    price_ret = capital_flow_result.get('PRICE_OI_DIVERGENCE', {}).get('price_return_pct', 0.0) if cap_ok else 0.0
    ob_regime = capital_flow_result.get('ORDER_BOOK_LIQUIDITY', {}).get('regime') if cap_ok else 'UNAVAILABLE'
    squeeze_risk = capital_flow_result.get('LEVERAGE_SQUEEZE_RISK', {}).get('risk_level') if cap_ok else 'UNAVAILABLE'

    surprise_z = (
        external_event_result.get('event_metadata', {}).get('surprise_z_score', 0.0)
        if ext_ok else 0.0
    )
    realized_post_event = (
        external_event_result.get('post_event_market_reaction', {}).get('realized_return_since_event_pct', 0.0)
        if ext_ok else 0.0
    )
    h_info = (
        external_event_result.get('horizons', {}).get(primary_horizon, {})
        if ext_ok else {}
    )
    absorbed_frac = (
        h_info.get('already_priced_in_impact', {}).get('price_absorbed_fraction')
        if h_info.get('status') == 'QUANTIFIED_RESIDUAL_ONLY' else None
    )
    total_impulse = h_info.get('total_calibrated_event_impulse_pct') or 0.0
    residual_delta = (
        h_info.get('residual_incremental_impact', {}).get('delta_expected_return_pct', 0.0)
        if h_info else 0.0
    )

    # Evaluate the 4 required structural market scenarios (Section V)
    scenario_classifications = []

    # Scenario 1: 真实现货买盘推动的上涨 (SPOT_LED_GENUINE_ADVANCE)
    if (cap_ok and price_ret > 0.25 and spot_state == 'CONFIRMED_SPOT_BUY'
            and ob_regime in ('DEEP_LIQUID', 'NORMAL', 'ASYMMETRIC_BID_HEAVY')
            and squeeze_risk in ('LOW', 'MODERATE')):
        scenario_classifications.append('SPOT_LED_GENUINE_ADVANCE')

    # Scenario 2: 空头清算驱动的短时上涨 (SHORT_SQUEEZE_LIQUIDATION_SPIKE)
    if (cap_ok and price_ret > 0.25 and poi_pattern == 'PRICE_UP_OI_DOWN_SHORT_COVERING'
            and spot_state in ('PERP_ONLY_UNCONFIRMED', 'SPOT_PERP_DIVERGENCE', 'NEUTRAL')):
        scenario_classifications.append('SHORT_SQUEEZE_LIQUIDATION_SPIKE')

    # Scenario 3: 利好公布但BTC未跟涨的背离 (BULLISH_EVENT_BTC_LAGGING_DIVERGENCE)
    if (ext_ok and surprise_z >= 1.0 and total_impulse > 0.25
            and realized_post_event <= 0.05
            and spot_state in ('SPOT_PERP_DIVERGENCE', 'CONFIRMED_SPOT_SELL', 'PERP_ONLY_UNCONFIRMED', 'NEUTRAL')):
        scenario_classifications.append('BULLISH_EVENT_BTC_LAGGING_DIVERGENCE')

    # Scenario 4: 消息已兑现、资金承接不足的回落风险 (PRICED_IN_WEAK_ABSORPTION_PULLBACK_RISK)
    if (ext_ok and surprise_z >= 1.0 and absorbed_frac is not None and absorbed_frac >= 0.75
            and cap_ok and (spot_state in ('PERP_ONLY_UNCONFIRMED', 'SPOT_PERP_DIVERGENCE', 'CONFIRMED_SPOT_SELL')
                            or ob_regime == 'THIN_FRAGILE')):
        scenario_classifications.append('PRICED_IN_WEAK_ABSORPTION_PULLBACK_RISK')

    primary_scenario = scenario_classifications[0] if scenario_classifications else 'UNCLASSIFIED_OR_NEUTRAL'

    # Research candidate direction (strictly research-only; formal execution remains WAIT)
    if not cap_ok:
        research_candidate_direction = 'WAIT'
    elif 'PRICED_IN_WEAK_ABSORPTION_PULLBACK_RISK' in scenario_classifications:
        research_candidate_direction = 'WAIT'
    elif 'SHORT_SQUEEZE_LIQUIDATION_SPIKE' in scenario_classifications:
        research_candidate_direction = 'WAIT'
    elif 'BULLISH_EVENT_BTC_LAGGING_DIVERGENCE' in scenario_classifications:
        research_candidate_direction = 'WAIT'
    elif 'SPOT_LED_GENUINE_ADVANCE' in scenario_classifications and residual_delta >= -0.1:
        research_candidate_direction = 'LONG_RESEARCH_CANDIDATE_ONLY'
    else:
        research_candidate_direction = 'NEUTRAL_OR_WAIT'

    return dict(
        schema=SYNTHESIS_SCHEMA_VERSION,
        component_maturity=COMPONENT_MATURITY,
        conceptual_topology=dict(
            node_01_foundation='01 系统基础 (SQLite Bus v4 + Causal Receipts + Provenance Gates)',
            node_02_market_understanding='02 市场理解 (Step 02 Multi-Track K-Lines + Step 10-B WSS Observation)',
            node_03_internal_assessment='03 内部市场与策略研判 (Step 04 Regime Engine + Capability A Capital Flow Detector)',
            external_factor_input='下方独立输入：外部因素模块 (Step 03 Macro/Events + Capability B Incremental Quantifier)',
            joint_synthesis_node='综合研判节点 (03 内部判断 + 外部因素独立汇聚，禁止把外部新闻影响直接加到 K 线预测上)',
            node_04_output='04 方向、区间、LONG/SHORT/NEUTRAL/WAIT（当前正式门禁锁定 WAIT / ABSTAIN / DENY）',
        ),
        direct_kline_addition_forbidden=True,
        step04_gate_status=step04_regime_result.get('gate_status') if isinstance(step04_regime_result, dict) else 'BLOCKED',
        internal_capital_flow_status=capital_flow_result.get('status') if isinstance(capital_flow_result, dict) else 'ABSTAIN',
        external_event_status=external_event_result.get('status') if isinstance(external_event_result, dict) else 'ABSTAIN',
        primary_scenario=primary_scenario,
        detected_scenarios=scenario_classifications,
        research_candidate_direction=research_candidate_direction,
        research_price_interval=(
            dict(
                horizon=primary_horizon,
                low=h_info['residual_incremental_impact']['adjusted_price_interval_low'],
                high=h_info['residual_incremental_impact']['adjusted_price_interval_high'],
            )
            if h_info and 'residual_incremental_impact' in h_info else None
        ),
        formal_output_direction='WAIT',
        validation_disclaimer=(
            'CAPABILITY_TARGET_REQUIRES_HISTORICAL_AND_FORWARD_PIT_VALIDATION_NOT_CLAIMED_AS_PROVEN_EDGE'
        ),
        **SAFETY_GATES,
    )


def get_twelve_step_ownership_and_maturity_matrix():
    """Return the explicit mapping of Capabilities A & B onto the 12-Step architecture and their validation maturity."""
    return dict(
        schema='MILLENNIUM_SHIELD_V1_CAPABILITY_OWNERSHIP_AND_MATURITY_MATRIX_V1',
        capabilities=[
            dict(
                capability_id='PLAN_B_STEP02_TO_STEP04_SIX_TRACK_PIPELINE',
                name='Step 02 → Step 04 最新真实六轨 K 线采集、HTTP Date 认证与状态计算管道',
                step_ownership=dict(
                    data_collection='Step 02 (crypto_warmup.py / crypto_collector.py / Bus v4)',
                    feature_and_regime='Step 04 (step04_adapter.py / aegis_w3_regime.py)',
                    workbench_exposure='V1 Assembly (historical_regime.py / adapter.py / app.py)',
                ),
                implementation_state='PRODUCTION_READY_CODE_AND_OFFLINE_VERIFIED',
                real_data_validation_state=(
                    'STEP02_20261115_ARCHIVE_99_BARS_REAL_VERIFIED; '
                    'PLAN_B_152_BAR_BATCH_AUTHORIZED_BUT_BLOCKED_BY_CONTAINER_DNS_GAIERROR'
                ),
                next_real_data_requirements=(
                    '在具备公网 DNS 与 HTTPS 访问 www.okx.com:443 权限的合规宿主机执行已授权的 6 次只读 GET '
                    '(limit=300, cursor=None, <= 4 MiB)，落盘 >= 152 根闭合 K 线并产出真实 Step 04 Sidecar state_id。'
                ),
            ),
            dict(
                capability_id='CAPABILITY_A_INTERNAL_CAPITAL_FLOW_DETECTOR',
                name='新增正式功能 A：BTC/ETH 内部大资金行为侦测 (capital_flow_detector.py)',
                step_ownership=dict(
                    data_collection='Step 02 (负责现货与永续主动买卖成交、CVD、带单位 OI、资金费率、订单簿深度与已验证实际强平数据采集)',
                    feature_computation='Step 04 (development/regime/capital_flow_detector.py 独立可关闭纯函数特征组件)',
                    validation_and_decision='Step 05–06 (样本外增量校准与综合研判节点输入，严禁塞入宏观外部事件模块)',
                ),
                implementation_state='RESEARCH_INTERFACE_PURE_FUNCTION_AND_OFFLINE_CONTRACT_TESTED',
                real_data_validation_state='NOT_YET_VALIDATED_ON_REAL_HISTORICAL_OR_FORWARD_DATA',
                next_real_data_requirements=(
                    '需在 Step 02 扩展并经老师单独授权采集：(1) BTC-USDT / ETH-USDT 现货与永续逐笔或聚合主动买卖成交 (CVD)；'
                    '(2) 明确标注单位 (CONTRACTS/BASE_COIN/USD_NOTIONAL) 的对齐窗口 OI 历史；(3) 订单簿 L2 深度与冲击快照；'
                    '(4) 交易所公开实际强平订单流（严禁使用未验证的清算热力图估算区替代）。'
                ),
            ),
            dict(
                capability_id='CAPABILITY_B_EXTERNAL_EVENT_INCREMENTAL_QUANTIFIER',
                name='新增正式功能 B：重大外部事件对 BTC/ETH 价格预测增量影响量化 (external_event_quantifier.py)',
                step_ownership=dict(
                    data_collection='Step 03 (负责美股/半导体、美债/美元/流动性、FOMC/CPI/PCE/就业、重大突发事件及交易时段因果收据)',
                    incremental_validation='Step 05 (development/forecast/external_event_quantifier.py 评估已消化影响与剩余增量影响)',
                    joint_decision='Step 06 (synthesize_internal_and_external_research 内外部综合研判节点 -> 04 方向/区间/WAIT)',
                ),
                implementation_state='RESEARCH_INTERFACE_PURE_FUNCTION_AND_OFFLINE_CONTRACT_TESTED',
                real_data_validation_state='NOT_YET_VALIDATED_ON_REAL_HISTORICAL_OR_FORWARD_DATA',
                next_real_data_requirements=(
                    '需在 Step 03 建立具备严格 first_published_at_utc 因果收据的事件库（>= 30 个同类别历史样本）并在 Step 05 '
                    '完成样本外 Brier / CRPS 增量显著性检验；在此之前系统保持 INSUFFICIENT_EVIDENCE 与 0 幅度修正。'
                ),
            ),
        ],
        **SAFETY_GATES,
    )


def get_five_external_factor_categories_contract():
    """Return the complete 5-category external factor contract required by the 12-Step Master Architecture.

    External factor analysis MUST NEVER be reduced to only CPI/PCE/FOMC. All 5 categories remain
    mandatory architectural inputs to the External Factor Analysis Layer (`外部因素分析层`).
    """
    return dict(
        schema='MILLENNIUM_SHIELD_FIVE_EXTERNAL_FACTOR_CATEGORIES_CONTRACT_V1',
        macro_only_reduction_forbidden=True,
        categories=list(CANONICAL_FIVE_EXTERNAL_FACTOR_CATEGORIES),
        valid_category_codes=list(VALID_EVENT_CATEGORIES),
    )


def get_20261123_liquidation_incident_risk_defense_acceptance_matrix():
    """Return the supplementary engineering acceptance criteria derived from the 2026-11-23 user forced-liquidation incident.

    Maps every root-cause lesson from the 2026-11-23 incident onto the 4 Acts / 12 Steps + External Factor Layer.
    """
    return dict(
        schema='MS_20261123_FORCED_LIQUIDATION_INCIDENT_RISK_DEFENSE_ACCEPTANCE_V1',
        incident_date='2026-11-23',
        architecture_backbone=(
            '01 系统底座（Step01–03） -> 02 市场理解（Step04–05） -> 03 策略与生存（Step06–09） '
            '+ 外部因素分析层 -> 综合研判 -> 04 最终涨跌研判与多空决策（Step10–12）'
        ),
        mandatory_principles=[
            dict(
                rule_id='RULE_01_UNANNOUNCED_NOT_EQUAL_FALSIFIED',
                principle='未官宣 ≠ 已证伪',
                requirement='官方渠道尚未发布公告或登记文件时，严禁将高影响突发事件判定为“已证伪/子虚乌有/市场安全”，必须标记为 UNCONFIRMED_HIGH_IMPACT_PENDING_VERIFICATION。',
                mapped_steps=['Step 03 (外部事件采集与真实性分级)', '外部因素分析层', '综合研判'],
            ),
            dict(
                rule_id='RULE_02_SEPARATE_FACT_VERIFICATION_FROM_RISK_DEFENSE',
                principle='事实核验与风险防御必须分离',
                requirement='在预测修正上对未证实传闻保持 ABSTAIN（不盲目加减涨跌点位），但在风险防御层（Step 07 生存边界 / Step 09 五动作 / Step 10 哨兵预警）必须立即触发高波动风险收缩或减仓防御提醒，禁止因事实待核实而放弃防御。',
                mapped_steps=['Step 05 (预测修正门禁)', 'Step 07 (生存边界)', 'Step 09 (五动作沙盘)', 'Step 10 (实时哨兵)'],
            ),
            dict(
                rule_id='RULE_03_UNCONFIRMED_HIGH_IMPACT_EVENT_CANNOT_BE_IGNORED',
                principle='高影响未证实事件不得直接按无事发生忽略',
                requirement='当高影响突发事件（如大型机构异常清算、主权/监管突发动作、核心流动性抽离）伴随盘面价格/成交量/OI 异动时，即使一级官方信源尚未确认，也必须进入风险警戒状态。',
                mapped_steps=['Step 02/04 (功能A 内部大资金异动)', 'Step 03/05 (功能B 外部事件)', '综合研判'],
            ),
            dict(
                rule_id='RULE_04_SAME_SOURCE_MULTI_AI_NOT_INDEPENDENT_EVIDENCE',
                principle='两个AI引用同一来源 ≠ 独立证据',
                requirement='多模型或多Agent交叉核验必须溯源至底层独立一级原始收据（Primary Receipt SHA256 / 独立官方域），同源转述或相互引用计为单一证据源（independent_source_count=1）。',
                mapped_steps=['Step 01 (因果收据审计)', 'Step 03 (外部信源溯源)', 'Step 12 (指挥台审计与归因)'],
            ),
            dict(
                rule_id='RULE_05_DIRECTION_ABSTAIN_NOT_EQUAL_RISK_SAFE',
                principle='方向预测 ABSTAIN ≠ 风险安全',
                requirement='Step 05 方向预测输出 ABSTAIN 或 Step 06 输出 WAIT 仅代表“无统计显著开仓优势”，绝不代表当前持仓无强平风险；禁止把 ABSTAIN/WAIT 渲染或解读为“可以安心扛单/无需防守”。',
                mapped_steps=['Step 05 (概率预测)', 'Step 06 (方向路由)', 'Step 07–09 (存量仓位风控)', 'V1 统一工作台'],
            ),
            dict(
                rule_id='RULE_06_LOST_DATA_SOURCE_MUST_BE_BLIND_NEVER_SAFE',
                principle='失去数据源必须显示 BLIND，不得静默当作安全',
                requirement='当行情连接中断、超过 TTL、DNS 阻断或未获授权时，系统健康态必须硬切换并醒目显示为 BLIND / BLOCKED，严禁静默维持旧的 FRESH 或输出安全提示。',
                mapped_steps=['Step 02 (历史K线管道)', 'Step 10-B (WSS实时观测网关)', 'V1 统一工作台'],
            ),
            dict(
                rule_id='RULE_07_NO_EXACT_LIQUIDATION_SAFETY_WITHOUT_POSITION_AND_LIQ_PRICE',
                principle='未拿到用户真实仓位与强平价前，不得给出精确爆仓风险结论',
                requirement='在未接入经验证的真实账户持仓、保证金率、维持保证金与交易所实际强平价（ACTUAL_LIQUIDATION_PRICE=UNAVAILABLE）前，严禁向用户宣称“距离强平安全/不会爆仓”。',
                mapped_steps=['Step 08 (净权益与成本账本)', 'Step 09 (五动作沙盘)', 'V1 统一工作台'],
            ),
        ],
        **SAFETY_GATES,
    )
