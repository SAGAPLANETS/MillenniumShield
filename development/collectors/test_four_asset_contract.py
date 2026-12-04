"""Offline contract tests for four-asset registry (BTC, ETH, SOL, XAUT) using SYNTHETIC_TEST_ONLY fixtures."""

from datetime import datetime, timedelta, timezone
import unittest

from development.collectors import asset_registry as reg


NOW = datetime(2026, 12, 5, 6, 0, 0, tzinfo=timezone.utc)


def _fx(inst_id: str | None, *, dt: datetime = NOW, price: str = '100.5') -> dict:
    return {
        'source_mode': 'SYNTHETIC_TEST_ONLY',
        'instrument_id': inst_id,
        'event_time': (dt - timedelta(seconds=5)).isoformat(),
        'received_at': dt.isoformat(),
        'effective_available_at': dt.isoformat(),
        'price': price,
    }


def _full_tracks(inst_id: str | None, price: str = '100.5') -> dict[str, dict]:
    return {t: _fx(inst_id, price=price) for t in reg.CORE_TRACKS}


class FourAssetContractTests(unittest.TestCase):
    def test_registry_covers_all_four_assets_and_blocks_unverified_live_specs(self):
        self.assertEqual(set(reg.ASSET_REGISTRY), {'BTC', 'ETH', 'SOL', 'XAUT'})
        # Neither SOL nor XAUT fabricates exchange contract IDs or endpoints
        for sym in ('SOL', 'XAUT'):
            spec = reg.get_asset_spec(sym)
            self.assertEqual(spec.exchange_spec_status, 'UNVERIFIED_OFFLINE_CANDIDATE')
            self.assertFalse(spec.endpoint_verified)
            self.assertTrue(spec.spec_verification_required)
            self.assertIsNone(spec.instrument_id)
            with self.assertRaisesRegex(ValueError, f'UNVERIFIED_EXCHANGE_SPEC_FORBIDDEN:{sym}'):
                reg.require_live_spec_verified(sym)
        # BTC and ETH are verified candidate specs, still locked offline unless permitted
        for sym, inst in (('BTC', 'BTC-USDT-SWAP'), ('ETH', 'ETH-USDT-SWAP')):
            spec = reg.get_asset_spec(sym)
            self.assertEqual(spec.instrument_id, inst)
            with self.assertRaisesRegex(PermissionError, f'LIVE_COLLECTION_LOCKED_OFFLINE_CANDIDATE:{sym}'):
                reg.require_live_spec_verified(sym)

    def test_independent_per_asset_health_missing_data_and_error_isolation(self):
        evaluator = reg.FourAssetContractEvaluator()
        bundle = {
            'BTC': _full_tracks('BTC-USDT-SWAP', '96000.0'),
            'ETH': {
                'TRADE': _fx('ETH-USDT-SWAP', price='3600.0'),
                # MARK corrupted JSON -> error isolated to ETH only
                'MARK': '{bad json',
                # remaining tracks missing -> ETH DEGRADED
            },
            'SOL': {
                # Stale timestamp + negative price
                'TRADE': _fx(None, dt=NOW - timedelta(hours=2), price='-5'),
                'MARK': _fx(None, price='240.0'),
            },
            'XAUT': 'corrupt-container-not-a-dict',
        }
        report = evaluator.evaluate_all(bundle, NOW)
        self.assertEqual(report['PIT_VALID'], 0)
        self.assertEqual(report['FORMAL_TRADE_PERMISSION'], 'DENY')
        self.assertEqual(report['AUTO_TRADE'], 'PROHIBITED')

        assets = report['assets']
        # BTC stays completely FRESH despite ETH/SOL/XAUT faults
        self.assertEqual(assets['BTC']['health'], 'FRESH')
        self.assertEqual(assets['BTC']['missing_tracks'], [])
        self.assertEqual(assets['BTC']['track_errors'], {})

        # ETH is DEGRADED with isolated MARK parse error & missing tracks
        self.assertEqual(assets['ETH']['health'], 'DEGRADED')
        self.assertEqual(assets['ETH']['track_errors'], {'MARK': 'ASSET_CORRUPT_PAYLOAD_JSON'})
        self.assertIn('OI', assets['ETH']['missing_tracks'])

        # SOL has UNVERIFIED_SPEC_DEGRADED with explicit isolated errors
        self.assertEqual(assets['SOL']['health'], 'UNVERIFIED_SPEC_DEGRADED')
        self.assertEqual(assets['SOL']['track_errors']['TRADE'], 'ASSET_NONPOSITIVE_PRICE')

        # XAUT corrupt container fails closed to BLIND without crashing siblings
        self.assertEqual(assets['XAUT']['health'], 'BLIND')
        self.assertEqual(assets['XAUT']['reason'], 'ASSET_CONTAINER_CORRUPT')

    def test_causal_lookahead_and_non_synthetic_fixture_rejected(self):
        evaluator = reg.FourAssetContractEvaluator()
        future_fx = _fx('BTC-USDT-SWAP')
        future_fx['effective_available_at'] = (NOW + timedelta(seconds=1)).isoformat()
        non_syn = _fx('BTC-USDT-SWAP')
        non_syn['source_mode'] = 'REAL_SPOOF'
        report = evaluator.evaluate_all({'BTC': {'TRADE': future_fx, 'MARK': non_syn}}, NOW)
        btc = report['assets']['BTC']
        self.assertEqual(btc['health'], 'BLIND')
        self.assertEqual(btc['track_errors']['TRADE'], 'ASSET_NOT_YET_CAUSALLY_AVAILABLE')
        self.assertEqual(btc['track_errors']['MARK'], 'SYNTHETIC_SOURCE_MARKER_REQUIRED')


if __name__ == '__main__':
    unittest.main(verbosity=2)
