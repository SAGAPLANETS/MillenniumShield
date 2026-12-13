"""Offline unit tests for P3 (Q-13 7-day SLO, Q-14 SOL/XAUT expansion, Q-15 Step06 unlock gate)."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..collectors import p3_slo_aggregator as slo_agg
from ..step08 import p3_asset_expansion as exp
from . import p3_conditional_unlock_gate as unlock


def _write_fake_capture(
    root: Path,
    name: str,
    *,
    stop_reason: str = 'DURATION_LIMIT',
    elapsed: float = 86390.0,
    spent: int = 8180,
    ready_count: int = 120,
    blocked_count: int = 1,
    refreshes: int = 180,
    stderr_text: str = '',
) -> Path:
    cap = root / name
    cap.mkdir(parents=True, exist_ok=True)
    analyses = [{'gate_status': 'READY'}] * ready_count + [{'gate_status': 'BLOCKED'}] * blocked_count
    (cap / 'result.json').write_text(json.dumps(dict(
        run_id=name,
        run_scope='sustained',
        stop_reason=stop_reason,
        polling_elapsed_seconds=elapsed,
        request_slots_consumed=spent,
        step04_analysis=analyses,
    )), encoding='utf-8')
    sup_lines = [json.dumps(dict(event='LIVE_CLOCK_PREFLIGHT_REFRESHED', clock_epoch=1))] * refreshes
    sup_lines.append(json.dumps(dict(event='LIVE_COLLECTOR_EXIT', reason=stop_reason, exit_code=0 if stop_reason == 'DURATION_LIMIT' else 2)))
    (cap / 'supervisor.jsonl').write_text('\n'.join(sup_lines) + '\n', encoding='utf-8')
    if stderr_text:
        (cap / 'stderr.log').write_text(stderr_text, encoding='utf-8')
    return cap


def _valid_sol_receipts() -> tuple[dict, dict]:
    inst_payload = {
        'code': '0',
        'data': [{
            'instId': 'SOL-USDT-SWAP',
            'instFamily': 'SOL-USDT',
            'instType': 'SWAP',
            'settleCcy': 'USDT',
            'state': 'live',
            'ctVal': '1',
            'ctValCcy': 'SOL',
            'lotSz': '1',
            'tickSz': '0.01',
            'minSz': '1',
            'lever': '50',
        }],
    }
    tiers_payload = {
        'code': '0',
        'data': [
            {'instId': 'SOL-USDT-SWAP', 'tier': '1', 'maxSz': '5000', 'mmr': '0.01'},
            {'instId': 'SOL-USDT-SWAP', 'tier': '2', 'maxSz': '15000', 'mmr': '0.015'},
            {'instId': 'SOL-USDT-SWAP', 'tier': '3', 'maxSz': '50000', 'mmr': '0.025'},
        ],
    }
    return inst_payload, tiers_payload


class P3SloExpansionAndUnlockTests(unittest.TestCase):
    def test_01_q13_slo_progress_pass_and_degraded_detection(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1 day clean -> IN_PROGRESS
            c1 = _write_fake_capture(root, 'day1')
            r1 = slo_agg.evaluate_7d_slo([c1])
            self.assertEqual(r1['slo_status'], 'SLO_7D_IN_PROGRESS')
            self.assertEqual(r1['summary']['completed_24h_runs'], 1)
            self.assertGreater(r1['summary']['aggregate_step04_ready_ratio'], 0.98)

            # 7 days clean -> SLO_7D_PASS
            days = [c1] + [_write_fake_capture(root, f'day{i}') for i in range(2, 8)]
            r7 = slo_agg.evaluate_7d_slo(days)
            self.assertEqual(r7['slo_status'], 'SLO_7D_PASS', r7)
            self.assertEqual(r7['failing_checks'], [])
            self.assertEqual(r7['summary']['completed_24h_runs'], 7)

            # Clock discontinuity exit -> SLO_7D_DEGRADED
            bad = _write_fake_capture(root, 'day_bad', stop_reason='COLLECTOR_ERROR:LIVE_GRANT_CLOCK_CHANGED:UTC_CLOCK_DISCONTINUITY', elapsed=5000.0)
            r_bad = slo_agg.evaluate_7d_slo(days[:6] + [bad])
            self.assertEqual(r_bad['slo_status'], 'SLO_7D_DEGRADED')
            self.assertTrue(any('CLOCK_DISCONTINUITY' in c for c in r_bad['failing_checks']))

    def test_02_q14_sol_xaut_receipt_validation_and_multi_asset_budget_tuning(self):
        inst_p, tiers_p = _valid_sol_receipts()
        spec = exp.verify_okx_public_spec_receipt('SOL-USDT-SWAP', inst_p, tiers_p)
        self.assertEqual(spec.instrument, 'SOL-USDT-SWAP')
        self.assertEqual(spec.tier_count, 3)
        self.assertEqual(len(spec.instruments_receipt_sha256), 64)

        # Reject unverified/unknown asset or non-monotonic tiers
        with self.assertRaisesRegex(ValueError, 'UNSUPPORTED_EXPANSION_CANDIDATE'):
            exp.verify_okx_public_spec_receipt('DOGE-USDT-SWAP', inst_p, tiers_p)
        bad_tiers = {'code': '0', 'data': [
            {'instId': 'SOL-USDT-SWAP', 'tier': '1', 'maxSz': '5000', 'mmr': '0.02'},
            {'instId': 'SOL-USDT-SWAP', 'tier': '2', 'maxSz': '15000', 'mmr': '0.01'},
        ]}
        with self.assertRaisesRegex(ValueError, 'NON_MONOTONIC_POSITION_TIERS'):
            exp.verify_okx_public_spec_receipt('SOL-USDT-SWAP', inst_p, bad_tiers)

        # Budget simulation for 3 assets (BTC+ETH+SOL) and 4 assets (BTC+ETH+SOL+XAUT)
        b3 = exp.simulate_multi_asset_24h_budget(3, fast_interval_seconds=75)
        self.assertIsNotNone(b3['recommended_fast_interval_seconds'])
        self.assertGreaterEqual(b3['recommended_headroom_ratio'], 0.25)

        b4 = exp.simulate_multi_asset_24h_budget(4, fast_interval_seconds=75)
        self.assertIn('requires_cap_increase', b4)

        # Expansion gate blocks when 7d SLO not passed, passes when all conditions hold
        blocked = exp.evaluate_expansion_readiness(
            candidate_instrument='SOL-USDT-SWAP',
            btc_eth_slo_report={'slo_status': 'SLO_7D_IN_PROGRESS'},
            verified_spec=spec,
            target_total_assets=3,
        )
        self.assertEqual(blocked['expansion_decision'], 'EXPANSION_BLOCKED')

        ready = exp.evaluate_expansion_readiness(
            candidate_instrument='SOL-USDT-SWAP',
            btc_eth_slo_report={'slo_status': 'SLO_7D_PASS'},
            verified_spec=spec,
            target_total_assets=3,
        )
        self.assertEqual(ready['expansion_decision'], 'READY_FOR_SHADOW_EXPANSION', ready)
        self.assertEqual(ready['FORMAL_TRADE_PERMISSION'], 'DENY')

    def test_03_q15_step06_conditional_unlock_fails_closed_until_all_five_gates_pass(self):
        base_eval = dict(
            instrument='BTC-USDT-SWAP',
            horizon_seconds=14400,
            issuance_mode='LIVE_PRE_REGISTERED',
            contains_post_hoc_backfill=False,
            live_pre_registration_verified=True,
            COUNTERTREND_ISOLATED=True,
            COUNTERTREND_LIVE_ENABLED=False,
            AUTO_TRADE='PROHIBITED',
            evaluation=dict(
                count=36,
                candidate_metrics=dict(cov80=0.81),
                skill_scores=dict(crps_skill=0.045, brier_skill=0.032),
                dm_crps=dict(dm_t_stat=2.45),
            ),
        )
        # 1. Fail when SLO < 7 days
        g_no_slo = unlock.evaluate_step06_conditional_unlock(
            slo_report={'slo_status': 'SLO_7D_IN_PROGRESS'},
            slim_eval_report=base_eval,
        )
        self.assertEqual(g_no_slo['unlock_decision'], 'DENY_KEEP_WAIT')
        self.assertEqual(g_no_slo['step06_real_route'], 'WAIT')
        self.assertIn('G1_SLO_7D_PASS', g_no_slo['blocking_gates'])

        # 2. Fail when sample size < 30 or coverage miscalibrated
        small_eval = json.loads(json.dumps(base_eval))
        small_eval['evaluation']['count'] = 12
        small_eval['evaluation']['candidate_metrics']['cov80'] = 0.55
        g_small = unlock.evaluate_step06_conditional_unlock(
            slo_report={'slo_status': 'SLO_7D_PASS'},
            slim_eval_report=small_eval,
        )
        self.assertEqual(g_small['unlock_decision'], 'DENY_KEEP_WAIT')
        self.assertIn('G2_SAMPLE_SIZE_30', g_small['blocking_gates'])
        self.assertIn('G4_CALIBRATION_COVERAGE', g_small['blocking_gates'])

        # 3. Pass all 5 gates -> eligible ONLY for human-approved shadow/paper, NEVER auto-trade!
        g_ok = unlock.evaluate_step06_conditional_unlock(
            slo_report={'slo_status': 'SLO_7D_PASS'},
            slim_eval_report=base_eval,
        )
        self.assertEqual(g_ok['unlock_decision'], 'ELIGIBLE_FOR_HUMAN_APPROVED_SHADOW_PAPER_ONLY', g_ok)
        self.assertEqual(g_ok['blocking_gates'], [])
        self.assertEqual(g_ok['FORMAL_TRADE_PERMISSION'], 'DENY')
        self.assertEqual(g_ok['AUTO_TRADE'], 'PROHIBITED')


if __name__ == '__main__':
    unittest.main(verbosity=2)
