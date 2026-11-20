"""Offline-only adversarial checks: no network, delivery, real account, or order execution."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import copy
import unittest

from .sentinel import OfflineSentinel, Observation, SAFETY

BASE = datetime(2026, 11, 21, 0, 0, tzinfo=timezone.utc)


def at(minutes: int = 0, seconds: int = 0) -> str:
    return (BASE + timedelta(minutes=minutes, seconds=seconds)).isoformat().replace('+00:00', 'Z')


def observation(i: int, price: str = '100', *, symbol='BTC-USDT-SWAP', channel='TRADE',
                received=None, source_id=None, grade='SYNTHETIC_REPLAY') -> Observation:
    return Observation(symbol, channel, price, at(i), at(i) if received is None else received,
                       f'{symbol}:{channel}:{i}' if source_id is None else source_id, grade)


def continuous(window: int, *, final_price='102', first='100') -> tuple[OfflineSentinel, list[dict]]:
    engine = OfflineSentinel()
    final: list[dict] = []
    for minute in range(window + 1):
        current = final_price if minute == window else first
        final = engine.ingest(observation(minute, current), decision_at=at(minute))
    return engine, final


class Step10ASentinel(unittest.TestCase):
    def test_initial_four_independent_streams_blind(self):
        engine = OfflineSentinel()
        status = engine.health(now=at())
        self.assertEqual(len(status), 4)
        self.assertEqual({r['state'] for r in status.values()}, {'BLIND'})
        self.assertEqual(SAFETY['AUTO_TRADE'], 'PROHIBITED')

    def test_health_cannot_validate_future_checkpoint_sample(self):
        e = OfflineSentinel()
        e.ingest(observation(2), decision_at=at(2))
        self.assertEqual(e.health(now=at(1))['BTC-USDT-SWAP:TRADE']['state'], 'BLIND')

    def test_time_order_and_utc_required(self):
        e = OfflineSentinel()
        for obs, decision in (
            (Observation('BTC-USDT-SWAP', 'TRADE', '100', at(3), at(2), 'reverse'), at(4)),
            (observation(3), at(2)),
            (Observation('BTC-USDT-SWAP', 'TRADE', '100', '2026-11-21T00:00:00', at(), 'naive'), at()),
            (Observation('BTC-USDT-SWAP', 'TRADE', '100', '2026-11-21T01:00:00+01:00', at(), 'offset'), at()),
        ):
            with self.subTest(obs=obs):
                with self.assertRaises(ValueError):
                    e.ingest(obs, decision_at=decision)

    def test_real_sources_and_unsafe_price_not_admitted(self):
        e = OfflineSentinel()
        for grade in ('LIVE', 'REAL_OBSERVED', 'VERIFIED'):
            with self.subTest(grade=grade):
                with self.assertRaisesRegex(ValueError, 'REAL_SOURCE_NOT_ADMITTED'):
                    e.ingest(observation(0, grade=grade), decision_at=at())
        for bad in ('NaN', '-5', 'Infinity', 100.0, True):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    e.ingest(observation(0, bad), decision_at=at())

    def test_staleness_boundary_120_and_independent_mark(self):
        e = OfflineSentinel()
        e.ingest(observation(0), decision_at=at())
        health = e.health(now=at(2))
        self.assertEqual(health['BTC-USDT-SWAP:TRADE']['state'], 'SYNTHETIC_FRESH_NOT_LIVE')
        self.assertEqual(health['BTC-USDT-SWAP:MARK']['state'], 'BLIND')
        self.assertEqual(e.health(now=at(2, 1))['BTC-USDT-SWAP:TRADE']['state'], 'BLIND')
        self.assertEqual(e.health(now=at(2, 1))['ETH-USDT-SWAP:TRADE']['state'], 'BLIND')

    def test_two_percent_at_each_window(self):
        for window in (15, 30, 60, 120):
            with self.subTest(window=window):
                engine, output = continuous(window)
                selected = [x for x in output if x.get('window_minutes') == window]
                self.assertEqual(len(selected), 1)
                self.assertEqual(selected[0]['direction'], 'UP')
                self.assertEqual(Decimal(selected[0]['move_fraction']), Decimal('0.02'))
                self.assertEqual(selected[0]['grade'], 'SYNTHETIC_ONLY_NOT_ACTIONABLE')
                self.assertIsNone(selected[0]['send_at'])
                self.assertIsNone(selected[0]['device_received_at'])

    def test_below_threshold_no_event_and_downward_alarm(self):
        _, nothing = continuous(15, final_price='101.99')
        self.assertEqual(nothing, [])
        _, down = continuous(15, final_price='98')
        self.assertEqual(len(down), 1)
        self.assertEqual(down[0]['direction'], 'DOWN')

    def test_15_min_window_gap_blocks_unsubstantiated_threshold(self):
        e = OfflineSentinel()
        e.ingest(observation(0), decision_at=at(0))
        self.assertEqual(e.ingest(observation(15, '102'), decision_at=at(15)), [])
        self.assertEqual(e.health(now=at(17, 1))['BTC-USDT-SWAP:TRADE']['state'], 'BLIND')

    def test_breakout_and_per_channel_dedup_and_rearm(self):
        e = OfflineSentinel(bounds={'ETH-USDT-SWAP': ('95', '105')})
        a = e.ingest(observation(0, '106', symbol='ETH-USDT-SWAP', channel='MARK'), decision_at=at())
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]['kind'], 'BOUNDARY')
        self.assertEqual(a[0]['direction'], 'ABOVE')
        self.assertEqual(e.ingest(observation(1, '106', symbol='ETH-USDT-SWAP', channel='MARK'), decision_at=at(1)), [])
        self.assertEqual(e.ingest(observation(2, '100', symbol='ETH-USDT-SWAP', channel='MARK'), decision_at=at(2)), [])
        b = e.ingest(observation(3, '106', symbol='ETH-USDT-SWAP', channel='MARK'), decision_at=at(3))
        self.assertEqual(len(b), 1)
        self.assertNotEqual(a[0]['event_id'], b[0]['event_id'])
        self.assertEqual(e.health(now=at(3))['ETH-USDT-SWAP:TRADE']['state'], 'BLIND')

    def test_duplicate_id_idempotent_conflict_fails(self):
        e = OfflineSentinel(bounds={'BTC-USDT-SWAP': ('90', '101')})
        x = observation(0, '102')
        self.assertEqual(len(e.ingest(x, decision_at=at())), 1)
        self.assertEqual(e.ingest(x, decision_at=at()), [])
        with self.assertRaisesRegex(ValueError, 'CONFLICTING_SOURCE_EVENT_ID'):
            e.ingest(observation(0, '104'), decision_at=at())
        self.assertEqual(len(e.outbox), 1)

    def test_out_of_order_rejected_without_mutation(self):
        e = OfflineSentinel()
        e.ingest(observation(2), decision_at=at(2))
        with self.assertRaisesRegex(ValueError, 'OUT_OF_ORDER_SAMPLE'):
            e.ingest(observation(1), decision_at=at(2))
        self.assertEqual(len(e.samples[('BTC-USDT-SWAP', 'TRADE')]), 1)

    def test_delayed_or_old_data_never_triggers(self):
        e = OfflineSentinel(bounds={'BTC-USDT-SWAP': ('90', '101')})
        self.assertEqual(e.ingest(observation(0, '102'), decision_at=at(2, 1)), [])
        self.assertEqual(e.health(now=at(2, 1))['BTC-USDT-SWAP:TRADE']['state'], 'BLIND')
        self.assertEqual(e.outbox, [])

    def test_checkpoint_restart_dedup_and_no_fake_delivery(self):
        e = OfflineSentinel(bounds={'ETH-USDT-SWAP': ('90', '101')})
        x = observation(0, '102', symbol='ETH-USDT-SWAP')
        emitted = e.ingest(x, decision_at=at())
        snapshot = e.checkpoint()
        restored = OfflineSentinel.restore(copy.deepcopy(snapshot))
        self.assertEqual(restored.ingest(x, decision_at=at()), [])
        self.assertEqual(restored.ingest(observation(1, '103', symbol='ETH-USDT-SWAP'), decision_at=at(1)), [])
        self.assertEqual(restored.outbox[0]['event_id'], emitted[0]['event_id'])
        corrupted = copy.deepcopy(snapshot)
        corrupted['outbox'][0]['delivery'] = 'DELIVERED_WITH_INDEPENDENT_RECEIPT'
        with self.assertRaisesRegex(ValueError, 'UNTRUSTED_RECEIPT_CLAIM'):
            OfflineSentinel.restore(corrupted)
        future = copy.deepcopy(snapshot)
        future['outbox'][0]['device_received_at'] = at(1)
        with self.assertRaisesRegex(ValueError, 'UNTRUSTED_RECEIPT_CLAIM'):
            OfflineSentinel.restore(future)

    def test_distinct_instrument_channels_keep_distinct_ids(self):
        e = OfflineSentinel(bounds={'BTC-USDT-SWAP': ('90', '101'), 'ETH-USDT-SWAP': ('90', '101')})
        ids = set()
        for symbol in sorted(('BTC-USDT-SWAP', 'ETH-USDT-SWAP')):
            for channel in ('TRADE', 'MARK'):
                result = e.ingest(observation(0, '102', symbol=symbol, channel=channel), decision_at=at())
                self.assertEqual(len(result), 1)
                ids.add(result[0]['event_id'])
        self.assertEqual(len(ids), 4)
        self.assertEqual(len(e.outbox), 4)
        self.assertEqual({x['delivery'] for x in e.outbox}, {'DELIVERY_UNVERIFIED'})


if __name__ == '__main__':
    unittest.main(verbosity=2)
