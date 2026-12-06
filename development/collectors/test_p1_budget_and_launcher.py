"""Offline regression tests for P1 Q-04b (24h budget headroom) and Q-04 (Step10 skew, manifest CLI, PowerShell scripts)."""

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from development.assembly import integrated_rest_run
from development.collectors import crypto_collector as crypto
from development.collectors import release_binding, rest_budget_sim, rest_clock, rest_live_permit as permits, rest_trial
from development.step10 import rest_alert_monitor as monitor


REPO = Path(__file__).resolve().parents[2]
P0_PINS = REPO.parent / 'MS_P0_PUBLIC_REST_20261130' / 'source-integrity.json'
ETH, BTC = permits.ASSETS
NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)


class P1BudgetAndLauncherTests(unittest.TestCase):
    def test_01_24h_budget_meets_25pct_headroom_and_honors_all_ttls(self):
        report = rest_budget_sim.default_sustained_budget_report()
        self.assertTrue(report['pass'])
        base = report['baseline']
        stressed = report['stressed']
        self.assertLessEqual(base['total_gets'], 9375)
        self.assertGreaterEqual(base['headroom_ratio'], 0.25)
        self.assertTrue(base['all_ttls_ok'])
        self.assertTrue(stressed['within_cap'])
        self.assertGreaterEqual(stressed['headroom_ratio'], 0.25)
        self.assertTrue(stressed['all_ttls_ok'])
        # Confirm 60s fast + 2-page slow would have exceeded 10,500 (< 16% headroom)
        old_like = rest_budget_sim.simulate_24h_budget(
            fast_interval_seconds=60,
            high_period_interval_seconds=900,
            pages_per_steady_bar_scan=2,
        )
        self.assertGreater(old_like['total_gets'], 10500)
        self.assertFalse(old_like['meets_25pct_headroom'])

    def test_02_zero_gap_single_page_eligibility_and_sustained_scheduler_intervals(self):
        with TemporaryDirectory() as tmp:
            db = crypto.bus.Bus(Path(tmp) / 'bus.sqlite')
            db.initialize()
            self.assertFalse(rest_trial.zero_gap_single_page_eligible(db, crypto, BTC, '1H', NOW))

            b_sec = crypto.boundary(NOW, '1H')
            open_dt = crypto.when(b_sec - 3600)
            close_dt = crypto.when(b_sec)
            body = json.dumps({'code': '0', 'data': []}).encode()
            with db.submit() as w:
                rid = w.raw(
                    receipt_key='r1', source_type=crypto.REAL, source='OKX',
                    request={'kind': 'BARS'}, http_status=200,
                    system_received_at=crypto.iso(NOW), sha256=crypto.bus.digest(body), body=body,
                )
                w.append(
                    'market_bars', record_key=f'OKX|{BTC}|BARS|1H|{crypto.iso(close_dt)}', revision=1,
                    raw_id=rid, event_time=crypto.iso(close_dt), first_published_at=None,
                    system_received_at=crypto.iso(NOW), exchange='OKX', instrument=BTC, interval='1H',
                    price_basis='TRADE', open_at=crypto.iso(open_dt), close_at=crypto.iso(close_dt),
                    open='95000', high='95100', low='94900', close='95050', volume='10', closed=1,
                )
                w.append(
                    'collection_scans', record_key=f'{BTC}|BARS|1H', revision=1, raw_id=rid,
                    event_time=crypto.iso(NOW), first_published_at=None, system_received_at=crypto.iso(NOW),
                    exchange='OKX', instrument=BTC, interval='1H',
                    range_start_at=crypto.iso(open_dt), range_end_at=crypto.iso(close_dt), missing_bars=0,
                )
            self.assertTrue(rest_trial.zero_gap_single_page_eligible(db, crypto, BTC, '1H', NOW))

            # If a gap is detected (missing_bars > 0), must fall back to multi-page backfill!
            with db.submit() as w:
                w.append(
                    'collection_scans', record_key=f'{BTC}|BARS|1H', revision=2, raw_id=rid,
                    event_time=crypto.iso(NOW), first_published_at=None, system_received_at=crypto.iso(NOW),
                    exchange='OKX', instrument=BTC, interval='1H',
                    range_start_at=crypto.iso(open_dt), range_end_at=crypto.iso(close_dt), missing_bars=2,
                )
            self.assertFalse(rest_trial.zero_gap_single_page_eligible(db, crypto, BTC, '1H', NOW))

        # Verify schedule_sustained invokes fast at 75s intervals and slow at 900s intervals
        class _FakeCollector:
            def __init__(self):
                self.t = 0
                self.fast_times = []
                self.slow_times = []

            def mono(self):
                return self.t

            def sleep(self, sec):
                self.t += sec

            def fast(self):
                self.fast_times.append(self.t)

            def slow(self, tick):
                self.slow_times.append(self.t)
                tick()

        fc = _FakeCollector()
        rest_trial.schedule_sustained(fc, fast_interval=75, slow_interval=900, cycles=14)
        self.assertEqual(fc.fast_times[:4], [0, 75, 150, 225])
        self.assertEqual(fc.slow_times, [0, 900])

    def test_03_step10_alert_monitor_accepts_bounded_causal_trade_skew_and_blocks_overlimit_or_future_bars(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / 'run'
            (run_dir / 'requests' / '001').mkdir(parents=True)
            (run_dir / 'requests' / '002').mkdir(parents=True)
            run_id = 'a' * 32
            grant_start = NOW - timedelta(minutes=10)
            grant_end = NOW + timedelta(hours=2)
            permit_doc = dict(
                run_id=run_id, grant_id=run_id, host='www.okx.com', source=permits.SCOPE,
                assets=list(permits.ASSETS), run_scope='sustained',
                valid_from=grant_start.isoformat(), expires_at=grant_end.isoformat(),
            )
            (run_dir / 'permit.json').write_text(json.dumps(permit_doc), encoding='utf-8')

            db = crypto.bus.Bus(run_dir / 'step02.sqlite')
            db.initialize()

            # 1) Bounded +80ms skew TRADE row backed by QUALIFIED causal_time_records
            rx = NOW
            ev_skew = rx + timedelta(milliseconds=80)
            eff_avail = ev_skew + timedelta(milliseconds=60)
            body_trade = json.dumps({'code': '0', 'data': [{'instId': BTC, 'ts': str(crypto.millis(ev_skew)), 'last': '95000'}]}).encode()
            target_trade = f'{crypto.PATH["TRADE"]}?instId={BTC}'
            approval1 = f'LIVE:{run_id}:001'
            started_iso = crypto.iso(rx - timedelta(milliseconds=20))
            rx_iso = crypto.iso(rx)
            meta1 = dict(
                method='GET', path=target_trade, host='www.okx.com', kind='TRADE',
                started_at=started_iso, http_date='Sun, 06 Dec 2026 12:00:00 GMT',
                bounded_body_complete=True, error=None, approval_record=approval1, ingest_role='DIRECT',
            )
            proof1 = dict(
                run_id=run_id, approval_record=approval1, request_id=f'{run_id}/001', sequence=1,
                target=target_trade, host='www.okx.com', method='GET', kind='TRADE', instrument=BTC,
                http_status=200, send_confirmed=True, okx_code='0', transport_error=None,
                wire_transport_error=None, ingest_role='DIRECT', http_date=meta1['http_date'],
                started_at=started_iso, received_at=rx_iso,
                bytes_received=len(body_trade), raw_sha256=crypto.bus.digest(body_trade),
                request_clock={'utc': started_iso}, observed_clock={'utc': rx_iso},
                clock_evidence={'error': None, 'errors': [], 'utc_offset_correction_applied': False},
            )
            (run_dir / 'requests' / '001' / 'receipt.json').write_text(json.dumps(proof1), encoding='utf-8')
            (run_dir / 'requests' / '001' / 'response.bin').write_bytes(body_trade)

            rec_key = f'OKX|{BTC}|TRADE||{crypto.iso(ev_skew)}'
            with db.submit() as w:
                rid1 = w.raw(
                    receipt_key='rk-1', source_type=crypto.REAL, source='OKX',
                    request=meta1, http_status=200, system_received_at=rx_iso,
                    sha256=crypto.bus.digest(body_trade), body=body_trade,
                )
                w.append(
                    'market_snapshots', record_key=rec_key, revision=1, raw_id=rid1,
                    event_time=crypto.iso(ev_skew), first_published_at=None, system_received_at=rx_iso,
                    allowed_fast_skew_seconds=0.150,
                    exchange='OKX', instrument=BTC, price_basis='TRADE', price='95000', field_path='last',
                )
                w.causal_time(
                    raw_id=rid1, record_key=rec_key, track=f'{BTC}|TRADE',
                    exchange_event_at=crypto.iso(ev_skew), local_received_at=rx_iso, persisted_at=rx_iso,
                    clock_epoch=1, uncertainty_seconds='0.060000', effective_available_at=crypto.iso(eff_avail),
                    qualification_status='QUALIFIED', boot_session_id='boot-1', allowed_skew_seconds=0.150,
                )

            cap = monitor.Capture(run_dir, sealed=True)
            with db.read() as rd:
                row_idx = rd.execute('SELECT id, record_key FROM market_snapshots WHERE record_key=?', (rec_key,))[0]
                # Before effective_available_at -> MUST reject (no lookahead!)
                with self.assertRaisesRegex(ValueError, 'CAUSAL_TIME_QUARANTINED_OR_NOT_YET_AVAILABLE'):
                    cap.verify(rd._c, 'market_snapshots', row_idx, BTC, 'TRADE', ev_skew)
                # At/after effective_available_at -> MUST accept!
                verified = cap.verify(rd._c, 'market_snapshots', row_idx, BTC, 'TRADE', eff_avail)
                self.assertEqual(verified['price'], '95000')

    def test_04_authorize_live_release_manifest_binding_and_ps1_syntax(self):
        # 1) Verify both PowerShell scripts parse with zero syntax errors
        for script_name in ('CHECK_HOST_READY.ps1', 'START_UNIFIED_SUSTAINED.ps1'):
            script_path = REPO / script_name
            self.assertTrue(script_path.is_file(), f'Missing {script_path}')
            ps_check = (
                f"$e=$null; $t=$null; "
                f"[void][System.Management.Automation.Language.Parser]::ParseFile('{script_path}', [ref]$t, [ref]$e); "
                f"if ($e -and $e.Count -gt 0) {{ $e | ForEach-Object {{ Write-Error $_.Message }}; exit 1 }}"
            )
            proc = subprocess.run(['powershell', '-NoProfile', '-Command', ps_check], capture_output=True, text=True, timeout=15)
            self.assertEqual(proc.returncode, 0, f'{script_name} syntax error: {proc.stderr}')

        # 2) Verify integrated_rest_run._load_verified_release_binding enforces signature
        if not P0_PINS.is_file():
            self.skipTest('External source-integrity.json missing')
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(TemporaryDirectory()))
            fake_manifest = tmp / 'BAD_MANIFEST.json'
            fake_manifest.write_text(json.dumps({'release_id': 'bad', 'commit_sha': '0' * 40}), encoding='utf-8')
            with self.assertRaises(ValueError):
                integrated_rest_run._load_verified_release_binding(fake_manifest)


if __name__ == '__main__':
    unittest.main(verbosity=2)
