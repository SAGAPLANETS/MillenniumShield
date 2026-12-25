"""Offline unit tests for SLIM_STEP05_FLOW_V3 (Volume + OI + Funding microstructure)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest

from ..bus import schema as bus
from ..collectors import crypto_collector as crypto
from . import shadow_forward_ledger as sfl
from . import slim_step05_flow_v3 as s5v3
from . import slim_step05_v2 as s5v2


class SlimStep05FlowV3Tests(unittest.TestCase):
    def test_01_leverage_buildup_and_short_covering_modulate_risk_and_drift(self):
        rng = random.Random(202612)
        closes = [50000.0]
        volumes = [1000.0]
        for _ in range(90):
            closes.append(closes[-1] * math.exp(0.002 + rng.gauss(0.0, 0.003)))
            volumes.append(1000.0)

        # Case A: Chop with +10% OI leverage buildup & negative funding -> wider interval + whipsaw caution
        closes_chop = list(closes) + [closes[-1] * 1.002, closes[-1] * 0.999, closes[-1] * 1.001, closes[-1] * 1.000]
        vols_chop = list(volumes) + [650.0, 620.0, 600.0, 610.0]
        oi_buildup = [3_000_000.0 + 30_000.0 * i for i in range(12)]  # +11% OI jump
        funding_neg = [-0.0004]
        v2_chop = s5v2.compute_slim_regime_forecast(closes_chop, 4)
        v3_chop = s5v3.compute_flow_v3_forecast(closes_chop, vols_chop, oi_buildup, funding_neg, 4)

        self.assertIn('LEVERAGE_BUILDUP_WHIPSAW_RISK', v3_chop['flow_features']['flow_tags'])
        self.assertIn('CROWDED_SHORTS_SQUEEZE_RISK', v3_chop['flow_features']['flow_tags'])
        self.assertGreater(v3_chop['horizon_sigma'], v2_chop['horizon_sigma'])
        self.assertTrue(v3_chop['abstain_recommended'])
        self.assertLessEqual(v3_chop['p10_price'], v3_chop['p50_price'])
        self.assertLessEqual(v3_chop['p50_price'], v3_chop['p90_price'])

        # Case B: Low-volume short-covering rally (price +3%, vol 0.5x, OI -5%) -> damps upward drift
        closes_sc = list(closes) + [closes[-1] * 1.008, closes[-1] * 1.016, closes[-1] * 1.024, closes[-1] * 1.032]
        vols_sc = list(volumes) + [500.0, 480.0, 510.0, 490.0]
        oi_drop = [3_000_000.0 - 15_000.0 * i for i in range(12)]  # -5.5% OI flush
        v3_sc = s5v3.compute_flow_v3_forecast(closes_sc, vols_sc, oi_drop, [0.0001], 4)
        self.assertIn('LOW_VOLUME_BOUNCE', v3_sc['flow_features']['flow_tags'])
        self.assertIn('SHORT_COVERING_RALLY', v3_sc['flow_features']['flow_tags'])
        self.assertLess(v3_sc['flow_features']['drift_damp'], 0.4)

        # Case C: Missing derivatives -> clean graceful fallback to V2
        v2_base = s5v2.compute_slim_regime_forecast(closes, 4)
        v3_nod = s5v3.compute_flow_v3_forecast(closes, volumes, [], [], 4)
        self.assertEqual(v3_nod['flow_features']['flow_regime'], 'DERIVATIVES_UNAVAILABLE_FALLBACK_V2')
        self.assertAlmostEqual(v3_nod['horizon_sigma'], v2_base['horizon_sigma'], places=6)

    def test_02_causal_bus_issuance_and_settlement_with_derivatives(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            market_bus = bus.Bus(p / 'bus.sqlite')
            market_bus.initialize()
            ledger = sfl.ShadowForwardLedger(p / 'shadow.sqlite')
            ledger.initialize()

            t0 = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
            rng = random.Random(101)
            px = 47000.0
            with market_bus.submit() as w:
                for i in range(100):
                    op = t0 + timedelta(hours=i)
                    cl = op + timedelta(hours=1)
                    px_next = px * math.exp(0.0005 + rng.gauss(0.0, 0.004))
                    rid = w.raw(
                        receipt_key=f'bar-{i}', source='OKX', source_type=crypto.MOCK,
                        request={'path': '/candles'}, http_status=200, system_received_at=crypto.iso(cl),
                        sha256=bus.digest(b'{}'), body=b'{}',
                    )
                    w.append(
                        'market_bars', record_key=f'OKX|BTC-USDT-SWAP|1H|{i}', revision=1, raw_id=rid,
                        event_time=crypto.iso(cl), first_published_at=None, system_received_at=crypto.iso(cl),
                        exchange='OKX', instrument='BTC-USDT-SWAP', interval='1H',
                        open_at=crypto.iso(op), close_at=crypto.iso(cl), closed=1, price_basis='TRADE',
                        open=f'{px:.2f}', high=f'{max(px, px_next)*1.002:.2f}',
                        low=f'{min(px, px_next)*0.998:.2f}', close=f'{px_next:.2f}', volume='1200',
                    )
                    w.append(
                        'derivatives', record_key=f'OKX|BTC-USDT-SWAP|OI|{i}', revision=1, raw_id=rid,
                        event_time=crypto.iso(cl), first_published_at=None, system_received_at=crypto.iso(cl),
                        exchange='OKX', instrument='BTC-USDT-SWAP', kind='OI',
                        value=f'{3000000 + 25000 * i}', unit='CONTRACTS', settlement_at=None,
                    )
                    w.append(
                        'derivatives', record_key=f'OKX|BTC-USDT-SWAP|PF|{i}', revision=1, raw_id=rid,
                        event_time=crypto.iso(cl), first_published_at=None, system_received_at=crypto.iso(cl),
                        exchange='OKX', instrument='BTC-USDT-SWAP', kind='PREDICTED_FUNDING',
                        value='-0.00035', unit='RATIO', settlement_at=crypto.iso(cl + timedelta(hours=8)),
                    )
                    px = px_next

            issue_ts = crypto.iso(t0 + timedelta(hours=80))
            sfl.issue_baselines_from_bus(ledger, market_bus, 'BTC-USDT-SWAP', issue_ts, horizon_seconds=14400)
            out_v3 = s5v3.issue_flow_v3_from_bus(ledger, market_bus, 'BTC-USDT-SWAP', issue_ts, horizon_seconds=14400)
            self.assertTrue(out_v3['forecast']['flow_features']['oi_available'])
            self.assertTrue(out_v3['forecast']['flow_features']['funding_available'])
            self.assertEqual(out_v3['forecast']['FORMAL_TRADE_PERMISSION'], 'DENY')

            settled = sfl.settle_mature_from_bus(ledger, market_bus, crypto.iso(t0 + timedelta(hours=95)))
            self.assertEqual(len(settled), 4)  # 3 baselines + SLIM_STEP05_FLOW_V3

            ev = s5v2.evaluate_slim_vs_random_walk(
                ledger, instrument='BTC-USDT-SWAP', horizon_seconds=14400, candidate_model=s5v3.MODEL_ID, min_samples=30
            )
            self.assertEqual(ev['candidate_model'], 'SLIM_STEP05_FLOW_V3')
            self.assertEqual(ev['evaluation']['count'], 1)
            self.assertEqual(ev['evaluation']['edge_verdict'], 'INSUFFICIENT_EVIDENCE')


if __name__ == '__main__':
    unittest.main(verbosity=2)
