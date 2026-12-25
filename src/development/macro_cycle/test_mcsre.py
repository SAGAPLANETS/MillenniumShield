"""Offline functional & R2 adversarial test suite reproducing every Chat independent audit attack."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import random
import sqlite3
import tempfile
import unittest

from ..bus import schema as bus_schema
from ..collectors import release_binding
from ..forecast import shadow_forward_ledger as sfl
from . import cycle_dynamics as cd
from . import data_governance as dg
from . import engine as mcsre_engine
from . import experiments as exp
from . import hypothesis_registry as hreg
from . import knowledge_libraries as klib
from . import theory_modules as tm

_ZERO_HEX64 = '0' * 64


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


def _unverified_real_obs(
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
    prov_sha: str | None = _ZERO_HEX64,
    archive_ref: str | None = 'does-not-exist',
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


def _make_m0_m8_dataset(n_rows: int = 84, *, step_days: int = 30, horizon_days: int = 90, seed: int = 42) -> list[dict]:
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
    def test_01_p1_02_r2_pit_provenance_blocks_forged_hash_fake_archive_and_fake_receipt(self):
        # All 13 mandated data sources registered; all external fetch calls fail closed
        self.assertEqual(len(dg.DATA_SOURCE_CATALOG), 13)
        for sid in ('FRED_ALFRED', 'IMF', 'BIS', 'OECD', 'OFR', 'FEDERAL_RESERVE', 'WORLD_GOLD_COUNCIL',
                    'SEC_EDGAR', 'EIA', 'GDELT', 'ACLED', 'UCDP', 'OKX_AUTHORIZED_CRYPTO'):
            self.assertIn(sid, dg.DATA_SOURCE_CATALOG)
            with self.assertRaises(PermissionError):
                dg.request_live_external_fetch(sid)

        # Store namespace isolation
        real_store = dg.PITStore()
        syn_store = dg.SyntheticPITStore()
        with self.assertRaisesRegex(ValueError, 'SYNTHETIC_DATA_FORBIDDEN_IN_REAL_PIT_STORE'):
            real_store.add(_syn_obs('GOLD_NOMINAL_USD', 100.0, '2026-07-15T00:00:00Z', '2026-07-16T00:00:00Z'))
        with self.assertRaisesRegex(ValueError, 'REAL_DATA_FORBIDDEN_IN_SYNTHETIC_STORE'):
            syn_store.add(_unverified_real_obs('GOLD_NOMINAL_USD', 100.0, '2026-07-15T00:00:00Z', '2026-07-16T00:00:00Z'))

        # EXACT CHAT R2 ATTACK (P1-02-R2):
        # 5 fake gold prices 100, 99, 95, 90, 75 with provenance_receipt_sha256='0'*64,
        # release_archive_ref='does-not-exist', and self-declared VERIFIED_PIT_VINTAGE!
        for i, px in enumerate((100.0, 99.0, 95.0, 90.0, 75.0)):
            real_store.add(_unverified_real_obs(
                'GOLD_NOMINAL_USD', px,
                f'2026-{7+i:02d}-15T00:00:00Z', f'2026-{7+i:02d}-16T00:00:00Z',
                source_id='WORLD_GOLD_COUNCIL', unit='USD_OZ',
                quality_status='VERIFIED_PIT_VINTAGE',
                prov_sha=_ZERO_HEX64, archive_ref='does-not-exist',
            ))

        # MARKET_INFORMATION_REPLAY MUST reject all 5 unverified records (0 visible!)
        mkt_audit = real_store.query_as_of_with_audit(
            'GOLD_NOMINAL_USD', '2026-12-10T00:00:00Z', replay_mode='MARKET_INFORMATION_REPLAY', require_verified_pit=True,
        )
        self.assertEqual(mkt_audit['visible_count'], 0)
        self.assertEqual(mkt_audit['excluded_counts']['unverified_market_provenance'], 5)

        # SYSTEM_RECEIPT_REPLAY with require_verified_pit=True MUST ALSO reject caller-forged ingested_at!
        sys_audit = real_store.query_as_of_with_audit(
            'GOLD_NOMINAL_USD', '2026-12-10T00:00:00Z', replay_mode='SYSTEM_RECEIPT_REPLAY', require_verified_pit=True,
        )
        self.assertEqual(sys_audit['visible_count'], 0)
        self.assertEqual(sys_audit['excluded_counts']['unverified_system_receipt'], 5)

        # H02 evaluated on those 5 forged records MUST return INSUFFICIENT_EVIDENCE (NEVER SUPPORTED!)
        h02 = hreg.build_default_hypothesis_registry()['H02']
        ev_mkt = hreg.evaluate_hypothesis(h02, real_store, '2026-12-10T00:00:00Z', replay_mode='MARKET_INFORMATION_REPLAY')
        self.assertEqual(ev_mkt['status'], 'INSUFFICIENT_EVIDENCE')
        ev_sys = hreg.evaluate_hypothesis(h02, real_store, '2026-12-10T00:00:00Z', replay_mode='SYSTEM_RECEIPT_REPLAY')
        self.assertEqual(ev_sys['status'], 'INSUFFICIENT_EVIDENCE')

        # Signed archive importer fails closed on missing file, hash mismatch, AND untrusted signer!
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / 'fake_gold.csv'
            f.write_text('date,price\n2026-07-15,100\n', encoding='utf-8')
            f_sha = sha256(f.read_bytes()).hexdigest()
            sample = _unverified_real_obs('GOLD_NOMINAL_USD', 100.0, '2026-07-15T00:00:00Z', '2026-07-16T00:00:00Z', unit='USD_OZ')
            with self.assertRaisesRegex(ValueError, 'ARCHIVE_FILE_NOT_FOUND'):
                real_store.add_verified_from_signed_archive(
                    sample, archive_path=Path(td) / 'missing.csv', expected_archive_sha256=f_sha,
                    signer_key_id='self', signature_hex='a' * 128,
                )
            with self.assertRaisesRegex(ValueError, 'SIGNER_NOT_TRUSTED_FAIL_CLOSED'):
                real_store.add_verified_from_signed_archive(
                    sample, archive_path=f, expected_archive_sha256=f_sha,
                    signer_key_id='self', signature_hex='a' * 128,
                )

        # Canonical timestamp dedup, conflict detection, and unit mismatch still enforced
        store2 = dg.PITStore(on_conflict='RAISE')
        store2.add(_unverified_real_obs('CPI', 310.0, '2026-09-30T00:00:00Z', '2026-10-15T12:30:00Z', unit='IDX'))
        store2.add(_unverified_real_obs('CPI', 310.0, '2026-09-30T00:00:00+00:00', '2026-10-15T12:30:00+00:00', unit='IDX'))
        self.assertEqual(store2.duplicate_ignored_count, 1)
        with self.assertRaisesRegex(ValueError, 'CONFLICTING_PIT_OBSERVATION'):
            store2.add(_unverified_real_obs('CPI', 315.0, '2026-09-30T00:00:00+00:00', '2026-10-15T12:30:00Z', unit='IDX'))
        with self.assertRaisesRegex(ValueError, 'UNIT_MISMATCH_FOR_SERIES'):
            store2.add(_unverified_real_obs('CPI', 312.0, '2026-10-31T00:00:00Z', '2026-11-15T12:30:00Z', unit='PCT'))

    def test_02_p1_01_r2_hypothesis_full_identity_anchor_dataclasses_replace_and_coverage(self):
        reg = hreg.build_default_hypothesis_registry()
        h02 = reg['H02']

        # Direct & nested mutation blocked
        with self.assertRaises(TypeError):
            h02.confirmation_criteria['threshold'] = -1.0  # type: ignore[index]
        with self.assertRaises(TypeError):
            h02.evaluation_window['start_utc'] = '2025-01-01T00:00:00Z'  # type: ignore[index]

        # EXACT CHAT R2 ATTACK (P1-01-R2):
        # dataclasses.replace swapping initial_registration_commit_sha, sealed_registry_json_sha256,
        # source, and source_verified MUST ALL FAIL!
        with self.assertRaisesRegex(ValueError, 'SEALED_ANCHOR_SOURCE_METADATA_MISMATCH'):
            replace(h02, source='FAMOUS_PROPHET', source_verified=True)
        with self.assertRaisesRegex(ValueError, 'SEALED_REGISTRATION_EVIDENCE_MISMATCH'):
            forged_ev = dict(h02.registration_evidence)
            forged_ev['initial_registration_commit_sha'] = 'f' * 40
            forged_ev['sealed_registry_json_sha256'] = 'e' * 64
            replace(h02, registration_evidence=forged_ev)
        with self.assertRaisesRegex(ValueError, 'SEALED_ANCHOR_PUBLICATION_TIME_MISMATCH'):
            replace(h02, original_publication_time='2025-01-01T00:00:00Z')
        with self.assertRaisesRegex(ValueError, 'ORIGINAL_REGISTRATION_MUTATED_WITH_EVALUATION_STATE'):
            replace(h02, status='SUPPORTED')

        # P1-01-R2 #4: Formal evaluation BEFORE registered_at MUST NOT produce SUPPORTED/REJECTED!
        empty_real = dg.PITStore()
        pre_reg = hreg.evaluate_hypothesis(h02, empty_real, '2026-12-08T23:59:59Z')
        self.assertEqual(pre_reg['status'], 'NOT_EVALUABLE')
        self.assertEqual(pre_reg['reason'], 'FORMAL_EVALUATION_BEFORE_REGISTRATION_FORBIDDEN')

        # P1-02-R2 #7: Window end with only 5 sparse observations (mild drawdown) MUST NOT declare REJECTED!
        syn_sparse = dg.SyntheticPITStore()
        for i, px in enumerate((2800.0, 2790.0, 2780.0, 2770.0, 2760.0)):
            syn_sparse.add(_syn_obs('GOLD_NOMINAL_USD', px, f'2026-{7+i:02d}-15T00:00:00Z', f'2026-{7+i:02d}-16T00:00:00Z', source_id='WORLD_GOLD_COUNCIL'))
        ev_sparse_end = hreg.evaluate_hypothesis(h02, syn_sparse, '2027-01-05T00:00:00Z', allow_synthetic_dry_run=True)
        self.assertEqual(ev_sparse_end['status'], 'NOT_EVALUABLE')
        self.assertEqual(ev_sparse_end['synthetic_dry_run_preview']['outcome'], 'INSUFFICIENT_EVIDENCE')
        self.assertEqual(ev_sparse_end['synthetic_dry_run_preview']['reason'], 'INCOMPLETE_WINDOW_COVERAGE_CANNOT_REJECT')

        # H03..H07 unimplemented evaluators return NOT_EVALUABLE
        res_h04 = hreg.evaluate_hypothesis(reg['H04'], empty_real, '2027-06-01T00:00:00Z')
        self.assertEqual(res_h04['status'], 'NOT_EVALUABLE')
        self.assertEqual(res_h04['reason'], 'HYPOTHESIS_EVALUATOR_NOT_IMPLEMENTED_YET')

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

        self.assertEqual(tm.evaluate_political_economic_cycle(as_of, store, allow_synthetic=True)['presidential_cycle_phase'], 'MIDTERM_YEAR_2')
        self.assertEqual(tm.evaluate_gold_cycle(as_of, store, allow_synthetic=True)['status'], 'DESCRIPTIVE_RESEARCH_ONLY')
        self.assertEqual(tm.evaluate_systemic_financial_risk(as_of, store, allow_synthetic=True)['risk_regime'], 'SYSTEMIC_FINANCIAL_CRISIS')
        mod_f = tm.evaluate_geopolitical_events(as_of, [
            dict(event_id='G1', region='EU', category='WAR', conflict_state='NEGOTIATION', source_verification_tier='GDELT', verified_official_source=False, publication_time='2026-12-01T01:00:00Z', available_at='2026-12-01T01:00:00Z'),
            dict(event_id='G2', region='EU', category='WAR', conflict_state='TEMPORARY_CEASEFIRE', source_verification_tier='UCDP_VERIFIED', verified_official_source=True, publication_time='2026-12-02T02:00:00Z', available_at='2026-12-02T02:00:00Z'),
        ])
        self.assertEqual(len(mod_f['rejected_unverified_or_future']), 1)
        self.assertEqual(len(mod_f['verified_events']), 1)

    def test_04_p1_04_r2_attacks_a_b_c_floors_hac_binding_and_bypass_closures(self):
        dataset = _make_m0_m8_dataset(n_rows=84, step_days=30, horizon_days=90, seed=42)

        # EXACT CHAT R2 ATTACK A (P1-04-R2):
        # Hashing a synthetic dataset & passing an unverified PITStore MUST FAIL!
        unverified_store = dg.PITStore()
        unverified_store.add(_unverified_real_obs('BTC-USDT-SWAP_1D_CLOSE', 50000.0, '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z', source_id='OKX_AUTHORIZED_CRYPTO'))
        spoof_prov = exp.RealDatasetProvenance(
            dataset_sha256=dg.canonical_sha256(dataset),
            source_ids=('OKX_AUTHORIZED_CRYPTO',),
            required_series_ids=('BTC-USDT-SWAP_1D_CLOSE',),
            pit_store=unverified_store,
            replay_mode='MARKET_INFORMATION_REPLAY',
            as_of_utc='2026-12-10T00:00:00Z',
        )
        with self.assertRaisesRegex(ValueError, 'NO_STORE_VERIFIED_PIT_RECORDS'):
            exp.run_m0_m8_controlled_experiments(dataset, data_origin='REAL_IMPORTED_OFFLINE_ARCHIVE', real_provenance=spoof_prov)

        # EXACT CHAT R2 ATTACK B (P1-04-R2):
        # Only 2 observations (1926 & 2026) -> nominal upper bound = 25.0, BUT continuous estimated_effective_cycles = 0.0!
        two_pt = [
            dict(decision_time_utc='1926-01-01T00:00:00Z', target_start_utc='1926-01-01T00:00:00Z', target_maturity_utc='1926-02-01T00:00:00Z'),
            dict(decision_time_utc='2026-01-01T00:00:00Z', target_start_utc='2026-01-01T00:00:00Z', target_maturity_utc='2026-02-01T00:00:00Z'),
        ]
        c_audit = exp.compute_auditable_effective_macro_cycles(two_pt, reference_cycle_years=4.0)
        self.assertGreaterEqual(c_audit['nominal_cycle_coverage_upper_bound'], 24.9)
        self.assertEqual(c_audit['continuously_covered_nominal_cycles'], 0)
        self.assertIsNone(c_audit['statistically_independent_effective_cycles'])
        self.assertTrue(c_audit['coverage_is_not_independence_proof'])

        # P1-04-R2 #5: Shortening reference_cycle_years or lowering sample floors MUST FAIL!
        with self.assertRaisesRegex(ValueError, 'FORMAL_MACRO_CYCLE_FLOOR_VIOLATION'):
            exp.run_m0_m8_controlled_experiments(dataset, data_origin='SYNTHETIC_TEST_ONLY', reference_cycle_years=0.5)
        with self.assertRaisesRegex(ValueError, 'FORMAL_MACRO_CYCLE_FLOOR_VIOLATION'):
            exp.run_m0_m8_controlled_experiments(dataset, data_origin='SYNTHETIC_TEST_ONLY', min_effective_macro_cycles=2.0)

        # EXACT CHAT R2 ATTACK C (P1-04-R2):
        # ActiveBaselineBenchmark with model_id='FAKE', p_up=2.0, or fake ledger MUST FAIL!
        fake_preds = {dataset[0]['decision_time_utc']: {'vintage_id': 'V1', 'y_hat': 0.01, 'p_up': 2.0}}
        with self.assertRaisesRegex(ValueError, 'UNKNOWN_ACTIVE_BASELINE_MODEL:FAKE'):
            exp.ActiveBaselineBenchmark(
                model_id='FAKE', model_version='1.0', expected_instrument='BTC-USDT-SWAP', expected_horizon_seconds=14400,
                ledger_sqlite_path='does_not_exist.sqlite',
                predictions_by_decision_utc=fake_preds, evidence_sha256=dg.canonical_sha256(fake_preds),
            ).verify()
        with self.assertRaisesRegex(ValueError, 'INVALID_BASELINE_PROBABILITY_OUT_OF_RANGE'):
            exp.ActiveBaselineBenchmark(
                model_id='SLIM_STEP05_FLOW_V3', model_version='3.0', expected_instrument='BTC-USDT-SWAP', expected_horizon_seconds=14400,
                ledger_sqlite_path='does_not_exist.sqlite',
                predictions_by_decision_utc=fake_preds, evidence_sha256=dg.canonical_sha256(fake_preds),
            ).verify()
        ok_p = {dataset[0]['decision_time_utc']: {'vintage_id': 'V1', 'y_hat': 0.01, 'p_up': 0.55}}
        with self.assertRaisesRegex(ValueError, 'ACTIVE_BASELINE_LEDGER_NOT_FOUND'):
            exp.ActiveBaselineBenchmark(
                model_id='SLIM_STEP05_FLOW_V3', model_version='3.0', expected_instrument='BTC-USDT-SWAP', expected_horizon_seconds=14400,
                ledger_sqlite_path='does_not_exist.sqlite',
                predictions_by_decision_utc=ok_p, evidence_sha256=dg.canonical_sha256(ok_p),
            ).verify()

        # P1-04-R2 #9: Overlapping 90d horizon / 30d cadence automatically forces derived_min_hac_lag >= 2!
        res_syn = exp.run_m0_m8_controlled_experiments(dataset, data_origin='SYNTHETIC_TEST_ONLY', horizon_steps_for_hac=1)
        self.assertGreaterEqual(res_syn['purge_embargo_config']['derived_min_hac_lag'], 2)
        self.assertGreaterEqual(res_syn['purge_embargo_config']['hac_lag_used'], 2)
        self.assertEqual(res_syn['overall_verdict'], 'SYNTHETIC_EXPERIMENT_HARNESS_VERIFIED_NO_REAL_EDGE_CLAIMED')

        # Missing value & temporal leakage still hard-blocked
        bad_missing = [dict(r) for r in dataset]
        bad_missing[5]['epu_z'] = None
        with self.assertRaisesRegex(ValueError, 'MISSING_OR_NONFINITE_FEATURE'):
            exp.run_m0_m8_controlled_experiments(bad_missing, data_origin='SYNTHETIC_TEST_ONLY')

        # P1-04-R2 #10: Crisis early-warning, nesting, and contagion CANNOT bypass real PIT provenance!
        with self.assertRaisesRegex(ValueError, 'UNVERIFIED_REAL_DATA_PROVENANCE'):
            cd.evaluate_crisis_early_warning([1.0] * 40, [0] * 40, indicator_name='X', data_origin='REAL_IMPORTED_OFFLINE_ARCHIVE')
        with self.assertRaisesRegex(ValueError, 'UNVERIFIED_REAL_DATA_PROVENANCE'):
            cd.analyze_multi_cycle_nesting({'A': [1.0] * 20, 'B': [2.0] * 20}, data_origin='REAL_IMPORTED_OFFLINE_ARCHIVE')
        with self.assertRaisesRegex(ValueError, 'UNVERIFIED_REAL_DATA_PROVENANCE'):
            cd.analyze_cross_asset_contagion([1.0] * 20, [0.1] * 20, source_name='A', target_name='B', data_origin='REAL_IMPORTED_OFFLINE_ARCHIVE')

    def test_05_seven_horizon_engine_separates_state_description_from_forecast(self):
        store = dg.PITStore()
        rep = mcsre_engine.run_mcsre_research_snapshot('2026-12-09T09:00:00Z', store, local_okx_sqlite=None, allow_synthetic=False)
        self.assertEqual(rep['RUNTIME_PERMISSION'], 'OFFLINE_RESEARCH_ONLY')
        self.assertEqual(rep['blocked_external_sources_count'], 12)
        for h_name, h_obj in rep['horizons'].items():
            self.assertFalse(h_obj['is_forecast'], h_name)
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
        self.assertEqual(sha_before, sha_after)
        self.assertTrue(rep['local_okx_ingestion']['readonly_bus_enforced'])
        self.assertGreater(rep['local_okx_ingestion']['daily_bars_loaded'], 200)
        self.assertFalse(rep['local_causal_multi_cycle_nesting']['is_true_multiscale'])

    def test_06_p1_03_r2_fail_closed_independent_audit_and_all_forgery_attacks(self):
        # Verify trust anchors are intentionally EMPTY (fail-closed, zero self-generated keys!)
        self.assertEqual(len(dg.TRUSTED_INDEPENDENT_AUDIT_PUBKEYS), 0)
        self.assertEqual(len(dg.TRUSTED_PIT_ARCHIVE_PUBKEYS), 0)

        def _make_bundle(
            *,
            claim_id: str = 'C1',
            run_id: str = 'not-run',
            ds_sha: str = _ZERO_HEX64,
            oos_rep: dict | None = None,
            causal_ev: dict | None = None,
        ) -> dg.ResearchEvidenceBundle:
            rep = oos_rep if oos_rep is not None else {
                'experiment_run_id': run_id,
                'data_origin': 'REAL_IMPORTED_OFFLINE_ARCHIVE',
                'oos_count': 48,
                'mse_skill_vs_m0': 0.08,
                'multiple_testing': {'bh_fdr_pass': True},
            }
            os_sha, b_sha = dg.compute_evidence_bundle_hashes(
                claim_id=claim_id, experiment_run_id=run_id, dataset_sha256=ds_sha,
                model_id='M4_GOLD', model_version='1.0', forecast_horizon='30D', applicable_scope='OFFLINE_RESEARCH',
                oos_report=rep, causal_identification_evidence=causal_ev,
            )
            return dg.ResearchEvidenceBundle(
                claim_id=claim_id, experiment_run_id=run_id, dataset_sha256=ds_sha,
                model_id='M4_GOLD', model_version='1.0', forecast_horizon='30D', applicable_scope='OFFLINE_RESEARCH',
                oos_report=rep, oos_report_sha256=os_sha, bundle_sha256=b_sha,
                causal_identification_evidence=causal_ev,
            )

        def _make_self_signed_approval(bundle: dg.ResearchEvidenceBundle, *, claim_id: str | None = None, status: str = 'APPROVED_BY_INDEPENDENT_AUDIT') -> dg.IndependentAuditApproval:
            # Even if attacker generates their own Ed25519 key and signs the exact approval bytes!
            seed = bytes.fromhex('11' * 32)
            tmp = dg.IndependentAuditApproval(
                approval_id='APPR-SELF-1', auditor_key_id='CHAT_INDEPENDENT_AUDITOR',
                bound_claim_id=claim_id or bundle.claim_id,
                bound_experiment_run_id=bundle.experiment_run_id,
                bound_dataset_sha256=bundle.dataset_sha256,
                bound_model_id=bundle.model_id, bound_model_version=bundle.model_version,
                bound_horizon=bundle.forecast_horizon, bound_scope=bundle.applicable_scope,
                approved_bundle_sha256=bundle.bundle_sha256,
                issued_at_utc='2026-12-09T00:00:00Z', expires_at_utc='2026-12-31T00:00:00Z',
                approval_status=status, signature_hex='00' * 64,
            )
            sig = release_binding.ed25519_sign(seed, dg.approval_signing_payload(tmp)).hex()
            return replace(tmp, signature_hex=sig)

        # 1. EXACT CHAT R2 ATTACK (P1-03-R2): self-signed approval with experiment_run_id='not-run',
        #    dataset_sha256='0'*64, CHAT_INDEPENDENT_AUDITOR, APPROVED_BY_INDEPENDENT_AUDIT -> MUST FAIL CLOSED!
        b_chat = _make_bundle()
        a_chat = _make_self_signed_approval(b_chat)
        with self.assertRaisesRegex(ValueError, 'FAIL_CLOSED_NO_EXTERNAL_AUDITOR_PUBKEY_INSTALLED'):
            dg.EpistemicClaim(
                'C1', 'Self-approved fake prediction', 'PREDICTIVE_CAPABILITY', 'REAL_IMPORTED_OFFLINE_ARCHIVE',
                supporting_source_ids=('FRED_ALFRED',), evidence_bundle=b_chat, audit_approval=a_chat,
                as_of_utc='2026-12-10T00:00:00Z',
            )

        # 2. Fake data_origin enum in OOS report rejected BEFORE signature check!
        b_bad_origin = _make_bundle(oos_rep={
            'experiment_run_id': 'not-run', 'data_origin': 'TRUST_ME_BRO',
            'oos_count': 48, 'mse_skill_vs_m0': 0.1, 'multiple_testing': {'bh_fdr_pass': True},
        })
        with self.assertRaisesRegex(ValueError, 'INVALID_REPORT_DATA_ORIGIN'):
            dg.EpistemicClaim(
                'C1', 'Bad origin', 'PREDICTIVE_CAPABILITY', 'REAL_IMPORTED_OFFLINE_ARCHIVE',
                supporting_source_ids=('FRED_ALFRED',), evidence_bundle=b_bad_origin,
                audit_approval=_make_self_signed_approval(b_bad_origin), as_of_utc='2026-12-10T00:00:00Z',
            )

        # 3. Non-finite numeric (NaN/inf) in OOS report rejected!
        with self.assertRaises(ValueError):
            _make_bundle(oos_rep={
                'experiment_run_id': 'not-run', 'data_origin': 'REAL_IMPORTED_OFFLINE_ARCHIVE',
                'oos_count': 48, 'mse_skill_vs_m0': float('inf'), 'multiple_testing': {'bh_fdr_pass': True},
            })

        # 4. Cross-claim / cross-experiment approval reuse rejected!
        b_other = _make_bundle(claim_id='C_OTHER', run_id='RUN-2')
        with self.assertRaisesRegex(ValueError, 'APPROVAL_SCOPE_OR_EXPERIMENT_BINDING_MISMATCH'):
            dg.EpistemicClaim(
                'C_OTHER', 'Reused approval', 'PREDICTIVE_CAPABILITY', 'REAL_IMPORTED_OFFLINE_ARCHIVE',
                supporting_source_ids=('FRED_ALFRED',), evidence_bundle=b_other,
                audit_approval=a_chat, as_of_utc='2026-12-10T00:00:00Z',
            )

        # 5. Causal inference without actual identification diagnostic evidence rejected!
        b_no_causal = _make_bundle(claim_id='C_CAUSAL', causal_ev=None)
        with self.assertRaisesRegex(ValueError, 'CAUSAL_IDENTIFICATION_EVIDENCE_REQUIRED'):
            dg.EpistemicClaim(
                'C_CAUSAL', 'Unproven causality', 'CAUSAL_INFERENCE', 'REAL_IMPORTED_OFFLINE_ARCHIVE',
                supporting_source_ids=('FRED_ALFRED',), identification_design='INSTRUMENTAL_VARIABLE',
                evidence_bundle=b_no_causal, audit_approval=_make_self_signed_approval(b_no_causal),
                as_of_utc='2026-12-10T00:00:00Z',
            )

        # 6. Libraries & 9 R1 macro indicators intact
        lib_rep = klib.export_unified_libraries_report()
        self.assertEqual(lib_rep['counts']['theories'], 10)
        self.assertEqual(lib_rep['counts']['candidate_macro_contracts'], 3)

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

        self.assertFalse(dg.audit_future_perturbation_invariance(centered_ma_leaky, series, shock_index=25)['causal_invariant'])
        for method in sorted(dg.APPROVED_CAUSAL_ONE_SIDED_FILTERS):
            audit = dg.audit_future_perturbation_invariance(
                lambda s, m=method: dg.causal_one_sided_detrend(s, window=6, method=m), series, shock_index=25,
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
        res_multi = cd.analyze_multi_cycle_nesting(
            {'KITCHIN': up, 'JUGLAR': up, 'BIS_FIN': up},
            scale_tiers={'KITCHIN': 'SHORT_3_5Y', 'JUGLAR': 'MEDIUM_7_11Y', 'BIS_FIN': 'FINANCIAL_10_20Y'},
        )
        self.assertTrue(res_multi['is_true_multiscale'])
        res_same = cd.analyze_multi_cycle_nesting(
            {'BTC_1D': up, 'ETH_1D': up},
            scale_tiers={'BTC_1D': 'CRYPTO_1D_7D', 'ETH_1D': 'CRYPTO_1D_7D'},
        )
        self.assertFalse(res_same['is_true_multiscale'])
        res_conflict = cd.analyze_multi_cycle_nesting(
            {'KITCHIN': up, 'JUGLAR': down},
            scale_tiers={'KITCHIN': 'SHORT_3_5Y', 'JUGLAR': 'MEDIUM_7_11Y'},
        )
        self.assertEqual(res_conflict['nesting_state'], 'TRUE_MULTISCALE_CYCLE_CONFLICT')

        n_per = 90
        crises = [1 if t in (30, 55, 80) else 0 for t in range(n_per)]
        lead_ind = [3.5 if any(0 < (c - t) <= 6 for c in (30, 55, 80)) else (0.1 * ((t * 7) % 5)) for t in range(n_per)]
        ew_good = cd.evaluate_crisis_early_warning(lead_ind, crises, indicator_name='SYN_LEAD', lead_window=6, data_origin='SYNTHETIC_TEST_ONLY')
        self.assertEqual(ew_good['crises_detected'], 3)
        self.assertGreater(ew_good['oos_incremental_vs_m0']['oos_auroc'], 0.85)
        self.assertEqual(ew_good['verdict'], 'SYNTHETIC_CRISIS_HARNESS_ONLY_NO_REAL_PREDICTIVE_CLAIM')

    def test_09_r3_bus_1to1_row_binding_pit_dataset_binding_and_ledger_1to1_verification(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            # --- R3 #1: Build real Bus V5 SQLite and verify 1-to-1 binding blocks every spoofed field ---
            bus_db = td_path / 'step02_r3.sqlite'
            b = bus_schema.Bus(bus_db)
            b.initialize()
            body = b'{"code":"0","data":[["1765238400000","50000","51000","49500","50500","100"]]}'
            raw_sha = sha256(body).hexdigest()
            recv_ts = '2026-12-09T00:00:05.000000Z'
            close_ts = '2026-12-09T00:00:00.000000Z'
            open_ts = '2026-12-08T00:00:00.000000Z'
            rk = 'OKX|BTC-USDT-SWAP|1D|TRADE|2026-12-08T00:00:00+00:00'
            with b.submit() as wr:
                rid = wr.raw(
                    receipt_key='r3-raw-1', source_type='REAL_OBSERVED_UNVERIFIED', source='OKX',
                    request={'path': '/api/v5/market/candles'}, http_status=200,
                    system_received_at=recv_ts, sha256=raw_sha, body=body,
                )
                wr.append(
                    'market_bars', record_key=rk, revision=1, raw_id=rid,
                    event_time=close_ts, first_published_at=close_ts, system_received_at=recv_ts,
                    exchange='OKX', instrument='BTC-USDT-SWAP', interval='1D', price_basis='TRADE',
                    open_at=open_ts, close_at=close_ts, open='50000', high='51000', low='49500', close='50500',
                    volume='100', closed=1,
                )
                wr.causal_time(
                    raw_id=rid, record_key=rk, track='CANDLE_1D',
                    exchange_event_at=close_ts, local_received_at=recv_ts, persisted_at=recv_ts,
                    clock_epoch=1, uncertainty_seconds='0.5', effective_available_at='2026-12-09T00:00:06.000000Z',
                    qualification_status='QUALIFIED', quarantine_reason=None, boot_session_id='boot-r3',
                )

            def _bus_obs(**kw):
                base = dict(
                    series_id='BTC-USDT-SWAP_1D_CLOSE', value=50500.0,
                    observation_time=close_ts, publication_time=close_ts,
                    available_at=recv_ts, ingested_at=recv_ts, vintage='rev-1',
                    source_id='OKX_AUTHORIZED_CRYPTO', quality_status='CAUSAL_QUALIFIED_LIVE_RECEIPT',
                    data_origin='REAL_OBSERVED_LOCAL_SEALED', unit='USDT',
                    provenance_receipt_sha256=raw_sha, release_archive_ref=f'BUS_V5:{bus_db.name}:raw_id={rid}',
                )
                base.update(kw)
                return dg.PITObservation(**base)

            store = dg.PITStore()
            # Spoofed close value bound to valid raw_id -> REJECTED!
            with self.assertRaisesRegex(ValueError, 'VALUE_MISMATCH'):
                store.add_verified_from_local_bus(_bus_obs(value=99999.0), bus_db_path=bus_db, raw_id=rid, raw_sha256=raw_sha, record_key=rk, revision=1, causal_qualified=True)
            # Spoofed asset / series_id bound to valid raw_id -> REJECTED!
            with self.assertRaisesRegex(ValueError, 'SERIES_ASSET_MISMATCH'):
                store.add_verified_from_local_bus(_bus_obs(series_id='ETH-USDT-SWAP_1D_CLOSE'), bus_db_path=bus_db, raw_id=rid, raw_sha256=raw_sha, record_key=rk, revision=1, causal_qualified=True)
            # Spoofed unit -> REJECTED!
            with self.assertRaisesRegex(ValueError, 'UNIT_MISMATCH'):
                store.add_verified_from_local_bus(_bus_obs(unit='USD'), bus_db_path=bus_db, raw_id=rid, raw_sha256=raw_sha, record_key=rk, revision=1, causal_qualified=True)
            # Spoofed quality status -> REJECTED!
            with self.assertRaisesRegex(ValueError, 'QUALITY_STATUS_MISMATCH'):
                store.add_verified_from_local_bus(_bus_obs(quality_status='PROVISIONAL_UNREVISED'), bus_db_path=bus_db, raw_id=rid, raw_sha256=raw_sha, record_key=rk, revision=1, causal_qualified=True)
            # Exact 1-to-1 matching Bus row -> ACCEPTED!
            store.add_verified_from_local_bus(_bus_obs(), bus_db_path=bus_db, raw_id=rid, raw_sha256=raw_sha, record_key=rk, revision=1, causal_qualified=True)

            # --- R3 #2: Row-level dataset binding rejects unbound tabular dataset & tampered dict value ---
            ds = _make_m0_m8_dataset(n_rows=40, step_days=30, horizon_days=30, seed=7)
            unbound_prov = exp.RealDatasetProvenance(
                dataset_sha256=dg.canonical_sha256(ds),
                source_ids=('OKX_AUTHORIZED_CRYPTO',),
                required_series_ids=('BTC-USDT-SWAP_1D_CLOSE',),
                pit_store=store,
                replay_mode='SYSTEM_RECEIPT_REPLAY',
                as_of_utc='2026-12-09T01:00:00Z',
            )
            with self.assertRaisesRegex(ValueError, 'ROW_LEVEL_FEATURE_AND_TARGET_MAPPING_REQUIRED'):
                unbound_prov.verify_against(ds)

            tampered_dict = {'BTC_SERIES': [50501.0]}  # +1.0 off from certified 50500.0!
            dict_prov = exp.RealDatasetProvenance(
                dataset_sha256=dg.canonical_sha256(tampered_dict),
                source_ids=('OKX_AUTHORIZED_CRYPTO',),
                required_series_ids=('BTC-USDT-SWAP_1D_CLOSE',),
                pit_store=store,
                replay_mode='SYSTEM_RECEIPT_REPLAY',
                as_of_utc='2026-12-09T01:00:00Z',
                series_key_map={'BTC_SERIES': 'BTC-USDT-SWAP_1D_CLOSE'},
            )
            with self.assertRaisesRegex(ValueError, 'SERIES_VALUE_MISMATCH'):
                dict_prov.verify_against(tampered_dict)

            # --- R3 #3: Row-by-row ActiveBaselineBenchmark 1-to-1 ledger verification ---
            ledger_db = td_path / 'shadow_r3.sqlite'
            con = sqlite3.connect(ledger_db)
            for stmt in sfl._DDL:
                con.execute(stmt)
            issued_ts = '2026-12-08T00:00:00.000000Z'
            target_end = '2026-12-08T04:00:00.000000Z'
            settled_ts = '2026-12-08T04:01:00.000000Z'
            con.execute(
                """INSERT INTO shadow_vintages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    'V-R3-01', 'SLIM_STEP05_FLOW_V3', 'BTC-USDT-SWAP', 14400,
                    issued_ts, target_end, 50000.0, 0.62, 49000.0, 50500.0, 52000.0,
                    'a' * 64, json.dumps({'model_version': '3.0'}),
                ),
            )
            con.execute(
                """INSERT INTO shadow_settlements VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    'V-R3-01', settled_ts, target_end, settled_ts, 50600.0, 1,
                    0.1444, 0.1, 0.1, 0.1, 0.1, 1, 'b' * 64,
                ),
            )
            con.commit()
            con.close()

            exact_preds = {issued_ts: {'vintage_id': 'V-R3-01', 'y_hat': 0.01, 'p_up': 0.62}}
            ok_bench = exp.ActiveBaselineBenchmark(
                model_id='SLIM_STEP05_FLOW_V3', model_version='3.0',
                expected_instrument='BTC-USDT-SWAP', expected_horizon_seconds=14400,
                ledger_sqlite_path=str(ledger_db),
                predictions_by_decision_utc=exact_preds,
                evidence_sha256=dg.canonical_sha256(exact_preds),
            ).verify()
            self.assertTrue(ok_bench['verified'])
            self.assertEqual(ok_bench['row_by_row_verified_count'], 1)

            # Tampered p_up, y_hat, version, horizon, or unsettled vintage MUST ALL FAIL!
            bad_p = {issued_ts: {'vintage_id': 'V-R3-01', 'y_hat': 0.01, 'p_up': 0.70}}
            with self.assertRaisesRegex(ValueError, 'ACTIVE_BASELINE_ROW_P_UP_MISMATCH'):
                exp.ActiveBaselineBenchmark(
                    model_id='SLIM_STEP05_FLOW_V3', model_version='3.0',
                    expected_instrument='BTC-USDT-SWAP', expected_horizon_seconds=14400,
                    ledger_sqlite_path=str(ledger_db), predictions_by_decision_utc=bad_p,
                    evidence_sha256=dg.canonical_sha256(bad_p),
                ).verify()
            bad_y = {issued_ts: {'vintage_id': 'V-R3-01', 'y_hat': 0.05, 'p_up': 0.62}}
            with self.assertRaisesRegex(ValueError, 'ACTIVE_BASELINE_ROW_YHAT_MISMATCH'):
                exp.ActiveBaselineBenchmark(
                    model_id='SLIM_STEP05_FLOW_V3', model_version='3.0',
                    expected_instrument='BTC-USDT-SWAP', expected_horizon_seconds=14400,
                    ledger_sqlite_path=str(ledger_db), predictions_by_decision_utc=bad_y,
                    evidence_sha256=dg.canonical_sha256(bad_y),
                ).verify()
            with self.assertRaisesRegex(ValueError, 'ACTIVE_BASELINE_ROW_VERSION_MISMATCH'):
                exp.ActiveBaselineBenchmark(
                    model_id='SLIM_STEP05_FLOW_V3', model_version='9.9',
                    expected_instrument='BTC-USDT-SWAP', expected_horizon_seconds=14400,
                    ledger_sqlite_path=str(ledger_db), predictions_by_decision_utc=exact_preds,
                    evidence_sha256=dg.canonical_sha256(exact_preds),
                ).verify()
            with self.assertRaisesRegex(ValueError, 'ACTIVE_BASELINE_ROW_HORIZON_MISMATCH'):
                exp.ActiveBaselineBenchmark(
                    model_id='SLIM_STEP05_FLOW_V3', model_version='3.0',
                    expected_instrument='BTC-USDT-SWAP', expected_horizon_seconds=86400,
                    ledger_sqlite_path=str(ledger_db), predictions_by_decision_utc=exact_preds,
                    evidence_sha256=dg.canonical_sha256(exact_preds),
                ).verify()
            bad_vid = {issued_ts: {'vintage_id': 'V-NONEXISTENT', 'y_hat': 0.01, 'p_up': 0.62}}
            with self.assertRaisesRegex(ValueError, 'ACTIVE_BASELINE_ROW_NOT_ISSUED_OR_UNSETTLED'):
                exp.ActiveBaselineBenchmark(
                    model_id='SLIM_STEP05_FLOW_V3', model_version='3.0',
                    expected_instrument='BTC-USDT-SWAP', expected_horizon_seconds=14400,
                    ledger_sqlite_path=str(ledger_db), predictions_by_decision_utc=bad_vid,
                    evidence_sha256=dg.canonical_sha256(bad_vid),
                ).verify()


if __name__ == '__main__':
    unittest.main(verbosity=2)
