"""Offline functional & R1 adversarial test suite for Macro Cycle & Systemic Risk Engine (MCSRE)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import math
from pathlib import Path
import random
import unittest

from . import cycle_dynamics as cd
from . import data_governance as dg
from . import engine as mcsre_engine
from . import experiments as exp
from . import hypothesis_registry as hreg
from . import knowledge_libraries as klib
from . import theory_modules as tm

_VALID_PROV_SHA = 'a' * 64


def _syn_obs(
    series_id: str,
    value: float,
    obs_t: str,
    pub_t: str,
    avl_t: str | None = None,
    *,
    ing_t: str | None = None,
    vintage: str = 'v1',
    source_id: str = 'FRED_ALFRED',
    unit: str = 'UNIT',
) -> dg.PITObservation:
    avl = avl_t or pub_t
    ing = ing_t or avl
    return dg.PITObservation(
        series_id=series_id,
        value=value,
        observation_time=obs_t,
        publication_time=pub_t,
        available_at=avl,
        vintage=vintage,
        ingested_at=ing,
        source_id=source_id,
        quality_status='SYNTHETIC_TEST_FIXTURE',
        data_origin='SYNTHETIC_TEST_ONLY',
        unit=unit,
    )


def _real_obs(
    series_id: str,
    value: float,
    obs_t: str,
    pub_t: str,
    avl_t: str | None = None,
    *,
    ing_t: str | None = None,
    vintage: str = 'v1',
    source_id: str = 'FRED_ALFRED',
    quality_status: str = 'VERIFIED_PIT_VINTAGE',
    unit: str = 'INDEX',
    prov_sha: str | None = _VALID_PROV_SHA,
    archive_ref: str | None = 'ALFRED:TEST_ARCHIVE_V1',
) -> dg.PITObservation:
    avl = avl_t or pub_t
    ing = ing_t or avl
    return dg.PITObservation(
        series_id=series_id,
        value=value,
        observation_time=obs_t,
        publication_time=pub_t,
        available_at=avl,
        vintage=vintage,
        ingested_at=ing,
        source_id=source_id,
        quality_status=quality_status,
        data_origin='REAL_IMPORTED_OFFLINE_ARCHIVE',
        unit=unit,
        provenance_receipt_sha256=prov_sha,
        release_archive_ref=archive_ref,
    )


def _make_m0_m8_dataset(n_rows: int = 84, *, step_days: int = 30, horizon_days: int = 30, seed: int = 42) -> list[dict]:
    rng = random.Random(seed)
    base_dt = datetime(1980, 1, 1, tzinfo=timezone.utc)
    dataset = []
    for t in range(n_rows):
        dec_dt = base_dt + timedelta(days=t * step_days)
        fav_dt = dec_dt - timedelta(hours=1)
        tst_dt = dec_dt
        tmt_dt = dec_dt + timedelta(days=horizon_days)
        pol_angle = 2.0 * math.pi * (t / 48.0)
        btc_angle = 2.0 * math.pi * ((t + 5) / 48.0)
        dataset.append(dict(
            decision_time_utc=dg.iso_utc(dec_dt),
            feature_available_at_utc=dg.iso_utc(fav_dt),
            target_start_utc=dg.iso_utc(tst_dt),
            target_maturity_utc=dg.iso_utc(tmt_dt),
            target_return=rng.gauss(0.0, 0.04),
            political_sin=math.sin(pol_angle),
            political_cos=math.cos(pol_angle),
            epu_z=rng.gauss(0.0, 1.0),
            kitchin_proxy=math.sin(2.0 * math.pi * t / 42.0),
            juglar_credit_gap=rng.gauss(0.0, 1.0),
            fed_rate_chg=rng.gauss(0.0, 0.25),
            global_liquidity_chg=rng.gauss(0.0, 0.02),
            gold_real_ret=rng.gauss(0.0, 0.03),
            dxy_chg=rng.gauss(0.0, 0.015),
            real_yield_chg=rng.gauss(0.0, 0.15),
            ai_capex_divergence=rng.gauss(0.0, 1.0),
            hy_oas_chg=rng.gauss(0.0, 20.0),
            geopolitical_intensity=rng.gauss(0.0, 1.0),
            btc_halving_sin=math.sin(btc_angle),
            btc_halving_cos=math.cos(btc_angle),
        ))
    return dataset


class MCSRETests(unittest.TestCase):
    def test_01_p1_02_pit_governance_replay_modes_isolation_conflicts_and_network_block(self):
        # All 13 mandated data sources registered (incl. OFR); 12 external sources network-blocked
        self.assertEqual(len(dg.DATA_SOURCE_CATALOG), 13)
        for sid in ('FRED_ALFRED', 'IMF', 'BIS', 'OECD', 'OFR', 'FEDERAL_RESERVE', 'WORLD_GOLD_COUNCIL',
                    'SEC_EDGAR', 'EIA', 'GDELT', 'ACLED', 'UCDP', 'OKX_AUTHORIZED_CRYPTO'):
            self.assertIn(sid, dg.DATA_SOURCE_CATALOG)
            with self.assertRaises(PermissionError):
                dg.request_live_external_fetch(sid)

        # Invalid PIT ordering rejected
        with self.assertRaisesRegex(ValueError, 'PIT_VIOLATION_PUBLISHED_BEFORE_OBSERVATION'):
            _syn_obs('US_CPI_INDEX', 310.0, '2026-10-31T00:00:00Z', '2026-10-15T00:00:00Z')
        with self.assertRaisesRegex(ValueError, 'PIT_VIOLATION_AVAILABLE_BEFORE_PUBLICATION'):
            _syn_obs('US_CPI_INDEX', 310.0, '2026-09-30T00:00:00Z', '2026-10-15T12:30:00Z', '2026-10-15T12:00:00Z')

        # P1-02 #4: Self-filled VERIFIED_PIT_VINTAGE without provenance receipt & archive ref MUST fail!
        with self.assertRaisesRegex(ValueError, 'VERIFIED_PIT_REQUIRES_PROVENANCE_RECEIPT_AND_ARCHIVE_REF'):
            _real_obs('US_CPI_INDEX', 310.0, '2026-09-30T00:00:00Z', '2026-10-15T12:30:00Z', prov_sha=None, archive_ref=None)

        # P1-02 #7: Strict store namespace isolation (real store rejects synthetic; synthetic rejects real)
        real_store = dg.PITStore()
        syn_store = dg.SyntheticPITStore()
        with self.assertRaisesRegex(ValueError, 'SYNTHETIC_DATA_FORBIDDEN_IN_REAL_PIT_STORE'):
            real_store.add(_syn_obs('US_CPI_INDEX', 310.0, '2026-09-30T00:00:00Z', '2026-10-15T12:30:00Z'))
        with self.assertRaisesRegex(ValueError, 'REAL_DATA_FORBIDDEN_IN_SYNTHETIC_STORE'):
            syn_store.add(_real_obs('US_CPI_INDEX', 310.0, '2026-09-30T00:00:00Z', '2026-10-15T12:30:00Z'))

        # P1-02 #1/#2/#3/#8: Fake historical backfill (published Oct 15, ingested Nov 30!)
        real_store.add(_real_obs(
            'US_CPI_INDEX', 310.0, '2026-09-30T00:00:00Z', '2026-10-15T12:30:00Z',
            ing_t='2026-11-30T00:00:00Z', vintage='v1',
        ))
        # SYSTEM_RECEIPT_REPLAY on Oct 20 MUST NOT see record ingested on Nov 30!
        sys_oct = real_store.query_as_of_with_audit('US_CPI_INDEX', '2026-10-20T00:00:00Z', replay_mode='SYSTEM_RECEIPT_REPLAY')
        self.assertEqual(sys_oct['visible_count'], 0)
        self.assertEqual(sys_oct['excluded_counts']['post_cutoff_system_receipt'], 1)
        # MARKET_INFORMATION_REPLAY on Oct 20 DOES see it ONLY because verified historical provenance exists!
        mkt_oct = real_store.query_as_of_with_audit('US_CPI_INDEX', '2026-10-20T00:00:00Z', replay_mode='MARKET_INFORMATION_REPLAY')
        self.assertEqual(mkt_oct['visible_count'], 1)
        self.assertEqual(mkt_oct['observations'][0].value, 310.0)

        # Unverified provisional record without provenance excluded in MARKET_INFORMATION_REPLAY by default
        real_store.add(_real_obs(
            'UNVERIFIED_SERIES', 99.0, '2026-09-30T00:00:00Z', '2026-10-15T12:30:00Z',
            quality_status='ASSUMED_SESSION_CLOSE_UNVERIFIED_PIT', prov_sha=None, archive_ref=None,
        ))
        self.assertEqual(
            real_store.query_as_of('UNVERIFIED_SERIES', '2026-10-20T00:00:00Z', replay_mode='MARKET_INFORMATION_REPLAY'),
            [],
        )

        # P1-02 #5/#8: Same timestamp different string formatting -> idempotent dedup vs conflict rejection
        real_store.add(_real_obs(
            'US_CPI_INDEX', 310.0, '2026-09-30T00:00:00+00:00', '2026-10-15T12:30:00+00:00',
            ing_t='2026-11-30T00:00:00+00:00', vintage='v1',
        ))
        self.assertEqual(real_store.duplicate_ignored_count, 1)
        with self.assertRaisesRegex(ValueError, 'CONFLICTING_PIT_OBSERVATION'):
            real_store.add(_real_obs(
                'US_CPI_INDEX', 999.0, '2026-09-30T00:00:00+00:00', '2026-10-15T12:30:00Z',
                ing_t='2026-11-30T00:00:00Z', vintage='v1',
            ))
        # Unit mismatch rejected
        with self.assertRaisesRegex(ValueError, 'UNIT_MISMATCH_FOR_SERIES'):
            real_store.add(_real_obs(
                'US_CPI_INDEX', 311.0, '2026-10-31T00:00:00Z', '2026-11-15T12:30:00Z',
                unit='PCT', vintage='v1',
            ))
        # Quarantine conflict mode excludes conflicted observations from formal research
        q_store = dg.PITStore(on_conflict='QUARANTINE')
        q_store.add(_real_obs('X_SER', 10.0, '2026-09-30T00:00:00Z', '2026-10-15T00:00:00Z', vintage='v1'))
        q_store.add(_real_obs('X_SER', 20.0, '2026-09-30T00:00:00+00:00', '2026-10-15T00:00:00Z', vintage='v1'))
        self.assertEqual(q_store.conflict_quarantined_count, 1)
        self.assertEqual(q_store.query_as_of('X_SER', '2026-10-20T00:00:00Z'), [])

    def test_02_p1_01_hypothesis_deep_immutability_anchor_and_p2_1_p2_2(self):
        reg = hreg.build_default_hypothesis_registry()
        self.assertEqual(set(reg.keys()), {'H02', 'H03', 'H04', 'H05', 'H06', 'H07'})
        h02 = reg['H02']

        # P1-01 #1/#6: Direct & nested mutation AFTER construction MUST raise TypeError!
        with self.assertRaises(TypeError):
            h02.confirmation_criteria['threshold'] = -1.0  # type: ignore[index]
        with self.assertRaises(TypeError):
            h02.evaluation_window['start_utc'] = '2025-01-01T00:00:00Z'  # type: ignore[index]
        with self.assertRaises(TypeError):
            reg['H04'].confirmation_criteria['required_indicators'][0] = 'FAKE'  # type: ignore[index]

        # P1-01 #3/#4/#6: Caller recomputing criteria_sha256 on tampered criteria CANNOT spoof sealed anchor!
        tampered_conf = dict(h02.confirmation_criteria)
        tampered_conf['threshold'] = -1.0
        forged_sha = hreg._canon_hash({
            'evaluation_window': h02.evaluation_window,
            'confirmation_criteria': tampered_conf,
            'falsification_criteria': h02.falsification_criteria,
        })
        with self.assertRaisesRegex(ValueError, 'SEALED_ANCHOR_CRITERIA_MISMATCH'):
            hreg.ExternalHypothesis(
                hypothesis_id='H02', title=h02.title, statement=h02.statement,
                source=h02.source, source_verified=False, original_publication_time=None,
                registered_at=h02.registered_at, evaluation_window=h02.evaluation_window,
                confirmation_criteria=tampered_conf, falsification_criteria=h02.falsification_criteria,
                evidence=(), status='PENDING', oos_eligible=False, evaluation_scope=h02.evaluation_scope,
                criteria_sha256=forged_sha,
            )

        # P1-01 #5/#6: Backdating & cross-version registry replacement rejected!
        with self.assertRaisesRegex(ValueError, 'RETROACTIVE_REGISTRATION_FORBIDDEN'):
            hreg.build_default_hypothesis_registry(registered_at='2026-06-01T00:00:00Z')
        with self.assertRaisesRegex(ValueError, 'CROSS_VERSION_REGISTRY_MISMATCH'):
            hreg.ExternalHypothesis(
                hypothesis_id='H02', title=h02.title, statement=h02.statement,
                source=h02.source, source_verified=False, original_publication_time=None,
                registered_at=h02.registered_at, evaluation_window=h02.evaluation_window,
                confirmation_criteria=h02.confirmation_criteria, falsification_criteria=h02.falsification_criteria,
                evidence=(), status='PENDING', oos_eligible=False, evaluation_scope=h02.evaluation_scope,
                criteria_sha256=h02.criteria_sha256, registry_version='FORGED_V99',
            )

        # P2-1: H03..H07 explicitly mark evaluator_implemented=False and return NOT_EVALUABLE once window starts
        empty_real = dg.PITStore()
        for hid in ('H03', 'H04', 'H05', 'H06', 'H07'):
            self.assertFalse(reg[hid].evaluator_implemented)
        res_h04_2027 = hreg.evaluate_hypothesis(reg['H04'], empty_real, '2027-06-01T00:00:00Z')
        self.assertEqual(res_h04_2027['status'], 'NOT_EVALUABLE')
        self.assertEqual(res_h04_2027['reason'], 'HYPOTHESIS_EVALUATOR_NOT_IMPLEMENTED_YET')

        # P2-2: Synthetic crash fixture MUST NOT pollute formal H02 status to SUPPORTED!
        syn_store = dg.SyntheticPITStore()
        for i, px in enumerate((2800.0, 2750.0, 2500.0, 2300.0, 2100.0)):
            syn_store.add(_syn_obs('GOLD_NOMINAL_USD', px, f'2026-{7+i:02d}-15T00:00:00Z', f'2026-{7+i:02d}-16T00:00:00Z', source_id='WORLD_GOLD_COUNCIL'))
        ev_syn = hreg.evaluate_hypothesis(h02, syn_store, '2026-12-09T09:00:00Z', allow_synthetic_dry_run=True)
        self.assertEqual(ev_syn['status'], 'NOT_EVALUABLE')
        self.assertEqual(ev_syn['synthetic_dry_run_preview']['outcome'], 'SUPPORTED')
        self.assertFalse(ev_syn['oos_eligible'])

    def test_03_all_six_theory_modules_a_through_f_and_adversarial_rumor_rejection(self):
        store = dg.SyntheticPITStore()
        as_of = '2026-12-09T09:00:00Z'
        y_vals = [1.80, 1.72, 1.60, 1.55, 1.38, 1.29, 1.15, 1.08, 0.90, 0.82]
        g_vals = [2300.0, 2335.0, 2390.0, 2410.0, 2495.0, 2530.0, 2610.0, 2645.0, 2740.0, 2785.0]
        for i in range(10):
            ts = f'2026-{i+1:02d}-15T00:00:00Z'
            pub = f'2026-{i+1:02d}-16T00:00:00Z'
            store.add(_syn_obs('GOLD_NOMINAL_USD', g_vals[i], ts, pub, source_id='WORLD_GOLD_COUNCIL'))
            store.add(_syn_obs('US_CPI_INDEX', 300.0 + i * 0.5, ts, pub, source_id='FRED_ALFRED'))
            store.add(_syn_obs('US_REAL_YIELD_10Y', y_vals[i], ts, pub, source_id='FRED_ALFRED'))
        store.add(_syn_obs('HY_OAS_BPS', 820.0, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z'))
        store.add(_syn_obs('IG_OAS_BPS', 260.0, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z'))
        store.add(_syn_obs('NFCI', 1.4, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z'))
        store.add(_syn_obs('VIX', 45.0, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z'))
        store.add(_syn_obs('BANK_RESERVES_CHG_PCT', -12.0, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z', source_id='FEDERAL_RESERVE'))
        store.add(_syn_obs('CROSS_ASSET_CONTAGION_CORR', 0.88, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z'))

        mod_a = tm.evaluate_political_economic_cycle(as_of, store, allow_synthetic=True)
        self.assertEqual(mod_a['presidential_cycle_phase'], 'MIDTERM_YEAR_2')
        mod_c = tm.evaluate_gold_cycle(as_of, store, allow_synthetic=True)
        self.assertEqual(mod_c['status'], 'DESCRIPTIVE_RESEARCH_ONLY')
        mod_d = tm.evaluate_systemic_financial_risk(as_of, store, allow_synthetic=True)
        self.assertEqual(mod_d['risk_regime'], 'SYSTEMIC_FINANCIAL_CRISIS')
        mod_f = tm.evaluate_geopolitical_events(as_of, [
            dict(event_id='G1', region='EU', category='WAR', conflict_state='NEGOTIATION', source_verification_tier='GDELT', verified_official_source=False, publication_time='2026-12-01T01:00:00Z', available_at='2026-12-01T01:00:00Z'),
            dict(event_id='G2', region='EU', category='WAR', conflict_state='TEMPORARY_CEASEFIRE', source_verification_tier='UCDP_VERIFIED', verified_official_source=True, publication_time='2026-12-02T02:00:00Z', available_at='2026-12-02T02:00:00Z'),
        ])
        self.assertEqual(len(mod_f['rejected_unverified_or_future']), 1)
        self.assertEqual(len(mod_f['verified_events']), 1)

    def test_04_p1_04_m0_m8_governance_purge_embargo_missing_collinearity_and_provenance(self):
        dataset = _make_m0_m8_dataset(n_rows=84, step_days=30, horizon_days=60, seed=42)

        # P1-04 #4: Arbitrary real data_origin string WITHOUT RealDatasetProvenance MUST fail!
        with self.assertRaisesRegex(ValueError, 'UNVERIFIED_REAL_DATA_PROVENANCE'):
            exp.run_m0_m8_controlled_experiments(dataset, data_origin='REAL_IMPORTED_OFFLINE_ARCHIVE')

        # P1-04 #5: Missing feature MUST NOT be silently imputed to 0.0!
        bad_missing = [dict(r) for r in dataset]
        bad_missing[10]['epu_z'] = None
        with self.assertRaisesRegex(ValueError, 'MISSING_OR_NONFINITE_FEATURE'):
            exp.run_m0_m8_controlled_experiments(bad_missing, data_origin='SYNTHETIC_TEST_ONLY')

        # P1-04 #6: Feature available AFTER decision time MUST fail temporal leakage guard!
        bad_leak = [dict(r) for r in dataset]
        bad_leak[5]['feature_available_at_utc'] = bad_leak[6]['decision_time_utc']
        with self.assertRaisesRegex(ValueError, 'TEMPORAL_LEAKAGE_FEATURE_AVAILABLE_AFTER_DECISION'):
            exp.run_m0_m8_controlled_experiments(bad_leak, data_origin='SYNTHETIC_TEST_ONLY')

        # P1-04 #3: Claiming inflated effective_macro_cycles_n > calendar span MUST fail!
        with self.assertRaisesRegex(ValueError, 'CLAIMED_MACRO_CYCLES_EXCEEDS_TIMESPAN'):
            exp.run_m0_m8_controlled_experiments(dataset, data_origin='SYNTHETIC_TEST_ONLY', effective_macro_cycles_n=50.0)

        # P1-04 #1: Unknown effective_macro_cycles_n=None MUST yield INSUFFICIENT_EVIDENCE on real provenance!
        prov = exp.RealDatasetProvenance(
            dataset_sha256=dg.canonical_sha256(dataset),
            source_ids=('FRED_ALFRED', 'OKX_AUTHORIZED_CRYPTO'),
            store_namespace='REAL_DATA_STORE',
            replay_mode='MARKET_INFORMATION_REPLAY',
        )
        res_unknown_n = exp.run_m0_m8_controlled_experiments(
            dataset, data_origin='REAL_IMPORTED_OFFLINE_ARCHIVE', real_provenance=prov,
            effective_macro_cycles_n=None, embargo_days=5.0, horizon_steps_for_hac=2,
        )
        self.assertEqual(res_unknown_n['overall_verdict'], 'INSUFFICIENT_EVIDENCE')
        self.assertFalse(res_unknown_n['effective_macro_cycles_sufficient'])
        self.assertGreater(res_unknown_n['m0_baseline']['purged_train_pairs_total'], 0)
        self.assertEqual(res_unknown_n['m0_baseline']['baseline_role'], 'M0_SIMPLE_INTERCEPT_CONTROL')
        self.assertFalse(res_unknown_n['m0_baseline']['is_active_millenniumshield_baseline'])

        # P1-04 #8: Long 45-year span -> collinearity blocks M1/M7 individual attribution BEFORE winner check!
        long_ds = _make_m0_m8_dataset(n_rows=180, step_days=90, horizon_days=90, seed=99)
        long_prov = exp.RealDatasetProvenance(
            dataset_sha256=dg.canonical_sha256(long_ds),
            source_ids=('FRED_ALFRED', 'OKX_AUTHORIZED_CRYPTO'),
            store_namespace='REAL_DATA_STORE',
            replay_mode='MARKET_INFORMATION_REPLAY',
        )
        # Also test P1-04 #10: ActiveBaselineBenchmark interface
        ms_preds = {r['decision_time_utc']: {'y_hat': 0.0, 'p_up': 0.5} for r in long_ds}
        ms_bench = exp.ActiveBaselineBenchmark(
            model_id='slim_step05_flow_v3', model_version='3.0',
            predictions_by_decision_utc=ms_preds, evidence_sha256=dg.canonical_sha256(ms_preds),
        )
        res_long = exp.run_m0_m8_controlled_experiments(
            long_ds, data_origin='REAL_IMPORTED_OFFLINE_ARCHIVE', real_provenance=long_prov,
            active_ms_baseline=ms_bench, effective_macro_cycles_n=10.5,
        )
        self.assertTrue(res_long['presidential_vs_btc_halving_collinearity']['severe_collinearity_detected'])
        self.assertEqual(res_long['ablation_m1_m8']['M1_POLITICAL']['factor_attribution_verdict'], 'UNIDENTIFIABLE_DUE_TO_COLLINEARITY')
        self.assertEqual(res_long['ablation_m1_m8']['M7_BTC_SUPPLY_CYCLE']['factor_attribution_verdict'], 'UNIDENTIFIABLE_DUE_TO_COLLINEARITY')
        self.assertTrue(res_long['active_millenniumshield_baseline']['supplied'])

    def test_05_seven_horizon_engine_separates_state_description_from_forecast(self):
        store = dg.PITStore()
        rep = mcsre_engine.run_mcsre_research_snapshot('2026-12-09T09:00:00Z', store, local_okx_sqlite=None, allow_synthetic=False)
        self.assertEqual(rep['RUNTIME_PERMISSION'], 'OFFLINE_RESEARCH_ONLY')
        self.assertEqual(rep['FORMAL_TRADE_PERMISSION'], 'DENY')
        self.assertEqual(rep['AUTO_TRADE'], 'PROHIBITED')
        self.assertEqual(rep['blocked_external_sources_count'], 12)
        for h_name, h_obj in rep['horizons'].items():
            # P2-5: State description strictly separated from forecast output!
            self.assertFalse(h_obj['is_forecast'], h_name)
            self.assertEqual(h_obj['output_type'], 'DESCRIPTIVE_STATE_SNAPSHOT_NOT_A_FORECAST')
            self.assertTrue(h_obj['forecast_output']['is_forecast'])
            self.assertEqual(h_obj['forecast_output']['status'], 'ABSTAIN_NO_VALIDATED_MACRO_FORECAST')

    def test_05b_p2_6_p2_9_real_local_okx_sealed_db_readonly_audit(self):
        real_cap_db = Path(r'H:\MillenniumShield_Unified\MS_REST_LIVE_RUNTIME\captures\d247935dd971430b9a9ba145ce035718\step02.sqlite')
        if not real_cap_db.is_file():
            self.skipTest('REAL_LOCAL_OKX_DB_NOT_FOUND_BLOCKED_NOT_PASSED')
        sha_before = sha256(real_cap_db.read_bytes()).hexdigest()
        store = dg.PITStore()
        rep = mcsre_engine.run_mcsre_research_snapshot(
            '2026-12-09T09:00:00Z', store, local_okx_sqlite=real_cap_db, allow_synthetic=False,
        )
        sha_after = sha256(real_cap_db.read_bytes()).hexdigest()
        self.assertEqual(sha_before, sha_after)  # Byte-exact read-only invariance!
        self.assertTrue(rep['local_okx_ingestion']['readonly_bus_enforced'])
        self.assertGreater(rep['local_okx_ingestion']['daily_bars_loaded'], 200)
        # P2-3: Local BTC/ETH 1D MUST be classified as SAME_SCALE_CROSS_ASSET_SYNCHRONIZATION, NOT true multiscale!
        self.assertFalse(rep['local_causal_multi_cycle_nesting']['is_true_multiscale'])
        self.assertEqual(rep['local_causal_multi_cycle_nesting']['classification_scope'], 'SAME_SCALE_CROSS_ASSET_SYNCHRONIZATION')

    def test_06_p1_03_epistemic_evidence_receipt_and_r1_macro_libraries(self):
        rep = klib.export_unified_libraries_report()
        self.assertEqual(rep['counts']['theories'], 10)
        self.assertEqual(rep['counts']['historical_crisis_cases'], 10)
        self.assertEqual(rep['counts']['candidate_macro_contracts'], 3)
        # Verify all 9 R1 mandated FRED/ALFRED indicators mapped
        mapped_series = {v['series_id'] for v in rep['macro_indicators'].values()}
        for req_s in ('PCEPI', 'PCEPILFE', 'DFF', 'TOTBKCR', 'BUSLOANS', 'DRTSCILM', 'ISRATIO', 'T10Y3M', 'SAHMREALTIME'):
            self.assertIn(req_s, mapped_series)
        self.assertIn('theory_coverage', rep['coverage_gap_audit'])

        # P1-03 adversarial attacks on EpistemicClaim
        # 1. Empty supporting_source_ids rejected
        with self.assertRaisesRegex(ValueError, 'SUPPORTING_SOURCES_REQUIRED'):
            dg.EpistemicClaim('C1', 'Fake claim', 'STATISTICAL_CORRELATION', 'REAL_IMPORTED_OFFLINE_ARCHIVE', supporting_source_ids=())
        # 2. Forged source ID rejected
        with self.assertRaisesRegex(ValueError, 'FORGED_OR_UNREGISTERED_SOURCE'):
            dg.EpistemicClaim('C2', 'Fake source', 'OBSERVED_FACT', 'REAL_IMPORTED_OFFLINE_ARCHIVE', supporting_source_ids=('RANDOM_BLOG',))
        # 3. Missing evidence receipt rejected (no boolean shortcuts exist!)
        with self.assertRaisesRegex(ValueError, 'VERIFIABLE_EVIDENCE_RECEIPT_REQUIRED'):
            dg.EpistemicClaim('C3', 'No receipt', 'PREDICTIVE_CAPABILITY', 'REAL_IMPORTED_OFFLINE_ARCHIVE', supporting_source_ids=('FRED_ALFRED',))

        # 4. Build valid receipt, then test expired, tampered hash, unapproved audit, and valid admission!
        good_oos = {
            'data_origin': 'REAL_IMPORTED_OFFLINE_ARCHIVE',
            'oos_count': 48,
            'mse_skill_vs_m0': 0.08,
            'multiple_testing': {'bh_fdr_pass': True},
        }
        oos_sha, rec_sha = dg.compute_evidence_receipt_hashes(
            receipt_id='REC-01', experiment_run_id='RUN-01', dataset_sha256='b' * 64,
            oos_report=good_oos, issued_at_utc='2026-12-09T00:00:00Z', expires_at_utc='2026-12-31T00:00:00Z',
            independent_audit_status='APPROVED_BY_INDEPENDENT_AUDIT', independent_auditor_id='CHAT_INDEPENDENT_AUDITOR',
        )
        valid_receipt = dg.ResearchEvidenceReceipt(
            receipt_id='REC-01', experiment_run_id='RUN-01', dataset_sha256='b' * 64,
            oos_report=good_oos, oos_report_sha256=oos_sha,
            issued_at_utc='2026-12-09T00:00:00Z', expires_at_utc='2026-12-31T00:00:00Z',
            independent_audit_status='APPROVED_BY_INDEPENDENT_AUDIT', independent_auditor_id='CHAT_INDEPENDENT_AUDITOR',
            receipt_sha256=rec_sha,
        )
        # Tampered hash rejected at construction
        with self.assertRaisesRegex(ValueError, 'OOS_REPORT_SHA256_MISMATCH'):
            dg.ResearchEvidenceReceipt(
                receipt_id='REC-01', experiment_run_id='RUN-01', dataset_sha256='b' * 64,
                oos_report=good_oos, oos_report_sha256='0' * 64,
                issued_at_utc='2026-12-09T00:00:00Z', expires_at_utc='2026-12-31T00:00:00Z',
                independent_audit_status='APPROVED_BY_INDEPENDENT_AUDIT', independent_auditor_id='CHAT_INDEPENDENT_AUDITOR',
                receipt_sha256=rec_sha,
            )
        # Expired receipt rejected
        with self.assertRaisesRegex(ValueError, 'EVIDENCE_RECEIPT_EXPIRED_OR_NOT_YET_VALID'):
            dg.EpistemicClaim(
                'C4', 'Expired', 'PREDICTIVE_CAPABILITY', 'REAL_IMPORTED_OFFLINE_ARCHIVE',
                supporting_source_ids=('FRED_ALFRED',), evidence_receipt=valid_receipt, as_of_utc='2027-01-05T00:00:00Z',
            )
        # Pending audit rejected
        p_oos_sha, p_rec_sha = dg.compute_evidence_receipt_hashes(
            receipt_id='REC-02', experiment_run_id='RUN-01', dataset_sha256='b' * 64,
            oos_report=good_oos, issued_at_utc='2026-12-09T00:00:00Z', expires_at_utc='2026-12-31T00:00:00Z',
            independent_audit_status='PENDING_INDEPENDENT_AUDIT', independent_auditor_id='CHAT_INDEPENDENT_AUDITOR',
        )
        pending_receipt = dg.ResearchEvidenceReceipt(
            receipt_id='REC-02', experiment_run_id='RUN-01', dataset_sha256='b' * 64,
            oos_report=good_oos, oos_report_sha256=p_oos_sha,
            issued_at_utc='2026-12-09T00:00:00Z', expires_at_utc='2026-12-31T00:00:00Z',
            independent_audit_status='PENDING_INDEPENDENT_AUDIT', independent_auditor_id='CHAT_INDEPENDENT_AUDITOR',
            receipt_sha256=p_rec_sha,
        )
        with self.assertRaisesRegex(ValueError, 'INDEPENDENT_AUDIT_APPROVAL_REQUIRED'):
            dg.EpistemicClaim(
                'C5', 'Pending', 'PREDICTIVE_CAPABILITY', 'REAL_IMPORTED_OFFLINE_ARCHIVE',
                supporting_source_ids=('FRED_ALFRED',), evidence_receipt=pending_receipt, as_of_utc='2026-12-10T00:00:00Z',
            )
        # Valid audited receipt succeeds
        admitted = dg.EpistemicClaim(
            'C6', 'Audited predictive signal', 'PREDICTIVE_CAPABILITY', 'REAL_IMPORTED_OFFLINE_ARCHIVE',
            supporting_source_ids=('FRED_ALFRED',), evidence_receipt=valid_receipt, as_of_utc='2026-12-10T00:00:00Z',
        )
        self.assertEqual(admitted.epistemic_level, 'PREDICTIVE_CAPABILITY')

    def test_07_causal_one_sided_filter_blocks_two_sided_leakage(self):
        for bad in ('HP_TWO_SIDED', 'BANDPASS_BK_CENTERED', 'BANDPASS_CF_FULL_SAMPLE',
                    'CENTERED_MOVING_AVERAGE', 'FULL_SAMPLE_ZSCORE', 'FULL_SAMPLE_PCA'):
            with self.assertRaisesRegex(ValueError, 'TWO_SIDED_FILTER_LEAKAGE_FORBIDDEN'):
                dg.assert_causal_filter_method(bad)

        series = [100.0 + 0.5 * i + 3.0 * math.sin(i / 4.0) for i in range(40)]

        def centered_ma_leaky(vals: list[float]) -> list[float | None]:
            out: list[float | None] = [None] * len(vals)
            for i in range(2, len(vals) - 2):
                out[i] = vals[i] - sum(vals[i - 2 : i + 3]) / 5.0
            return out

        leaky_audit = dg.audit_future_perturbation_invariance(centered_ma_leaky, series, shock_index=25)
        self.assertFalse(leaky_audit['causal_invariant'])
        self.assertEqual(leaky_audit['verdict'], 'FUTURE_LEAKAGE_DETECTED_TWO_SIDED_FILTER')

        for method in sorted(dg.APPROVED_CAUSAL_ONE_SIDED_FILTERS):
            audit = dg.audit_future_perturbation_invariance(
                lambda s, m=method: dg.causal_one_sided_detrend(s, window=6, method=m),
                series, shock_index=25,
            )
            self.assertTrue(audit['causal_invariant'], method)
            self.assertEqual(audit['max_pre_shock_abs_diff'], 0.0, method)

    def test_08_multiscale_vs_same_scale_contagion_perez_bis_minsky_and_crisis_early_warning(self):
        store = dg.SyntheticPITStore()
        as_of = '2026-12-09T09:00:00Z'
        store.add(_syn_obs('AI_HYPERSCALER_CAPEX_YOY_PCT', 55.0, '2026-09-30T00:00:00Z', '2026-11-01T00:00:00Z', source_id='SEC_EDGAR'))
        store.add(_syn_obs('AI_FREE_CASH_FLOW_MARGIN_PCT', 3.0, '2026-09-30T00:00:00Z', '2026-11-01T00:00:00Z', source_id='SEC_EDGAR'))
        store.add(_syn_obs('AI_DEBT_ISSUANCE_YOY_PCT', 40.0, '2026-09-30T00:00:00Z', '2026-11-01T00:00:00Z', source_id='SEC_EDGAR'))
        store.add(_syn_obs('AI_CIRCULAR_FINANCING_EXPOSURE_SCORE', 0.85, '2026-09-30T00:00:00Z', '2026-11-01T00:00:00Z', source_id='SEC_EDGAR'))
        store.add(_syn_obs('PRIVATE_CREDIT_STRESS_INDEX', 2.4, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z', source_id='OFR'))
        store.add(_syn_obs('OFR_FINANCIAL_STRESS_INDEX', 3.4, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z', source_id='OFR'))
        store.add(_syn_obs('HY_OAS_BPS', 710.0, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z', source_id='FRED_ALFRED'))
        store.add(_syn_obs('BANK_LIQUIDITY_STRESS_INDEX', 2.3, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z', source_id='FEDERAL_RESERVE'))
        store.add(_syn_obs('BIS_CREDIT_TO_GDP_GAP', 12.5, '2026-06-30T00:00:00Z', '2026-11-15T00:00:00Z', source_id='BIS'))
        store.add(_syn_obs('BIS_DEBT_SERVICE_RATIO', 19.2, '2026-06-30T00:00:00Z', '2026-11-15T00:00:00Z', source_id='BIS'))

        self.assertEqual(cd.evaluate_perez_tech_cycle(as_of, store, allow_synthetic=True)['phase_candidate'], 'TURNING_POINT_STRESS_CANDIDATE')
        self.assertEqual(cd.evaluate_bis_financial_cycle(as_of, store, allow_synthetic=True)['financial_cycle_state'], 'FINANCIAL_PEAK_STRESS_CANDIDATE')
        self.assertEqual(cd.evaluate_minsky_instability(as_of, store, allow_synthetic=True)['minsky_stage'], 'MINSKY_MOMENT_DELEVERAGING_ALERT')

        up = [10.0 + i * 1.2 for i in range(24)]
        down = [40.0 - i * 1.2 for i in range(24)]
        # P2-3: Distinct tiers -> TRUE_MULTISCALE; same tier -> SAME_SCALE_CROSS_ASSET_SYNCHRONIZATION
        res_multi = cd.analyze_multi_cycle_nesting(
            {'KITCHIN': up, 'JUGLAR': up, 'BIS_FIN': up},
            scale_tiers={'KITCHIN': 'SHORT_3_5Y', 'JUGLAR': 'MEDIUM_7_11Y', 'BIS_FIN': 'FINANCIAL_10_20Y'},
        )
        self.assertTrue(res_multi['is_true_multiscale'])
        self.assertEqual(res_multi['nesting_state'], 'TRUE_MULTISCALE_PHASE_RESONANCE_EXPANSION')
        res_same = cd.analyze_multi_cycle_nesting(
            {'BTC_1D': up, 'ETH_1D': up},
            scale_tiers={'BTC_1D': 'CRYPTO_1D_7D', 'ETH_1D': 'CRYPTO_1D_7D'},
        )
        self.assertFalse(res_same['is_true_multiscale'])
        self.assertEqual(res_same['classification_scope'], 'SAME_SCALE_CROSS_ASSET_SYNCHRONIZATION')
        res_conflict = cd.analyze_multi_cycle_nesting(
            {'KITCHIN': up, 'JUGLAR': down},
            scale_tiers={'KITCHIN': 'SHORT_3_5Y', 'JUGLAR': 'MEDIUM_7_11Y'},
        )
        self.assertEqual(res_conflict['nesting_state'], 'TRUE_MULTISCALE_CYCLE_CONFLICT')

        # Crisis early-warning matched-granularity KLR NSR + noise rejection
        n_per = 90
        crises = [1 if t in (30, 55, 80) else 0 for t in range(n_per)]
        lead_ind = [3.5 if any(0 < (c - t) <= 6 for c in (30, 55, 80)) else (0.1 * ((t * 7) % 5)) for t in range(n_per)]
        ew_good = cd.evaluate_crisis_early_warning(lead_ind, crises, indicator_name='SYN_LEAD', lead_window=6, data_origin='SYNTHETIC_TEST_ONLY')
        self.assertEqual(ew_good['crises_detected'], 3)
        self.assertGreater(ew_good['oos_incremental_vs_m0']['oos_auroc'], 0.85)
        self.assertEqual(ew_good['verdict'], 'SYNTHETIC_CRISIS_HARNESS_ONLY_NO_REAL_PREDICTIVE_CLAIM')

        rng = random.Random(20261210)
        noise_ind = [rng.gauss(0.0, 1.0) for _ in range(n_per)]
        ew_noise = cd.evaluate_crisis_early_warning(noise_ind, crises, indicator_name='NOISE_CTRL', lead_window=6, data_origin='REAL_IMPORTED_OFFLINE_ARCHIVE')
        self.assertEqual(ew_noise['verdict'], 'NO_OOS_EARLY_WARNING_INCREMENT_OVER_M0')


if __name__ == '__main__':
    unittest.main(verbosity=2)
