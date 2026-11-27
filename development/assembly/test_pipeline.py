"""Integration regressions for the actual pinned archives and offline step interfaces."""
import json
from http.client import HTTPConnection
from http.server import HTTPServer
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from . import adapter, app, pipeline
from .architecture import RESEARCH_ANCHOR, RunConfig, SAFETY


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.state = Path(temporary.name) / 'default'
        cls.archive_before = adapter.sha(pipeline.ARCHIVE)
        denied = AssertionError('Unexpected socket access in the offline runner')
        with (patch('socket.getaddrinfo', side_effect=denied),
              patch('socket.socket.connect', side_effect=denied),
              patch('socket.socket.sendto', side_effect=denied)):
            cls.receipt = pipeline.run(cls.state)
        cls.steps = {entry['step']: entry for entry in cls.receipt['steps']}

    def test_receipt_has_twelve_ordered_steps_and_linked_digests(self):
        self.assertEqual(self.receipt['research_anchor'], RESEARCH_ANCHOR)
        self.assertEqual(self.receipt['status'], 'COMPLETED_OFFLINE')
        self.assertEqual({k: self.receipt[k] for k in SAFETY}, SAFETY)
        self.assertEqual(list(self.steps), [f'{n:02}' for n in range(1, 13)])
        self.assertEqual(json.loads((self.state / pipeline.RECEIPT_NAME).read_bytes()), self.receipt)
        body = dict(self.receipt)
        receipt_digest = body.pop('receipt_body_sha256')
        self.assertEqual(receipt_digest, adapter.forecast.digest(body))
        for step, entry in self.steps.items():
            for lane, dependencies in (('historical', 'dependencies'),
                                       ('synthetic', 'synthetic_dependencies')):
                row = entry[lane]
                if row is None:
                    continue
                self.assertEqual(row['source'], 'SYNTHETIC' if lane == 'synthetic' else 'HISTORICAL_ARCHIVE')
                self.assertEqual(row['output_sha256'], adapter.forecast.digest(row['output_summary']))
                upstream = row['input_summary']['upstream']
                self.assertCountEqual(upstream, entry[dependencies])
                for dep, record in upstream.items():
                    self.assertLess(dep, step)
                    self.assertEqual(record['output_sha256'], self.steps[dep][lane]['output_sha256'])
                    self.assertEqual(record['status'], self.steps[dep][lane]['status'])
        for step in ('11', '12'):
            self.assertEqual(self.steps[step]['historical']['status'], 'NOT_IMPLEMENTED')
            self.assertFalse(self.steps[step]['historical']['executed'])

    def test_archive_is_materialized_and_unchanged(self):
        step02 = self.steps['02']['historical']
        self.assertEqual(step02['status'], 'READY')
        self.assertEqual(step02['input_summary']['sources']['archive_sha256'], self.archive_before)
        self.assertEqual(adapter.sha(pipeline.ARCHIVE), self.archive_before)
        summary = step02['output_summary']
        self.assertEqual((summary['total_bars'], summary['raw_receipts'], summary['excluded_unclosed']),
                         (594, 6, 6))
        with pipeline.bus.Bus(self.state / 'research.sqlite').read() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM market_bars')[0][0], 594)
            self.assertEqual(db.execute('SELECT count(*) FROM raw_payloads')[0][0], 6)
        self.assertEqual(self.steps['03']['historical']['status'], 'DEGRADED')
        self.assertEqual(self.steps['04']['historical']['status'], 'BLOCKED')
        self.assertIsNone(self.steps['04']['historical']['output_summary']['feature_sha256'])

    def test_real_admission_and_direction_use_sealed_abstentions(self):
        step05 = self.steps['05']['historical']
        self.assertEqual(step05['status'], 'ABSTAIN')
        self.assertEqual(step05['output_summary']['admitted_real_vintages'], 0)
        groups = step05['output_summary']['sealed_abstentions']
        self.assertEqual(set(groups), set(adapter.forecast.INSTRUMENTS))
        with adapter.forecast.ForecastLedger(self.state / 'archive-abstentions.sqlite') as ledger:
            for ids in groups.values():
                self.assertEqual(len(ids), len(adapter.forecast.HORIZONS))
                for ident in ids:
                    row = ledger.forecast(ident)
                    self.assertEqual(row['status'], 'ABSTAIN')
                    self.assertIsNone(row['probabilities'])
        step06 = self.steps['06']['historical']
        self.assertTrue(step06['executed'])
        self.assertEqual(step06['status'], 'WAIT')
        for instrument, route in step06['output_summary']['routes'].items():
            self.assertEqual(route['decision'], 'WAIT')
            self.assertEqual(route['forecast_ids_sha256'], adapter.forecast.digest(groups[instrument]))
        self.assertEqual(self.steps['07']['historical']['status'], 'ABSTAIN')
        for step in ('08', '09'):
            self.assertEqual(self.steps[step]['historical']['reason'], 'NO_ADMITTED_ACCOUNT_LEDGER')
            self.assertFalse(self.steps[step]['historical']['executed'])

    def test_synthetic_consumers_keep_snapshot_identity_and_never_send(self):
        self.assertTrue(all(self.steps[f'{n:02}']['synthetic']['status'] == 'READY' for n in range(5, 11)))
        step = {f'{n:02}': self.steps[f'{n:02}']['synthetic']['output_summary'] for n in range(5, 11)}
        self.assertEqual(step['06']['decision'], 'SHORT_GRID')
        self.assertEqual(step['07']['source_sha256'], step['06']['output_sha256'])
        self.assertEqual(step['08']['evidence_sha256'], step['09']['evidence_sha256'])
        self.assertEqual(step['08']['marked_equity'], step['09']['actions']['CONTINUE']['marked_equity'])
        self.assertFalse(step['09']['executable'])
        self.assertEqual(step['09']['actions']['EXIT_REARM']['status'], 'BLOCKED_UNVERIFIED_REARM')
        self.assertEqual(step['05']['w8']['horizons'], 5)
        self.assertEqual(step['05']['w8']['status'], 'SYNTHETIC_REPLAY')
        self.assertEqual(step['10']['s1']['status'], 'SYNTHETIC_REPLAY')
        self.assertEqual(step['10']['delivery'], 'NOT_SENT')
        self.assertTrue(step['10']['alerts'])
        self.assertTrue(all(row['send_at'] is None and row['trading_permission'] == 'DENY'
                            for row in step['10']['alerts']))
        history = self.steps['10']['historical']['output_summary']
        self.assertEqual(history['frames'], 4)
        self.assertFalse(history['live_candidate'])
        self.assertEqual(history['monitoring'], 'BLIND_NO_LIVE_INPUT')

    def test_pre_receipt_cutoff_blocks_future_archives_and_synthetic_vintages(self):
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / 'run'
            receipt = pipeline.run(state, RunConfig(as_of='2026-09-15T23:59:59Z'))
            self.assertEqual({path.name for path in state.iterdir()}, {pipeline.RECEIPT_NAME})
        steps = {entry['step']: entry for entry in receipt['steps']}
        self.assertEqual(steps['02']['historical']['reason'], 'ARCHIVE_AFTER_CUTOFF')
        self.assertEqual(steps['02']['historical']['output_summary'], {})
        self.assertEqual(steps['03']['historical']['reason'], 'UPSTREAM_STEP_02_BLOCKED')
        self.assertEqual(steps['05']['synthetic']['reason'], 'SYNTHETIC_VINTAGES_AFTER_CUTOFF')
        self.assertEqual(steps['10']['historical']['reason'], 'OBSERVATION_ARCHIVE_AFTER_CUTOFF')
        self.assertFalse(receipt['workbench']['w8']['horizons'])
        self.assertFalse(receipt['workbench']['s1']['alerts'])

    def test_workbench_serves_the_same_receipt_and_validated_evidence(self):
        with HTTPServer(('127.0.0.1', 0), app.handler(self.state, receipt=self.receipt)) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            client = HTTPConnection('127.0.0.1', server.server_port, timeout=15)
            try:
                client.request('GET', '/api/receipt')
                response = client.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read()), self.receipt)
                client.request('GET', '/api/status')
                response = client.getresponse()
                data = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertEqual(data['run_receipt_sha256'], self.receipt['receipt_body_sha256'])
                self.assertEqual(data['workbench_evidence'], self.receipt['workbench'])
            finally:
                client.close()
                server.shutdown()
                thread.join()

    def test_replay_only_uses_received_events_and_never_future_account(self):
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / 'run'
            receipt = pipeline.run(state, RunConfig(as_of='2026-11-10T10:01:02Z'))
            self.assertFalse((state / 'step10b_observations.sqlite').exists())
        steps = {entry['step']: entry for entry in receipt['steps']}
        self.assertEqual(steps['07']['synthetic']['output_summary']['observed_unique'], 1)
        self.assertEqual(steps['08']['synthetic']['reason'], 'SYNTHETIC_ACCOUNT_AFTER_CUTOFF')
        self.assertEqual(steps['09']['synthetic']['reason'], 'UPSTREAM_STEP_08_BLOCKED')

    def test_integrity_error_blocks_downstream_work_and_keeps_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / 'run'
            with patch.object(adapter, 'verify_sources', side_effect=ValueError('SOURCE_SHA_MISMATCH')):
                receipt = pipeline.run(state)
            self.assertEqual({path.name for path in state.iterdir()}, {pipeline.RECEIPT_NAME})
        steps = {entry['step']: entry for entry in receipt['steps']}
        self.assertEqual(receipt['status'], 'ERROR')
        self.assertEqual(steps['01']['historical']['reason'], 'ValueError: SOURCE_SHA_MISMATCH')
        self.assertFalse(steps['02']['historical']['executed'])
        self.assertFalse(steps['05']['synthetic']['executed'])
        self.assertFalse(steps['10']['historical']['executed'])

    def test_run_directory_is_exclusive(self):
        path = self.state / pipeline.RECEIPT_NAME
        before = path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'STATE_ALREADY_EXISTS'):
            pipeline.run(self.state)
        self.assertEqual(path.read_bytes(), before)

    def test_cli_uses_the_registry_and_rejects_external_sources(self):
        cmd = [sys.executable, '-B', '-m', 'development.assembly.app', '--run-offline']
        with tempfile.TemporaryDirectory() as temp:
            proc = subprocess.run(
                [*cmd, '--state-root', temp, '--as-of', '2026-11-10T09:59:59Z'],
                cwd=adapter.ROOT, capture_output=True, text=True, check=True, timeout=20,
            )
            result = json.loads(proc.stdout)
            receipt = json.loads(Path(result['receipt']).read_bytes())
            self.assertEqual(result['status'], 'COMPLETED_OFFLINE')
            self.assertEqual(len(receipt['steps']), 12)
        with self.assertRaises(PermissionError):
            app.offline_guard('socket.sendto', (None, ('192.0.2.1', 443)))
        bad = subprocess.run([*cmd, '--step02-db', 'external.sqlite'], cwd=adapter.ROOT,
                             capture_output=True, text=True, timeout=20)
        self.assertEqual(bad.returncode, 2)
        self.assertIn('pinned bundled archives', bad.stderr)
