"""Offline P0 regression tests: bounded fast-track skew, multi-period closed loop, Step12 decode, and 24h preflight refresh (0 real network calls)."""

from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from development.assembly import integrated_rest_run, rest_analysis_feed, verified_rest_view
from development.collectors import crypto_collector as crypto
from development.collectors import rest_clock, rest_clock_preflight as preflight
from development.collectors import rest_live_permit as permits
from development.collectors import rest_step04_handoff, rest_trial
from development.step10 import rest_alert_monitor as monitor


REPO = Path(__file__).resolve().parents[2]
P0_DECODE_EXE = REPO.parent / 'MS_UNIFIED_P0_20261205' / 'bin' / 'test_step12_decode.exe'
ETH, BTC = permits.ASSETS
PERIODS = permits.PERIODS
T0 = datetime(2026, 12, 5, 3, 5, 0, tzinfo=timezone.utc)
T1 = datetime(2026, 12, 5, 4, 0, 10, tzinfo=timezone.utc)


_MONO_STEP = [0]


def _clock_sample_at(dt: datetime) -> dict:
    _MONO_STEP[0] += 1_000_000
    offset_ns = int((dt - T0).total_seconds() * 1_000_000_000) + _MONO_STEP[0]
    mono = 10_000_000_000 + max(0, offset_ns)
    return dict(
        utc=dt.isoformat(timespec='microseconds'),
        monotonic_before_ns=mono,
        monotonic_after_ns=mono + 200_000,
    )


def _write_preflight_blob(root: Path, grant_id: str, *, instance_id='inst-p0', clock_epoch=1,
                          at_dt=T0, ttl_seconds=1800, offset='+0.050', status_override=None):
    out_dir = root / 'clock-preflights'
    out_dir.mkdir(parents=True, exist_ok=True)
    results = {
        peer: dict(
            at=at_dt.isoformat(),
            exit_code=0,
            stdout='\n'.join(f'03:05:0{i}, {offset}s' for i in range(5)),
            stderr='',
        )
        for peer in preflight.PEERS
    }
    status, peers = preflight.assess(results)
    if status_override is not None:
        status = status_override
    path = out_dir / f'{grant_id}-{clock_epoch}-{int(at_dt.timestamp())}.json'
    payload = dict(
        grant_id=grant_id,
        instance_id=instance_id,
        clock_epoch=clock_epoch,
        status=status,
        peers=peers,
        results=results,
        at_utc=at_dt.isoformat(),
        expires_at_utc=(at_dt + timedelta(seconds=ttl_seconds)).isoformat(),
        ttl_seconds=ttl_seconds,
        changed_system_clock=False,
        NEW_GETS=0,
    )
    raw = json.dumps(payload, indent=2).encode('utf-8')
    path.write_bytes(raw)
    return path, sha256(raw).hexdigest()


class _P0FakeFastTransport:
    def __init__(self, trial_transport, clock_fn):
        self._trial = trial_transport
        self._clock = clock_fn
        self.mode = crypto.REAL
        self.approval = 'LIVE-P0-TEST'
        self.queue = []

    def fast_skew_cap_seconds(self, *, now=None):
        return self._trial.fast_skew_cap_seconds(now=now if now is not None else self._clock())

    def causal_metadata(self, table, record_key, track, event_time, received, persisted_now):
        return self._trial.causal_metadata(table, record_key, track, event_time, received, persisted_now)

    def get(self, kind, inst, bar, after):
        body = self.queue.pop(0)
        return 200, body, format_datetime(self._clock()), None


def _bar_rows_payload(asset: str, period: str, closes_dt: list[datetime], *, base_price: float) -> bytes:
    width = crypto.WIDTH[period]
    entries = []
    for idx, close_dt in enumerate(closes_dt):
        open_dt = close_dt - timedelta(seconds=width)
        px = base_price + (idx % 7) * 2.5
        entries.append([
            str(crypto.millis(open_dt)),
            f'{px:.2f}', f'{px + 3.0:.2f}', f'{px - 2.0:.2f}', f'{px + 1.0:.2f}',
            '12.5', '1.2', '1250', '1',
        ])
    return json.dumps({'code': '0', 'data': entries}, separators=(',', ':')).encode('utf-8')


class P0FastSkewAndClosedLoopTests(unittest.TestCase):
    def _setup_sustained(self, stack: ExitStack, *, now_dt: datetime = T0, offset: str = '+0.050'):
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(
            patch.multiple(permits, ROOT=root, GRANTS=root / 'grants', RUNS=root / 'captures', FEEDS=root / 'feeds')
        )
        stack.enter_context(patch.object(permits, 'ordinary_desktop'))
        with patch.object(rest_clock, 'capture', side_effect=lambda: _clock_sample_at(now_dt)):
            class _FixedNow(datetime):
                @classmethod
                def now(cls, tz=None):
                    return now_dt if tz is not None else now_dt.replace(tzinfo=None)
            with patch.object(permits, 'datetime', _FixedNow):
                grant = permits.issue('TEST-P0-SUST-01', 1440, 12500, probe_policy='per-track', run_scope='sustained')
                ledger = permits.Ledger(grant['grant_id'], create=True)
                ledger.register('supervisor', 1001, instance_id='inst-p0')
                ledger.register('collector', 1002, parent=1001)
                pf_path, pf_sha = _write_preflight_blob(root, ledger.id, at_dt=now_dt, offset=offset)
                ledger.record_clock_preflight(1001, path=pf_path, expected_sha=pf_sha, instance_id='inst-p0', now=now_dt)
        return root, ledger

    def test_01_bounded_fast_skew_persists_causal_and_blocks_overlimit_or_future_bars(self):
        with ExitStack() as stack:
            _, ledger = self._setup_sustained(stack, now_dt=T0, offset='+0.050')
            db = crypto.bus.Bus(ledger.run / 'step02.sqlite')
            db.initialize()
            (ledger.run / 'requests').mkdir(exist_ok=True)
            stack.enter_context(patch.object(rest_trial, 'RUN', ledger.run))
            trial_t = rest_trial.TrialTransport(SimpleNamespace(crypto=crypto), 10**9, ledger.id, ledger=ledger)
            now_ref = [T0]
            fake_t = _P0FakeFastTransport(trial_t, lambda: now_ref[0])
            collector = crypto.Collector(db, fake_t, clock=lambda: now_ref[0], sleep=lambda _: None, monotonic=lambda: 100.0)

            cap = trial_t.fast_skew_cap_seconds(now=T0)
            self.assertAlmostEqual(cap, 0.110, places=3)  # 50ms offset + 10ms asymmetry + 50ms margin = 110ms

            # +80ms positive exchange skew (t_ex = T0 + 80ms <= 110ms cap) -> ACCEPTED for TRADE, MARK, OI
            ev_ok = T0 + timedelta(milliseconds=80)
            ev_ms = str(crypto.millis(ev_ok))
            for asset in permits.ASSETS:
                for kind, payload in (
                    ('TRADE', json.dumps({'code': '0', 'data': [{'instId': asset, 'ts': ev_ms, 'last': '95000'}]}).encode()),
                    ('MARK', json.dumps({'code': '0', 'data': [{'instId': asset, 'instType': 'SWAP', 'ts': ev_ms, 'markPx': '95001'}]}).encode()),
                    ('OI', json.dumps({'code': '0', 'data': [{'instId': asset, 'instType': 'SWAP', 'ts': ev_ms, 'oi': '12345'}]}).encode()),
                ):
                    fake_t.queue.append(payload)
                    res = collector.once(kind, asset)
                    self.assertIsNone(res[-1], f'{asset}|{kind} failed: {res[-1]}')
                    collector.heartbeat(f'{asset}|{kind}', res, 1800 if kind == 'OI' else 120)

            with db.read() as rd:
                snaps = rd.execute('SELECT event_time, system_received_at FROM market_snapshots ORDER BY id')
                ois = rd.execute("SELECT event_time, system_received_at FROM derivatives WHERE kind='OI' ORDER BY id")
                causal = rd.execute('SELECT exchange_event_at, local_received_at, effective_available_at, qualification_status FROM causal_time_records')
                self.assertEqual(len(snaps), 4)
                self.assertEqual(len(ois), 2)
                self.assertEqual(len(causal), 6)
                for row in snaps:
                    # Raw timestamps MUST NOT be rewritten!
                    self.assertEqual(row['event_time'], crypto.iso(ev_ok))
                    self.assertEqual(row['system_received_at'], crypto.iso(T0))
                for c in causal:
                    self.assertEqual(c['qualification_status'], 'QUALIFIED')
                    self.assertEqual(c['exchange_event_at'], crypto.iso(ev_ok))
                    self.assertGreater(c['effective_available_at'], c['exchange_event_at'])
                # Strict causal query at ev_ok (before effective_available_at) MUST see 0 rows (no lookahead!)
                self.assertEqual(len(crypto.bus.as_of_causal(rd, 'market_snapshots', crypto.iso(ev_ok), require_causal=True)), 0)
                # At max effective_available_at, all 4 snapshots become visible
                eff_max = max(c['effective_available_at'] for c in causal)
                self.assertEqual(len(crypto.bus.as_of_causal(rd, 'market_snapshots', eff_max, require_causal=True)), 4)

            # fast_health MUST report FRESH (6/6)
            gate = ledger.live_gate_status(now=T0)
            with patch.object(rest_clock, 'capture', return_value=_clock_sample_at(T0)), patch.object(ledger, 'window', return_value=3600):
                health = verified_rest_view.fast_health(ledger, ledger.status(), gate=gate)
            self.assertEqual(health['state'], 'FRESH')
            self.assertEqual(len(health['fresh_tracks']), 6)

            # Over-limit skew (+300ms > 110ms) MUST STILL be rejected with FUTURE_MARKET_EVENT
            ev_far = T0 + timedelta(milliseconds=300)
            fake_t.queue.append(json.dumps({'code': '0', 'data': [{'instId': ETH, 'ts': str(crypto.millis(ev_far)), 'last': '3500'}]}).encode())
            self.assertEqual(collector.once('TRADE', ETH)[-1], 'FUTURE_MARKET_EVENT')

            # BARS (+50ms future close) MUST STILL be rejected with CLOSED_FROM_FUTURE even with sustained preflight
            bar_open = datetime(2026, 12, 5, 2, 45, 0, tzinfo=timezone.utc)
            now_bar_check = bar_open + timedelta(minutes=15) - timedelta(milliseconds=50)
            now_ref[0] = now_bar_check
            fake_t.queue.append(_bar_rows_payload(ETH, '15m', [bar_open + timedelta(minutes=15)], base_price=3500.0))
            self.assertEqual(collector.once('BARS', ETH, '15m')[-1], 'CLOSED_FROM_FUTURE')

            # Without valid preflight (expired TTL -> skew_cap == 0.0), +50ms fast quote MUST be rejected
            now_ref[0] = T0 + timedelta(seconds=1900)
            ev_expired = now_ref[0] + timedelta(milliseconds=50)
            fake_t.queue.append(json.dumps({'code': '0', 'data': [{'instId': ETH, 'ts': str(crypto.millis(ev_expired)), 'last': '3501'}]}).encode())
            self.assertEqual(collector.once('TRADE', ETH)[-1], 'FUTURE_MARKET_EVENT')

    def test_02_closed_loop_new_1h_4h_bars_auto_trigger_step04_and_step12_cpp(self):
        self.assertTrue(P0_DECODE_EXE.is_file(), f'Missing P0 compiled decoder {P0_DECODE_EXE}')
        with ExitStack() as stack:
            root, ledger = self._setup_sustained(stack, now_dt=T0, offset='+0.050')
            db = crypto.bus.Bus(ledger.run / 'step02.sqlite')
            db.initialize()
            req_dir = ledger.run / 'requests'
            req_dir.mkdir(exist_ok=True)
            analysis_root = ledger.run / 'step04-analysis'
            analysis_root.mkdir(exist_ok=True)
            feed_dir = permits.FEEDS / ledger.id

            # Seed Bus with 152 closed 1H/4H/1D bars + valid local raw receipts & request.bin files (0 real GETs)
            seq = 0
            transport_requests = []
            now_ref = [T0]

            def record_seed_request(kind, inst, bar, payload_bytes, recv_dt):
                nonlocal seq
                seq += 1
                target = crypto.request_path(kind, inst, bar, None)
                d = req_dir / f'{seq:03d}'
                d.mkdir()
                (d / 'response.bin').write_bytes(payload_bytes)
                rec = dict(
                    sequence=seq,
                    run_id=ledger.id,
                    request_id=f'{ledger.id}/{seq:03d}',
                    approval_record=f'LIVE:{ledger.id}:{seq:03d}',
                    host='www.okx.com',
                    method='GET',
                    kind=kind,
                    instrument=inst,
                    period=bar,
                    target=target,
                    http_status=200,
                    okx_code='0',
                    transport_error=None,
                    send_confirmed=True,
                    received_at=crypto.iso(recv_dt),
                    raw_sha256=sha256(payload_bytes).hexdigest(),
                    ingest_role='DIRECT',
                )
                transport_requests.append(rec)
                return rec

            # Fake Collector whose once() writes verified local receipt into both Bus & transport_requests
            stack.enter_context(patch.object(rest_trial, 'RUN', ledger.run))
            trial_t = rest_trial.TrialTransport(SimpleNamespace(crypto=crypto), 10**9, ledger.id, ledger=ledger)

            class _SeedCollector(crypto.Collector):
                def once(self, kind, inst, bar=None, after=None, *, bounds=None):
                    nonlocal seq
                    res = super().once(kind, inst, bar, after, bounds=bounds)
                    rid, rec_dt, rows, cursor, err = res
                    if not err:
                        with self.db.read() as rd:
                            raw_row = rd.execute('SELECT request_json, body, sha256 FROM raw_payloads WHERE id=?', (rid,))[0]
                        req_json = json.loads(raw_row['request_json'])
                        if req_json.get('approval_record') is None:
                            pass
                        seq_num = int(req_json['approval_record'].rsplit(':', 1)[1])
                        d = req_dir / f'{seq_num:03d}'
                        d.mkdir(exist_ok=True)
                        (d / 'response.bin').write_bytes(raw_row['body'])
                        transport_requests.append(dict(
                            sequence=seq_num,
                            run_id=ledger.id,
                            request_id=f'{ledger.id}/{seq_num:03d}',
                            approval_record=req_json['approval_record'],
                            host='www.okx.com',
                            method='GET',
                            kind=kind,
                            instrument=inst,
                            period=bar,
                            target=req_json['path'],
                            http_status=200,
                            okx_code='0',
                            transport_error=None,
                            send_confirmed=True,
                            received_at=crypto.iso(rec_dt),
                            raw_sha256=raw_row['sha256'],
                            ingest_role='DIRECT',
                        ))
                    return res

            next_slot = [0]

            class _QueuedTransport:
                mode = crypto.REAL
                def __init__(self):
                    self.queue = []
                    self.approval = 'INIT'
                def fast_skew_cap_seconds(self, *, now=None):
                    return trial_t.fast_skew_cap_seconds(now=now if now is not None else now_ref[0])
                def causal_metadata(self, table, record_key, track, event_time, received, persisted_now):
                    return trial_t.causal_metadata(table, record_key, track, event_time, received, persisted_now)
                def get(self, kind, inst, bar, after):
                    next_slot[0] += 1
                    self.approval = f'LIVE:{ledger.id}:{next_slot[0]:03d}'
                    body = self.queue.pop(0)
                    return 200, body, format_datetime(now_ref[0]), None

            qt = _QueuedTransport()
            collector = _SeedCollector(db, qt, clock=lambda: now_ref[0], sleep=lambda _: None, monotonic=lambda: 100.0)
            collector.pages = 2
            collector.bootstrap = 160

            # Seed 160 bars ending cleanly BEFORE T0 boundary (1H -> 03:00Z, 4H -> 00:00Z, 1D -> 00:00Z local = 16:00Z prev day)
            for asset in permits.ASSETS:
                base_px = 3500.0 if asset == ETH else 95000.0
                for period in PERIODS:
                    width = crypto.WIDTH[period]
                    b_sec = crypto.boundary(T0, period)
                    closes = [crypto.when(b_sec - k * width) for k in range(159, -1, -1)]
                    # OKX returns latest page (100 rows) then cursor page (60 rows)
                    qt.queue.append(_bar_rows_payload(asset, period, list(reversed(closes[60:])), base_price=base_px))
                    qt.queue.append(_bar_rows_payload(asset, period, list(reversed(closes[:60])), base_price=base_px))
                    collector.bars(asset, period)
                # Fast tracks (+60ms skew)
                ev_fast = T0 + timedelta(milliseconds=60)
                ev_ms = str(crypto.millis(ev_fast))
                for kind, field, val in (('TRADE', 'last', str(base_px)), ('MARK', 'markPx', str(base_px)), ('OI', 'oi', '50000')):
                    d_extra = {'instType': 'SWAP'} if kind != 'TRADE' else {}
                    qt.queue.append(json.dumps({'code': '0', 'data': [{'instId': asset, 'ts': ev_ms, field: val, **d_extra}]}).encode())
                    res = collector.once(kind, asset)
                    self.assertIsNone(res[-1])
                    collector.heartbeat(f'{asset}|{kind}', res, 1800 if kind == 'OI' else 120)

            def analyze(stage):
                # Advance simulated decision clock past conservative causal effective_available_at (~60ms).
                now_ref[0] = now_ref[0] + timedelta(seconds=1)
                at = crypto.iso(now_ref[0])
                result = rest_step04_handoff.evaluate_rest_bars(
                    db, analysis_root / 'step04-states.sqlite', at, transport_requests, req_dir, require_macro=False
                )
                p = analysis_root / f'{next_slot[0]:03d}-{stage}.json'
                rest_trial.save(p, dict(run_id=ledger.id, trigger=stage, step04=result))
                with patch.object(ledger, 'live_gate_status', return_value=ledger.live_gate_status(now=now_ref[0])), \
                     patch.object(permits, 'Ledger', return_value=ledger):
                    rest_analysis_feed.publish(ledger.run, p, feed=feed_dir)
                return result

            recovery = rest_trial.BarHeartbeatRecovery(db, qt, analyze)
            res1 = analyze('historical-warmup')
            self.assertEqual(res1['gate_status'], 'READY', res1)
            self.assertEqual(res1['macro_gate_mode'], 'OPTIONAL_ADVISORY')
            state_id_1 = res1['state_id']
            self.assertIsNotNone(state_id_1)

            # Advance past 04:00:00Z (triggers BOTH 1H and 4H close!). Refresh preflight at T1.
            collector.pages = 1
            now_ref[0] = T1
            pf2_path, pf2_sha = _write_preflight_blob(root, ledger.id, at_dt=T1, offset='+0.050')
            with patch.object(rest_clock, 'capture', return_value=_clock_sample_at(T1)):
                class _NowT1(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return T1 if tz is not None else T1.replace(tzinfo=None)
                with patch.object(permits, 'datetime', _NowT1):
                    ledger.record_clock_preflight(1001, path=pf2_path, expected_sha=pf2_sha, instance_id='inst-p0', now=T1)

            # Update fast tracks at T1 so all 6 remain FRESH
            ev_t1 = T1 + timedelta(milliseconds=60)
            ev_t1_ms = str(crypto.millis(ev_t1))
            for asset in permits.ASSETS:
                for kind, field, val in (('TRADE', 'last', '3515'), ('MARK', 'markPx', '3516'), ('OI', 'oi', '50100')):
                    d_extra = {'instType': 'SWAP'} if kind != 'TRADE' else {}
                    qt.queue.append(json.dumps({'code': '0', 'data': [{'instId': asset, 'ts': ev_t1_ms, field: val, **d_extra}]}).encode())
                    r_f = collector.once(kind, asset)
                    self.assertIsNone(r_f[-1], f'{asset}|{kind} fast update failed: {r_f[-1]}')
                    collector.heartbeat(f'{asset}|{kind}', r_f, 1800 if kind == 'OI' else 120)

            # Enqueue newly closed 04:00Z bars for BOTH 1H and 4H
            close_04 = datetime(2026, 12, 5, 4, 0, 0, tzinfo=timezone.utc)
            for period in ('1H', '4H'):
                w_sec = crypto.WIDTH[period]
                for asset in permits.ASSETS:
                    base_px = 3510.0 if asset == ETH else 95100.0
                    closes = [close_04 - timedelta(seconds=k * w_sec) for k in range(10)]
                    qt.queue.append(_bar_rows_payload(asset, period, closes, base_price=base_px))

            triggered = rest_trial.check_and_trigger_closed_bars(collector, db, crypto, permits.ASSETS, PERIODS, T1, analyze, recovery)
            self.assertEqual(triggered, ['1H', '4H'])

            class _NowT1Live(datetime):
                @classmethod
                def now(cls, tz=None):
                    return T1 if tz is not None else T1.replace(tzinfo=None)

            with patch.object(permits, 'Ledger', return_value=ledger), \
                 patch.object(ledger, 'live_gate_status', return_value=ledger.live_gate_status(now=T1)), \
                 patch.object(rest_clock, 'capture', return_value=_clock_sample_at(T1)), \
                 patch.object(ledger, 'window', return_value=3600), \
                 patch.object(verified_rest_view, 'datetime', _NowT1Live):
                view_payload = verified_rest_view.current_view(feed_dir, live_mode=True)

            self.assertEqual(view_payload['market']['status'], 'READY')
            self.assertEqual(view_payload['market']['macro_gate_mode'], 'OPTIONAL_ADVISORY')
            self.assertEqual(view_payload['market']['last_close_at'], '2026-12-05T04:00:00.000000+00:00')
            self.assertEqual(view_payload['market']['per_period_last_close']['4H'], '2026-12-05T04:00:00.000000+00:00')
            self.assertEqual(view_payload['market']['fast_state'], 'FRESH')
            self.assertEqual(len(view_payload['market']['fresh_tracks']), 6)
            self.assertEqual(view_payload['audit']['trigger'], 'new-bar-close-1H+4H')
            self.assertNotEqual(view_payload['audit']['evidence_hash'], state_id_1)

            # Verify compiled C++ Step 12 decoder parses this live closed-loop JSON cleanly
            json_out = Path(root) / 'live_view_t1.json'
            json_out.write_text(json.dumps(view_payload, ensure_ascii=False), encoding='utf-8')
            proc = subprocess.run([str(P0_DECODE_EXE), str(json_out), 'expect_ok'], capture_output=True, text=True, encoding='utf-8', timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn('FRESH (6/6)', proc.stdout)
            self.assertIn('最新 4H 闭合  2026-12-05T04:00:00.000000+00:00', proc.stdout)
            self.assertIn('可选参考', proc.stdout)
            self.assertIn('new-bar-close-1H+4H', proc.stdout)

    def test_03_sustained_proactive_preflight_refresh_prevents_30m_silent_expiry_and_fails_closed(self):
        with ExitStack() as stack:
            root, ledger = self._setup_sustained(stack, now_dt=T0, offset='+0.010')
            clock_root = root / 'clock-preflights'

            # At T0 + 10 min (20 min remaining > 300s lead), no refresh needed
            t_early = T0 + timedelta(minutes=10)
            res_early = integrated_rest_run.maybe_refresh_sustained_preflight(
                ledger, owner_pid=1001, instance_id='inst-p0', clock_root=clock_root,
                measure_fn=lambda *a, **kw: self.fail('should not measure when fresh'),
                now=t_early, lead_seconds=300,
            )
            self.assertEqual(res_early['action'], 'FRESH')

            # At T0 + 26 min (4 min remaining <= 300s lead), proactively measures and refreshes TTL
            t_due = T0 + timedelta(minutes=26)

            def ok_measure(cr, gid, *, instance_id=None, clock_epoch=1):
                p, _ = _write_preflight_blob(root, gid, instance_id=instance_id, clock_epoch=clock_epoch, at_dt=t_due, offset='+0.015')
                return 'CLOCK_REFERENCE_QUORUM_OK', p

            with patch.object(rest_clock, 'capture', return_value=_clock_sample_at(t_due)):
                class _NowDue(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return t_due if tz is not None else t_due.replace(tzinfo=None)
                with patch.object(permits, 'datetime', _NowDue):
                    res_refreshed = integrated_rest_run.maybe_refresh_sustained_preflight(
                        ledger, owner_pid=1001, instance_id='inst-p0', clock_root=clock_root,
                        measure_fn=ok_measure, now=t_due, lead_seconds=300,
                    )
            self.assertEqual(res_refreshed['action'], 'REFRESHED')
            self.assertEqual(res_refreshed['clock_epoch'], 1)

            # At T0 + 35 min (past initial 30-min TTL!), live_gate_status MUST stay ok=True
            gate_past_30 = ledger.live_gate_status(now=T0 + timedelta(minutes=35))
            self.assertTrue(gate_past_30['ok'], gate_past_30)

            # Now test failed refresh near second expiry (t_due + 26 min = T0 + 52 min) -> fails closed once TTL passes
            t_due_2 = t_due + timedelta(minutes=26)

            def bad_measure(cr, gid, *, instance_id=None, clock_epoch=1):
                p, _ = _write_preflight_blob(root, gid, instance_id=instance_id, clock_epoch=clock_epoch, at_dt=t_due_2, offset='+0.650')
                return 'CLOCK_OFFSET_EXCEEDS_250MS', p

            res_fail = integrated_rest_run.maybe_refresh_sustained_preflight(
                ledger, owner_pid=1001, instance_id='inst-p0', clock_root=clock_root,
                measure_fn=bad_measure, now=t_due_2, lead_seconds=300,
            )
            self.assertEqual(res_fail['action'], 'FAILED')
            self.assertEqual(res_fail['status'], 'CLOCK_OFFSET_EXCEEDS_250MS')

            gate_expired = ledger.live_gate_status(now=t_due + timedelta(minutes=31))
            self.assertFalse(gate_expired['ok'])
            self.assertEqual(gate_expired['reason'], 'CLOCK_PREFLIGHT_EXPIRED')


if __name__ == '__main__':
    unittest.main(verbosity=2)
