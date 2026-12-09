"""Offline functional & adversarial test suite for Macro Cycle & Systemic Risk Engine (MCSRE)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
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


def _obs(
    series_id: str,
    value: float,
    obs_t: str,
    pub_t: str,
    avl_t: str | None = None,
    *,
    vintage: str = 'v1',
    source_id: str = 'FRED_ALFRED',
    origin: str = 'SYNTHETIC_TEST_ONLY',
) -> dg.PITObservation:
    avl = avl_t or pub_t
    return dg.PITObservation(
        series_id=series_id,
        value=value,
        observation_time=obs_t,
        publication_time=pub_t,
        available_at=avl,
        vintage=vintage,
        ingested_at=avl,
        source_id=source_id,
        quality_status='SYNTHETIC_TEST_FIXTURE' if origin == 'SYNTHETIC_TEST_ONLY' else 'VERIFIED_PIT_VINTAGE',
        data_origin=origin,
    )


class MCSRETests(unittest.TestCase):
    def test_01_pit_governance_blocks_lookahead_revisions_and_unauthorized_network(self):
        # All 13 mandated data sources registered (incl. OFR); 12 external sources network-blocked
        self.assertEqual(len(dg.DATA_SOURCE_CATALOG), 13)
        for sid in ('FRED_ALFRED', 'IMF', 'BIS', 'OECD', 'OFR', 'FEDERAL_RESERVE', 'WORLD_GOLD_COUNCIL',
                    'SEC_EDGAR', 'EIA', 'GDELT', 'ACLED', 'UCDP', 'OKX_AUTHORIZED_CRYPTO'):
            self.assertIn(sid, dg.DATA_SOURCE_CATALOG)
            with self.assertRaises(PermissionError):
                dg.request_live_external_fetch(sid)

        # Invalid PIT ordering rejected
        with self.assertRaisesRegex(ValueError, 'PIT_VIOLATION_PUBLISHED_BEFORE_OBSERVATION'):
            _obs('US_CPI_INDEX', 310.0, '2026-10-31T00:00:00Z', '2026-10-15T00:00:00Z')
        with self.assertRaisesRegex(ValueError, 'PIT_VIOLATION_AVAILABLE_BEFORE_PUBLICATION'):
            _obs('US_CPI_INDEX', 310.0, '2026-09-30T00:00:00Z', '2026-10-15T12:30:00Z', '2026-10-15T12:00:00Z')

        # Anti-revision-leakage: provisional v1 visible on Oct 20, revised v2 invisible until Nov 15
        store = dg.PITStore()
        store.add(_obs('US_CPI_INDEX', 310.0, '2026-09-30T00:00:00Z', '2026-10-15T12:30:00Z', vintage='v1'))
        store.add(_obs('US_CPI_INDEX', 312.5, '2026-09-30T00:00:00Z', '2026-11-15T12:30:00Z', vintage='v2'))
        # Unreleased SEC filing (period ended Sep 30, filed Nov 10 -> invisible on Oct 20!)
        store.add(_obs('AI_HYPERSCALER_CAPEX_YOY_PCT', 55.0, '2026-09-30T00:00:00Z', '2026-11-10T21:00:00Z',
                       source_id='SEC_EDGAR', vintage='10Q-2026Q3'))

        # Synthetic hidden by default when allow_synthetic=False
        self.assertEqual(store.query_as_of('US_CPI_INDEX', '2026-12-01T00:00:00Z', allow_synthetic=False), [])

        oct_cpi = store.query_as_of('US_CPI_INDEX', '2026-10-20T00:00:00Z', allow_synthetic=True)
        self.assertEqual(len(oct_cpi), 1)
        self.assertEqual(oct_cpi[0].value, 310.0)
        self.assertEqual(oct_cpi[0].vintage, 'v1')
        self.assertIsNone(store.latest_as_of('AI_HYPERSCALER_CAPEX_YOY_PCT', '2026-10-20T00:00:00Z', allow_synthetic=True))

        nov_cpi = store.query_as_of('US_CPI_INDEX', '2026-11-20T00:00:00Z', allow_synthetic=True)
        self.assertEqual(len(nov_cpi), 1)
        self.assertEqual(nov_cpi[0].value, 312.5)
        self.assertEqual(nov_cpi[0].vintage, 'v2')
        self.assertIsNotNone(store.latest_as_of('AI_HYPERSCALER_CAPEX_YOY_PCT', '2026-11-20T00:00:00Z', allow_synthetic=True))

    def test_02_external_hypothesis_registry_h02_to_h07_anti_retroactive_and_frozen_criteria(self):
        reg = hreg.build_default_hypothesis_registry()
        self.assertEqual(set(reg.keys()), {'H02', 'H03', 'H04', 'H05', 'H06', 'H07'})
        for hid, hyp in reg.items():
            self.assertFalse(hyp.source_verified, hid)
            self.assertIsNone(hyp.original_publication_time, hid)
            self.assertEqual(hyp.status, 'PENDING', hid)
            self.assertEqual(len(hyp.criteria_sha256), 64, hid)

        # Backdated registration before 2026-12-09 MUST be forbidden
        with self.assertRaisesRegex(ValueError, 'RETROACTIVE_REGISTRATION_FORBIDDEN'):
            hreg.build_default_hypothesis_registry(registered_at='2026-06-30T00:00:00Z')

        # H02 (2026 H2 gold crash registered on 2026-12-09) MUST NOT be OOS-eligible
        h02 = reg['H02']
        self.assertFalse(h02.oos_eligible)
        self.assertEqual(h02.evaluation_scope, 'RETROSPECTIVE_RESEARCH_ONLY_NEVER_OOS_SUCCESS')

        # Tampering criteria hash MUST raise
        with self.assertRaisesRegex(ValueError, 'CRITERIA_INTEGRITY_HASH_MISMATCH'):
            hreg.ExternalHypothesis(
                hypothesis_id='H02', title=h02.title, statement=h02.statement, source=h02.source,
                source_verified=False, original_publication_time=None, registered_at=h02.registered_at,
                evaluation_window=h02.evaluation_window,
                confirmation_criteria={'tampered': True}, falsification_criteria=h02.falsification_criteria,
                evidence=(), status='PENDING', oos_eligible=False, evaluation_scope=h02.evaluation_scope,
                criteria_sha256=h02.criteria_sha256,
            )

        # Even if synthetic gold drops -25% in 2026 H2, H02 is NEVER credited as OOS success
        store = dg.PITStore()
        for i, px in enumerate((2800.0, 2750.0, 2600.0, 2300.0, 2080.0)):
            ts = f'2026-{7 + i:02d}-15T00:00:00Z'
            store.add(_obs('GOLD_NOMINAL_USD', px, ts, ts, source_id='WORLD_GOLD_COUNCIL'))
        ev_h02 = hreg.evaluate_hypothesis(h02, store, '2026-12-09T09:00:00Z', allow_synthetic=True)
        self.assertEqual(ev_h02['status'], 'SUPPORTED')
        self.assertFalse(ev_h02['oos_eligible'])
        self.assertFalse(ev_h02['evidence_observed'][0]['counted_as_oos_success'])

    def test_03_all_six_theory_modules_a_through_f_and_adversarial_rumor_rejection(self):
        asof = '2026-12-09T09:00:00Z'
        store = dg.PITStore()

        # A. Political Economic Cycle (2026 = Midterm Year 2; Love 1977 unverified)
        a = tm.evaluate_political_economic_cycle(asof, store)
        self.assertTrue(a['hypothesis_only'])
        self.assertFalse(a['verified'])
        self.assertEqual(a['presidential_cycle_year'], 2)
        self.assertEqual(a['presidential_cycle_phase'], 'MIDTERM_YEAR_2')
        self.assertIn('Richard S. Love', a['literature_reference'])

        # B. Multiscale Economic Cycles (all 6 cycles present; high_freq != macro N)
        b = tm.evaluate_multiscale_economic_cycles(asof, store)
        self.assertEqual(len(b['cycles']), 6)
        self.assertTrue(b['high_freq_bars_not_independent_macro_n'])
        self.assertTrue(all(c['hypothesis_only'] and not c['verified'] for c in b['cycles']))

        # C. Gold Cycle: nominal + CPI-adjusted real + dynamic correlations
        gold_pxs = (2400.0, 2415.0, 2490.0, 2470.0, 2560.0, 2595.0, 2680.0, 2670.0)
        real_ylds = (2.35, 2.32, 2.12, 2.18, 1.92, 1.85, 1.62, 1.66)
        for i, (g_px, ry) in enumerate(zip(gold_pxs, real_ylds)):
            ts = f'2026-{i + 1:02d}-28T00:00:00Z'
            store.add(_obs('GOLD_NOMINAL_USD', g_px, ts, ts, source_id='WORLD_GOLD_COUNCIL'))
            store.add(_obs('US_CPI_INDEX', 300.0 + 1.5 * i, ts, ts, source_id='FRED_ALFRED'))
            store.add(_obs('US_REAL_YIELD_10Y', ry, ts, ts, source_id='FRED_ALFRED'))
        c = tm.evaluate_gold_cycle(asof, store, allow_synthetic=True)
        self.assertIsNotNone(c['nominal_gold'])
        self.assertIsNotNone(c['real_gold_cpi_adjusted'])
        self.assertIsNotNone(c['driver_correlations']['US_REAL_YIELD_10Y'])
        self.assertLess(c['driver_correlations']['US_REAL_YIELD_10Y'], 0.0)

        # D. Systemic Crisis Monitor: distinguish CORRECTION vs SYSTEMIC_FINANCIAL_CRISIS
        store_corr = dg.PITStore()
        for sid, val in (('HY_OAS_BPS', 420.0), ('IG_OAS_BPS', 130.0), ('VIX', 28.0), ('NFCI', -0.2)):
            store_corr.add(_obs(sid, val, '2026-12-08T00:00:00Z', '2026-12-08T21:00:00Z'))
        d_corr = tm.evaluate_systemic_financial_risk(asof, store_corr, allow_synthetic=True)
        self.assertEqual(d_corr['risk_regime'], 'MARKET_CORRECTION')
        self.assertFalse(d_corr['subjective_weighted_score_used'])

        store_sys = dg.PITStore()
        for sid, val in (('HY_OAS_BPS', 820.0), ('IG_OAS_BPS', 260.0), ('VIX', 48.0), ('NFCI', 1.4), ('CROSS_ASSET_CONTAGION_CORR', 0.85)):
            store_sys.add(_obs(sid, val, '2026-12-08T00:00:00Z', '2026-12-08T21:00:00Z'))
        d_sys = tm.evaluate_systemic_financial_risk(asof, store_sys, allow_synthetic=True)
        self.assertEqual(d_sys['risk_regime'], 'SYSTEMIC_FINANCIAL_CRISIS')

        # E. AI Technology Cycle: CapEx/FCF/debt/circular financing divergence (no calendar year mapping)
        store_ai = dg.PITStore()
        for sid, val in (('AI_HYPERSCALER_CAPEX_YOY_PCT', 52.0), ('AI_FREE_CASH_FLOW_MARGIN_PCT', 6.5),
                         ('AI_DEBT_FINANCING_YOY_PCT', 38.0), ('AI_CIRCULAR_FINANCING_RATIO', 0.28)):
            store_ai.add(_obs(sid, val, '2026-09-30T00:00:00Z', '2026-11-05T21:00:00Z', source_id='SEC_EDGAR'))
        e = tm.evaluate_ai_technology_cycle(asof, store_ai, allow_synthetic=True)
        self.assertEqual(e['cycle_state'], 'OVERINVESTMENT_AND_FINANCING_DIVERGENCE_WARNING')
        self.assertTrue(e['historical_year_mapping_forbidden'])

        # F. Geopolitical Risk: distinguishes negotiation/truce/peace & rejects unverified rumors
        geo = tm.evaluate_geopolitical_events(asof, [
            dict(event_id='RUMOR-1', conflict_state='FORMAL_PEACE_TREATY', verified_official_source=False,
                 source_verification_tier='UNVERIFIED_SOCIAL_MEDIA', publication_time='2026-12-08T10:00:00Z',
                 available_at='2026-12-08T10:00:00Z'),
            dict(event_id='TRUCE-1', conflict_state='TEMPORARY_CEASEFIRE', verified_official_source=True,
                 source_verification_tier='UCDP_VERIFIED', publication_time='2026-12-08T10:00:00Z',
                 available_at='2026-12-08T12:00:00Z'),
        ])
        self.assertEqual(len(geo['rejected_unverified_or_future']), 1)
        self.assertEqual(geo['rejected_unverified_or_future'][0]['reason'], 'UNVERIFIED_POLITICAL_CLAIM_REJECTED')
        self.assertEqual(len(geo['verified_events']), 1)
        self.assertFalse(geo['verified_events'][0]['formal_peace_confirmed'])

    def test_04_m0_m8_controlled_experiments_collinearity_and_honest_null_verdict(self):
        rng = random.Random(20261209)
        dataset = []
        # 80 monthly observations (~6.7 years) where 4-year Presidential and 4-year BTC Halving are phase-locked
        for t in range(80):
            pol_angle = 2.0 * math.pi * (t / 48.0)
            btc_angle = 2.0 * math.pi * ((t - 6.0) / 48.0)  # Constant ~6-month phase offset -> collinear!
            dataset.append(dict(
                target_return=rng.gauss(0.0, 0.05),  # Pure noise -> honest NO_PREDICTIVE_INCREMENT!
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

        # 1. Synthetic origin MUST NEVER claim real edge
        res_syn = exp.run_m0_m8_controlled_experiments(dataset, data_origin='SYNTHETIC_TEST_ONLY', effective_macro_cycles_n=2)
        self.assertEqual(len(res_syn['ablation_m1_m8']), 8)
        self.assertTrue(res_syn['presidential_vs_btc_halving_collinearity']['severe_collinearity_detected'])
        self.assertGreater(res_syn['presidential_vs_btc_halving_collinearity']['vif'], 10.0)
        self.assertEqual(res_syn['overall_verdict'], 'SYNTHETIC_EXPERIMENT_HARNESS_VERIFIED_NO_REAL_EDGE_CLAIMED')
        self.assertFalse(res_syn['calibrated_probability_claimed'])

        # 2. Pure noise under real-origin simulation -> honest NO_PREDICTIVE_INCREMENT / collinearity rejection
        res_real_noise = exp.run_m0_m8_controlled_experiments(
            dataset, data_origin='REAL_IMPORTED_OFFLINE_ARCHIVE', effective_macro_cycles_n=12,
        )
        self.assertEqual(res_real_noise['overall_verdict'], 'NO_PREDICTIVE_INCREMENT_OVER_M0_BASELINE')
        self.assertEqual(res_real_noise['ablation_m1_m8']['M1_POLITICAL']['verdict'], 'UNIDENTIFIABLE_DUE_TO_COLLINEARITY')
        self.assertEqual(res_real_noise['ablation_m1_m8']['M7_BTC_SUPPLY_CYCLE']['verdict'], 'UNIDENTIFIABLE_DUE_TO_COLLINEARITY')

    def test_05_seven_horizon_engine_separates_real_local_okx_from_blocked_external_sources(self):
        store = dg.PITStore()
        real_cap_db = Path(r'H:\MillenniumShield_Unified\MS_REST_LIVE_RUNTIME\captures\d247935dd971430b9a9ba145ce035718\step02.sqlite')
        rep = mcsre_engine.run_mcsre_research_snapshot(
            '2026-12-09T09:00:00Z',
            store,
            local_okx_sqlite=real_cap_db if real_cap_db.is_file() else None,
            allow_synthetic=False,
        )
        self.assertEqual(rep['RUNTIME_PERMISSION'], 'OFFLINE_RESEARCH_ONLY')
        self.assertEqual(rep['FORMAL_TRADE_PERMISSION'], 'DENY')
        self.assertEqual(rep['AUTO_TRADE'], 'PROHIBITED')
        self.assertFalse(rep['MODIFIES_LIVE_GRID'])
        self.assertEqual(rep['blocked_external_sources_count'], 12)
        self.assertIn('OFR', rep['blocked_external_sources'])
        self.assertEqual(rep['unified_libraries_counts']['theories'], 10)
        self.assertEqual(rep['unified_libraries_counts']['historical_crisis_cases'], 10)
        self.assertEqual(set(rep['horizons'].keys()), {'1D', '7D', '30D', '90D', '180D', '365D', 'MULTI_YEAR_STRUCTURAL'})
        for h_name, h_obj in rep['horizons'].items():
            for req_key in ('market_state', 'risk_state', 'risk_transmission_paths',
                            'data_quality', 'model_uncertainty', 'supporting_evidence', 'contradicting_evidence'):
                self.assertIn(req_key, h_obj, f'{h_name} missing {req_key}')
            self.assertFalse(h_obj['model_uncertainty']['calibrated_probability_available'])
        if real_cap_db.is_file():
            self.assertTrue(rep['local_okx_ingestion']['loaded'])
            self.assertGreater(rep['local_okx_ingestion']['daily_bars_loaded'], 200)
            self.assertEqual(rep['data_origin_audit']['synthetic_series_count'], 0)
            self.assertGreaterEqual(rep['data_origin_audit']['real_series_count'], 2)
            self.assertTrue(rep['local_causal_multi_cycle_nesting']['one_sided_causal_filter_verified'])

    def test_06_unified_libraries_and_epistemic_hierarchy_guard(self):
        rep = klib.export_unified_libraries_report()
        self.assertEqual(rep['counts']['theories'], 10)
        for tid in ('KONDRATIEV', 'PEREZ_TECH_REVOLUTION', 'BIS_FINANCIAL_CYCLE', 'JUGLAR',
                    'KUZNETS', 'KITCHIN', 'BENNER', 'US_PRESIDENTIAL_ELECTION',
                    'BTC_HALVING_SUPPLY', 'MINSKY_FIH'):
            self.assertIn(tid, rep['theories'])
            self.assertEqual(rep['theories'][tid]['epistemic_level'], 'THEORY')
            self.assertFalse(rep['theories'][tid]['empirically_verified'])
        self.assertEqual(rep['counts']['external_hypotheses'], 6)
        self.assertEqual(rep['counts']['historical_crisis_cases'], 10)
        self.assertGreaterEqual(rep['counts']['macro_indicators'], 15)
        self.assertGreaterEqual(rep['counts']['literature_references'], 9)
        self.assertEqual(rep['counts']['official_data_sources'], 13)
        self.assertIn('OFR_FSI', rep['macro_indicators'])

        # Epistemic guard MUST reject illegal promotions
        with self.assertRaisesRegex(ValueError, 'EPISTEMIC_UPGRADE_FORBIDDEN'):
            dg.EpistemicClaim('C1', 'Synthetic correlation is observed fact', 'OBSERVED_FACT', 'SYNTHETIC_TEST_ONLY')
        with self.assertRaisesRegex(ValueError, 'EPISTEMIC_UPGRADE_FORBIDDEN'):
            dg.EpistemicClaim('C2', 'Cycle causes crash without ID design', 'CAUSAL_INFERENCE', 'REAL_IMPORTED_OFFLINE_ARCHIVE')
        with self.assertRaisesRegex(ValueError, 'EPISTEMIC_UPGRADE_FORBIDDEN'):
            dg.EpistemicClaim(
                'C3', 'Synthetic harness proves live edge', 'PREDICTIVE_CAPABILITY', 'SYNTHETIC_TEST_ONLY',
                real_oos_verified=True, multiple_testing_survived=True,
            )
        # Valid theory & valid statistical correlation pass cleanly
        ok_theory = dg.EpistemicClaim('C4', 'Minsky FIH candidate', 'THEORY', 'LITERATURE_AND_THEORY_ONLY')
        self.assertEqual(ok_theory.epistemic_level, 'THEORY')

    def test_07_causal_one_sided_filter_blocks_two_sided_leakage(self):
        for bad in ('HP_TWO_SIDED', 'BANDPASS_BK_CENTERED', 'BANDPASS_CF_FULL_SAMPLE',
                    'CENTERED_MOVING_AVERAGE', 'FULL_SAMPLE_ZSCORE', 'FULL_SAMPLE_PCA'):
            with self.assertRaisesRegex(ValueError, 'TWO_SIDED_FILTER_LEAKAGE_FORBIDDEN'):
                dg.assert_causal_filter_method(bad)

        series = [100.0 + 0.5 * i + 3.0 * math.sin(i / 4.0) for i in range(40)]

        # Adversarial proof: a two-sided centered MA leaks future shock at t=25 backwards into t<25!
        def centered_ma_leaky(vals: list[float]) -> list[float | None]:
            out: list[float | None] = [None] * len(vals)
            for i in range(2, len(vals) - 2):
                out[i] = vals[i] - sum(vals[i - 2 : i + 3]) / 5.0
            return out

        leaky_audit = dg.audit_future_perturbation_invariance(centered_ma_leaky, series, shock_index=25)
        self.assertFalse(leaky_audit['causal_invariant'])
        self.assertGreater(len(leaky_audit['leaked_pre_shock_indices']), 0)
        self.assertEqual(leaky_audit['verdict'], 'FUTURE_LEAKAGE_DETECTED_TWO_SIDED_FILTER')

        # All 4 approved one-sided causal filters MUST have bit-exact 0.0 pre-shock difference!
        for method in sorted(dg.APPROVED_CAUSAL_ONE_SIDED_FILTERS):
            audit = dg.audit_future_perturbation_invariance(
                lambda s, m=method: dg.causal_one_sided_detrend(s, window=6, method=m),
                series,
                shock_index=25,
            )
            self.assertTrue(audit['causal_invariant'], f'{method} leaked future shock!')
            self.assertEqual(audit['max_pre_shock_abs_diff'], 0.0, method)
            self.assertEqual(audit['verdict'], 'CAUSAL_ONE_SIDED_VERIFIED')

    def test_08_multi_cycle_nesting_contagion_perez_bis_minsky_and_crisis_early_warning(self):
        store = dg.PITStore()
        as_of = '2026-12-09T09:00:00Z'
        store.add(_obs('AI_HYPERSCALER_CAPEX_YOY_PCT', 55.0, '2026-09-30T00:00:00Z', '2026-11-01T00:00:00Z', source_id='SEC_EDGAR'))
        store.add(_obs('AI_FREE_CASH_FLOW_MARGIN_PCT', 3.0, '2026-09-30T00:00:00Z', '2026-11-01T00:00:00Z', source_id='SEC_EDGAR'))
        store.add(_obs('AI_DEBT_ISSUANCE_YOY_PCT', 40.0, '2026-09-30T00:00:00Z', '2026-11-01T00:00:00Z', source_id='SEC_EDGAR'))
        store.add(_obs('AI_CIRCULAR_FINANCING_EXPOSURE_SCORE', 0.85, '2026-09-30T00:00:00Z', '2026-11-01T00:00:00Z', source_id='SEC_EDGAR'))
        store.add(_obs('PRIVATE_CREDIT_STRESS_INDEX', 2.4, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z', source_id='OFR'))
        store.add(_obs('OFR_FINANCIAL_STRESS_INDEX', 3.4, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z', source_id='OFR'))
        store.add(_obs('HY_OAS_BPS', 710.0, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z', source_id='FRED_ALFRED'))
        store.add(_obs('BANK_LIQUIDITY_STRESS_INDEX', 2.3, '2026-12-01T00:00:00Z', '2026-12-02T00:00:00Z', source_id='FEDERAL_RESERVE'))
        store.add(_obs('BIS_CREDIT_TO_GDP_GAP', 12.5, '2026-06-30T00:00:00Z', '2026-11-15T00:00:00Z', source_id='BIS'))
        store.add(_obs('BIS_DEBT_SERVICE_RATIO', 19.2, '2026-06-30T00:00:00Z', '2026-11-15T00:00:00Z', source_id='BIS'))

        perez = cd.evaluate_perez_tech_cycle(as_of, store, allow_synthetic=True)
        self.assertEqual(perez['phase_candidate'], 'TURNING_POINT_STRESS_CANDIDATE')
        self.assertTrue(perez['calendar_year_analogy_prohibited'])

        bis_c = cd.evaluate_bis_financial_cycle(as_of, store, allow_synthetic=True)
        self.assertEqual(bis_c['financial_cycle_state'], 'FINANCIAL_PEAK_STRESS_CANDIDATE')

        minsky = cd.evaluate_minsky_instability(as_of, store, allow_synthetic=True)
        self.assertEqual(minsky['minsky_stage'], 'MINSKY_MOMENT_DELEVERAGING_ALERT')
        self.assertFalse(minsky['subjective_composite_score_used'])

        # Multi-cycle nesting: resonance vs conflict
        up = [10.0 + i * 1.2 for i in range(24)]
        down = [40.0 - i * 1.2 for i in range(24)]
        res_aligned = cd.analyze_multi_cycle_nesting({'KITCHIN': up, 'JUGLAR': up, 'BIS_FIN': up})
        self.assertEqual(res_aligned['nesting_state'], 'PHASE_RESONANCE_EXPANSION')
        res_conflict = cd.analyze_multi_cycle_nesting({'KITCHIN': up, 'JUGLAR': down})
        self.assertEqual(res_conflict['nesting_state'], 'CYCLE_CONFLICT')

        # Cross-asset contagion: strictly statistical correlation, never proven causality
        stress = [0.5 + (3.0 if i in (18, 19, 20, 35, 36, 37) else 0.0) for i in range(45)]
        tgt_ret = [0.01 if i == 0 else (-0.06 if stress[i - 1] > 2.0 else 0.005) for i in range(45)]
        cont = cd.analyze_cross_asset_contagion(stress, tgt_ret, source_name='OFR_FSI', target_name='BTC_RET', max_lag=2)
        self.assertEqual(cont['epistemic_level'], 'STATISTICAL_CORRELATION')
        self.assertFalse(cont['causal_proof_established'])
        self.assertEqual(cont['strongest_lag'], 'lag_1')
        self.assertLess(cont['strongest_lag_corr'], -0.5)

        # Crisis retrospective early-warning: informative leading indicator vs pure noise
        n_per = 90
        crises = [1 if t in (30, 55, 80) else 0 for t in range(n_per)]
        lead_ind = [0.0] * n_per
        for t in range(n_per):
            lead_ind[t] = 3.5 if any(0 < (c - t) <= 6 for c in (30, 55, 80)) else (0.1 * ((t * 7) % 5))
        ew_good = cd.evaluate_crisis_early_warning(
            lead_ind, crises, indicator_name='SYNTHETIC_CREDIT_GAP', lead_window=6,
            data_origin='SYNTHETIC_TEST_ONLY',
        )
        self.assertEqual(ew_good['total_crises_evaluated'], 3)
        self.assertEqual(ew_good['crises_detected'], 3)
        self.assertEqual(ew_good['miss_rate_fnr'], 0.0)
        self.assertLess(ew_good['klr_noise_to_signal_ratio'], 0.3)
        self.assertGreater(ew_good['oos_incremental_vs_m0']['oos_auroc'], 0.85)
        self.assertEqual(ew_good['verdict'], 'SYNTHETIC_CRISIS_HARNESS_ONLY_NO_REAL_PREDICTIVE_CLAIM')

        # Pure noise indicator MUST fail early-warning increment test honestly!
        rng = random.Random(20261210)
        noise_ind = [rng.gauss(0.0, 1.0) for _ in range(n_per)]
        ew_noise = cd.evaluate_crisis_early_warning(
            noise_ind, crises, indicator_name='PURE_NOISE_CONTROL', lead_window=6,
            data_origin='REAL_IMPORTED_OFFLINE_ARCHIVE',
        )
        self.assertEqual(ew_noise['verdict'], 'NO_OOS_EARLY_WARNING_INCREMENT_OVER_M0')


if __name__ == '__main__':
    unittest.main(verbosity=2)
