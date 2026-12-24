"""Offline tests for the Unified 12-Step Paper-Simulation Closed-Loop Runner."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import random
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ..bus import schema as bus
from ..collectors import crypto_collector as crypto
from ..collectors import step03_advisory_v2 as s3v2
from ..collectors.rest_capture_seal import seal_capture
from . import paper_closed_loop_v2 as pcl
from . import verified_rest_view as vrv


def _build_synthetic_capture(root: Path, *, include_crash: bool = False) -> Path:
    cap = root / 'cap_syn'
    cap.mkdir(parents=True, exist_ok=True)
    db = bus.Bus(cap / 'step02.sqlite')
    db.initialize()
    t0 = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
    warmup_rx = t0 + timedelta(hours=100, seconds=10)
    rng = random.Random(20261208)

    with db.submit() as w:
        for inst, start_px in (('BTC-USDT-SWAP', 50000.0), ('ETH-USDT-SWAP', 1500.0)):
            px = start_px
            for i in range(124):
                op = t0 + timedelta(hours=i)
                cl = op + timedelta(hours=1)
                rx = warmup_rx if i < 100 else cl + timedelta(seconds=2)
                step_ret = 0.001 + rng.gauss(0.0, 0.004)
                if include_crash and i == 106:
                    step_ret = -0.14  # sharp 14% drop during replay
                px_next = px * math.exp(step_ret)
                lo = min(px, px_next) * (0.94 if (include_crash and i == 106) else 0.998)
                hi = max(px, px_next) * 1.002
                rid = w.raw(
                    receipt_key=f'{inst}-{i}', source='OKX', source_type=crypto.MOCK,
                    request={'path': '/candles'}, http_status=200, system_received_at=crypto.iso(rx),
                    sha256=bus.digest(b'{}'), body=b'{}',
                )
                w.append(
                    'market_bars', record_key=f'OKX|{inst}|1H|{i}', revision=1, raw_id=rid,
                    event_time=crypto.iso(cl), first_published_at=None, system_received_at=crypto.iso(rx),
                    exchange='OKX', instrument=inst, interval='1H',
                    open_at=crypto.iso(op), close_at=crypto.iso(cl), closed=1, price_basis='TRADE',
                    open=f'{px:.2f}', high=f'{hi:.2f}', low=f'{lo:.2f}', close=f'{px_next:.2f}', volume='100',
                )
                px = px_next

    seal_capture(cap, dict(
        run_id='cap_syn', run_scope='sustained', stop_reason='DURATION_LIMIT',
        polling_elapsed_seconds=86390.0, request_slots_consumed=8100,
        step04_analysis=[{'gate_status': 'READY'}] * 120,
    ))
    return cap


class PaperClosedLoopV2Tests(unittest.TestCase):
    def test_01_full_12step_paper_loop_executes_and_enforces_append_only_journal_and_safety(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap = _build_synthetic_capture(root, include_crash=False)
            out = root / 'paper_out'
            rep = pcl.run_12step_paper_closed_loop(cap, out)

            self.assertTrue(rep['PAPER_SIMULATION_ONLY'])
            self.assertEqual(rep['STEP06_REAL_ROUTE'], 'WAIT')
            self.assertEqual(rep['FORMAL_TRADE_PERMISSION'], 'DENY')
            self.assertEqual(rep['AUTO_TRADE'], 'PROHIBITED')
            self.assertGreaterEqual(rep['cycles_executed'], 8)
            self.assertGreater(rep['shadow_vintages_settled'], 0)
            self.assertTrue(rep['step11_journal_chain']['ok'])
            self.assertEqual(rep['step11_journal_chain']['count'], rep['cycles_executed'])

            # Step 11 paper journal MUST reject UPDATE and DELETE via SQLite triggers
            con = sqlite3.connect(out / 'step11_paper_journal.sqlite')
            try:
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'APPEND_ONLY'):
                    con.execute("UPDATE paper_cycles SET simulated_pnl_usdt=999999 WHERE cycle_seq=1")
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'APPEND_ONLY'):
                    con.execute("DELETE FROM paper_cycles WHERE cycle_seq=1")
            finally:
                con.close()

            # Re-running idempotently does NOT duplicate journal entries
            rep2 = pcl.run_12step_paper_closed_loop(cap, out)
            self.assertTrue(rep2['step11_journal_chain']['ok'])
            self.assertEqual(rep2['step11_journal_chain']['count'], rep['cycles_executed'])

            # Step 12 verified_rest_view helper computes orthogonal regime_v2 read-only
            rv2 = vrv.compute_regime_v2_summary(cap / 'step02.sqlite', '2026-12-06T03:00:00.000000+00:00')
            self.assertIn('BTC-USDT-SWAP', rv2)
            self.assertIn('ETH-USDT-SWAP', rv2)
            self.assertIn('orthogonal_state', rv2['BTC-USDT-SWAP'])

    def test_02_calendar_live_event_window_forces_paper_wait_and_crash_triggers_risk_escalation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap = _build_synthetic_capture(root, include_crash=True)
            out = root / 'paper_crash'
            # Place a live FOMC window exactly on the first decision timestamp (t0 + 101h)
            ev = s3v2.CalendarEvent(
                event_id='FOMC-TEST', event_type='FOMC',
                scheduled_at_utc='2026-12-05T05:00:00Z', source='FED_CALENDAR',
            )
            rep = pcl.run_12step_paper_closed_loop(cap, out, calendar_events=[ev])
            intents = [c['step06']['paper_intent'] for c in rep['cycles']]
            self.assertIn('PAPER_WAIT_EVENT_WINDOW', intents)
            # Crash bar triggers either R3 shock wait or elevated drawdown / PAUSE+ action
            actions = set(c['step09']['recommended_action'] for c in rep['cycles'])
            self.assertTrue(actions.intersection({'PAUSE', 'REDUCE', 'FLATTEN', 'CIRCUIT_BREAK'}), actions)

    def test_03_step03_public_calendar_treasury_parser_and_cpp_step12_regime_v2_decode(self):
        import subprocess
        from ..collectors import step03_public_calendar as s3cal

        # 1. Public calendar registry: CLEAR with upcoming CPI on Dec 8; PRE_EVENT_CAUTION 1h before Dec 16 FOMC
        c_clear = s3cal.evaluate_default_calendar_window('2026-12-08T04:00:00Z')
        self.assertEqual(c_clear['risk_window_state'], 'CLEAR')
        self.assertEqual(c_clear['next_scheduled_event']['event_id'], 'CPI-2026-12')

        c_pre = s3cal.evaluate_default_calendar_window('2026-12-16T18:00:00Z')
        self.assertEqual(c_pre['risk_window_state'], 'PRE_EVENT_CAUTION')
        self.assertFalse(c_pre['BLOCKS_TRACK_A'])

        # 2. Pure offline Treasury Daily Par Yield CSV parser -> Layer-2 causal feature pack
        sample_csv = 'Date,2 Yr,10 Yr,30 Yr\n12/07/2026,4.12,4.28,4.51\n'
        obs = s3cal.parse_treasury_daily_yield_csv(sample_csv, received_at_utc='2026-12-07T21:15:00Z')
        self.assertEqual(len(obs), 3)
        pack = s3v2.build_macro_incremental_feature_pack('2026-12-08T04:00:00Z', obs)
        self.assertEqual(pack['status'], 'ADVISORY_FEATURES_READY')
        self.assertAlmostEqual(pack['features']['US10Y']['value'], 4.28)
        self.assertFalse(pack['BLOCKS_TRACK_A'])

        # 3. Native C++ Step 12 decoder parses regime_v2 and step03_calendar_advisory cleanly
        decode_exe = Path(r'H:\MillenniumShield_Unified\MS_UNIFIED_P0_20261205\bin\test_step12_decode.exe')
        if decode_exe.is_file():
            analysis = dict(
                gate_status='READY',
                asof_time='2026-12-08T04:00:00.000000+00:00',
                macro={'status': 'UNAVAILABLE'},
                macro_gate_mode='OPTIONAL_ADVISORY',
                features={
                    f'{inst}|{p}': {'last_close_at': '2026-12-08T04:00:00.000000+00:00', 'window_bars': 152}
                    for inst in ('BTC-USDT-SWAP', 'ETH-USDT-SWAP') for p in ('1H', '4H', '1D')
                },
            )
            tracks = {k: {'bars': 152, 'classification': 'R1'} for k in analysis['features']}
            audit = dict(run_id='a' * 32, evidence_hash='b' * 64, source_label='TEST', closed_bars=912)
            payload = vrv.format_view(
                analysis, audit, tracks,
                live_health={'state': 'FRESH', 'tracks': {}, 'fresh_tracks': [], 'blind_tracks': []},
                regime_v2={'BTC-USDT-SWAP': {'orthogonal_state': 'R2_BULL', 'vr': 1.18}},
                calendar_advisory=vrv.compute_step03_calendar_advisory('2026-12-08T04:00:00Z'),
            )
            with TemporaryDirectory() as tmp:
                jpath = Path(tmp) / 'step12_v2.json'
                jpath.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
                proc = subprocess.run([str(decode_exe), str(jpath), 'expect_ok'], capture_output=True, text=True, encoding='utf-8', timeout=10)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn('宏观日历窗口', proc.stdout)
                self.assertIn('CPI-2026-12', proc.stdout)
                self.assertIn('正交状态 V2 BTC-USDT-SWAP', proc.stdout)
                self.assertIn('R2_BULL', proc.stdout)

    def test_04_live_4h_shadow_and_paper_hook_issues_settles_and_journals_automatically(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cap = _build_synthetic_capture(root, include_crash=False)
            market_bus = bus.Bus(cap / 'step02.sqlite')
            # t0 = 2026-12-01T00:00Z; warmup_rx = t0 + 100h10s; live bars run to t0 + 124h
            t_first = '2026-12-05T08:00:15.000000+00:00'   # t0 + 104h -> 104 closed 1H bars visible
            t_second = '2026-12-05T12:00:15.000000+00:00'  # t0 + 108h -> 4H vintages from t_first mature!

            r1 = pcl.run_live_4h_shadow_and_paper_hook(market_bus, cap, t_first, trigger='new-bar-close-1H+4H')
            self.assertTrue(r1['PAPER_SIMULATION_ONLY'])
            self.assertEqual(r1['STEP06_REAL_ROUTE'], 'WAIT')
            self.assertEqual(r1['issued_baseline_vintages'], 12)  # 2 inst * 2 horizons (4H,24H) * 3 baselines
            self.assertEqual(r1['issued_slim_step05_vintages'], 8)  # 2 inst * 2 horizons * (V2 + V3)
            self.assertEqual(r1['newly_settled_vintages'], 0)
            self.assertTrue(r1['step11_chain_ok'])
            self.assertEqual(r1['step11_chain_count'], 2)

            # Idempotent re-call at same timestamp adds 0 duplicates
            r1_dup = pcl.run_live_4h_shadow_and_paper_hook(market_bus, cap, t_first, trigger='new-bar-close-1H+4H')
            self.assertEqual(r1_dup['step11_chain_count'], 2)

            # 4 hours later -> automatically settles all 10 matured 4H vintages & appends 2 new journal entries
            r2 = pcl.run_live_4h_shadow_and_paper_hook(market_bus, cap, t_second, trigger='new-bar-close-1H+4H')
            self.assertEqual(r2['newly_settled_vintages'], 10)  # 2 inst * 5 models (3 baselines + V2 + V3)
            self.assertTrue(r2['step11_chain_ok'])
            self.assertEqual(r2['step11_chain_count'], 4)


if __name__ == '__main__':
    unittest.main(verbosity=2)
