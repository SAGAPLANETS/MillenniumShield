"""Offline tests for four-clock separation, conservative availability, and epoch quarantine (Stage 3 Section 5)."""

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from development.collectors import rest_live_permit as permits
from development.collectors.rest_time_engine import (
    EpochChainMonitor,
    FourClockObservation,
    compute_ntp_uncertainty_budget,
    decision_can_consume,
    evaluate_causal_availability,
)


T0 = datetime(2026, 12, 5, 0, 0, 0, tzinfo=timezone.utc)


class TimeEngineTests(unittest.TestCase):
    def _budget(self, *, elapsed=0.0, persist=0.015, rtt=0.020):
        peers = {
            'time.cloudflare.com': {'median_seconds': 0.010, 'spread_seconds': 0.010},
            'time.nist.gov': {'median_seconds': 0.012, 'spread_seconds': 0.008},
        }
        return compute_ntp_uncertainty_budget(
            peers,
            elapsed_since_anchor_seconds=elapsed,
            capture_bracket_seconds=0.004,
            persistence_duration_seconds=persist,
            rtt_seconds=rtt,
            drift_ppm=50.0,
        )

    def test_conservative_availability_includes_receive_and_persistence_uncertainty(self):
        budget = self._budget(persist=0.020, rtt=0.030)
        # U_anchor = 0.012 + 0.005 + 0.015(rtt/2) + 0.002 = 0.034; + 0.020 persist = 0.054
        self.assertAlmostEqual(budget.receive_and_persist_uncertainty_seconds, 0.054, places=6)
        obs = FourClockObservation(
            exchange_event_at=T0 - timedelta(milliseconds=50),
            local_received_at=T0,
            local_persisted_at=T0 + timedelta(milliseconds=20),
            local_utc_sample=T0,
            monotonic_ns=1_000_000_000,
            boot_session_id='boot-1',
            clock_epoch=1,
        )
        res = evaluate_causal_availability(obs, budget=budget, ttl_seconds=120.0)
        self.assertEqual(res['status'], 'ACCEPTED_CAUSAL')
        self.assertTrue(res['advance_heartbeat'])
        self.assertEqual(res['raw_exchange_event_at'], (T0 - timedelta(milliseconds=50)).isoformat())
        self.assertEqual(res['effective_available_at'], T0 + timedelta(milliseconds=74))

    def test_small_skew_shifts_availability_forward_without_mutating_raw_timestamps(self):
        budget = self._budget(persist=0.010, rtt=0.020)
        # Exchange ts appears 30ms ahead of local_received_at (within skew bound)
        obs = FourClockObservation(
            exchange_event_at=T0 + timedelta(milliseconds=30),
            local_received_at=T0,
            local_persisted_at=T0 + timedelta(milliseconds=10),
            local_utc_sample=T0,
            monotonic_ns=1_000_000_000,
            boot_session_id='boot-1',
            clock_epoch=1,
        )
        res = evaluate_causal_availability(obs, budget=budget, ttl_seconds=120.0)
        self.assertEqual(res['status'], 'ACCEPTED_SKEW_BOUNDED')
        # Raw timestamps strictly preserved
        self.assertEqual(res['raw_exchange_event_at'], (T0 + timedelta(milliseconds=30)).isoformat())
        self.assertEqual(res['raw_local_received_at'], T0.isoformat())
        # Effective available time is conservatively pushed past max(t_ex, t_rx, t_persist) + U_rx_persist
        expected_avail = T0 + timedelta(milliseconds=30) + timedelta(seconds=budget.receive_and_persist_uncertainty_seconds)
        self.assertEqual(res['effective_available_at'], expected_avail)
        # Decision clock must ALSO pass its own conservative lower bound
        self.assertFalse(
            decision_can_consume(
                res['effective_available_at'],
                expected_avail + timedelta(milliseconds=10),
                decision_uncertainty_seconds=0.020,
            )
        )
        self.assertTrue(
            decision_can_consume(
                res['effective_available_at'],
                expected_avail + timedelta(milliseconds=25),
                decision_uncertainty_seconds=0.020,
            )
        )
        # Strict causal consumer can reject skew-bounded records
        self.assertFalse(
            decision_can_consume(
                res['effective_available_at'],
                expected_avail + timedelta(seconds=1),
                decision_uncertainty_seconds=0.020,
                require_strict_causal=True,
                availability_status=res['status'],
            )
        )

    def test_large_future_skew_rejected_and_inflight_quarantined_across_clock_step(self):
        budget = self._budget()
        obs_far = FourClockObservation(
            exchange_event_at=T0 + timedelta(milliseconds=400),
            local_received_at=T0,
            local_persisted_at=T0 + timedelta(milliseconds=5),
            local_utc_sample=T0,
            monotonic_ns=1_000_000_000,
            boot_session_id='boot-1',
            clock_epoch=1,
        )
        far_res = evaluate_causal_availability(obs_far, budget=budget, ttl_seconds=120.0)
        self.assertEqual(far_res['status'], 'FUTURE_MARKET_EVENT')
        self.assertFalse(far_res['advance_heartbeat'])

        # In-flight observation crossing a clock step must NEVER advance heartbeat
        obs_inflight = FourClockObservation(
            exchange_event_at=T0 - timedelta(milliseconds=10),
            local_received_at=T0,
            local_persisted_at=T0 + timedelta(milliseconds=5),
            local_utc_sample=T0,
            monotonic_ns=1_000_000_000,
            boot_session_id='boot-1',
            clock_epoch=1,
        )
        q_res = evaluate_causal_availability(obs_inflight, budget=budget, ttl_seconds=120.0, in_flight_across_step=True)
        self.assertEqual(q_res['status'], 'QUARANTINED_CLOCK_EPOCH')
        self.assertFalse(q_res['advance_heartbeat'])
        self.assertIsNone(q_res['effective_available_at'])

    def test_epoch_monitor_allows_slew_quarantines_step_and_blocks_reboot_inheritance(self):
        mon = EpochChainMonitor(
            boot_session_id='winboot-100',
            grant_start=T0,
            grant_end=T0 + timedelta(hours=24),
            anchor_utc=T0,
            anchor_mono_ns=1_000_000_000,
            anchor_expires_at=T0 + timedelta(minutes=30),
        )
        # 10 minutes elapsed, +150ms normal NTP slew (within 500ppm * 600s = 300ms) -> OK
        ok = mon.step(
            boot_session_id='winboot-100',
            utc_now=T0 + timedelta(seconds=600, milliseconds=150),
            mono_ns=1_000_000_000 + 600 * 1_000_000_000,
        )
        self.assertTrue(ok['ok'])
        # Sudden 800ms step jump 5s later -> Quarantined!
        stepped = mon.step(
            boot_session_id='winboot-100',
            utc_now=T0 + timedelta(seconds=605, milliseconds=950),
            mono_ns=1_000_000_000 + 605 * 1_000_000_000,
        )
        self.assertFalse(stepped['ok'])
        self.assertTrue(stepped['quarantined'])
        self.assertEqual(stepped['reason'], 'INTER_REQUEST_CLOCK_STEP')

        # Re-anchor requires verified NTP preflight and same boot session
        with self.assertRaisesRegex(ValueError, 'REANCHOR_REQUIRES_VERIFIED_NTP_PREFLIGHT'):
            mon.reanchor(boot_session_id='winboot-100', preflight_ok=False, utc_now=T0 + timedelta(seconds=610), mono_ns=1_000_000_000 + 610 * 1_000_000_000)
        reanchored = mon.reanchor(
            boot_session_id='winboot-100',
            preflight_ok=True,
            utc_now=T0 + timedelta(seconds=610),
            mono_ns=1_000_000_000 + 610 * 1_000_000_000,
        )
        self.assertEqual(reanchored['clock_epoch'], 2)

        # Reboot changes boot_session_id -> permanently refuses inheriting grant
        with self.assertRaisesRegex(ValueError, 'LIVE_SYSTEM_REBOOT_INVALIDATES_GRANT'):
            mon.reanchor(boot_session_id='winboot-101', preflight_ok=True, utc_now=T0 + timedelta(seconds=700), mono_ns=10_000_000_000)

    def test_permit_ledger_rejects_old_grant_after_host_reboot(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(patch.multiple(permits, ROOT=root, GRANTS=root / 'grants', RUNS=root / 'captures', FEEDS=root / 'feeds'))
            stack.enter_context(patch.object(permits, 'ordinary_desktop'))
            with patch.object(permits, 'boot_session_id', return_value='winboot-1000'):
                grant = permits.issue('TEST-REBOOT-01', 1440, 12500, probe_policy='per-track', run_scope='sustained')
                ledger = permits.Ledger(grant['grant_id'], create=True)
                ledger.register('supervisor', 100, instance_id='i1')
            # Simulate OS reboot -> boot_session_id changes
            with patch.object(permits, 'boot_session_id', return_value='winboot-1001'):
                self.assertEqual(permits.active_grants(), [])
                reloaded = permits.Ledger(grant['grant_id'])
                with self.assertRaisesRegex(ValueError, 'LIVE_SYSTEM_REBOOT_INVALIDATES_GRANT'):
                    reloaded.register('supervisor', 200, instance_id='i2')
                gate = reloaded.live_gate_status()
                self.assertFalse(gate['ok'])
                self.assertEqual(gate['reason'], 'LIVE_SYSTEM_REBOOT_INVALIDATES_GRANT')


if __name__ == '__main__':
    unittest.main(verbosity=2)
