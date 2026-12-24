"""Offline mock-HTTP tests for license-constrained HTTP 429 shared backoff & recovery (0 real GETs)."""

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from development.collectors import rest_backoff, rest_live_permit as permits, rest_trial


NOW = datetime(2026, 12, 5, 1, 0, 0, tzinfo=timezone.utc)


class RateLimitBackoffTests(unittest.TestCase):
    def test_shared_cooldown_invalid_retry_after_and_no_early_retry_over_max_wait(self):
        ctrl = rest_backoff.RateLimitBackoffController()
        # 1) Valid Retry-After <= MAX_WAIT_SECONDS -> wait >= Retry-After across all tracks
        d1 = ctrl.record_outcome(
            429, mono_now=100.0, now_utc=NOW, remaining_grant_seconds=3600.0,
            remaining_budget=100, retry_after_header='20', sustained=True,
        )
        self.assertEqual(d1['action'], 'WAIT')
        self.assertEqual(d1['wait_seconds'], 20.0)
        self.assertGreater(ctrl.pending_cooldown_seconds(110.0), 0.0)

        # 2) Invalid Retry-After -> conservative floor, never 0s
        d2 = ctrl.record_outcome(
            429, mono_now=125.0, now_utc=NOW, remaining_grant_seconds=3600.0,
            remaining_budget=99, retry_after_header='not-a-number', sustained=True,
        )
        self.assertEqual(d2['action'], 'WAIT')
        self.assertEqual(d2['retry_after_kind'], 'INVALID')
        self.assertGreaterEqual(d2['wait_seconds'], rest_backoff.INVALID_RETRY_AFTER_FLOOR_SECONDS)

        # 3) Retry-After > MAX_WAIT_SECONDS -> NEVER retry early, must stop safely
        d3 = ctrl.record_outcome(
            429, mono_now=150.0, now_utc=NOW, remaining_grant_seconds=3600.0,
            remaining_budget=98, retry_after_header='300', sustained=True,
        )
        self.assertEqual(d3['action'], 'STOP')
        self.assertEqual(d3['reason'], 'PROTECTIVE_HTTP_STOP:429_RETRY_AFTER_EXCEEDS_MAX_WAIT')

    def test_consecutive_429_and_window_ratio_circuit_breakers(self):
        ctrl = rest_backoff.RateLimitBackoffController(max_consecutive_429=5, min_window_samples=10, max_window_ratio=0.20)
        for i in range(4):
            res = ctrl.record_outcome(429, mono_now=10.0 + i, now_utc=NOW, remaining_grant_seconds=3600.0, remaining_budget=50)
            self.assertEqual(res['action'], 'WAIT')
        fifth = ctrl.record_outcome(429, mono_now=14.0, now_utc=NOW, remaining_grant_seconds=3600.0, remaining_budget=46)
        self.assertEqual(fifth['action'], 'STOP')
        self.assertEqual(fifth['reason'], 'PROTECTIVE_HTTP_STOP:429_CONSECUTIVE_LIMIT')

        # Rolling ratio breaker (> 20% over >= 10 requests even when interrupted by 200s)
        ctrl2 = rest_backoff.RateLimitBackoffController(max_consecutive_429=5, min_window_samples=10, max_window_ratio=0.20)
        for i in range(8):
            ctrl2.record_outcome(200, mono_now=10.0 + i, now_utc=NOW, remaining_grant_seconds=3600.0, remaining_budget=50)
        for i in range(2):
            r = ctrl2.record_outcome(429, mono_now=20.0 + i, now_utc=NOW, remaining_grant_seconds=3600.0, remaining_budget=48)
            self.assertEqual(r['action'], 'WAIT')
        tripped = ctrl2.record_outcome(429, mono_now=25.0, now_utc=NOW, remaining_grant_seconds=3600.0, remaining_budget=47)
        self.assertEqual(tripped['action'], 'STOP')
        self.assertEqual(tripped['reason'], 'PROTECTIVE_HTTP_STOP:429_WINDOW_RATIO_EXCEEDED')

    def test_wait_exceeding_grant_remaining_time_or_zero_budget_stops(self):
        ctrl = rest_backoff.RateLimitBackoffController()
        exp_stop = ctrl.record_outcome(
            429, mono_now=100.0, now_utc=NOW, remaining_grant_seconds=3.0, remaining_budget=50, retry_after_header='10'
        )
        self.assertEqual(exp_stop['action'], 'STOP')
        self.assertEqual(exp_stop['reason'], 'DURATION_LIMIT_DURING_429_BACKOFF')

        bud_stop = ctrl.record_outcome(
            429, mono_now=100.0, now_utc=NOW, remaining_grant_seconds=3600.0, remaining_budget=0
        )
        self.assertEqual(bud_stop['action'], 'STOP')
        self.assertEqual(bud_stop['reason'], 'REQUEST_LIMIT')

    def test_401_403_451_3xx_remain_immediate_hard_stop(self):
        ctrl = rest_backoff.RateLimitBackoffController()
        for code in (401, 403, 451, 302, 307):
            out = ctrl.record_outcome(code, mono_now=100.0, now_utc=NOW, remaining_grant_seconds=3600.0, remaining_budget=100)
            self.assertEqual(out['action'], 'STOP')
            self.assertEqual(out['reason'], f'PROTECTIVE_HTTP_STOP:{code}')

    def test_sliced_wait_aborts_immediately_on_revocation_and_only_emits_backoff_heartbeat(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(patch.multiple(permits, ROOT=root, GRANTS=root / 'grants', RUNS=root / 'captures', FEEDS=root / 'feeds'))
            stack.enter_context(patch.object(permits, 'ordinary_desktop'))
            grant = permits.issue('TEST-429-REVOKE', 1440, 20, probe_policy='per-track', run_scope='sustained')
            ledger = permits.Ledger(grant['grant_id'], create=True)
            ledger.register('supervisor', 100)
            ledger.register('collector', 101, parent=100)

            ctrl = rest_backoff.RateLimitBackoffController(heartbeat_interval_seconds=0.5)
            fake_clock = [0.0]
            heartbeats = []

            def mono():
                return fake_clock[0]

            def sleep_fn(dt):
                fake_clock[0] += dt
                if fake_clock[0] >= 2.0:
                    # Operator revokes grant mid-backoff
                    permits.safe_child(permits.GRANTS, ledger.id + '.cancelled').touch()

            def remaining_fn():
                if permits.cancelled(ledger.id):
                    raise rest_trial.TrialStop('SUSTAINED_OPERATOR_CANCELLED')
                return 3600.0

            with self.assertRaisesRegex(rest_trial.TrialStop, 'SUSTAINED_OPERATOR_CANCELLED'):
                ctrl.wait_sliced(
                    30.0,
                    remaining_fn=remaining_fn,
                    heartbeat_fn=lambda rem: heartbeats.append(rem),
                    sleep_fn=sleep_fn,
                    mono_fn=mono,
                    slice_seconds=1.0,
                )
            self.assertGreaterEqual(len(heartbeats), 1)
            # Revocation caught in <= 2s, never slept full 30s
            self.assertLess(fake_clock[0], 5.0)

    def test_trial_transport_mock_http_429_consumes_real_slots_and_shares_cooldown(self):
        from types import SimpleNamespace
        from development.collectors import crypto_collector as crypto

        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(patch.multiple(permits, ROOT=root, GRANTS=root / 'grants', RUNS=root / 'captures', FEEDS=root / 'feeds'))
            stack.enter_context(patch.object(permits, 'ordinary_desktop'))
            grant = permits.issue('TEST-429-TRANS', 1440, 20, probe_policy='per-track', run_scope='sustained')
            ledger = permits.Ledger(grant['grant_id'], create=True)
            ledger.register('supervisor', 100)
            ledger.register('collector', 101, parent=100)

            scope = SimpleNamespace(crypto=crypto)
            (ledger.run / 'requests').mkdir(exist_ok=True)
            profile = rest_trial.TrialProfile('LIVE-' + ledger.id, 86400, 20)
            with patch.object(rest_trial, 'RUN', ledger.run), patch.object(rest_trial, 'PROFILE', profile):
                transport = rest_trial.TrialTransport(scope, time.monotonic() + 3600, ledger.id, ledger=ledger)
                transport.backoff = rest_backoff.RateLimitBackoffController(base_seconds=5.0, heartbeat_interval_seconds=1.0)
                mono_now = [100.0]

                def fake_mono():
                    return mono_now[0]

                def fake_sleep(dt):
                    mono_now[0] += dt

                # Simulate worker writing 429 wire receipt first, then 200 on second call
                responses = [
                    (429, {'code': '50011', 'msg': 'Too Many Requests'}, '6'),
                    (200, {'code': '0', 'data': []}, None),
                ]
                call_idx = [0]

                def fake_subproc(cmd, **kwargs):
                    seq = int(cmd[-2])
                    d = ledger.run / 'requests' / f'{seq:03d}'
                    status_code, body_doc, retry_after = responses[call_idx[0]]
                    call_idx[0] += 1
                    worker_started = rest_trial.rest_clock.capture()
                    http_started = rest_trial.rest_clock.capture()
                    sent_clk = rest_trial.rest_clock.capture()
                    observed = rest_trial.rest_clock.capture()
                    req = rest_trial.load(d / 'request.json')
                    rest_trial.save(d / 'sent.json', dict(request_id=req['request_id'], at=sent_clk['utc'], clock=sent_clk))
                    rest_trial.save(d / 'wire.json', dict(
                        http_status=status_code,
                        http_date=None,
                        http_retry_after=retry_after,
                        transport_error=None,
                        received_at=observed['utc'],
                        observed_clock=observed,
                        started_clock=worker_started,
                        http_started_clock=http_started,
                    ))
                    (d / 'response.bin').write_bytes(json.dumps(body_doc).encode('utf-8'))
                    return SimpleNamespace(returncode=0, stdout=b'', stderr=b'')

                with patch.object(rest_trial.subprocess, 'run', side_effect=fake_subproc), \
                        patch.object(rest_trial.os, 'getpid', return_value=101), \
                        patch.object(rest_trial.time, 'monotonic', side_effect=fake_mono), \
                        patch.object(rest_trial.time, 'sleep', side_effect=fake_sleep):
                    st1, _, _, _ = transport.get('TRADE', permits.ASSETS[0], None, None)
                    self.assertEqual(st1, 429)
                    # Second request on a DIFFERENT track consumes a real budget slot (#2) and succeeds
                    st2, _, _, _ = transport.get('MARK', permits.ASSETS[1], None, None)
                    self.assertEqual(st2, 200)

                self.assertEqual(ledger.status()['spent'], 2)
                events = [json.loads(line)['event'] for line in (ledger.run / 'run.jsonl').read_text(encoding='utf-8').splitlines()]
                self.assertIn('HTTP_429_BACKOFF_SCHEDULED', events)
                self.assertIn('BACKOFF_HEARTBEAT', events)
                # Ensure market step02.sqlite was NOT updated with fake heartbeats during backoff
                self.assertFalse((ledger.run / 'step02.sqlite').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
