from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from development.collectors import crypto_collector, rest_clock, rest_trial


AT = datetime(2026, 12, 1, tzinfo=timezone.utc)


def stamp(seconds, wall_shift=0, precision_ns=250):
    utc = AT + timedelta(seconds=seconds, milliseconds=wall_shift)
    monotonic = 20_000_000_000+int(seconds*1_000_000_000)
    return rest_clock.ClockSample(utc, monotonic, monotonic+precision_ns).as_json()


class RestClockTests(unittest.TestCase):
    def setUp(self):
        self.request = dict(started_at=stamp(0)['utc'], request_clock=stamp(0), request_id='run/001')
        self.sent = dict(at=stamp(1)['utc'], clock=stamp(1), request_id='run/001')
        self.wire = dict(http_status=200, http_date='Tue, 01 Dec 2026 00:00:02 GMT', transport_error=None,
                         received_at=stamp(2)['utc'], observed_clock=stamp(2), started_clock=stamp(.5),
                         http_started_clock=stamp(.75))

    def test_wire_timestamp_remains_the_worker_observation(self):
        record = rest_trial.qualify_wire(self.request, self.wire, self.sent, stamp(2.5))
        self.assertIsNone(record['error'])
        self.assertEqual(record['samples']['body_observed']['utc'], self.wire['received_at'])
        self.assertEqual(record['absolute_calibration'], 'NOT_ESTABLISHED')
        self.assertIs(record['utc_offset_correction_applied'], False)

    def test_host_wall_jump_in_each_direction(self):
        for offset in (-1800, 1800):
            with self.subTest(offset=offset):
                jumped = stamp(2, offset)
                wire = dict(self.wire, observed_clock=jumped, received_at=jumped['utc'])
                result = rest_trial.qualify_wire(self.request, wire, self.sent, stamp(3, offset))
                self.assertEqual(result['error'], 'UTC_CLOCK_DISCONTINUITY')
                self.assertEqual(result['samples']['body_observed']['utc'], jumped['utc'])

    def test_clock_jump_between_requests(self):
        previous = stamp(-1, -2000)
        result = rest_trial.qualify_wire(self.request, self.wire, self.sent, stamp(2.5), previous_clock=previous)
        self.assertEqual(result['error'], 'UTC_CLOCK_DISCONTINUITY')
        self.assertEqual(result['errors'][0]['phase'], 'reserved')

    def test_reversed_monotonic_and_wide_sampling_bracket(self):
        self.assertEqual(rest_clock.qualification({'first': stamp(1), 'second': stamp(0)})['error'],
                         'MONOTONIC_PHASE_ORDER')
        self.assertEqual(rest_clock.qualification({'first': stamp(0, precision_ns=30_000_000),
                                                  'second': stamp(1)})['error'], 'UTC_CAPTURE_UNCERTAIN')

    def test_naive_local_and_malformed_observations(self):
        for value in ('2026-12-01T08:00:00', '2026-12-01T08:00:00+08:00', '2026-13-01T00:00:00+00:00', None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'INVALID_CLOCK_SAMPLE'):
                rest_clock.parse_sample(dict(stamp(0), utc=value))

    def test_receipt_cannot_substitute_parent_time(self):
        forged = dict(self.wire, received_at=stamp(2.5)['utc'])
        with self.assertRaisesRegex(ValueError, 'WIRE_CLOCK_TIME_MISMATCH'):
            rest_trial.qualify_wire(self.request, forged, self.sent, stamp(3))
        with self.assertRaisesRegex(ValueError, 'WIRE_SEND_EVIDENCE_REQUIRED'):
            rest_trial.qualify_wire(self.request, self.wire, None, stamp(3))
        with self.assertRaisesRegex(ValueError, 'WIRE_SEND_IDENTITY_MISMATCH'):
            rest_trial.qualify_wire(self.request, self.wire, dict(self.sent, request_id='other/001'), stamp(3))

    def test_missing_wire_retains_attempt_and_does_not_set_bus_receipt(self):
        scope = SimpleNamespace(crypto=crypto_collector)
        with TemporaryDirectory() as temporary:
            run = Path(temporary)
            (run/'requests').mkdir()
            with patch.object(rest_trial, 'RUN', run), patch.object(rest_trial.time, 'monotonic', return_value=1), \
                    patch.object(rest_trial.subprocess, 'run', side_effect=subprocess.TimeoutExpired('test', 1)):
                transport = rest_trial.TrialTransport(scope, 20, 'run')
                with self.assertRaisesRegex(rest_trial.TrialStop, 'UNQUALIFIED_WIRE_RECEIPT:REQUEST_WALL_TIMEOUT'):
                    transport.get('TRADE', 'BTC-USDT-SWAP', None, None)
            receipt = json.loads((run/'requests'/'001'/'receipt.json').read_bytes())
            self.assertIsNone(receipt['received_at'])
            self.assertIsNotNone(receipt['failure_observed_clock'])
            self.assertIsNone(transport.pending_receipt)
            self.assertEqual(len(transport.requests), 1)

    def test_runtime_wall_jump_is_preserved_and_halts_later_gets(self):
        scope = SimpleNamespace(crypto=crypto_collector)
        with TemporaryDirectory() as temporary:
            run = Path(temporary)
            (run/'requests').mkdir()
            attempt = run/'requests'/'001'

            def worker(*args, **kwargs):
                observed = stamp(2, 1800)
                rest_trial.save(attempt/'wire.json', dict(self.wire, observed_clock=observed, received_at=observed['utc']))
                rest_trial.save(attempt/'sent.json', self.sent)
                (attempt/'response.bin').write_bytes(b'original bytes')
                return SimpleNamespace(returncode=0)

            with patch.object(rest_trial, 'RUN', run), patch.object(rest_trial.time, 'monotonic', return_value=1), \
                    patch.object(rest_trial.rest_clock, 'capture', side_effect=[stamp(0), stamp(3, 1800)]), \
                    patch.object(rest_trial.subprocess, 'run', side_effect=worker) as process:
                transport = rest_trial.TrialTransport(scope, 20, 'run')
                status, response, _, error = transport.get('TRADE', 'BTC-USDT-SWAP', None, None)
                self.assertEqual((status, response, error), (200, b'original bytes', 'UTC_CLOCK_DISCONTINUITY'))
                self.assertEqual(transport.clock().isoformat(timespec='microseconds'), stamp(2, 1800)['utc'])
                with self.assertRaisesRegex(rest_trial.TrialStop, 'TIME_CHAIN_UNSAFE'):
                    transport.get('TRADE', 'BTC-USDT-SWAP', None, None)
                self.assertEqual(process.call_count, 1)

    def test_frozen_causality_and_epoch_units_are_unchanged(self):
        for kind, value_name in (('TRADE','last'), ('MARK','markPx'), ('OI','oi')):
            for event_shift, error in ((0,None), (1,'FUTURE_MARKET_EVENT'), (None,'TIMESTAMP_MS_REQUIRED')):
                with self.subTest(kind=kind, shift=event_shift):
                    timestamp = str(crypto_collector.millis(AT)+event_shift) if event_shift is not None else '1796083200'
                    row = dict(instId='BTC-USDT-SWAP', instType='SWAP', ts=timestamp, **{value_name:'1'})
                    body = json.dumps(dict(code='0', data=[row])).encode()
                    if error is not None:
                        with self.assertRaisesRegex(ValueError, error):
                            crypto_collector.decode(body, kind, 'BTC-USDT-SWAP', None, AT)
                    else:
                        items, _ = crypto_collector.decode(body, kind, 'BTC-USDT-SWAP', None, AT)
                        self.assertEqual(len(items), 1)

    def test_live_probe_timeout_keeps_raw_receipt_and_stops_before_retry(self):
        scope = SimpleNamespace(crypto=crypto_collector)
        ledger = SimpleNamespace(run_scope='full',status=lambda: {'spent': 0, 'qualified': False}, reserve=lambda *_: 1)
        with TemporaryDirectory() as temporary:
            run = Path(temporary)
            (run/'requests').mkdir()
            db = crypto_collector.bus.Bus(run/'step02.sqlite')
            db.initialize()
            attempt = run/'requests'/'001'

            def worker(*args, **kwargs):
                wire = dict(self.wire, http_status=None, http_date=None, transport_error='TimeoutError')
                rest_trial.save(attempt/'wire.json', wire)
                rest_trial.save(attempt/'sent.json', self.sent)
                (attempt/'response.bin').write_bytes(b'')
                return SimpleNamespace(returncode=0)

            with patch.object(rest_trial,'RUN',run), patch.object(rest_trial.time,'monotonic',return_value=1), \
                    patch.object(rest_trial.rest_clock,'capture',side_effect=[stamp(0),stamp(3)]), \
                    patch.object(rest_trial.subprocess,'run',side_effect=worker) as process:
                profile = rest_trial.TrialProfile('test', 60, 20)
                with patch.object(rest_trial,'PROFILE',profile):
                    transport = rest_trial.TrialTransport(scope,60,'run',ledger=ledger)
                collector = crypto_collector.Collector(db,transport,clock=transport.clock,
                                                       sleep=transport.sleep,monotonic=lambda:1)
                with self.assertRaisesRegex(rest_trial.TrialStop,'^LIVE_FAST_PROBE_TRANSPORT:TimeoutError$'):
                    collector.once('TRADE','ETH-USDT-SWAP')
                self.assertEqual(process.call_count,1)
            with db.read() as reader:
                raw, = reader.execute('SELECT request_json,body FROM raw_payloads')
            self.assertEqual(json.loads(raw['request_json'])['error'],'TimeoutError')
            self.assertEqual(raw['body'],b'')

    def test_candle_wait_reports_progress_without_reserving_any_request(self):
        scope = SimpleNamespace(crypto=crypto_collector)
        ledger = SimpleNamespace(run_scope='candles-only',status=lambda: {'spent':0})
        elapsed = 0

        def advance(seconds):
            nonlocal elapsed
            elapsed += seconds

        with TemporaryDirectory() as temporary, \
                patch.object(rest_trial,'RUN',Path(temporary)), \
                patch.object(rest_trial.time,'monotonic',side_effect=lambda: elapsed), \
                patch.object(rest_trial.time,'sleep',side_effect=advance), \
                patch.object(rest_trial.subprocess,'run') as worker:
            transport = rest_trial.TrialTransport(scope,200,'run',ledger=ledger)
            transport.sleep(125)
            rows = [json.loads(line) for line in (Path(temporary)/'run.jsonl').read_bytes().splitlines()]
            self.assertEqual([row['event'] for row in rows],['CANDLE_IDLE_HEARTBEAT','CANDLE_IDLE_HEARTBEAT'])
            self.assertEqual(transport.requests,[])
            worker.assert_not_called()


if __name__ == '__main__':
    unittest.main()
