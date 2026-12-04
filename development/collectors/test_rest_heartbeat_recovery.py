from contextlib import nullcontext
import json
import unittest
from unittest.mock import Mock

from development.collectors import rest_trial


ASSET = 'BTC-USDT-SWAP'
BLOCKED = dict(gate_status='BLOCKED', reason='BLOCKED_BAR_HEARTBEAT_EVIDENCE',
               blocked_track=f'{ASSET}|1H', asof_time='2026-12-01T14:08:05.007769+00:00')
REAL = 'REAL_OBSERVED_UNVERIFIED'


class HeartbeatRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.request = dict(error='TimeoutError', kind='BARS', method='GET', host='www.okx.com',
                            path=f'/api/v5/market/history-candles?instId={ASSET}&bar=1H&limit=100')
        self.reader = Mock()
        self.db = Mock()
        self.db.read.side_effect = lambda: nullcontext(self.reader)
        self.set_receipt(self.request)
        self.transport = Mock(mode=REAL)
        self.analyze = Mock()
        self.fetch = Mock()
        self.recovery = rest_trial.BarHeartbeatRecovery(self.db,self.transport,self.analyze)

    def set_receipt(self, request, *, source=REAL):
        self.reader.execute.return_value = [dict(source='OKX', source_type=source,
                                                 request_json=json.dumps(request))]

    def test_recheck_only_the_failed_track_then_use_new_gate_verdict(self):
        self.recovery.after_scan(BLOCKED)
        self.reader.execute.assert_called_with(unittest.mock.ANY,(f'{ASSET}|BARS|1H',BLOCKED['asof_time']))
        self.analyze.return_value = dict(gate_status='DEGRADED', reason=None)
        self.recovery.tick(self.fetch)
        self.recovery.tick(self.fetch)
        self.fetch.assert_called_once_with(ASSET,'1H')
        self.analyze.assert_called_once_with('bar-heartbeat-recheck')
        self.assertEqual(BLOCKED['gate_status'],'BLOCKED')

    def test_still_blocked_after_two_rechecks_does_not_loop(self):
        self.recovery.after_scan(BLOCKED)
        self.analyze.return_value = BLOCKED
        for _ in range(3):
            self.recovery.tick(self.fetch)
        self.assertEqual(self.fetch.call_count,2)
        self.assertEqual(self.analyze.call_count,2)

    def test_scope_and_non_transport_failures_are_not_retried(self):
        wrong_track = dict(self.request,path=self.request['path'].replace(ASSET,'ETH-USDT-SWAP'))
        for request, source in ((wrong_track,REAL), (self.request,'SYNTHETIC'),
                                (dict(self.request,error='FUTURE_MARKET_EVENT'),REAL),
                                (dict(self.request,ingest_role='HISTORICAL_IMPORT'),REAL)):
            with self.subTest(request=request,source=source):
                self.set_receipt(request,source=source)
                self.recovery.after_scan(BLOCKED)
                self.recovery.tick(self.fetch)
        self.fetch.assert_not_called()

    def test_consumed_run_budget_prevents_recheck(self):
        self.recovery.after_scan(BLOCKED)
        self.transport.remaining.side_effect = rest_trial.TrialStop('REQUEST_LIMIT')
        with self.assertRaisesRegex(rest_trial.TrialStop,'^REQUEST_LIMIT$'):
            self.recovery.tick(self.fetch)
        self.fetch.assert_not_called()
        self.analyze.assert_not_called()
