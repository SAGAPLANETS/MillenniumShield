"""Deterministic offline unit tests for Formal Capability B and Joint Internal-External Research Synthesis."""
import unittest
from . import external_event_quantifier as eeq
from ..regime import capital_flow_detector as cfd
from ..regime.test_capital_flow_detector import _base_valid_payload as _base_cap_payload


def _base_event_payload():
    return dict(
        instrument='BTC-USDT-SWAP',
        source_type='REAL_OBSERVED_UNVERIFIED',
        assume_fixed_cross_market_ratio=False,
        event=dict(
            event_id='MACRO-CPI-202611-01',
            category='MACRO_FOMC_CPI_PCE_EMPLOYMENT',
            title='US Core CPI YoY Release (Lower Than Consensus -> Dovish Surprise)',
            first_published_at_utc='2026-11-23T13:30:00+00:00',
            trusted_source='BLS_OFFICIAL_RELEASE_RECEIPT',
            information_reliability='OFFICIAL_PRIMARY_RELEASE',
            surprise_z_score='2.0',
        ),
        pre_event_baseline_forecast=dict(
            baseline_asof_utc='2026-11-23T13:29:00+00:00',
            reference_price_before_event='60000.0',
            horizons={
                '15m': dict(
                    up_probability='0.50',
                    expected_return_pct='0.00',
                    return_std_pct='0.45',
                    price_interval_low='59550.0',
                    price_interval_high='60450.0',
                ),
                '1D': dict(
                    up_probability='0.51',
                    expected_return_pct='0.10',
                    return_std_pct='2.20',
                    price_interval_low='57800.0',
                    price_interval_high='62200.0',
                ),
                '3D': dict(
                    up_probability='0.52',
                    expected_return_pct='0.25',
                    return_std_pct='3.80',
                    price_interval_low='56250.0',
                    price_interval_high='63750.0',
                ),
                '7D': dict(
                    up_probability='0.53',
                    expected_return_pct='0.40',
                    return_std_pct='5.60',
                    price_interval_low='54500.0',
                    price_interval_high='65500.0',
                ),
            },
        ),
        post_event_market_reaction=dict(
            observation_asof_utc='2026-11-23T14:30:00+00:00',
            current_price_at_observation='60300.0',  # +0.50% realized move in first hour
        ),
        oos_calibration=dict(
            oos_sample_count=48,
            min_required_samples=30,
            verified_out_of_sample=True,
            oos_brier_skill_delta='0.018',
            oos_crps_improvement_pct='3.4',
            calibrated_return_pct_per_surprise_z='0.80',
            calibrated_return_std_error_pct='0.22',
            impact_half_life_seconds='28800',  # 8 hours half-life
        ),
    )


class ExternalEventQuantifierTests(unittest.TestCase):
    def test_01_residual_impact_discounts_already_priced_in_kline_move(self):
        p = _base_event_payload()
        res = eeq.quantify_external_event_incremental_impact(p)
        self.assertEqual(res['status'], 'QUANTIFIED_RESEARCH_ONLY')
        self.assertTrue(res['direct_kline_addition_forbidden'])
        self.assertTrue(res['fixed_cross_market_beta_forbidden'])
        h3d = res['horizons']['3D']
        self.assertEqual(h3d['status'], 'QUANTIFIED_RESIDUAL_ONLY')
        total_imp = h3d['total_calibrated_event_impulse_pct']
        absorbed = h3d['already_priced_in_impact']['price_absorbed_impulse_pct']
        residual = h3d['residual_incremental_impact']['delta_expected_return_pct']
        # Realized move is +0.50%, so 0.50% is already absorbed by price; residual MUST be strictly less than total_imp - 0.50%
        self.assertAlmostEqual(absorbed, 0.50, places=5)
        self.assertGreater(total_imp, 0.50)
        self.assertLess(residual, total_imp - absorbed)
        self.assertGreater(residual, 0.0)

        # Now test when K-line has ALREADY rallied by more than the entire expected impulse (+3.0% realized > total_imp)
        p_full = _base_event_payload()
        p_full['post_event_market_reaction']['current_price_at_observation'] = '61800.0'  # +3.0%
        res_full = eeq.quantify_external_event_incremental_impact(p_full)
        h3d_full = res_full['horizons']['3D']
        self.assertAlmostEqual(h3d_full['already_priced_in_impact']['price_absorbed_fraction'], 1.0, places=6)
        # Residual expected return adjustment MUST be 0.0 (zero double-counting!)
        self.assertAlmostEqual(h3d_full['residual_incremental_impact']['delta_expected_return_pct'], 0.0, places=6)

    def test_05_invalid_baseline_probabilities_and_intervals_abstain(self):
        p = _base_event_payload()
        p['pre_event_baseline_forecast']['horizons']['1D']['up_probability'] = '1.20'
        p['pre_event_baseline_forecast']['horizons']['1D']['price_interval_low'] = '62000'
        p['pre_event_baseline_forecast']['horizons']['1D']['price_interval_high'] = '58000'
        r = eeq.quantify_external_event_incremental_impact(p)
        self.assertEqual(r['status'], 'ABSTAIN')
        self.assertIn('INVALID_BASELINE_PROBABILITY_OR_INTERVAL:1D', r['abstain_reasons'])

    def test_06_self_reported_oos_is_not_independent_verification(self):
        r = eeq.quantify_external_event_incremental_impact(_base_event_payload())
        self.assertEqual(r['uncertainty_and_oos_validation']['status'],
                         'SELF_REPORTED_CALIBRATION_NOT_INDEPENDENTLY_VERIFIED')
        self.assertEqual(r['uncertainty_and_oos_validation']['receipt_authentication'],
                         'NOT_PERFORMED_IN_PURE_FUNCTION')

    def test_02_insufficient_oos_evidence_refuses_to_fabricate_impact_percentages(self):
        p = _base_event_payload()
        p['oos_calibration']['oos_sample_count'] = 12  # < 30 required
        res = eeq.quantify_external_event_incremental_impact(p)
        self.assertEqual(res['status'], 'INSUFFICIENT_EVIDENCE')
        self.assertEqual(res['uncertainty_and_oos_validation']['status'], 'INSUFFICIENT_EVIDENCE')
        for h_key, h_val in res['horizons'].items():
            self.assertEqual(h_val['status'], 'INSUFFICIENT_EVIDENCE')
            self.assertIsNone(h_val['total_calibrated_event_impulse_pct'])
            self.assertEqual(h_val['residual_incremental_impact']['delta_up_probability'], 0.0)
            self.assertEqual(h_val['residual_incremental_impact']['delta_expected_return_pct'], 0.0)

    def test_03_fixed_beta_rumor_synthetic_and_future_event_rejected(self):
        # 1. Fixed cross-market ratio assumption forbidden
        p_beta = _base_event_payload()
        p_beta['assume_fixed_cross_market_ratio'] = True
        res_beta = eeq.quantify_external_event_incremental_impact(p_beta)
        self.assertEqual(res_beta['status'], 'ABSTAIN')
        self.assertIn('FIXED_CROSS_MARKET_BETA_ASSUMPTION_FORBIDDEN', res_beta['abstain_reasons'])

        # 2. Unverified rumor rejected
        p_rumor = _base_event_payload()
        p_rumor['event']['information_reliability'] = 'UNVERIFIED_MEDIA_OR_RUMOR'
        res_rumor = eeq.quantify_external_event_incremental_impact(p_rumor)
        self.assertEqual(res_rumor['status'], 'ABSTAIN')
        self.assertIn('UNVERIFIED_RUMOR_CANNOT_MODIFY_FORECAST', res_rumor['abstain_reasons'])

        # 3. Future publication time (causal PIT violation)
        p_fut = _base_event_payload()
        p_fut['event']['first_published_at_utc'] = '2026-11-23T15:00:00+00:00'  # after 14:30 observation
        res_fut = eeq.quantify_external_event_incremental_impact(p_fut)
        self.assertEqual(res_fut['status'], 'ABSTAIN')
        self.assertIn('CAUSAL_VIOLATION_EVENT_PUBLISHED_AFTER_OBSERVATION_ASOF', res_fut['abstain_reasons'])

    def test_04_joint_synthesis_node_distinguishes_four_target_market_scenarios(self):
        step04_stub = dict(gate_status='DEGRADED')

        # Scenario 1: SPOT_LED_GENUINE_ADVANCE (真实现货买盘推动的上涨)
        cap_1 = cfd.evaluate_internal_capital_flow(_base_cap_payload())
        ext_1 = eeq.quantify_external_event_incremental_impact(_base_event_payload())
        syn_1 = eeq.synthesize_internal_and_external_research(
            step04_regime_result=step04_stub,
            capital_flow_result=cap_1,
            external_event_result=ext_1,
        )
        self.assertIn('SPOT_LED_GENUINE_ADVANCE', syn_1['detected_scenarios'])
        self.assertEqual(syn_1['formal_output_direction'], 'WAIT')
        self.assertEqual(syn_1['STEP05_REAL_FORECAST'], 'ABSTAIN')

        # Scenario 2: SHORT_SQUEEZE_LIQUIDATION_SPIKE (空头清算驱动的短时上涨)
        p_cap2 = _base_cap_payload()
        p_cap2['spot_flow']['active_buy_volume'] = '6000000'
        p_cap2['spot_flow']['active_sell_volume'] = '8500000'
        p_cap2['open_interest']['oi_start'] = '120000'
        p_cap2['open_interest']['oi_end'] = '112000'
        cap_2 = cfd.evaluate_internal_capital_flow(p_cap2)
        syn_2 = eeq.synthesize_internal_and_external_research(
            step04_regime_result=step04_stub,
            capital_flow_result=cap_2,
            external_event_result=ext_1,
        )
        self.assertIn('SHORT_SQUEEZE_LIQUIDATION_SPIKE', syn_2['detected_scenarios'])
        self.assertEqual(syn_2['research_candidate_direction'], 'WAIT')

        # Scenario 3: BULLISH_EVENT_BTC_LAGGING_DIVERGENCE (利好公布但BTC未跟涨的背离)
        p_ext3 = _base_event_payload()
        p_ext3['post_event_market_reaction']['current_price_at_observation'] = '59920.0'  # slightly negative despite +2z bullish surprise
        ext_3 = eeq.quantify_external_event_incremental_impact(p_ext3)
        syn_3 = eeq.synthesize_internal_and_external_research(
            step04_regime_result=step04_stub,
            capital_flow_result=cap_2,
            external_event_result=ext_3,
        )
        self.assertIn('BULLISH_EVENT_BTC_LAGGING_DIVERGENCE', syn_3['detected_scenarios'])
        self.assertEqual(syn_3['research_candidate_direction'], 'WAIT')

        # Scenario 4: PRICED_IN_WEAK_ABSORPTION_PULLBACK_RISK (消息已兑现、资金承接不足的回落风险)
        p_ext4 = _base_event_payload()
        p_ext4['post_event_market_reaction']['current_price_at_observation'] = '61800.0'  # 100% priced in
        ext_4 = eeq.quantify_external_event_incremental_impact(p_ext4)
        syn_4 = eeq.synthesize_internal_and_external_research(
            step04_regime_result=step04_stub,
            capital_flow_result=cap_2,
            external_event_result=ext_4,
        )
        self.assertIn('PRICED_IN_WEAK_ABSORPTION_PULLBACK_RISK', syn_4['detected_scenarios'])
        self.assertEqual(syn_4['research_candidate_direction'], 'WAIT')
        self.assertEqual(syn_4['FORMAL_TRADE_PERMISSION'], 'DENY')


if __name__ == '__main__':
    unittest.main()
