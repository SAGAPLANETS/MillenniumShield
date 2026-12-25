"""Offline tests for Q-05 Track C OKX real-rules grid stress-test sandbox."""

from decimal import Decimal
import json
import subprocess
import sys
import unittest

from development.step08 import track_c_stress as tc


class TrackCStressTests(unittest.TestCase):
    def test_01_btc_and_eth_specs_verified_and_unverified_assets_blocked(self):
        btc = tc.get_contract_spec('BTC-USDT-SWAP')
        eth = tc.get_contract_spec('ETH-USDT-SWAP')
        self.assertEqual(btc.ct_val, Decimal('0.01'))
        self.assertEqual(eth.ct_val, Decimal('0.1'))
        for unsupported in ('SOL-USDT-SWAP', 'XAUT-USDT-SWAP', 'DOGE-USDT-SWAP'):
            with self.assertRaisesRegex(ValueError, 'UNSUPPORTED_OR_UNVERIFIED_INSTRUMENT'):
                tc.get_contract_spec(unsupported)

    def test_02_exact_tiered_mmr_and_liquidation_price_math(self):
        btc = tc.get_contract_spec('BTC-USDT-SWAP')
        # Tier 1 (100 contracts = 1.0 BTC): mmr=0.004, taker_fee=0.0005 -> combined 0.0045
        # Entry = 100,000, Margin = 10,000 -> Long liq = (100,000 - 10,000) / (1 - 0.0045) = 90,406.83 -> tick 90406.8
        liq_long, tier1 = tc.compute_liquidation_price(
            spec=btc,
            signed_contracts=Decimal('100'),
            avg_entry_price=Decimal('100000'),
            effective_margin_usdt=Decimal('10000'),
        )
        self.assertEqual(tier1.tier, 1)
        self.assertEqual(tier1.mmr, Decimal('0.004'))
        self.assertEqual(liq_long, Decimal('90406.8'))

        # Short liq = (100,000 + 10,000) / (1 + 0.0045) = 109,507.22 -> tick 109507.2
        liq_short, _ = tc.compute_liquidation_price(
            spec=btc,
            signed_contracts=Decimal('-100'),
            avg_entry_price=Decimal('100000'),
            effective_margin_usdt=Decimal('10000'),
        )
        self.assertEqual(liq_short, Decimal('109507.2'))

        # Higher tier (30,000 contracts > 20,000 -> Tier 2 mmr=0.005, max_lev=75)
        _, tier2 = tc.compute_liquidation_price(
            spec=btc,
            signed_contracts=Decimal('30000'),
            avg_entry_price=Decimal('100000'),
            effective_margin_usdt=Decimal('5000000'),
        )
        self.assertEqual(tier2.tier, 2)
        self.assertEqual(tier2.mmr, Decimal('0.005'))
        self.assertEqual(tier2.max_leverage, Decimal('75'))

    def test_03_conservative_plan_survives_and_overleveraged_plan_flags_liquidation(self):
        # Conservative BTC long grid: 5000 USDT margin, 1 contract/grid (0.01 BTC/grid), 10 grids -> max 0.05-0.1 BTC
        safe_plan = tc.GridPlan(
            instrument='BTC-USDT-SWAP',
            side='LONG_GRID',
            lower_price=Decimal('85000'),
            upper_price=Decimal('100000'),
            grid_count=10,
            reference_price=Decimal('95000'),
            wallet_margin_usdt=Decimal('5000'),
            leverage=Decimal('3'),
            contracts_per_grid=Decimal('1'),
        )
        safe_rep = tc.evaluate_grid_stress(safe_plan)
        self.assertEqual(safe_rep['summary']['verdict'], 'PASS_SURVIVES_STRESS')
        self.assertFalse(safe_rep['summary']['any_liquidated'])
        self.assertEqual(safe_rep['AUTO_TRADE'], 'PROHIBITED')
        self.assertEqual(safe_rep['FORMAL_TRADE_PERMISSION'], 'DENY')
        self.assertFalse(safe_rep['EXECUTABLE'])
        self.assertIn('DOWN', safe_rep['five_action_thresholds'])
        self.assertEqual(
            safe_rep['five_action_thresholds']['DOWN']['EXIT_REARM']['status'],
            'BLOCKED_REQUIRES_MANUAL_REGIME_CONFIRMATION',
        )

        # Overleveraged ETH neutral grid: 500 USDT margin, 10 contracts/grid (1 ETH/grid) -> liquidates under crash/squeeze!
        risky_plan = tc.GridPlan(
            instrument='ETH-USDT-SWAP',
            side='NEUTRAL_GRID',
            lower_price=Decimal('3000'),
            upper_price=Decimal('4000'),
            grid_count=10,
            reference_price=Decimal('3500'),
            wallet_margin_usdt=Decimal('500'),
            leverage=Decimal('20'),
            contracts_per_grid=Decimal('10'),
        )
        risky_rep = tc.evaluate_grid_stress(risky_plan)
        self.assertEqual(risky_rep['summary']['verdict'], 'FAIL_LIQUIDATION_RISK')
        self.assertTrue(risky_rep['summary']['any_liquidated'])
        # Neutral grid must evaluate BOTH DOWN and UP across all 3 scenarios = 6 scenario evaluations
        self.assertEqual(risky_rep['summary']['scenarios_evaluated'], 6)
        self.assertEqual(set(risky_rep['five_action_thresholds'].keys()), {'DOWN', 'UP'})

    def test_04_cli_outputs_valid_json_with_safety_gates(self):
        proc = subprocess.run(
            [
                sys.executable, '-B', '-X', 'utf8', '-m', 'development.step08.track_c_stress',
                '--instrument', 'BTC-USDT-SWAP', '--side', 'LONG_GRID',
                '--lower', '85000', '--upper', '100000', '--grids', '10',
                '--ref', '95000', '--margin', '3000', '--leverage', '5', '--contracts-per-grid', '1',
            ],
            capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc['schema'], 'MILLENNIUMSHIELD_TRACK_C_STRESS_V1')
        self.assertEqual(doc['AUTO_TRADE'], 'PROHIBITED')
        self.assertEqual(len(doc['scenarios']), 3)


if __name__ == '__main__':
    unittest.main(verbosity=2)
