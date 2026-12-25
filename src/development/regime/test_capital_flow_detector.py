"""Deterministic offline unit tests for Formal Capability A: BTC/ETH Internal Large-Capital Behavior Detection."""
import unittest
from . import capital_flow_detector as cfd


def _base_valid_payload():
    return dict(
        instrument='BTC-USDT-SWAP',
        asof_utc='2026-11-24T00:00:00+00:00',
        window_seconds=3600,
        max_staleness_seconds=300,
        source_type='REAL_OBSERVED_UNVERIFIED',
        spot_flow=dict(
            market_type='SPOT',
            instrument='BTC-USDT',
            evidence_kind='EXECUTED_TRADES',
            unit='USD_NOTIONAL',
            window_seconds=3600,
            last_event_utc='2026-11-23T23:59:50+00:00',
            active_buy_volume='48000000',
            active_sell_volume='22000000',
            price_open='60000',
            price_close='60900',
        ),
        perp_flow=dict(
            market_type='PERPETUAL_SWAP',
            instrument='BTC-USDT-SWAP',
            evidence_kind='EXECUTED_TRADES',
            unit='USD_NOTIONAL',
            window_seconds=3600,
            last_event_utc='2026-11-23T23:59:55+00:00',
            active_buy_volume='95000000',
            active_sell_volume='75000000',
            price_open='60000',
            price_close='60920',
        ),
        open_interest=dict(
            unit='CONTRACTS',
            window_seconds=3600,
            oi_start='120000',
            oi_end='122400',
            last_event_utc='2026-11-23T23:59:50+00:00',
        ),
        funding_rate=dict(
            unit='RATE_FRACTION',
            interval_hours=8,
            funding_rate_start='0.00010',
            funding_rate_end='0.00012',
            last_event_utc='2026-11-23T23:59:50+00:00',
        ),
        order_book=dict(
            evidence_kind='RESTING_ORDER_BOOK',
            reference_notional_usd='250000',
            bid_depth_usd='4500000',
            ask_depth_usd='4100000',
            spread_bps='1.2',
            buy_impact_bps='4.5',
            sell_impact_bps='4.2',
            snapshot_utc='2026-11-23T23:59:58+00:00',
        ),
        liquidations=dict(
            evidence_kind='VERIFIED_FORCE_LIQUIDATION',
            window_seconds=3600,
            long_liquidated_usd='150000',
            short_liquidated_usd='420000',
            trusted_source='OKX_PUBLIC_LIQUIDATION_ORDERS',
            last_event_utc='2026-11-23T23:59:45+00:00',
        ),
    )


class CapitalFlowDetectorTests(unittest.TestCase):
    def test_01_spot_led_genuine_advance_and_required_output_contract(self):
        res = cfd.evaluate_internal_capital_flow(_base_valid_payload())
        self.assertEqual(res['status'], 'COMPUTED_RESEARCH_ONLY')
        for k in cfd.REQUIRED_OUTPUT_KEYS:
            self.assertIn(k, res)
        self.assertEqual(res['ABSTAIN_REASON'], [])
        self.assertEqual(res['SPOT_CONFIRMATION']['state'], 'CONFIRMED_SPOT_BUY')
        self.assertEqual(res['ORDER_BOOK_LIQUIDITY']['regime'], 'DEEP_LIQUID')
        self.assertEqual(res['ORDER_BOOK_LIQUIDITY']['evidence_kind'], 'RESTING_ORDER_BOOK')
        self.assertEqual(res['PRICE_OI_DIVERGENCE']['pattern'], 'PRICE_UP_OI_UP_LEVERAGED_EXPANSION')
        self.assertTrue(res['PRICE_OI_DIVERGENCE']['standalone_intent_claim_forbidden'])
        self.assertEqual(res['TREND_CONTINUATION_EVIDENCE']['classification'], 'SPOT_SUPPORTED_UPTREND_CONTINUATION')
        self.assertEqual(res['DATA_QUALITY']['status'], 'INPUT_CONTRACT_COMPLETE_PROVENANCE_UNVERIFIED')
        self.assertEqual(res['STEP05_REAL_FORECAST'], 'ABSTAIN')
        self.assertEqual(res['REAL_DIRECTION'], 'WAIT')
        self.assertEqual(res['FORMAL_TRADE_PERMISSION'], 'DENY')

    def test_05_stale_liquidation_is_rejected_instead_of_included(self):
        p = _base_valid_payload()
        p['liquidations']['last_event_utc'] = '2026-11-23T22:00:00+00:00'
        res = cfd.evaluate_internal_capital_flow(p)
        self.assertEqual(res['status'], 'ABSTAIN')
        self.assertIn('STALE_INPUT_EXCEEDS_TTL:LIQUIDATIONS', res['ABSTAIN_REASON'])
        self.assertNotEqual(res['DATA_QUALITY']['status'], 'COMPLETE_VERIFIED')

    def test_06_pure_function_never_claims_raw_receipt_provenance(self):
        res = cfd.evaluate_internal_capital_flow(_base_valid_payload())
        self.assertIn('PROVENANCE_UNVERIFIED', res['DATA_QUALITY']['status'])
        self.assertEqual(res['DATA_QUALITY']['receipt_authentication'], 'NOT_PERFORMED_IN_PURE_FUNCTION')

    def test_02_short_squeeze_spike_without_spot_confirmation_detected(self):
        p = _base_valid_payload()
        # Spot is slightly net selling and low volume relative to perp, while perp rallies and OI drops sharply
        p['spot_flow']['active_buy_volume'] = '6000000'
        p['spot_flow']['active_sell_volume'] = '8500000'
        p['open_interest']['oi_start'] = '120000'
        p['open_interest']['oi_end'] = '112000'  # -6.67% OI contraction during rally
        p['funding_rate']['funding_rate_end'] = '-0.00045'
        p['order_book']['spread_bps'] = '9.5'
        p['order_book']['buy_impact_bps'] = '28.0'
        p['liquidations']['short_liquidated_usd'] = '9500000'
        p['liquidations']['long_liquidated_usd'] = '200000'
        res = cfd.evaluate_internal_capital_flow(p)
        self.assertEqual(res['SPOT_CONFIRMATION']['state'], 'SPOT_PERP_DIVERGENCE')
        self.assertEqual(res['PRICE_OI_DIVERGENCE']['pattern'], 'PRICE_UP_OI_DOWN_SHORT_COVERING')
        self.assertEqual(res['LEVERAGE_SQUEEZE_RISK']['direction_at_risk'], 'SHORT_SQUEEZE')
        self.assertIn(res['LEVERAGE_SQUEEZE_RISK']['risk_level'], ('HIGH', 'EXTREME'))
        self.assertEqual(res['TREND_CONTINUATION_EVIDENCE']['classification'], 'SHORT_SQUEEZE_DRIVEN_EXHAUSTION_RISK')

    def test_03_estimated_liquidation_zone_rejected_as_actual_liquidation(self):
        p = _base_valid_payload()
        p['liquidations'] = dict(
            evidence_kind='ESTIMATED_LIQUIDATION_ZONE_UNVERIFIED',
            estimated_short_cluster_usd='50000000',
        )
        res = cfd.evaluate_internal_capital_flow(p)
        self.assertEqual(res['status'], 'COMPUTED_RESEARCH_ONLY')
        self.assertTrue(res['DATA_QUALITY']['rejected_unverified_liquidation_estimates'])
        self.assertFalse(res['DATA_QUALITY']['actual_force_liquidation_included'])
        self.assertIsNone(res['LEVERAGE_SQUEEZE_RISK']['supporting_metrics']['verified_force_liquidations'])

        # Order book pretending to be liquidation must trigger hard abstention
        p2 = _base_valid_payload()
        p2['liquidations'] = dict(evidence_kind='RESTING_ORDER_BOOK')
        res2 = cfd.evaluate_internal_capital_flow(p2)
        self.assertEqual(res2['status'], 'ABSTAIN')
        self.assertIn('ORDER_BOOK_CANNOT_MASQUERADE_AS_LIQUIDATION', res2['ABSTAIN_REASON'])

    def test_04_missing_stale_synthetic_or_unit_mismatched_inputs_fail_closed_to_abstain(self):
        # 1. Disabled component
        res_dis = cfd.evaluate_internal_capital_flow(_base_valid_payload(), enabled=False)
        self.assertEqual(res_dis['status'], 'DISABLED_ABSTAIN')
        self.assertEqual(res_dis['ABSTAIN_REASON'], ['COMPONENT_DISABLED'])

        # 2. Synthetic source rejected in real mode
        p_syn = _base_valid_payload()
        p_syn['source_type'] = 'SYNTHETIC_REPLAY'
        res_syn = cfd.evaluate_internal_capital_flow(p_syn, allow_synthetic_for_test=False)
        self.assertEqual(res_syn['status'], 'ABSTAIN')
        self.assertIn('UNTRUSTED_SOURCE_SYNTHETIC_REJECTED', res_syn['ABSTAIN_REASON'])

        # 3. Missing spot flow leg
        p_miss = _base_valid_payload()
        del p_miss['spot_flow']
        res_miss = cfd.evaluate_internal_capital_flow(p_miss)
        self.assertEqual(res_miss['status'], 'ABSTAIN')
        self.assertIn('MISSING_REQUIRED_INPUT:SPOT_FLOW', res_miss['ABSTAIN_REASON'])
        self.assertEqual(res_miss['SPOT_CONFIRMATION']['state'], 'UNAVAILABLE')

        # 4. Stale data & future data (causal violation)
        p_stale = _base_valid_payload()
        p_stale['spot_flow']['last_event_utc'] = '2026-11-23T22:00:00+00:00'  # 2 hours old > 300s TTL
        res_stale = cfd.evaluate_internal_capital_flow(p_stale)
        self.assertEqual(res_stale['status'], 'ABSTAIN')
        self.assertIn('STALE_INPUT_EXCEEDS_TTL:SPOT_FLOW', res_stale['ABSTAIN_REASON'])

        p_fut = _base_valid_payload()
        p_fut['open_interest']['last_event_utc'] = '2026-11-24T00:05:00+00:00'  # 5m in the future
        res_fut = cfd.evaluate_internal_capital_flow(p_fut)
        self.assertEqual(res_fut['status'], 'ABSTAIN')
        self.assertIn('CAUSAL_VIOLATION_FUTURE_DATA:OPEN_INTEREST', res_fut['ABSTAIN_REASON'])

        # 5. Spot vs Perp unit mismatch or missing OI unit
        p_unit = _base_valid_payload()
        p_unit['spot_flow']['unit'] = 'BASE_COIN'
        p_unit['perp_flow']['unit'] = 'USD_NOTIONAL'
        p_unit['open_interest']['unit'] = 'UNKNOWN_UNIT'
        res_unit = cfd.evaluate_internal_capital_flow(p_unit)
        self.assertEqual(res_unit['status'], 'ABSTAIN')
        self.assertIn('SPOT_PERP_FLOW_UNIT_MISMATCH', res_unit['ABSTAIN_REASON'])
        self.assertIn('INVALID_OR_MISSING_OI_UNIT', res_unit['ABSTAIN_REASON'])


if __name__ == '__main__':
    unittest.main()
