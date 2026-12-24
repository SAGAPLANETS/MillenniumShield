"""Adversarial regression suite verifying every P0/P1/P2 Codex independent audit remediation (2026-12-14)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import math
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from development.assembly import paper_closed_loop_v2 as pcl2
from development.bus import schema as bus
from development.collectors import crypto_collector as crypto, p3_slo_aggregator as slo_agg
from development.forecast import (
    external_event_quantifier as eeq,
    path_scoring_v2 as ps2,
    shadow_forward_ledger as sfl,
    slim_step05_flow_v3 as s5v3,
    slim_step05_v2 as s5v2,
)
from development.regime import regime_math_v2 as rm2, step04_adapter as s4a
from development.step06 import p3_conditional_unlock_gate as unlock
from development.step08 import track_c_stress as tc
from development.step10 import rest_alert_monitor as monitor


class CodexAuditRemediationTests(unittest.TestCase):
    def test_01_track_c_blocks_insufficient_initial_margin_and_tracks_realized_pnl(self):
        # Exact Codex counterexample: 3x leverage, 1,500 USDT wallet, grid requiring ~3,000 USDT initial margin
        # Under mild -5% drop it does NOT liquidate, yet MUST FAIL due to insufficient initial margin!
        plan = tc.GridPlan(
            instrument='BTC-USDT-SWAP',
            side='LONG_GRID',
            lower_price=Decimal('90000'),
            upper_price=Decimal('100000'),
            grid_count=10,
            reference_price=Decimal('95000'),
            wallet_margin_usdt=Decimal('1500'),
            leverage=Decimal('3'),
            contracts_per_grid=Decimal('2'),
        )
        mild = (tc.StressScenario('MILD_5PCT', Decimal('0.05'), Decimal('0.0001'), 1, Decimal('0.001')),)
        rep = tc.evaluate_grid_stress(plan, scenarios=mild)
        self.assertFalse(rep['summary']['any_liquidated'])
        self.assertTrue(rep['summary']['any_initial_margin_violation'])
        self.assertEqual(rep['summary']['verdict'], 'FAIL_INSUFFICIENT_INITIAL_MARGIN', rep['summary'])
        self.assertTrue(rep['summary']['risk_blocked'])
        self.assertTrue(all(s['recommended_action'] == 'EXIT_NOW' for s in rep['scenarios'] if s['initial_margin_exceeds_wallet']))
        self.assertEqual(rep['FORMAL_TRADE_PERMISSION'], 'DENY')
        self.assertEqual(rep['AUTO_TRADE'], 'PROHIBITED')

        # Reverse netting against existing short must record non-zero realized PnL
        net_plan = tc.GridPlan(
            instrument='BTC-USDT-SWAP',
            side='LONG_GRID',
            lower_price=Decimal('85000'),
            upper_price=Decimal('100000'),
            grid_count=6,
            reference_price=Decimal('95000'),
            wallet_margin_usdt=Decimal('10000'),
            leverage=Decimal('3'),
            contracts_per_grid=Decimal('2'),
            existing_contracts=Decimal('-4'),
            existing_entry_price=Decimal('98000'),
        )
        net_rep = tc.evaluate_grid_stress(net_plan)
        self.assertGreater(Decimal(net_rep['scenarios'][0]['realized_pnl_usdt']), Decimal('0'))

    def test_02_step06_unlock_rejects_inf_min_sample_weakening_and_backfill(self):
        base_eval = dict(
            instrument='BTC-USDT-SWAP',
            horizon_seconds=14400,
            issuance_mode='LIVE_PRE_REGISTERED',
            contains_post_hoc_backfill=False,
            COUNTERTREND_ISOLATED=True,
            COUNTERTREND_LIVE_ENABLED=False,
            AUTO_TRADE='PROHIBITED',
            evaluation=dict(
                count=36,
                candidate_metrics=dict(cov80=0.80),
                skill_scores=dict(crps_skill=float('inf'), brier_skill=0.05),
                dm_crps=dict(dm_t_stat=2.5),
            ),
        )
        g_inf = unlock.evaluate_step06_conditional_unlock(
            slo_report={'slo_status': 'SLO_7D_PASS'}, slim_eval_report=base_eval,
        )
        self.assertEqual(g_inf['unlock_decision'], 'DENY_KEEP_WAIT')
        self.assertIn('G3_STATISTICAL_SKILL_VS_RW', g_inf['blocking_gates'])

        # Caller cannot weaken min_samples below 30
        low_n = json.loads(json.dumps(base_eval, default=lambda _: 0.05))
        low_n['evaluation']['skill_scores']['crps_skill'] = 0.05
        low_n['evaluation']['count'] = 10
        g_low = unlock.evaluate_step06_conditional_unlock(
            slo_report={'slo_status': 'SLO_7D_PASS'}, slim_eval_report=low_n, min_samples=5,
        )
        self.assertEqual(g_low['unlock_decision'], 'DENY_KEEP_WAIT')
        self.assertIn('G2_SAMPLE_SIZE_30', g_low['blocking_gates'])

        # Post-hoc backfill provenance cannot pass G2
        bf = json.loads(json.dumps(low_n))
        bf['evaluation']['count'] = 40
        bf['contains_post_hoc_backfill'] = True
        bf['issuance_mode'] = 'POST_HOC_BACKFILL'
        g_bf = unlock.evaluate_step06_conditional_unlock(
            slo_report={'slo_status': 'SLO_7D_PASS'}, slim_eval_report=bf,
        )
        self.assertEqual(g_bf['unlock_decision'], 'DENY_KEEP_WAIT')
        self.assertIn('G2_SAMPLE_SIZE_30', g_bf['blocking_gates'])

    def test_03_paper_journal_rejects_key_conflict_and_verifies_summary_columns(self):
        with TemporaryDirectory() as tmp:
            j = pcl2.PaperExecutionJournal(Path(tmp) / 'journal.sqlite')
            j.initialize()
            rec1 = dict(
                instrument='BTC-USDT-SWAP',
                decision_at='2026-12-14T04:01:09.000000+00:00',
                horizon_seconds=14400,
                step04=dict(orthogonal_state='R1_NEUTRAL'),
                step06=dict(paper_intent='NEUTRAL_GRID'),
                step08=dict(overall_verdict='STRESS_SURVIVED'),
                step09=dict(recommended_action='CONTINUE', simulated_pnl_usdt=0.0, max_adverse_drawdown_pct=0.0),
            )
            r1 = j.append_cycle(rec1)
            self.assertFalse(r1['duplicate'])
            # Identical replay is idempotent
            r_dup = j.append_cycle(rec1)
            self.assertTrue(r_dup['duplicate'])
            # Same key with different verdict MUST raise conflict instead of returning old hash silently
            rec2 = json.loads(json.dumps(rec1))
            rec2['step08']['overall_verdict'] = 'RISK_BLOCKED_TRACK_C'
            with self.assertRaisesRegex(ValueError, 'PAPER_JOURNAL_KEY_CONFLICT'):
                j.append_cycle(rec2)
            self.assertTrue(j.verify_hash_chain()['ok'])

    def test_04_live_4h_hook_preserves_newly_received_bar_and_anchors_maturity_grid(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = bus.Bus(root / 'step02.sqlite')
            db.initialize()
            now_hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
            t0 = now_hour - timedelta(hours=60)
            px = 90000.0
            with db.submit() as w:
                for i in range(60):
                    o_dt = t0 + timedelta(hours=i)
                    c_dt = o_dt + timedelta(hours=1)
                    # Real-world latency: bar received 69 seconds AFTER close_at!
                    rx_dt = c_dt + timedelta(seconds=69)
                    raw_id = w.raw(
                        receipt_key=f'bar-{i}', source='OKX', source_type=crypto.MOCK,
                        request={'bar': i}, http_status=200, system_received_at=crypto.iso(rx_dt),
                        sha256=bus.digest(b'{}'), body=b'{}',
                    )
                    px_prev = px
                    px = px * (1.0 + (0.002 if i % 2 == 0 else -0.001))
                    w.append(
                        'market_bars', record_key=f'OKX|BTC-USDT-SWAP|1H|{i}', revision=1, raw_id=raw_id,
                        event_time=crypto.iso(c_dt), first_published_at=None, system_received_at=crypto.iso(rx_dt),
                        exchange='OKX', instrument='BTC-USDT-SWAP', interval='1H',
                        open_at=crypto.iso(o_dt), close_at=crypto.iso(c_dt), closed=1, price_basis='TRADE',
                        open=f'{px_prev:.2f}', high=f'{max(px_prev, px) * 1.003:.2f}',
                        low=f'{min(px_prev, px) * 0.997:.2f}', close=f'{px:.2f}', volume='120.0',
                    )
            latest_close = now_hour
            hook_as_of = latest_close + timedelta(seconds=75)  # 6s after latest bar arrived
            res = pcl2.run_live_4h_shadow_and_paper_hook(
                db, root, hook_as_of.isoformat(), instruments=('BTC-USDT-SWAP',), horizons_seconds=(14400,),
            )
            self.assertGreater(res['issued_slim_step05_vintages'], 0)
            con = sqlite3.connect(root / 'shadow_forward_live.sqlite')
            con.row_factory = sqlite3.Row
            v_rows = con.execute("SELECT * FROM shadow_vintages WHERE model_id='SLIM_STEP05_REGIME_V2'").fetchall()
            con.close()
            self.assertEqual(len(v_rows), 1)
            v = v_rows[0]
            # Must use the freshly received 60th bar's exact close price (NOT dropped back to 59th bar!)
            self.assertAlmostEqual(float(v['reference_price']), round(px, 2), places=2)
            # Maturity target anchored to exact bar close + 4H
            self.assertEqual(v['target_end_at'], bus.stamp((latest_close + timedelta(hours=4)).isoformat()))
            payload = json.loads(v['payload_json'])
            self.assertEqual(payload['issuance_mode'], 'LIVE_PRE_REGISTERED')
            self.assertEqual(payload['reference_bar_close_at'], bus.stamp(latest_close.isoformat()))

            # Negative check: late/backdated LIVE_PRE_REGISTERED after maturity MUST be rejected!
            led = sfl.ShadowForwardLedger(root / 'late_live.sqlite')
            led.initialize()
            with self.assertRaisesRegex(ValueError, 'LIVE_PRE_REGISTRATION_AFTER_MATURITY_FORBIDDEN'):
                led.issue(
                    model_id='SLIM_STEP05_REGIME_V2', instrument='BTC-USDT-SWAP', horizon_seconds=14400,
                    issued_at='2025-01-01T00:00:00Z', reference_price=90000.0, p_up=0.55,
                    q10=88000.0, q50=90200.0, q90=92000.0, input_bars_sha256='a' * 64,
                    issuance_mode='LIVE_PRE_REGISTERED',
                )

    def test_05_slo_aggregator_reads_background_stderr_exit_code_dedups_and_verifies_checksums(self):
        with TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            caps = runtime / 'captures'
            bg = runtime / 'background-starts'
            caps.mkdir()
            bg.mkdir()

            # Build a run with non-empty stderr in background-starts/ and exit_code=2
            c_bad = caps / 'run_bad_01'
            c_bad.mkdir()
            res_bytes = json.dumps(dict(
                run_id='run_bad_01', run_scope='sustained', stop_reason='DURATION_LIMIT',
                polling_elapsed_seconds=86390.0, max_public_gets=10000, request_slots_consumed=5000,
                sqlite_integrity='ok', step04_analysis=[{'gate_status': 'READY'}] * 100,
            )).encode('utf-8')
            (c_bad / 'result.json').write_bytes(res_bytes)
            (c_bad / 'step02.sqlite').write_bytes(b'fake-sqlite')
            (c_bad / 'SHA256SUMS.txt').write_text(
                f"{sha256(res_bytes).hexdigest()}  result.json\n"
                f"{sha256(b'fake-sqlite').hexdigest()}  step02.sqlite\n",
                encoding='utf-8',
            )
            (c_bad / 'supervisor.jsonl').write_text(
                json.dumps(dict(event='LIVE_COLLECTOR_EXIT', exit_code=2, reason='ERROR')) + '\n',
                encoding='utf-8',
            )
            (bg / 'run_bad_01.stderr.log').write_text('Traceback: boom\n', encoding='utf-8')

            # Duplicate directory referencing same run_id must be deduped, and crash MUST be counted!
            slo = slo_agg.evaluate_7d_slo([c_bad, c_bad], require_checksums=True)
            self.assertEqual(slo['slo_status'], 'SLO_7D_DEGRADED')
            self.assertEqual(slo['summary']['crash_runs'], 1)
            self.assertEqual(slo['summary']['completed_24h_runs'], 0)
            self.assertEqual(slo['summary']['duplicate_run_ids_ignored'], ['run_bad_01'])
            # Must use run's actual max_public_gets=10000 (50% headroom, not 60% from hardcoded 12500)
            self.assertAlmostEqual(slo['runs'][0]['budget_headroom_ratio'], 0.5, places=6)

            # New run missing SEALED.json fails when require_seal_marker=True
            slo_strict = slo_agg.evaluate_7d_slo([c_bad], require_checksums=True, require_seal_marker=True)
            self.assertFalse(slo_strict['runs'][0]['sealed'])
            self.assertEqual(slo_strict['runs'][0]['checksum_error'], 'SEALED_MARKER_MISSING')

            # Tampered shadow_forward_live.sqlite fails checksum verification
            (c_bad / 'shadow_forward_live.sqlite').write_bytes(b'tampered-ledger')
            slo_tamper = slo_agg.evaluate_7d_slo([c_bad], require_checksums=True)
            self.assertFalse(slo_tamper['runs'][0]['sealed'])
            self.assertEqual(slo_tamper['runs'][0]['checksum_error'], 'SHA256SUMS_MISSING_ENTRY:shadow_forward_live.sqlite')

    def test_06_step10_active_alert_does_not_vanish_at_901_seconds(self):
        with TemporaryDirectory() as tmp:
            jpath = Path(tmp) / 'alerts.sqlite'
            j = monitor.Journal(jpath)
            t_open = datetime(2026, 12, 14, 0, 0, 0, tzinfo=timezone.utc)
            run_id = 'a' * 32
            j.record(
                run_id, 'BTC-USDT-SWAP',
                {'last_close_at': t_open.isoformat(), 'signals': {'SHORT_DROP': True, 'HIGH_VOLATILITY': False},
                 'change_percent': '-2.5', 'range_percent': '2.6'},
                t_open,
            )
            j.db.close()
            # At t = 901s (past old 900s alert_ttl_seconds), active episode MUST STILL show ALERT_ACTIVE!
            s901 = monitor.read_alert_summary(run_id, t_open + timedelta(seconds=901), journal_path=jpath, live_gate_ok=True)
            self.assertEqual(s901['alerts_status'], 'ALERT_ACTIVE')
            self.assertEqual(len(s901['active_alerts']), 1)
            # When live_gate_ok=False, it immediately moves to HISTORICAL_ONLY
            s_off = monitor.read_alert_summary(run_id, t_open + timedelta(seconds=901), journal_path=jpath, live_gate_ok=False)
            self.assertEqual(s_off['alerts_status'], 'HISTORICAL_ONLY')
            self.assertEqual(s_off['active_alerts'], [])

    def test_07_math_bugs_mr01_lookahead_mr03_vr_scale_weighted_quantile_and_bool_false(self):
        # 1. MR-01 EWMA warmup: changing future log_prices[1] must NOT change sigma2[0] or sigma2[1]
        lp_a = [10.0, 10.01, 10.02, 10.015, 10.03]
        lp_b = [10.0, 10.50, 10.02, 10.015, 10.03]
        va = rm2.causal_ewma_variance_series(lp_a)
        vb = rm2.causal_ewma_variance_series(lp_b)
        self.assertEqual(va[0], vb[0])
        self.assertEqual(va[1], vb[1])

        # 2. MR-03 Lo-MacKinlay VR z_star matches step04_adapter scaling (no extra 1/sqrt(n) attenuation)
        log_p = [10.0]
        for i in range(1, 51):
            log_p.append(log_p[-1] + (0.012 if i % 2 == 0 else -0.008))
        v2_vr = rm2.variance_ratio_lo_mackinlay(log_p, q=2)
        ref_vr = s4a.vr_robust(log_p, 2, 1e-18)
        self.assertEqual(v2_vr['status'], 'AVAILABLE')
        # Exact match to step04_adapter.vr_robust (previously attenuated by sqrt(50) ~ 7.07x!)
        self.assertAlmostEqual(v2_vr['z_star'], ref_vr['vr_z_robust'], places=5)

        # 3. Weighted quantile permutation invariance on duplicate support points
        q1 = ps2.weighted_quantiles_linear([0.0, 0.0, 5.0], [0.6, 0.2, 0.2])
        q2 = ps2.weighted_quantiles_linear([0.0, 0.0, 5.0], [0.2, 0.6, 0.2])
        self.assertEqual(q1, q2)

        # 4. External event quantifier rejects string "false" for verified_out_of_sample
        payload = {
            'instrument': 'BTC-USDT-SWAP',
            'event': {
                'category': 'MACRO_POLICY_RATE',
                'trusted_source': 'FEDERAL_RESERVE_OFFICIAL',
                'information_reliability': 'OFFICIAL_RELEASE',
                'first_published_at_utc': '2026-12-09T19:00:00Z',
                'surprise_z_score': '2.0',
            },
            'pre_event_baseline': {
                'baseline_asof_utc': '2026-12-09T18:55:00Z',
                'reference_price_before_event': '90000',
            },
            'market_reaction': {
                'observation_asof_utc': '2026-12-09T19:05:00Z',
                'current_price_at_observation': '89500',
            },
            'oos_calibration': {
                'oos_sample_count': 45,
                'min_required_samples': 30,
                'verified_out_of_sample': 'false',
                'oos_brier_skill_delta': '0.02',
                'oos_crps_improvement_pct': '3.0',
                'calibrated_return_pct_per_surprise_z': '-1.5',
                'calibrated_return_std_error_pct': '0.3',
                'impact_half_life_seconds': '14400',
            },
        }
        ev_res = eeq.quantify_external_event_incremental_impact(payload)
        self.assertEqual(ev_res['status'], 'ABSTAIN')

    def test_08_v3_input_hash_covers_full_48_oi_window(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            def _run_with_oi_val(oi_at_15: float) -> str:
                sub = root / f'oi_{oi_at_15}'
                sub.mkdir()
                db = bus.Bus(sub / 'step02.sqlite')
                db.initialize()
                t0 = datetime(2026, 12, 11, 0, 0, 0, tzinfo=timezone.utc)
                px = 90000.0
                with db.submit() as w:
                    for i in range(55):
                        o_dt = t0 + timedelta(hours=i)
                        c_dt = o_dt + timedelta(hours=1)
                        rx = crypto.iso(c_dt + timedelta(seconds=2))
                        rid = w.raw(
                            receipt_key=f'oi-{i}', source='OKX', source_type=crypto.MOCK,
                            request={'i': i}, http_status=200, system_received_at=rx,
                            sha256=bus.digest(b'{}'), body=b'{}',
                        )
                        px_prev = px
                        px *= 1.001
                        w.append(
                            'market_bars', record_key=f'OKX|BTC-USDT-SWAP|1H|{i}', revision=1, raw_id=rid,
                            event_time=crypto.iso(c_dt), first_published_at=None, system_received_at=rx,
                            exchange='OKX', instrument='BTC-USDT-SWAP', interval='1H',
                            open_at=crypto.iso(o_dt), close_at=crypto.iso(c_dt), closed=1, price_basis='TRADE',
                            open=f'{px_prev:.2f}', high=f'{px * 1.002:.2f}',
                            low=f'{px_prev * 0.998:.2f}', close=f'{px:.2f}', volume='100.0',
                        )
                        oi_val = oi_at_15 if i == 20 else (10000.0 + i * 10.0)
                        w.append(
                            'derivatives', record_key=f'OKX|BTC-USDT-SWAP|OI|{i}', revision=1, raw_id=rid,
                            event_time=crypto.iso(c_dt), first_published_at=None, system_received_at=rx,
                            exchange='OKX', instrument='BTC-USDT-SWAP', kind='OI',
                            value=str(oi_val), unit='CONTRACTS', settlement_at=None,
                        )
                led = sfl.ShadowForwardLedger(sub / 'led.sqlite')
                led.initialize()
                out = s5v3.issue_flow_v3_from_bus(
                    led, db, 'BTC-USDT-SWAP', (t0 + timedelta(hours=55, seconds=10)).isoformat(),
                )
                return out['vintage']['input_bars_sha256']

            h1 = _run_with_oi_val(10200.0)
            h2 = _run_with_oi_val(19999.0)
            self.assertNotEqual(h1, h2)

    def test_09_rereview_fixes_full_probe_allowlist_bonferroni_alert_eviction_and_transport_stop(self):
        from contextlib import ExitStack
        from unittest.mock import patch
        from development.collectors import rest_backoff, rest_live_permit as permits

        # 1. Non-sustained 'full' scope initial probe (qualified=False) must NOT be blocked by sustained preflight gate
        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(patch.multiple(permits, ROOT=root, GRANTS=root / 'grants', RUNS=root / 'captures', FEEDS=root / 'feeds'))
            stack.enter_context(patch.object(permits, 'ordinary_desktop'))
            g_full = permits.issue('TEST-FULL-PROBE', 60, 40, probe_policy='strict', run_scope='full')
            led_full = permits.Ledger(g_full['grant_id'], create=True)
            led_full.register('supervisor', 500)
            led_full.register('collector', 501, parent=500)
            gate = led_full.require_sustained_send_gate()
            self.assertTrue(gate['ok'])
            self.assertFalse(gate['qualified'])

        # 2. Step06 G2 strict allowlist rejects missing / UNSPECIFIED issuance_mode; G3 enforces Bonferroni m=4 (>2.2414)
        ev_missing = dict(
            instrument='BTC-USDT-SWAP', horizon_seconds=14400,
            COUNTERTREND_ISOLATED=True, COUNTERTREND_LIVE_ENABLED=False, AUTO_TRADE='PROHIBITED',
            evaluation=dict(count=40, candidate_metrics=dict(cov80=0.80),
                            skill_scores=dict(crps_skill=0.04, brier_skill=0.03), dm_crps=dict(dm_t_stat=2.5)),
        )
        g_missing = unlock.evaluate_step06_conditional_unlock(slo_report={'slo_status': 'SLO_7D_PASS'}, slim_eval_report=ev_missing)
        self.assertIn('G2_SAMPLE_SIZE_30', g_missing['blocking_gates'])

        ev_weak_dm = dict(ev_missing, issuance_mode='LIVE_PRE_REGISTERED', contains_post_hoc_backfill=False,
                          live_pre_registration_verified=True, pairing_integrity={'multiple_comparisons_family_size': 1})
        ev_weak_dm['evaluation'] = dict(ev_missing['evaluation'], dm_crps=dict(dm_t_stat=2.05))
        g_bonf = unlock.evaluate_step06_conditional_unlock(slo_report={'slo_status': 'SLO_7D_PASS'}, slim_eval_report=ev_weak_dm)
        self.assertIn('G3_STATISTICAL_SKILL_VS_RW', g_bonf['blocking_gates'])

        # Missing live_pre_registration_verified MUST fail G2 even if issuance_mode='LIVE_PRE_REGISTERED'
        ev_unver = dict(ev_missing, issuance_mode='LIVE_PRE_REGISTERED', contains_post_hoc_backfill=False)
        g_unver = unlock.evaluate_step06_conditional_unlock(slo_report={'slo_status': 'SLO_7D_PASS'}, slim_eval_report=ev_unver)
        self.assertIn('G2_SAMPLE_SIZE_30', g_unver['blocking_gates'])

        # 3. Active Step10 alert is NEVER evicted by 50+ newer alerts exceeding global LIMIT
        with TemporaryDirectory() as tmp:
            jpath = Path(tmp) / 'alerts_evict.sqlite'
            j = monitor.Journal(jpath)
            t0 = datetime(2026, 12, 14, 0, 0, 0, tzinfo=timezone.utc)
            run_id = 'b' * 32
            j.record(
                run_id, 'BTC-USDT-SWAP',
                {'last_close_at': t0.isoformat(), 'signals': {'SHORT_DROP': True, 'HIGH_VOLATILITY': False},
                 'change_percent': '-2.5', 'range_percent': '2.6'},
                t0,
            )
            # Flood 40 newer historical/other-run alert rows to exceed LIMIT
            for k in range(40):
                j.record_health('c' * 32, [{'instrument': 'ETH-USDT-SWAP', 'rail': 'ticker', 'reasons': [f'T{k}']}], t0 + timedelta(seconds=k + 1))
                j.record_health('c' * 32, [], t0 + timedelta(seconds=k + 2))
            j.db.close()
            summ = monitor.read_alert_summary(run_id, t0 + timedelta(seconds=1200), journal_path=jpath, live_gate_ok=True)
            self.assertEqual(summ['alerts_status'], 'ALERT_ACTIVE')
            self.assertEqual(len(summ['active_alerts']), 1)

        # 4. Backoff hard-stops on 12th consecutive transport error
        ctrl = rest_backoff.RateLimitBackoffController()
        now_dt = datetime(2026, 12, 14, 0, 0, 0, tzinfo=timezone.utc)
        last_dec = None
        for i in range(12):
            last_dec = ctrl.record_outcome(None, mono_now=100.0 + i, now_utc=now_dt, remaining_grant_seconds=3600.0, remaining_budget=100, sustained=True)
        self.assertEqual(last_dec['action'], 'STOP')
        self.assertEqual(last_dec['reason'], 'PROTECTIVE_TRANSPORT_STOP:CONSECUTIVE_LIMIT')

    def test_10_native_trust_chain_pipeline_coverage_embargo_and_calendar_proxy(self):
        from ..collectors import step03_public_calendar as s3cal
        from ..forecast import path_research
        from ..regime import research_inputs

        repo = Path(__file__).resolve().parents[2]
        # 1. Step 11 native Guardian enforces -E -s and event-keyed alert dedup
        step11_cpp = (repo / 'development' / 'step11' / 'native.cpp').read_text(encoding='utf-8')
        self.assertIn('-E -s -B -X utf8 -m development.step11.worker', step11_cpp)
        self.assertIn('alert_key', step11_cpp)

        # 2. Step 12 native snapshot decode explicitly allowlists READY / DEGRADED / BLOCKED
        step12_cpp = (repo / 'development' / 'step12' / 'snapshot.cpp').read_text(encoding='utf-8')
        self.assertIn('gate==L"READY"||gate==L"DEGRADED"||gate==L"BLOCKED"', step12_cpp)

        # 3. Step 03 calendar discloses coverage window and fixed 21:00Z Treasury proxy
        rep_in = s3cal.evaluate_default_calendar_window('2026-12-15T00:00:00Z')
        self.assertFalse(rep_in['calendar_coverage']['out_of_coverage_warning'])
        rep_out = s3cal.evaluate_default_calendar_window('2027-06-01T00:00:00Z')
        self.assertTrue(rep_out['calendar_coverage']['out_of_coverage_warning'])
        obs = s3cal.parse_treasury_daily_yield_csv(
            'Date,2 Yr,10 Yr,30 Yr\n12/14/2026,4.10,4.35,4.55\n',
            received_at_utc='2026-12-15T01:00:00Z',
        )
        self.assertTrue(all(row['publication_timestamp_is_proxy'] is True for row in obs))

        # 4. Path research cohorts enforce >= 1 forecast horizon embargo between splits
        bars = research_inputs.synthetic_history('RANGE', datetime(2026, 11, 26, 12, 0, 30, tzinfo=timezone.utc))
        for hours in (1, 4, 24):
            groups = path_research.cohorts(bars, hours, path_research.CONFIG['barrier'])
            for earlier, later in zip(groups, groups[1:]):
                gap = (
                    datetime.fromisoformat(later[0]['reference']['issued_at'])
                    - datetime.fromisoformat(earlier[-1]['matured_at'])
                )
                self.assertGreaterEqual(gap, timedelta(hours=hours))


if __name__ == '__main__':
    unittest.main(verbosity=2)
