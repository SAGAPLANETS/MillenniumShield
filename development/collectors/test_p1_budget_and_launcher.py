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
        # 1) Verify all PowerShell launcher scripts parse with zero syntax errors
        for script_name in ('RUN.ps1', 'CHECK_HOST_READY.ps1', 'START_UNIFIED_SUSTAINED.ps1'):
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

    def test_05_preflight_refresh_slides_clock_anchor_and_prevents_24h_cumulative_drift(self):
        from contextlib import closing
        from development.collectors import rest_clock, rest_live_permit as permits
        from development.collectors.test_p0_fast_skew_and_closed_loop import _write_preflight_blob

        t0 = datetime(2026, 12, 6, 15, 0, 0, tzinfo=timezone.utc)
        base_mono = 10_000_000_000_000

        def sample_with_drift(elapsed_s, drift_ms):
            utc_dt = t0 + timedelta(seconds=elapsed_s, milliseconds=drift_ms)
            mono_ns = base_mono + int(elapsed_s * 1_000_000_000)
            return dict(utc=utc_dt.isoformat(timespec='microseconds'),
                        monotonic_before_ns=mono_ns, monotonic_after_ns=mono_ns)

        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(patch.object(permits, 'ROOT', root))
            stack.enter_context(patch.object(permits, 'GRANTS', root / 'grants'))
            stack.enter_context(patch.object(permits, 'RUNS', root / 'runs'))
            stack.enter_context(patch.object(permits, 'FEEDS', root / 'feeds'))
            stack.enter_context(patch.object(permits, 'cancelled', return_value=False))
            for d in ('grants', 'runs', 'feeds', 'clock-preflights'):
                (root / d).mkdir(parents=True, exist_ok=True)
            stack.enter_context(patch.object(permits, 'boot_session_id', return_value='boot-test-drift'))

            stack.enter_context(patch.object(permits, 'ordinary_desktop'))
            with patch.object(rest_clock, 'capture', return_value=sample_with_drift(0, 0)):
                class _Now0(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return t0 if tz is not None else t0.replace(tzinfo=None)
                with patch.object(permits, 'datetime', _Now0):
                    grant = permits.issue('TEST-DRIFT', 1440, 12500, probe_policy='per-track', run_scope='sustained')
                    gid = grant['grant_id']
                ledger = permits.Ledger(gid, create=True)
                ledger.register('supervisor', 1001, instance_id='inst-drift')
                pf0, sha0 = _write_preflight_blob(root, gid, instance_id='inst-drift', clock_epoch=1, at_dt=t0, offset='+0.010')
                ledger.record_clock_preflight(1001, path=pf0, expected_sha=sha0, instance_id='inst-drift', clock_epoch=1, now=t0)

            # 3 consecutive 25-min renewals with +45ms crystal drift each -> +135ms cumulative (> 100ms hard gate!)
            for step in (1, 2, 3):
                elapsed_s = step * 1500
                drift_ms = step * 45
                now_dt = t0 + timedelta(seconds=elapsed_s, milliseconds=drift_ms)
                pf_path, pf_sha = _write_preflight_blob(root, gid, instance_id='inst-drift', clock_epoch=1, at_dt=now_dt, offset='+0.010')
                with patch.object(rest_clock, 'capture', return_value=sample_with_drift(elapsed_s, drift_ms)):
                    ledger.record_clock_preflight(1001, path=pf_path, expected_sha=pf_sha, instance_id='inst-drift', clock_epoch=1, now=now_dt)

            # Verify active() succeeds at +150ms cumulative drift (only +15ms from last slided anchor)
            with closing(ledger.db(readonly=True)) as rdb:
                row = ledger.state(rdb)
                ledger.active(row, sample_with_drift(4800, 150))
                # Sudden +150ms step in a single interval (+150ms from last anchor) MUST still fail closed!
                with self.assertRaisesRegex(ValueError, 'LIVE_GRANT_CLOCK_CHANGED:UTC_CLOCK_DISCONTINUITY'):
                    ledger.active(row, sample_with_drift(4810, 285))

    def test_06_sustained_warmup_retries_transient_failure_and_heals_incomplete_tracks(self):
        from types import SimpleNamespace

        class _FakeBackfill:
            call_counts = {}

            def __init__(self, db, transport, clock=None, sleep=None, limit=18):
                self.remaining = limit
                self.requests = 0

            def series(self, kind, inst, bar=None):
                self.requests += 1
                self.remaining -= 1
                key = f'{inst}|{bar}'
                n = _FakeBackfill.call_counts.get(key, 0) + 1
                _FakeBackfill.call_counts[key] = n
                # Simulate transient TimeoutError on round 1 for ETH 1H and 4H
                if inst == 'ETH-USDT-SWAP' and bar in ('1H', '4H') and n == 1:
                    return dict(state='GAPPED_OR_UNPROVEN', integer_points=0, errors=['TimeoutError'])
                return dict(state='COMPLETE', integer_points=152, errors=[])

        scope = SimpleNamespace(warmup=SimpleNamespace(PAGES=3, WARMUP=152, Backfill=_FakeBackfill))
        sleeps = []
        logs = []
        transport = SimpleNamespace(
            clock=lambda: datetime(2026, 12, 6, 16, 0, 0, tzinfo=timezone.utc),
            sleep=lambda s: sleeps.append(s),
            log=lambda ev, **kw: logs.append((ev, kw)),
            ingest_role='HISTORICAL_IMPORT',
        )
        res = rest_trial.run_sustained_warmup(scope, None, transport, assets=('ETH-USDT-SWAP', 'BTC-USDT-SWAP'), periods=('1H', '4H', '1D'))
        self.assertEqual(res['attempts'], 8)  # 6 initial + 2 retries
        self.assertEqual(sleeps, [2])
        for tk, tv in res['tracks'].items():
            self.assertEqual(tv['state'], 'COMPLETE', tk)

        # Verify heal_incomplete_warmup_tracks only heals tracks with < 152 closed bars
        from development.bus import schema as bus
        with TemporaryDirectory() as tmp:
            db = bus.Bus(Path(tmp) / 'heal.sqlite')
            db.initialize()
            t0 = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
            rx_iso = crypto.iso(t0 + timedelta(hours=153))
            with db.submit() as w:
                rid = w.raw(
                    receipt_key='r-heal', source='OKX', source_type=crypto.MOCK,
                    request={'path': '/candles'}, http_status=200, system_received_at=rx_iso,
                    sha256=bus.digest(b'{}'), body=b'{}',
                )
                for i in range(152):
                    op = t0 + timedelta(hours=i)
                    cl = op + timedelta(hours=1)
                    w.append(
                        'market_bars', record_key=f'OKX|BTC|1H|{i}', revision=1, raw_id=rid,
                        event_time=crypto.iso(cl), first_published_at=None, system_received_at=rx_iso,
                        exchange='OKX', instrument=BTC, interval='1H', open_at=crypto.iso(op), close_at=crypto.iso(cl),
                        closed=1, price_basis='TRADE', open='95000', high='95100', low='94900', close='95050', volume='10',
                    )
            _FakeBackfill.call_counts.clear()
            healed = rest_trial.heal_incomplete_warmup_tracks(scope, db, transport, assets=(BTC,), periods=('1H', '4H'))
            self.assertEqual(len(healed), 1)
            self.assertEqual(healed[0]['period'], '4H')
            self.assertEqual(healed[0]['result_state'], 'COMPLETE')


if __name__ == '__main__':
    unittest.main(verbosity=2)
