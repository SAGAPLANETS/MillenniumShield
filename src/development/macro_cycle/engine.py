"""MCSRE Section 7: Multi-Horizon Macro Research Output Engine (1D..Multi-Year).

Produces structured, strictly auditable offline research reports across all
7 mandated timescales:
- `1D`, `7D`, `30D`, `90D`, `180D`, `365D`, `MULTI_YEAR_STRUCTURAL`

Each timescale explicitly outputs:
- `market_state`
- `risk_state`
- `risk_transmission_paths`
- `data_quality`
- `model_uncertainty`
- `supporting_evidence`
- `contradicting_evidence`

Can ingest real sealed local OKX Bus V5 captures (`step02.sqlite`, strictly
read-only, tagged `REAL_OBSERVED_LOCAL_SEALED`) alongside any offline PIT macro
store, while strictly separating real observations from synthetic test fixtures
and refusing to alter live grid or trade permissions.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
from typing import Any

from ..bus import schema as bus
from ..collectors import step03_public_calendar as s3cal
from ..regime import regime_math_v2 as rm2
from . import ARCHITECTURE_V1_BINDING, MCSRE_SAFETY_GATES, MCSRE_SCHEMA_VERSION
from .data_governance import (
    DATA_SOURCE_CATALOG,
    PITObservation,
    PITStore,
    SyntheticPITStore,
    canonical_sha256,
    export_source_catalog_report,
)
from .experiments import RealDatasetProvenance
from .hypothesis_registry import export_hypothesis_registry_report
from . import cycle_dynamics as cd
from . import knowledge_libraries as klib
from . import theory_modules as tm

HORIZONS: tuple[tuple[str, int], ...] = (
    ('1D', 1),
    ('7D', 7),
    ('30D', 30),
    ('90D', 90),
    ('180D', 180),
    ('365D', 365),
    ('MULTI_YEAR_STRUCTURAL', 1460),
)


def ingest_local_sealed_okx_to_pit(
    step02_sqlite: Path | str,
    pit_store: PITStore,
    as_of_utc: str,
    *,
    require_causal: bool = False,
) -> dict[str, Any]:
    """Strictly read-only (`Bus.read()` -> `?mode=ro` + `PRAGMA query_only=ON` + SQLite authorizer)
    ingestion of locally sealed OKX Bus V5 bars/derivatives into a REAL `PITStore`.

    P2-9 boundary disclosure:
    - `require_causal=False` (default for historical warmup continuity) still STRICTLY excludes all
      quarantined `causal_time_records` rows, and tags rows lacking live `causal_time_records`
      as `WARMUP_BACKFILL_UNVERIFIED_CAUSAL` while live qualified rows receive
      `CAUSAL_QUALIFIED_LIVE_RECEIPT`.
    - `require_causal=True` ingests ONLY rows with `causal_qualification_status == 'QUALIFIED'`.
    """
    db_path = Path(step02_sqlite)
    if not db_path.is_file():
        return dict(loaded=False, reason=f'SQLITE_NOT_FOUND:{db_path}', bars_loaded=0, regime_v2={})

    market_bus = bus.Bus(db_path)
    cutoff = bus.stamp(as_of_utc)
    with market_bus.read() as rd:
        bars = bus.as_of_causal(rd, 'market_bars', cutoff, closed_only=True, require_causal=require_causal)
        derivs = bus.as_of_causal(rd, 'derivatives', cutoff, require_causal=require_causal)
        raw_sha_map = {
            int(r['id']): str(r['sha256'])
            for r in rd.execute('SELECT id, sha256 FROM raw_payloads')
        }

    bars_loaded = 0
    causal_qualified_bars = 0
    warmup_uncausal_bars = 0
    regime_summary: dict[str, Any] = {}
    for inst in ('BTC-USDT-SWAP', 'ETH-USDT-SWAP'):
        daily = sorted(
            [b for b in bars if b['exchange'] == 'OKX' and b['instrument'] == inst
             and b['interval'] == '1D' and b['price_basis'] == 'TRADE' and b['close_at'] <= cutoff],
            key=lambda b: b['close_at'],
        )
        for b in daily:
            is_causal_qual = (b['causal_qualification_status'] == 'QUALIFIED')
            if is_causal_qual:
                causal_qualified_bars += 1
                q_status = 'CAUSAL_QUALIFIED_LIVE_RECEIPT'
            else:
                warmup_uncausal_bars += 1
                q_status = 'WARMUP_BACKFILL_UNVERIFIED_CAUSAL'
            raw_id = int(b['raw_id'])
            raw_sha = raw_sha_map[raw_id]
            pit_store.add_verified_from_local_bus(
                PITObservation(
                    series_id=f'{inst}_1D_CLOSE',
                    value=float(b['close']),
                    observation_time=b['close_at'],
                    publication_time=b['close_at'],
                    available_at=b['system_received_at'],
                    vintage=f"rev-{b['revision']}",
                    ingested_at=b['system_received_at'],
                    source_id='OKX_AUTHORIZED_CRYPTO',
                    quality_status=q_status,
                    data_origin='REAL_OBSERVED_LOCAL_SEALED',
                    unit='USDT',
                    provenance_receipt_sha256=raw_sha,
                    release_archive_ref=f'BUS_V5:{db_path.name}:raw_id={raw_id}',
                ),
                bus_db_path=db_path,
                raw_id=raw_id,
                raw_sha256=raw_sha,
                record_key=str(b['record_key']),
                revision=int(b['revision']),
                causal_qualified=is_causal_qual,
            )
            bars_loaded += 1

        hourly = sorted(
            [b for b in bars if b['exchange'] == 'OKX' and b['instrument'] == inst
             and b['interval'] == '1H' and b['price_basis'] == 'TRADE' and b['close_at'] <= cutoff],
            key=lambda b: b['close_at'],
        )
        closes_1h = [float(b['close']) for b in hourly]
        if len(closes_1h) >= 40:
            reg = rm2.analyze_regime_v2(closes_1h)
            regime_summary[inst] = dict(
                orthogonal_state=reg['orthogonal_state'],
                regime_code=reg['regime_code'],
                trend_direction=reg['trend_direction'],
                vr=reg['features']['variance_ratio'].get('vr'),
                ou_stationary=reg['features']['ou'].get('stationarity_supported'),
            )

    oi_count = sum(1 for d in derivs if d['kind'] == 'OI')
    return dict(
        loaded=True,
        db_path=str(db_path),
        readonly_bus_enforced=True,
        require_causal_flag=require_causal,
        require_causal_boundary_note=(
            'STRICT_CAUSAL_LIVE_ONLY'
            if require_causal
            else 'INCLUDES_HISTORICAL_WARMUP_ROWS_WITH_EXPLICIT_WARMUP_QUALITY_TAG_QUARANTINED_ROWS_STILL_EXCLUDED'
        ),
        data_origin='REAL_OBSERVED_LOCAL_SEALED',
        daily_bars_loaded=bars_loaded,
        causal_qualified_daily_bars=causal_qualified_bars,
        warmup_uncausal_daily_bars=warmup_uncausal_bars,
        oi_observations_visible=oi_count,
        regime_v2_1h=regime_summary,
    )


def run_mcsre_research_snapshot(
    as_of_utc: str,
    pit_store: PITStore,
    *,
    geopolitical_events: list[dict[str, Any]] | None = None,
    local_okx_sqlite: Path | str | None = None,
    allow_synthetic: bool = False,
) -> dict[str, Any]:
    """Execute full offline MCSRE diagnostic snapshot across all 6 theories & 7 horizons."""
    okx_meta = (
        ingest_local_sealed_okx_to_pit(local_okx_sqlite, pit_store, as_of_utc)
        if local_okx_sqlite is not None
        else dict(loaded=False, reason='NO_LOCAL_OKX_CAPTURE_SUPPLIED', daily_bars_loaded=0, regime_v2_1h={})
    )

    # Reuse Step 03 Layer-1 calendar advisory directly (no duplication!)
    step03_cal = s3cal.evaluate_default_calendar_window(as_of_utc)

    # Evaluate all 6 theory modules (A..F) + supplemental Perez / BIS / Minsky evaluators
    mod_a = tm.evaluate_political_economic_cycle(as_of_utc, pit_store, allow_synthetic=allow_synthetic)
    mod_b = tm.evaluate_multiscale_economic_cycles(as_of_utc, pit_store, allow_synthetic=allow_synthetic)
    mod_c = tm.evaluate_gold_cycle(as_of_utc, pit_store, allow_synthetic=allow_synthetic)
    mod_d = tm.evaluate_systemic_financial_risk(as_of_utc, pit_store, allow_synthetic=allow_synthetic)
    mod_e = tm.evaluate_ai_technology_cycle(as_of_utc, pit_store, allow_synthetic=allow_synthetic)
    mod_f = tm.evaluate_geopolitical_events(as_of_utc, geopolitical_events or [])
    mod_perez = cd.evaluate_perez_tech_cycle(as_of_utc, pit_store, allow_synthetic=allow_synthetic)
    mod_bis = cd.evaluate_bis_financial_cycle(as_of_utc, pit_store, allow_synthetic=allow_synthetic)
    mod_minsky = cd.evaluate_minsky_instability(as_of_utc, pit_store, allow_synthetic=allow_synthetic)
    lib_summary = klib.export_unified_libraries_report()['counts']

    # P2-3 & P2-4: Same-scale local BTC/ETH 1D synchronization (NEVER mislabeled as multiscale cycle resonance!)
    btc_obs = pit_store.query_as_of(
        'BTC-USDT-SWAP_1D_CLOSE', as_of_utc,
        replay_mode='SYSTEM_RECEIPT_REPLAY', require_verified_pit=False,
        exclude_unverified_and_degraded=False, allow_synthetic=allow_synthetic,
    )
    eth_obs = pit_store.query_as_of(
        'ETH-USDT-SWAP_1D_CLOSE', as_of_utc,
        replay_mode='SYSTEM_RECEIPT_REPLAY', require_verified_pit=False,
        exclude_unverified_and_degraded=False, allow_synthetic=allow_synthetic,
    )
    local_nesting_inputs: dict[str, list[float]] = {}
    local_scale_tiers: dict[str, str] = {}
    local_time_indices: dict[str, list[str]] = {}
    local_eff_counts: dict[str, float] = {}
    if len(btc_obs) >= 14:
        local_nesting_inputs['BTC_1D_7D_CAUSAL'] = [r.value for r in btc_obs]
        local_scale_tiers['BTC_1D_7D_CAUSAL'] = 'CRYPTO_1D_7D_SHORT_SCALE'
        local_time_indices['BTC_1D_7D_CAUSAL'] = [r.observation_time for r in btc_obs]
        local_eff_counts['BTC_1D_7D_CAUSAL'] = round(len(btc_obs) / 365.25, 4)
    if len(eth_obs) >= 14:
        local_nesting_inputs['ETH_1D_7D_CAUSAL'] = [r.value for r in eth_obs]
        local_scale_tiers['ETH_1D_7D_CAUSAL'] = 'CRYPTO_1D_7D_SHORT_SCALE'
        local_time_indices['ETH_1D_7D_CAUSAL'] = [r.observation_time for r in eth_obs]
        local_eff_counts['ETH_1D_7D_CAUSAL'] = round(len(eth_obs) / 365.25, 4)
    local_nesting_origin = (
        'REAL_OBSERVED_LOCAL_SEALED'
        if (not allow_synthetic and local_nesting_inputs and not isinstance(pit_store, SyntheticPITStore))
        else 'SYNTHETIC_TEST_ONLY'
    )
    local_nesting_prov = None
    if local_nesting_origin == 'REAL_OBSERVED_LOCAL_SEALED':
        # Only bind real provenance if ALL daily series elements match certified live-causal records 1-to-1!
        btc_cert = pit_store.query_as_of_with_audit(
            'BTC-USDT-SWAP_1D_CLOSE', as_of_utc, replay_mode='SYSTEM_RECEIPT_REPLAY', require_verified_pit=True,
            exclude_unverified_and_degraded=True, allow_synthetic=False,
        )['observations']
        eth_cert = pit_store.query_as_of_with_audit(
            'ETH-USDT-SWAP_1D_CLOSE', as_of_utc, replay_mode='SYSTEM_RECEIPT_REPLAY', require_verified_pit=True,
            exclude_unverified_and_degraded=True, allow_synthetic=False,
        )['observations']
        if (
            len(btc_cert) == len(local_nesting_inputs.get('BTC_1D_7D_CAUSAL', []))
            and len(eth_cert) == len(local_nesting_inputs.get('ETH_1D_7D_CAUSAL', []))
            and len(btc_cert) > 0
        ):
            local_nesting_prov = RealDatasetProvenance(
                dataset_sha256=canonical_sha256(local_nesting_inputs),
                source_ids=('OKX_AUTHORIZED_CRYPTO',),
                required_series_ids=('BTC-USDT-SWAP_1D_CLOSE', 'ETH-USDT-SWAP_1D_CLOSE'),
                pit_store=pit_store,
                replay_mode='SYSTEM_RECEIPT_REPLAY',
                as_of_utc=as_of_utc,
                series_key_map={
                    'BTC_1D_7D_CAUSAL': 'BTC-USDT-SWAP_1D_CLOSE',
                    'ETH_1D_7D_CAUSAL': 'ETH-USDT-SWAP_1D_CLOSE',
                },
            )
    local_nesting = cd.analyze_multi_cycle_nesting(
        local_nesting_inputs,
        scale_tiers=local_scale_tiers,
        time_indices=local_time_indices,
        effective_cycle_counts=local_eff_counts,
        filter_method='ONE_SIDED_TRAILING_MA',
        window=7,
        data_origin=(local_nesting_origin if local_nesting_prov is not None else 'SYNTHETIC_TEST_ONLY'),
        real_provenance=local_nesting_prov,
    ) if local_nesting_inputs else dict(
        classification_scope='INSUFFICIENT_ACTIVE_SERIES',
        is_true_multiscale=False,
        nesting_state='INSUFFICIENT_ACTIVE_CYCLES',
        one_sided_causal_filter_verified=True,
    )

    hyp_report = export_hypothesis_registry_report(
        as_of_utc=as_of_utc, pit_store=pit_store, allow_synthetic_dry_run=allow_synthetic,
    )
    origin_audit = pit_store.data_origin_summary(as_of_utc, allow_synthetic=allow_synthetic)

    # Identify active transmission channels solely from present PIT indicators (zero fabrication)
    transmission_paths: list[str] = []
    if mod_d['risk_regime'] in ('LIQUIDITY_CRISIS', 'SYSTEMIC_FINANCIAL_CRISIS'):
        transmission_paths.append('CREDIT_SPREADS_AND_BANK_LIQUIDITY -> CROSS_ASSET_DELEVERAGING -> CRYPTO_PERP_LIQUIDATIONS')
    if mod_d['risk_regime'] == 'ECONOMIC_RECESSION':
        transmission_paths.append('YIELD_CURVE_AND_DEFAULTS -> EARNINGS_CONTRACTION -> RISK_ASSET_MULTIPLE_COMPRESSION')
    if mod_e['cycle_state'] == 'OVERINVESTMENT_AND_FINANCING_DIVERGENCE_WARNING':
        transmission_paths.append('AI_CAPEX_DEBT_AND_PRIVATE_CREDIT -> SEMICONDUCTOR_AND_TECH_EQUITY_DERATING -> CRYPTO_RISK_CORRELATION')
    if mod_f['overall_state'] == 'ELEVATED_ACTIVE_CONFLICT_RISK':
        transmission_paths.append('GEOPOLITICAL_ESCALATION -> ENERGY_AND_SAFE_HAVEN_FLOWS -> GOLD_AND_USD_VOLATILITY')
    if not transmission_paths:
        transmission_paths.append('NO_VERIFIED_ACTIVE_MACRO_CONTAGION_CHANNEL_OBSERVED_IN_AVAILABLE_PIT_DATA')

    # Build structured outputs across all 7 required timescales
    horizons_out: dict[str, dict[str, Any]] = {}
    btc_reg = (okx_meta.get('regime_v2_1h') or {}).get('BTC-USDT-SWAP')
    for h_label, h_days in HORIZONS:
        supporting: list[str] = []
        contradicting: list[str] = []

        if h_days <= 7:
            mkt_state = (btc_reg['orthogonal_state'] if btc_reg else 'UNAVAILABLE_NO_LOCAL_CRYPTO_SERIES')
            if step03_cal['risk_window_state'] != 'CLEAR':
                supporting.append(f"STEP03_CALENDAR_WINDOW:{step03_cal['risk_window_state']}")
            if btc_reg:
                supporting.append(f"LOCAL_OKX_1H_REGIME_V2:{btc_reg['orthogonal_state']} (VR={btc_reg['vr']})")
            else:
                contradicting.append('LOCAL_OKX_1H_BARS_NOT_LOADED')
            unc_band = 'HIGH_UNVALIDATED_SHORT_HORIZON_MACRO_NOISE'
        elif h_days <= 90:
            mkt_state = (
                f"SYSTEMIC:{mod_d['risk_regime']} | AI:{mod_e['cycle_state']}"
                if mod_d['risk_regime'] != 'INSUFFICIENT_EVIDENCE'
                else 'INSUFFICIENT_MACRO_PIT_EVIDENCE'
            )
            if mod_d['triggered_criteria']:
                supporting.extend(mod_d['triggered_criteria'])
            if mod_e['divergence_flags']:
                supporting.extend(mod_e['divergence_flags'])
            if mod_c['status'] == 'INSUFFICIENT_EVIDENCE':
                contradicting.append('GOLD_REAL_AND_NOMINAL_PIT_MISSING')
            unc_band = 'HIGH_PENDING_EXTERNAL_PIT_FEEDS_AND_OOS_VALIDATION'
        else:
            mkt_state = (
                f"POLITICAL:{mod_a['presidential_cycle_phase']} | "
                f"BTC_HALVING_DAYS:{mod_b['btc_halving_context']['days_since_last_halving']} | "
                f"SYSTEMIC:{mod_d['risk_regime']}"
            )
            supporting.append(f"PRESIDENTIAL_CYCLE_PHASE:{mod_a['presidential_cycle_phase']} (UNVERIFIED_HYPOTHESIS)")
            contradicting.append('PRESIDENTIAL_4Y_AND_BTC_HALVING_4Y_COLLINEAR_UNDERIDENTIFIED')
            contradicting.append('LONG_CYCLES_INSUFFICIENT_INDEPENDENT_MACRO_N')
            unc_band = 'VERY_HIGH_STRUCTURAL_UNDERIDENTIFICATION'

        if origin_audit['real_series_count'] == 0 and origin_audit['synthetic_series_count'] == 0:
            dq_grade = 'OFFLINE_NO_EXTERNAL_MACRO_PIT_DATA_AUTHORIZED'
        elif origin_audit['synthetic_series_count'] > 0 and origin_audit['real_series_count'] == 0:
            dq_grade = 'SYNTHETIC_TEST_ONLY_NOT_REAL_MARKET_EVIDENCE'
        elif origin_audit['synthetic_mixed_with_real']:
            dq_grade = 'MIXED_REAL_AND_SYNTHETIC_TEST_ONLY'
        else:
            dq_grade = 'LOCAL_SEALED_OKX_ONLY_EXTERNAL_MACRO_BLOCKED'

        # P2-5: Strictly separate descriptive state snapshot (`is_forecast=False`) from actual forecast (`ABSTAIN`)!
        horizons_out[h_label] = dict(
            horizon=h_label,
            horizon_days=h_days,
            output_type='DESCRIPTIVE_STATE_SNAPSHOT_NOT_A_FORECAST',
            is_forecast=False,
            market_state=mkt_state,
            risk_state=mod_d['risk_regime'],
            risk_transmission_paths=list(transmission_paths),
            data_quality=dq_grade,
            model_uncertainty=dict(
                level=unc_band,
                calibrated_probability_available=False,
                calibration_status='UNCALIBRATED_RESEARCH_ONLY',
            ),
            forecast_output=dict(
                is_forecast=True,
                status='ABSTAIN_NO_VALIDATED_MACRO_FORECAST',
                direction='ABSTAIN',
                calibrated_probability_available=False,
                reason='EXTERNAL_MACRO_PIT_BLOCKED_AND_NO_AUDITED_OOS_INCREMENT',
            ),
            supporting_evidence=supporting,
            contradicting_evidence=contradicting,
        )

    blocked_external_sources = sorted(
        sid for sid, spec in DATA_SOURCE_CATALOG.items() if not spec.network_authorized
    )

    return dict(
        schema=MCSRE_SCHEMA_VERSION,
        as_of_utc=as_of_utc,
        architecture_v1_binding=dict(ARCHITECTURE_V1_BINDING),
        data_origin_audit=origin_audit,
        local_okx_ingestion=okx_meta,
        blocked_external_sources_count=len(blocked_external_sources),
        blocked_external_sources=blocked_external_sources,
        step03_calendar_reused=step03_cal,
        theories=dict(
            A_political_economic=mod_a,
            B_multiscale_cycles=mod_b,
            C_gold_cycle=mod_c,
            D_systemic_crisis=mod_d,
            E_ai_technology=mod_e,
            F_geopolitical=mod_f,
            G_perez_tech_revolution=mod_perez,
            H_bis_financial_cycle=mod_bis,
            I_minsky_fih=mod_minsky,
        ),
        unified_libraries_counts=lib_summary,
        local_causal_multi_cycle_nesting=local_nesting,
        hypothesis_registry=hyp_report,
        horizons=horizons_out,
        future_advisory_hooks=dict(
            market_weather_ready=False,
            track_c_stress_advisory_ready=False,
            reason='REQUIRES_AUTHORIZED_EXTERNAL_PIT_FEEDS_AND_INDEPENDENT_CHAT_AUDIT',
        ),
        **MCSRE_SAFETY_GATES,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Run offline MCSRE diagnostic snapshot (zero external network)')
    parser.add_argument('--as-of', default='2026-12-09T09:00:00Z', help='UTC as-of timestamp')
    parser.add_argument('--local-okx-db', default=None, help='Optional read-only path to sealed step02.sqlite')
    parser.add_argument('--out', default=None, help='Optional JSON output path')
    args = parser.parse_args(argv)

    store = PITStore()
    report = run_mcsre_research_snapshot(args.as_of, store, local_okx_sqlite=args.local_okx_db)
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text, encoding='utf-8')
    print(json.dumps({
        'schema': report['schema'],
        'as_of_utc': report['as_of_utc'],
        'RUNTIME_PERMISSION': report['RUNTIME_PERMISSION'],
        'data_origin_audit': report['data_origin_audit'],
        'blocked_external_sources_count': report['blocked_external_sources_count'],
        'hypotheses_status': {k: v['status'] for k, v in report['hypothesis_registry']['evaluations'].items()},
        'horizons_count': len(report['horizons']),
        'FORMAL_TRADE_PERMISSION': report['FORMAL_TRADE_PERMISSION'],
        'AUTO_TRADE': report['AUTO_TRADE'],
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
