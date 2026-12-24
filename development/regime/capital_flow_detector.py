"""Formal Capability A: BTC/ETH Internal Large-Capital Behavior Detection (Step 02 -> Step 04 -> Step 05/06).

Architectural Ownership & Scope:
- Step 02 (Raw Market Data Layer): Responsible for raw data ingestion & receipt authentication of spot/perp
  active buy/sell trades, volume/CVD, open interest (OI) with explicit units, funding rate changes,
  order book depth/spread/impact, and verified actual forced liquidation records.
- Step 04 (This Module: Internal Capital Behavior Feature Engine): Pure-function computation of internal
  capital flow and microstructure features. Strictly isolated from macro/external events (Step 03/05).
  Independent and toggleable (`enabled=True/False`).
- Step 05-06 (Downstream Validation & Decision Layer): Out-of-sample calibration, incremental edge verification,
  and integration with external event adjustments in the joint research synthesis node.

Hard Engineering Rules (Section III Requirements 1-6):
1. Verifiable Data Only: Never guess or fabricate hidden positions of a specific whale or market maker.
2. Evidence Type Separation: Strictly distinguish actual executed trades (`EXECUTED_TRADES`), resting order-book
   quotes (`RESTING_ORDER_BOOK`), unverified estimated liquidation zones (`ESTIMATED_LIQUIDATION_ZONE_UNVERIFIED`
   — rejected as actual liquidation evidence), and verified forced liquidations (`VERIFIED_FORCE_LIQUIDATION`).
3. Spot vs. Perpetual Separation: Explicitly distinguish `SPOT` (`BTC-USDT`, `ETH-USDT`) and `PERPETUAL_SWAP`
   (`BTC-USDT-SWAP`, `ETH-USDT-SWAP`), preserving measurement units and time windows.
4. No Standalone Price+OI Intent Claims: OI and price changes are evaluated ONLY as combined evidence together
   with spot CVD, funding rate shifts, and verified liquidations; never used alone to assert dealer intent.
5. Fail-Closed Abstention: When required data is missing, stale (exceeds TTL or future-dated relative to `asof_utc`),
   unit-inconsistent, or from an untrusted/synthetic source, return `UNAVAILABLE` / `ABSTAIN` with explicit
   `ABSTAIN_REASON` codes; never impute or fabricate numbers.
6. Offline Pure-Function Contract: Makes zero external network or API requests.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

SCHEMA_VERSION = 'STEP04_INTERNAL_CAPITAL_FLOW_DETECTOR_V1'
COMPONENT_MATURITY = 'RESEARCH_INTERFACE_AND_OFFLINE_CONTRACT_ONLY_PENDING_REAL_DATA_VALIDATION'

SUPPORTED_PERP_INSTRUMENTS = ('BTC-USDT-SWAP', 'ETH-USDT-SWAP')
PAIRED_SPOT_INSTRUMENTS = {
    'BTC-USDT-SWAP': 'BTC-USDT',
    'ETH-USDT-SWAP': 'ETH-USDT',
}
VALID_FLOW_UNITS = ('BASE_COIN', 'USD_NOTIONAL')
VALID_OI_UNITS = ('CONTRACTS', 'BASE_COIN', 'USD_NOTIONAL')
TRUSTED_REAL_SOURCE_TYPES = ('REAL_OBSERVED_UNVERIFIED', 'RESEARCH_IMPORT_UNVERIFIED')

REQUIRED_OUTPUT_KEYS = (
    'LEVERAGE_SQUEEZE_RISK',
    'SPOT_CONFIRMATION',
    'ORDER_BOOK_LIQUIDITY',
    'PRICE_OI_DIVERGENCE',
    'TREND_CONTINUATION_EVIDENCE',
    'DATA_QUALITY',
    'ABSTAIN_REASON',
)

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


def _unavailable_outputs(abstain_reasons, data_quality):
    reason_str = ', '.join(abstain_reasons) if abstain_reasons else 'ABSTAIN_UNSPECIFIED'
    return dict(
        LEVERAGE_SQUEEZE_RISK=dict(
            status='ABSTAIN',
            risk_level='UNAVAILABLE',
            direction_at_risk='UNAVAILABLE',
            score=None,
            supporting_metrics=None,
            reason=reason_str,
        ),
        SPOT_CONFIRMATION=dict(
            status='ABSTAIN',
            state='UNAVAILABLE',
            spot_cvd_ratio=None,
            perp_cvd_ratio=None,
            spot_to_perp_volume_ratio=None,
            reason=reason_str,
        ),
        ORDER_BOOK_LIQUIDITY=dict(
            status='ABSTAIN',
            regime='UNAVAILABLE',
            evidence_kind='RESTING_ORDER_BOOK',
            spread_bps=None,
            buy_impact_bps=None,
            sell_impact_bps=None,
            depth_imbalance=None,
            reason=reason_str,
        ),
        PRICE_OI_DIVERGENCE=dict(
            status='ABSTAIN',
            pattern='UNAVAILABLE',
            price_return_pct=None,
            oi_change_pct=None,
            oi_unit=None,
            standalone_intent_claim_forbidden=True,
            combined_context=None,
            reason=reason_str,
        ),
        TREND_CONTINUATION_EVIDENCE=dict(
            status='ABSTAIN',
            classification='UNAVAILABLE',
            evidence_components=None,
            reason=reason_str,
        ),
        DATA_QUALITY=data_quality,
        ABSTAIN_REASON=list(abstain_reasons),
    )


def evaluate_internal_capital_flow(payload, *, enabled=True, allow_synthetic_for_test=False):
    """Evaluate BTC/ETH internal large-capital behavior features from verifiable multi-leg market evidence.

    Parameters
    ----------
    payload : dict
        Input bundle containing `instrument`, `asof_utc`, `window_seconds`, `max_staleness_seconds`,
        `source_type`, and sub-records `spot_flow`, `perp_flow`, `open_interest`, `funding_rate`,
        `order_book`, and optional `liquidations`.
    enabled : bool
        Independent toggle for this research component. When `False`, returns clean `DISABLED` / `ABSTAIN`
        without affecting Step 04 regime calculation.
    allow_synthetic_for_test : bool
        Must be `False` in real evaluation mode so `SYNTHETIC_REPLAY` is strictly rejected.
    """
    if not enabled:
        abstain = ['COMPONENT_DISABLED']
        dq = dict(
            status='DISABLED',
            completeness_ratio=0.0,
            missing_inputs=[],
            stale_inputs=[],
            rejected_unverified_liquidation_estimates=False,
            unit_consistency_verified=False,
            window_alignment_verified=False,
        )
        out = _unavailable_outputs(abstain, dq)
        return dict(
            schema=SCHEMA_VERSION,
            component_maturity=COMPONENT_MATURITY,
            enabled=False,
            status='DISABLED_ABSTAIN',
            instrument=payload.get('instrument') if isinstance(payload, dict) else None,
            asof_utc=payload.get('asof_utc') if isinstance(payload, dict) else None,
            **out,
            **SAFETY_GATES,
        )

    if not isinstance(payload, dict):
        abstain = ['INVALID_PAYLOAD_TYPE']
        dq = dict(
            status='UNAVAILABLE',
            completeness_ratio=0.0,
            missing_inputs=['ALL'],
            stale_inputs=[],
            rejected_unverified_liquidation_estimates=False,
            unit_consistency_verified=False,
            window_alignment_verified=False,
        )
        out = _unavailable_outputs(abstain, dq)
        return dict(
            schema=SCHEMA_VERSION,
            component_maturity=COMPONENT_MATURITY,
            enabled=True,
            status='ABSTAIN',
            instrument=None,
            asof_utc=None,
            **out,
            **SAFETY_GATES,
        )

    abstain_reasons = []
    missing_inputs = []
    stale_inputs = []
    rejected_liq_estimate = False

    inst = payload.get('instrument')
    if inst not in SUPPORTED_PERP_INSTRUMENTS:
        abstain_reasons.append('UNSUPPORTED_INSTRUMENT')
    expected_spot = PAIRED_SPOT_INSTRUMENTS.get(inst)

    try:
        asof_dt = _parse_utc(payload.get('asof_utc'))
    except ValueError:
        asof_dt = None
        abstain_reasons.append('INVALID_OR_MISSING_ASOF_UTC')

    window_sec = payload.get('window_seconds')
    if not isinstance(window_sec, int) or window_sec <= 0:
        abstain_reasons.append('INVALID_WINDOW_SECONDS')

    max_staleness_sec = payload.get('max_staleness_seconds', 300)
    if not isinstance(max_staleness_sec, (int, float)) or max_staleness_sec <= 0:
        abstain_reasons.append('INVALID_MAX_STALENESS_SECONDS')

    source_type = payload.get('source_type')
    if source_type == 'SYNTHETIC_REPLAY' and not allow_synthetic_for_test:
        abstain_reasons.append('UNTRUSTED_SOURCE_SYNTHETIC_REJECTED')
    elif source_type not in TRUSTED_REAL_SOURCE_TYPES and not (
        allow_synthetic_for_test and source_type == 'SYNTHETIC_REPLAY'
    ):
        abstain_reasons.append('UNTRUSTED_OR_UNKNOWN_SOURCE_TYPE')

    required_sections = ('spot_flow', 'perp_flow', 'open_interest', 'funding_rate', 'order_book')
    present_count = 0
    for sec in required_sections:
        if isinstance(payload.get(sec), dict):
            present_count += 1
        else:
            missing_inputs.append(sec)
            abstain_reasons.append(f'MISSING_REQUIRED_INPUT:{sec.upper()}')

    completeness_ratio = round(present_count / len(required_sections), 4)

    # Check liquidations provenance if provided
    liq_raw = payload.get('liquidations')
    verified_liq = None
    if liq_raw is not None:
        if not isinstance(liq_raw, dict):
            abstain_reasons.append('INVALID_LIQUIDATIONS_RECORD')
        else:
            ev_kind = liq_raw.get('evidence_kind')
            if ev_kind == 'ESTIMATED_LIQUIDATION_ZONE_UNVERIFIED':
                rejected_liq_estimate = True
                # Estimated liquidation heatmaps/zones are rejected as actual liquidation evidence
            elif ev_kind == 'RESTING_ORDER_BOOK':
                rejected_liq_estimate = True
                abstain_reasons.append('ORDER_BOOK_CANNOT_MASQUERADE_AS_LIQUIDATION')
            elif ev_kind == 'VERIFIED_FORCE_LIQUIDATION':
                try:
                    liq_dt = _parse_utc(liq_raw.get('last_event_utc'))
                    if asof_dt is not None:
                        age = (asof_dt - liq_dt).total_seconds()
                        if age < 0:
                            stale_inputs.append('liquidations:FUTURE_EVENT')
                            abstain_reasons.append('FUTURE_TIMESTAMP_IN_LIQUIDATIONS')
                        elif age > max_staleness_sec:
                            stale_inputs.append('liquidations:STALE')
                            abstain_reasons.append('STALE_INPUT_EXCEEDS_TTL:LIQUIDATIONS')
                    if liq_raw.get('window_seconds') != window_sec:
                        abstain_reasons.append('LIQUIDATION_WINDOW_MISMATCH')
                    long_liq = _dec(liq_raw.get('long_liquidated_usd'), non_negative=True)
                    short_liq = _dec(liq_raw.get('short_liquidated_usd'), non_negative=True)
                    if not liq_raw.get('trusted_source'):
                        abstain_reasons.append('LIQUIDATION_TRUSTED_SOURCE_MISSING')
                    else:
                        verified_liq = dict(
                            long_liquidated_usd=float(long_liq),
                            short_liquidated_usd=float(short_liq),
                            total_liquidated_usd=float(long_liq + short_liq),
                            trusted_source=str(liq_raw['trusted_source']),
                        )
                except ValueError as exc:
                    abstain_reasons.append(f'INVALID_LIQUIDATION_FIELDS:{exc}')
            else:
                abstain_reasons.append('UNKNOWN_LIQUIDATION_EVIDENCE_KIND')

    unit_consistency_ok = True
    window_alignment_ok = True

    spot = payload.get('spot_flow') if isinstance(payload.get('spot_flow'), dict) else None
    perp = payload.get('perp_flow') if isinstance(payload.get('perp_flow'), dict) else None
    oi = payload.get('open_interest') if isinstance(payload.get('open_interest'), dict) else None
    funding = payload.get('funding_rate') if isinstance(payload.get('funding_rate'), dict) else None
    ob = payload.get('order_book') if isinstance(payload.get('order_book'), dict) else None

    # Validate timestamp freshness, market type, evidence kind, units, and windows
    def _check_clock(section_name, ts_val):
        if asof_dt is None:
            return
        try:
            dt = _parse_utc(ts_val)
        except ValueError:
            stale_inputs.append(f'{section_name}:INVALID_UTC')
            abstain_reasons.append(f'INVALID_TIMESTAMP:{section_name.upper()}')
            return
        age = (asof_dt - dt).total_seconds()
        if age < 0:
            stale_inputs.append(f'{section_name}:FUTURE_EVENT')
            abstain_reasons.append(f'CAUSAL_VIOLATION_FUTURE_DATA:{section_name.upper()}')
        elif age > max_staleness_sec:
            stale_inputs.append(f'{section_name}:STALE_{int(age)}S')
            abstain_reasons.append(f'STALE_INPUT_EXCEEDS_TTL:{section_name.upper()}')

    if spot is not None:
        _check_clock('spot_flow', spot.get('last_event_utc'))
        if spot.get('market_type') != 'SPOT' or spot.get('instrument') != expected_spot:
            abstain_reasons.append('SPOT_FLOW_MARKET_OR_INSTRUMENT_MISMATCH')
        if spot.get('evidence_kind') != 'EXECUTED_TRADES':
            abstain_reasons.append('SPOT_FLOW_MUST_BE_EXECUTED_TRADES')
        if spot.get('unit') not in VALID_FLOW_UNITS:
            unit_consistency_ok = False
            abstain_reasons.append('INVALID_SPOT_FLOW_UNIT')
        if spot.get('window_seconds') != window_sec:
            window_alignment_ok = False
            abstain_reasons.append('SPOT_FLOW_WINDOW_MISMATCH')

    if perp is not None:
        _check_clock('perp_flow', perp.get('last_event_utc'))
        if perp.get('market_type') != 'PERPETUAL_SWAP' or perp.get('instrument') != inst:
            abstain_reasons.append('PERP_FLOW_MARKET_OR_INSTRUMENT_MISMATCH')
        if perp.get('evidence_kind') != 'EXECUTED_TRADES':
            abstain_reasons.append('PERP_FLOW_MUST_BE_EXECUTED_TRADES')
        if perp.get('unit') not in VALID_FLOW_UNITS:
            unit_consistency_ok = False
            abstain_reasons.append('INVALID_PERP_FLOW_UNIT')
        if spot is not None and spot.get('unit') != perp.get('unit'):
            unit_consistency_ok = False
            abstain_reasons.append('SPOT_PERP_FLOW_UNIT_MISMATCH')
        if perp.get('window_seconds') != window_sec:
            window_alignment_ok = False
            abstain_reasons.append('PERP_FLOW_WINDOW_MISMATCH')

    if oi is not None:
        _check_clock('open_interest', oi.get('last_event_utc'))
        if oi.get('unit') not in VALID_OI_UNITS:
            unit_consistency_ok = False
            abstain_reasons.append('INVALID_OR_MISSING_OI_UNIT')
        if oi.get('window_seconds') != window_sec:
            window_alignment_ok = False
            abstain_reasons.append('OI_WINDOW_MISMATCH')

    if funding is not None:
        _check_clock('funding_rate', funding.get('last_event_utc'))
        if funding.get('unit') != 'RATE_FRACTION':
            unit_consistency_ok = False
            abstain_reasons.append('INVALID_FUNDING_RATE_UNIT')

    if ob is not None:
        _check_clock('order_book', ob.get('snapshot_utc'))
        if ob.get('evidence_kind') != 'RESTING_ORDER_BOOK':
            abstain_reasons.append('ORDER_BOOK_EVIDENCE_KIND_MUST_BE_RESTING_ORDER_BOOK')

    # Parse numeric values if no structural/clock abstentions so far
    if not abstain_reasons:
        try:
            s_buy = _dec(spot.get('active_buy_volume'), non_negative=True)
            s_sell = _dec(spot.get('active_sell_volume'), non_negative=True)
            s_tot = s_buy + s_sell
            if s_tot <= 0:
                raise ValueError('ZERO_SPOT_VOLUME')
            s_cvd = s_buy - s_sell
            s_open = _dec(spot.get('price_open'), positive=True)
            s_close = _dec(spot.get('price_close'), positive=True)

            p_buy = _dec(perp.get('active_buy_volume'), non_negative=True)
            p_sell = _dec(perp.get('active_sell_volume'), non_negative=True)
            p_tot = p_buy + p_sell
            if p_tot <= 0:
                raise ValueError('ZERO_PERP_VOLUME')
            p_cvd = p_buy - p_sell
            p_open = _dec(perp.get('price_open'), positive=True)
            p_close = _dec(perp.get('price_close'), positive=True)

            oi_start = _dec(oi.get('oi_start'), positive=True)
            oi_end = _dec(oi.get('oi_end'), positive=True)
            oi_unit = oi['unit']

            f_start = _dec(funding.get('funding_rate_start'))
            f_end = _dec(funding.get('funding_rate_end'))
            f_delta = f_end - f_start

            bid_depth = _dec(ob.get('bid_depth_usd'), positive=True)
            ask_depth = _dec(ob.get('ask_depth_usd'), positive=True)
            spread_bps = _dec(ob.get('spread_bps'), non_negative=True)
            buy_imp_bps = _dec(ob.get('buy_impact_bps'), non_negative=True)
            sell_imp_bps = _dec(ob.get('sell_impact_bps'), non_negative=True)
            ref_notional = _dec(ob.get('reference_notional_usd'), positive=True)
        except ValueError as exc:
            abstain_reasons.append(f'NUMERIC_DOMAIN_ERROR:{exc}')

    if abstain_reasons:
        dq_status = (
            'UNTRUSTED_OR_SYNTHETIC'
            if any('UNTRUSTED' in r for r in abstain_reasons)
            else ('STALE' if stale_inputs else 'UNAVAILABLE')
        )
        dq = dict(
            status=dq_status,
            completeness_ratio=completeness_ratio,
            missing_inputs=missing_inputs,
            stale_inputs=stale_inputs,
            rejected_unverified_liquidation_estimates=rejected_liq_estimate,
            unit_consistency_verified=unit_consistency_ok,
            window_alignment_verified=window_alignment_ok,
        )
        out = _unavailable_outputs(abstain_reasons, dq)
        return dict(
            schema=SCHEMA_VERSION,
            component_maturity=COMPONENT_MATURITY,
            enabled=True,
            status='ABSTAIN',
            instrument=inst,
            asof_utc=payload.get('asof_utc'),
            **out,
            **SAFETY_GATES,
        )

    # Pure-function deterministic feature calculations
    spot_cvd_ratio = float(s_cvd / s_tot)
    perp_cvd_ratio = float(p_cvd / p_tot)
    spot_to_perp_vol_ratio = float(s_tot / p_tot)
    price_ret_pct = float((p_close - p_open) / p_open * Decimal('100'))
    spot_ret_pct = float((s_close - s_open) / s_open * Decimal('100'))
    oi_chg_pct = float((oi_end - oi_start) / oi_start * Decimal('100'))
    funding_end_bps = float(f_end * Decimal('10000'))
    funding_delta_bps = float(f_delta * Decimal('10000'))

    # 1. SPOT_CONFIRMATION
    if spot_cvd_ratio >= 0.12 and spot_to_perp_vol_ratio >= 0.25 and price_ret_pct > 0:
        spot_state = 'CONFIRMED_SPOT_BUY'
        spot_reason = 'Spot active buy CVD and spot/perp volume share confirm upward price displacement'
    elif spot_cvd_ratio <= -0.12 and spot_to_perp_vol_ratio >= 0.25 and price_ret_pct < 0:
        spot_state = 'CONFIRMED_SPOT_SELL'
        spot_reason = 'Spot active sell CVD and spot/perp volume share confirm downward price displacement'
    elif (price_ret_pct > 0.2 and spot_cvd_ratio < -0.05) or (price_ret_pct < -0.2 and spot_cvd_ratio > 0.05):
        spot_state = 'SPOT_PERP_DIVERGENCE'
        spot_reason = 'Spot CVD direction diverges from perpetual price displacement'
    elif abs(perp_cvd_ratio) >= 0.12 and (abs(spot_cvd_ratio) < 0.08 or spot_to_perp_vol_ratio < 0.20):
        spot_state = 'PERP_ONLY_UNCONFIRMED'
        spot_reason = 'Displacement is driven by perpetual flow without sufficient spot active participation'
    else:
        spot_state = 'NEUTRAL'
        spot_reason = 'Spot and perpetual active flows are balanced within neutral bands'

    spot_confirmation = dict(
        status='COMPUTED',
        state=spot_state,
        spot_instrument=expected_spot,
        perp_instrument=inst,
        flow_unit=spot['unit'],
        window_seconds=window_sec,
        spot_cvd=float(s_cvd),
        perp_cvd=float(p_cvd),
        spot_cvd_ratio=round(spot_cvd_ratio, 6),
        perp_cvd_ratio=round(perp_cvd_ratio, 6),
        spot_to_perp_volume_ratio=round(spot_to_perp_vol_ratio, 6),
        spot_return_pct=round(spot_ret_pct, 6),
        reason=spot_reason,
    )

    # 2. ORDER_BOOK_LIQUIDITY (strictly tagged as RESTING_ORDER_BOOK)
    total_depth = bid_depth + ask_depth
    depth_imbalance = float((bid_depth - ask_depth) / total_depth)
    max_impact_bps = float(max(buy_imp_bps, sell_imp_bps))
    spread_bps_f = float(spread_bps)
    if spread_bps_f <= 2.0 and max_impact_bps <= 8.0:
        ob_regime = 'DEEP_LIQUID'
        ob_reason = 'Tight spread and low price impact across reference notional'
    elif spread_bps_f >= 8.0 or max_impact_bps >= 25.0:
        ob_regime = 'THIN_FRAGILE'
        ob_reason = 'Elevated spread or price impact indicates fragile resting order book liquidity'
    elif depth_imbalance <= -0.25:
        ob_regime = 'ASYMMETRIC_ASK_HEAVY'
        ob_reason = 'Resting ask depth exceeds bid depth significantly (resting quotes only, not executed trades)'
    elif depth_imbalance >= 0.25:
        ob_regime = 'ASYMMETRIC_BID_HEAVY'
        ob_reason = 'Resting bid depth exceeds ask depth significantly (resting quotes only, not executed trades)'
    else:
        ob_regime = 'NORMAL'
        ob_reason = 'Order book depth and price impact within standard operating range'

    order_book_liquidity = dict(
        status='COMPUTED',
        regime=ob_regime,
        evidence_kind='RESTING_ORDER_BOOK',
        reference_notional_usd=float(ref_notional),
        bid_depth_usd=float(bid_depth),
        ask_depth_usd=float(ask_depth),
        spread_bps=round(spread_bps_f, 4),
        buy_impact_bps=round(float(buy_imp_bps), 4),
        sell_impact_bps=round(float(sell_imp_bps), 4),
        depth_imbalance=round(depth_imbalance, 6),
        reason=ob_reason,
    )

    # 3. PRICE_OI_DIVERGENCE (combined with spot CVD, funding, and verified liquidations; never standalone dealer intent)
    if price_ret_pct >= 0.25 and oi_chg_pct <= -1.0:
        poi_pattern = 'PRICE_UP_OI_DOWN_SHORT_COVERING'
        poi_reason = 'Price rose while Open Interest contracted, consistent with short covering / position closure rather than new leveraged expansion'
    elif price_ret_pct >= 0.25 and oi_chg_pct >= 1.0:
        poi_pattern = 'PRICE_UP_OI_UP_LEVERAGED_EXPANSION'
        poi_reason = 'Price and Open Interest expanded together; must be cross-checked with spot CVD and funding to distinguish organic trend from crowded longs'
    elif price_ret_pct <= -0.25 and oi_chg_pct >= 1.0:
        poi_pattern = 'PRICE_DOWN_OI_UP_SHORT_BUILDUP'
        poi_reason = 'Price fell while Open Interest expanded, indicating new short/hedge positioning entering during decline'
    elif price_ret_pct <= -0.25 and oi_chg_pct <= -1.0:
        poi_pattern = 'PRICE_DOWN_OI_DOWN_LONG_DELEVERAGING'
        poi_reason = 'Price and Open Interest contracted together, consistent with long deleveraging / liquidation flush'
    else:
        poi_pattern = 'FLAT_OR_NO_DIVERGENCE'
        poi_reason = 'Price and Open Interest changes are within neutral threshold'

    price_oi_divergence = dict(
        status='COMPUTED',
        pattern=poi_pattern,
        price_return_pct=round(price_ret_pct, 6),
        oi_change_pct=round(oi_chg_pct, 6),
        oi_unit=oi_unit,
        window_seconds=window_sec,
        standalone_intent_claim_forbidden=True,
        combined_context=dict(
            spot_confirmation_state=spot_state,
            funding_rate_bps=round(funding_end_bps, 4),
            funding_delta_bps=round(funding_delta_bps, 4),
            verified_force_liquidations=verified_liq,
        ),
        reason=poi_reason,
    )

    # 4. LEVERAGE_SQUEEZE_RISK
    # Combines OI crowding, funding extremity/shift, order-book fragility, and verified liquidations (when available)
    squeeze_score = 0.0
    direction_at_risk = 'NONE'
    if oi_chg_pct >= 3.0 and funding_end_bps <= -3.0:
        squeeze_score += min(45.0, abs(oi_chg_pct) * 4.0 + abs(funding_end_bps) * 3.0)
        direction_at_risk = 'SHORT_SQUEEZE'
    elif oi_chg_pct >= 3.0 and funding_end_bps >= 3.0:
        squeeze_score += min(45.0, abs(oi_chg_pct) * 4.0 + abs(funding_end_bps) * 3.0)
        direction_at_risk = 'LONG_SQUEEZE'
    elif poi_pattern == 'PRICE_UP_OI_DOWN_SHORT_COVERING':
        squeeze_score += min(40.0, abs(oi_chg_pct) * 5.0 + abs(price_ret_pct) * 4.0)
        direction_at_risk = 'SHORT_SQUEEZE'
    elif poi_pattern == 'PRICE_DOWN_OI_DOWN_LONG_DELEVERAGING':
        squeeze_score += min(40.0, abs(oi_chg_pct) * 5.0 + abs(price_ret_pct) * 4.0)
        direction_at_risk = 'LONG_SQUEEZE'

    if ob_regime == 'THIN_FRAGILE':
        squeeze_score += 20.0
    elif max_impact_bps >= 15.0:
        squeeze_score += 10.0

    if verified_liq is not None:
        if verified_liq['short_liquidated_usd'] > verified_liq['long_liquidated_usd'] * 2.0 and verified_liq['short_liquidated_usd'] > 0:
            squeeze_score += 25.0
            if direction_at_risk == 'NONE':
                direction_at_risk = 'SHORT_SQUEEZE'
        elif verified_liq['long_liquidated_usd'] > verified_liq['short_liquidated_usd'] * 2.0 and verified_liq['long_liquidated_usd'] > 0:
            squeeze_score += 25.0
            if direction_at_risk == 'NONE':
                direction_at_risk = 'LONG_SQUEEZE'

    squeeze_score = round(min(100.0, squeeze_score), 2)
    if squeeze_score >= 70.0:
        risk_level = 'EXTREME'
    elif squeeze_score >= 45.0:
        risk_level = 'HIGH'
    elif squeeze_score >= 20.0:
        risk_level = 'MODERATE'
    else:
        risk_level = 'LOW'
        if direction_at_risk == 'NONE':
            direction_at_risk = 'BALANCED'

    leverage_squeeze_risk = dict(
        status='COMPUTED',
        risk_level=risk_level,
        direction_at_risk=direction_at_risk,
        score=squeeze_score,
        supporting_metrics=dict(
            oi_change_pct=round(oi_chg_pct, 4),
            funding_rate_bps=round(funding_end_bps, 4),
            funding_delta_bps=round(funding_delta_bps, 4),
            max_order_book_impact_bps=round(max_impact_bps, 4),
            verified_force_liquidations=verified_liq,
            unverified_liquidation_zone_rejected=rejected_liq_estimate,
        ),
        reason=f'Combined OI/funding/liquidity/verified-liquidation squeeze assessment: {risk_level} ({direction_at_risk})',
    )

    # 5. TREND_CONTINUATION_EVIDENCE
    if (price_ret_pct > 0.25 and spot_state == 'CONFIRMED_SPOT_BUY'
            and ob_regime in ('DEEP_LIQUID', 'NORMAL', 'ASYMMETRIC_BID_HEAVY')
            and risk_level in ('LOW', 'MODERATE')):
        trend_cls = 'SPOT_SUPPORTED_UPTREND_CONTINUATION'
        trend_reason = 'Upward price action is backed by spot active buying, healthy order-book liquidity, and non-extreme leverage'
    elif (price_ret_pct < -0.25 and spot_state == 'CONFIRMED_SPOT_SELL'
          and ob_regime in ('DEEP_LIQUID', 'NORMAL', 'ASYMMETRIC_ASK_HEAVY')
          and risk_level in ('LOW', 'MODERATE')):
        trend_cls = 'SPOT_SUPPORTED_DOWNTREND_CONTINUATION'
        trend_reason = 'Downward price action is backed by spot active selling and healthy liquidity'
    elif (price_ret_pct > 0.25 and poi_pattern == 'PRICE_UP_OI_DOWN_SHORT_COVERING'
          and spot_state in ('PERP_ONLY_UNCONFIRMED', 'SPOT_PERP_DIVERGENCE', 'NEUTRAL')):
        trend_cls = 'SHORT_SQUEEZE_DRIVEN_EXHAUSTION_RISK'
        trend_reason = 'Price advance is driven by perpetual short covering / squeeze without spot active buying confirmation'
    elif (price_ret_pct > 0.25 and spot_state in ('SPOT_PERP_DIVERGENCE', 'PERP_ONLY_UNCONFIRMED')
          and (ob_regime == 'THIN_FRAGILE' or funding_end_bps >= 3.0)):
        trend_cls = 'WEAK_SPOT_ABSORPTION_PULLBACK_RISK'
        trend_reason = 'Perpetual rally lacks spot absorption and exhibits crowded funding or fragile order-book depth'
    else:
        trend_cls = 'INCONCLUSIVE_MIXED_EVIDENCE'
        trend_reason = 'Multi-leg evidence does not show a decisive continuation or exhaustion asymmetry'

    trend_continuation_evidence = dict(
        status='COMPUTED',
        classification=trend_cls,
        evidence_components=dict(
            spot_confirmation=spot_state,
            price_oi_pattern=poi_pattern,
            order_book_regime=ob_regime,
            squeeze_risk_level=risk_level,
        ),
        reason=trend_reason,
    )

    data_quality = dict(
        status='INPUT_CONTRACT_COMPLETE_PROVENANCE_UNVERIFIED' if (verified_liq is not None and not rejected_liq_estimate) else 'INPUT_CONTRACT_PARTIAL_PROVENANCE_UNVERIFIED',
        receipt_authentication='NOT_PERFORMED_IN_PURE_FUNCTION',
        completeness_ratio=completeness_ratio,
        missing_inputs=missing_inputs,
        stale_inputs=stale_inputs,
        rejected_unverified_liquidation_estimates=rejected_liq_estimate,
        actual_force_liquidation_included=(verified_liq is not None),
        unit_consistency_verified=True,
        window_alignment_verified=True,
    )

    return dict(
        schema=SCHEMA_VERSION,
        component_maturity=COMPONENT_MATURITY,
        enabled=True,
        status='COMPUTED_RESEARCH_ONLY',
        instrument=inst,
        spot_instrument=expected_spot,
        asof_utc=payload['asof_utc'],
        window_seconds=window_sec,
        source_type=source_type,
        LEVERAGE_SQUEEZE_RISK=leverage_squeeze_risk,
        SPOT_CONFIRMATION=spot_confirmation,
        ORDER_BOOK_LIQUIDITY=order_book_liquidity,
        PRICE_OI_DIVERGENCE=price_oi_divergence,
        TREND_CONTINUATION_EVIDENCE=trend_continuation_evidence,
        DATA_QUALITY=data_quality,
        ABSTAIN_REASON=[],
        **SAFETY_GATES,
    )
