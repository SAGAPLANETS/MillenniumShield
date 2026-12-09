"""Offline functional & adversarial test suite for Macro Cycle & Systemic Risk Engine (MCSRE)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import random
import unittest

from . import data_governance as dg
from . import engine as mcsre_engine
from . import experiments as exp
from . import hypothesis_registry as hreg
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
        # All 12 mandated data sources registered; 11 external sources network-blocked
        self.assertEqual(len(dg.DATA_SOURCE_CATALOG), 12)
        for sid in ('FRED_ALFRED', 'IMF', 'BIS', 'OECD', 'FEDERAL_RESERVE', 'WORLD_GOLD_COUNCIL',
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
        self.assertEqual(rep['blocked_external_sources_count'], 11)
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


if __name__ == '__main__':
    unittest.main(verbosity=2)
