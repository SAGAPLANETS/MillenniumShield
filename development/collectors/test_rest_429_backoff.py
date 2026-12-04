"""Offline mock-HTTP tests for license-constrained HTTP 429 shared backoff & recovery (0 real GETs)."""

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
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


if __name__ == '__main__':
    unittest.main(verbosity=2)
