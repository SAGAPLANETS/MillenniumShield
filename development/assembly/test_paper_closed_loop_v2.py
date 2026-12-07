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

    (cap / 'result.json').write_text(json.dumps(dict(
        run_id='cap_syn', run_scope='sustained', stop_reason='DURATION_LIMIT',
        polling_elapsed_seconds=86390.0, request_slots_consumed=8100,
        step04_analysis=[{'gate_status': 'READY'}] * 120,
    )), encoding='utf-8')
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


if __name__ == '__main__':
    unittest.main(verbosity=2)
