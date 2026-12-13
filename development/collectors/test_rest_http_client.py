"""Offline tests for FCR-1 controlled HTTP client, Retry-After parsing/forwarding, and permit-bound backoff."""

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import http.client
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from development.collectors import rest_backoff, rest_clock_preflight, rest_http_client, rest_live_permit as permits, rest_trial
from hashlib import sha256


NOW = datetime(2026, 12, 5, 2, 0, 0, tzinfo=timezone.utc)


class _FakeResponse:
    def __init__(self, status: int, body: bytes, headers: dict[str, str], *, length: int | None = None):
        self.status = status
        self._body = body
        self._headers = {k.lower(): v for k, v in headers.items()}
        self._offset = 0
        self.length = length

    def getheader(self, name: str, default=None):
        return self._headers.get(name.lower(), default)

    def read(self, amt: int = -1):
        if amt is None or amt < 0:
            chunk = self._body[self._offset:]
            self._offset = len(self._body)
            return chunk
        chunk = self._body[self._offset:self._offset + amt]
        self._offset += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeConn:
    def __init__(self, response: _FakeResponse):
        self._response = response
        self.closed = False
        self.requests = []

    def request(self, method, target, headers=None):
        self.requests.append((method, target, headers or {}))

    def getresponse(self):
        return self._response

    def close(self):
        self.closed = True


class RestHttpClientTests(unittest.TestCase):
    def test_real_network_refused_without_valid_claimed_auth_token(self):
        chunks = []
        sent = []
        with self.assertRaisesRegex(PermissionError, 'LIVE_HTTP_AUTHORIZATION_REQUIRED'):
            rest_http_client.read_http('/api/v5/market/ticker?instId=BTC-USDT-SWAP', chunks.append, lambda: sent.append(1))
        bad = rest_http_client.HttpAuthorizationToken(
            grant_id='g1', run_id='r1', sequence=1,
            target='/api/v5/market/ticker?instId=BTC-USDT-SWAP', slot_claimed=False,
        )
        with self.assertRaisesRegex(PermissionError, 'LIVE_HTTP_AUTHORIZATION_INVALID'):
            rest_http_client.read_http('/api/v5/market/ticker?instId=BTC-USDT-SWAP', chunks.append, lambda: sent.append(1), auth_token=bad)
        wrong_target = rest_http_client.HttpAuthorizationToken(
            grant_id='g1', run_id='r1', sequence=1,
            target='/api/v5/market/other', slot_claimed=True,
        )
        with self.assertRaisesRegex(PermissionError, 'LIVE_HTTP_AUTHORIZATION_INVALID'):
            rest_http_client.read_http('/api/v5/market/ticker?instId=BTC-USDT-SWAP', chunks.append, lambda: sent.append(1), auth_token=wrong_target)
        self.assertEqual(chunks, [])
        self.assertEqual(sent, [])

    def test_retry_after_header_matrix_integer_httpdate_absent_invalid_overmax(self):
        # 1. Integer seconds
        p_int = rest_http_client.parse_retry_after_header('17', now_utc=NOW)
        self.assertEqual(p_int['kind'], 'VALID')
        self.assertEqual(p_int['seconds'], 17.0)
        self.assertFalse(p_int['exceeds_max'])

        # 2. RFC 7231 HTTP-date
        http_date = format_datetime(NOW + timedelta(seconds=42), usegmt=True)
        p_date = rest_http_client.parse_retry_after_header(http_date, now_utc=NOW)
        self.assertEqual(p_date['kind'], 'VALID')
        self.assertAlmostEqual(p_date['seconds'], 42.0, delta=0.5)
        self.assertFalse(p_date['exceeds_max'])

        # 3. Absent / None
        p_abs = rest_http_client.parse_retry_after_header(None, now_utc=NOW)
        self.assertEqual(p_abs['kind'], 'ABSENT')
        self.assertIsNone(p_abs['seconds'])

        # 4. Invalid / negative / garbage
        for bad in ('', '-5', 'NaN', 'garbage-date'):
            p_bad = rest_http_client.parse_retry_after_header(bad, now_utc=NOW)
            self.assertEqual(p_bad['kind'], 'INVALID')
            self.assertIsNone(p_bad['seconds'])

        # 5. Over-max wait
        p_over = rest_http_client.parse_retry_after_header('900', now_utc=NOW, max_seconds=120.0)
        self.assertEqual(p_over['kind'], 'VALID')
        self.assertTrue(p_over['exceeds_max'])

    def test_read_http_extracts_date_and_retry_after_from_offline_fixture(self):
        http_date = format_datetime(NOW, usegmt=True)
        body = b'{"code":"50011","msg":"Too Many Requests"}'
        fake_resp = _FakeResponse(429, body, {'Date': http_date, 'Retry-After': '19', 'Content-Encoding': 'identity'})
        conn = _FakeConn(fake_resp)
        token = rest_http_client.HttpAuthorizationToken(
            grant_id='g1', run_id='r1', sequence=1,
            target='/api/v5/market/ticker?instId=BTC-USDT-SWAP', slot_claimed=True,
        )
        received = bytearray()
        sent = []
        res = rest_http_client.read_http(
            '/api/v5/market/ticker?instId=BTC-USDT-SWAP',
            received.extend,
            lambda: sent.append(True),
            auth_token=token,
            connection_factory=lambda host, port, timeout: conn,
        )
        self.assertTrue(conn.closed)
        self.assertEqual(sent, [True])
        self.assertEqual(bytes(received), body)
        self.assertEqual(res.status, 429)
        self.assertEqual(res.http_date, http_date)
        self.assertEqual(res.retry_after, '19')
        self.assertIsNone(res.error)

    def test_worker_forwards_http_date_retry_after_into_wire_json_and_backoff_obeys_no_early_retry(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(patch.multiple(permits, ROOT=root, GRANTS=root / 'grants', RUNS=root / 'captures', FEEDS=root / 'feeds'))
            stack.enter_context(patch.object(permits, 'ordinary_desktop'))
            grant = permits.issue('TEST-FCR1-WORKER', 1440, 20, probe_policy='per-track', run_scope='sustained')
            ledger = permits.Ledger(grant['grant_id'], create=True)
            ledger.register('supervisor', 100)
            # Wave 1 P0-1: sustained grants require a valid clock preflight before reserve/claim/send
            pf_root = root / 'clock-preflights'
            pf_root.mkdir(parents=True, exist_ok=True)
            now_pf = datetime.now(timezone.utc)
            pf_payload = {
                'grant_id': ledger.id,
                'status': 'CLOCK_REFERENCE_QUORUM_OK',
                'changed_system_clock': False,
                'NEW_GETS': 0,
                'clock_epoch': 1,
                'at_utc': now_pf.isoformat(),
                'expires_at_utc': (now_pf + timedelta(seconds=1800)).isoformat(),
                'ttl_seconds': 1800,
                'results': {
                    'time.cloudflare.com': {'exit_code': 0, 'stdout': '01:00:00, +0.0050000s\n01:00:01, +0.0060000s\n01:00:02, +0.0070000s\n', 'stderr': ''},
                    'time.nist.gov': {'exit_code': 0, 'stdout': '01:00:00, +0.0060000s\n01:00:01, +0.0070000s\n01:00:02, +0.0080000s\n', 'stderr': ''},
                },
            }
            pf_path = pf_root / f'{ledger.id}-pf1.json'
            pf_bytes = json.dumps(pf_payload).encode('utf-8')
            pf_path.write_bytes(pf_bytes)
            ledger.record_clock_preflight(100, path=pf_path, expected_sha=sha256(pf_bytes).hexdigest())
            ledger.register('collector', 101, parent=100)

            target = '/api/v5/market/ticker?instId=BTC-USDT-SWAP'
            seq = ledger.reserve('TRADE', 'BTC-USDT-SWAP', target, 101)
            req_dir = ledger.run / 'requests' / f'{seq:03d}'
            req_dir.mkdir(parents=True)
            req_clk = rest_trial.rest_clock.capture()
            rest_trial.save(
                req_dir / 'request.json',
                dict(
                    sequence=seq,
                    run_id=ledger.id,
                    request_id=f'{ledger.id}/{seq:03d}',
                    host=rest_trial.HOST,
                    kind='TRADE',
                    instrument='BTC-USDT-SWAP',
                    period=None,
                    cursor=None,
                    ingest_role='DIRECT',
                    target=target,
                    started_at=req_clk['utc'],
                    request_clock=req_clk,
                ),
            )
            from development.collectors import crypto_collector as real_crypto
            fake_scope = SimpleNamespace(crypto=real_crypto)
            profile = rest_trial.TrialProfile('LIVE-' + ledger.id, 86400, 20)

            future_date = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=25), usegmt=True)
            fake_res = rest_http_client.HttpReadResult(
                status=429,
                http_date=format_datetime(datetime.now(timezone.utc), usegmt=True),
                retry_after=future_date,
                content_encoding='identity',
                bytes_received=2,
                error=None,
            )

            def fake_read(t, emit, mark_sent, **kwargs):
                self.assertIsInstance(kwargs.get('auth_token'), rest_http_client.HttpAuthorizationToken)
                mark_sent()
                emit(b'{}')
                return fake_res

            with patch.object(rest_trial, 'RUN', ledger.run), \
                    patch.object(rest_trial, 'PROFILE', profile), \
                    patch.object(rest_trial, 'LIVE', ledger), \
                    patch.object(rest_trial, 'dependencies', return_value=(fake_scope, fake_read)), \
                    patch.object(rest_trial.os, 'getppid', return_value=101):
                rc = rest_trial.worker(seq)
            self.assertEqual(rc, 0)
            wire = json.loads((req_dir / 'wire.json').read_text(encoding='utf-8'))
            self.assertEqual(wire['http_status'], 429)
            self.assertEqual(wire['http_retry_after'], future_date)

            # Verify RateLimitBackoffController waits at least HTTP-date delta (never retries early)
            ctrl = rest_backoff.RateLimitBackoffController(base_seconds=5.0)
            now_dt = datetime.fromisoformat(wire['received_at'])
            dec = ctrl.record_outcome(
                wire['http_status'],
                mono_now=500.0,
                now_utc=now_dt,
                remaining_grant_seconds=3600.0,
                remaining_budget=19,
                retry_after_header=wire['http_retry_after'],
                sustained=True,
            )
            self.assertEqual(dec['action'], 'WAIT')
            self.assertEqual(dec['retry_after_kind'], 'VALID')
            self.assertGreaterEqual(dec['wait_seconds'], 23.0)
            self.assertGreater(ctrl.pending_cooldown_seconds(510.0), 10.0)

    def test_wave1_p0_send_gate_blocks_without_verifier_or_preflight_and_transport_breaker_waits(self):
        # 1. Real network call without gate_verifier fails closed even with syntactically valid token
        tok = rest_http_client.HttpAuthorizationToken(
            grant_id='g1', run_id='r1', sequence=1,
            target='/api/v5/market/ticker?instId=BTC-USDT-SWAP', slot_claimed=True,
        )
        with self.assertRaisesRegex(PermissionError, 'LIVE_HTTP_GATE_VERIFIER_REQUIRED'):
            rest_http_client.read_http(
                '/api/v5/market/ticker?instId=BTC-USDT-SWAP', lambda _: None, lambda: None, auth_token=tok,
            )

        # 2. Sustained grant without preflight cannot reserve or claim any slot (0 GETs)
        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(patch.multiple(permits, ROOT=root, GRANTS=root / 'grants', RUNS=root / 'captures', FEEDS=root / 'feeds'))
            stack.enter_context(patch.object(permits, 'ordinary_desktop'))
            grant = permits.issue('TEST-W1-P0-GATE', 1440, 20, probe_policy='per-track', run_scope='sustained')
            ledger = permits.Ledger(grant['grant_id'], create=True)
            ledger.register('supervisor', 200)
            ledger.register('collector', 201, parent=200)
            target = '/api/v5/market/ticker?instId=BTC-USDT-SWAP'
            with self.assertRaisesRegex(ValueError, 'LIVE_SEND_GATE_BLOCKED:CLOCK_PREFLIGHT_MISSING'):
                ledger.reserve('TRADE', 'BTC-USDT-SWAP', target, 201)
            self.assertEqual(ledger.status()['spent'], 0)

            # Quarantine -> supervisor recovery via allow_quarantined_reanchor + reanchor_clock_epoch
            ledger.quarantine_clock_epoch('CLOCK_JUMP_SIMULATED')
            with self.assertRaisesRegex(ValueError, 'LIVE_CLOCK_EPOCH_QUARANTINED'):
                ledger.register('supervisor', 200)
            ledger.register('supervisor', 200, instance_id='inst-2', allow_quarantined_reanchor=True)
            pf_root = root / 'clock-preflights'
            pf_root.mkdir(parents=True, exist_ok=True)
            now_pf = datetime.now(timezone.utc)
            pf2 = {
                'grant_id': ledger.id, 'instance_id': 'inst-2', 'clock_epoch': 2,
                'status': 'CLOCK_REFERENCE_QUORUM_OK', 'changed_system_clock': False, 'NEW_GETS': 0,
                'at_utc': now_pf.isoformat(), 'expires_at_utc': (now_pf + timedelta(seconds=1800)).isoformat(),
                'ttl_seconds': 1800,
                'results': {
                    'time.cloudflare.com': {'exit_code': 0, 'stdout': '01:00:00, +0.0050000s\n01:00:01, +0.0060000s\n01:00:02, +0.0070000s\n', 'stderr': ''},
                    'time.nist.gov': {'exit_code': 0, 'stdout': '01:00:00, +0.0060000s\n01:00:01, +0.0070000s\n01:00:02, +0.0080000s\n', 'stderr': ''},
                },
            }
            pf2_path = pf_root / f'{ledger.id}-pf2.json'
            pf2_bytes = json.dumps(pf2).encode('utf-8')
            pf2_path.write_bytes(pf2_bytes)
            new_epoch = ledger.reanchor_clock_epoch(
                200, instance_id='inst-2', path=pf2_path, expected_sha=sha256(pf2_bytes).hexdigest(),
                anchor_sample=rest_trial.rest_clock.capture(),
            )
            self.assertEqual(new_epoch, 2)
            self.assertTrue(ledger.live_gate_status()['ok'])

        # 3. Repeated DNS/transport errors trigger bounded circuit breaker instead of burning slots blindly
        ctrl = rest_backoff.RateLimitBackoffController()
        for i in range(2):
            d = ctrl.record_outcome(None, mono_now=100.0 + i, now_utc=NOW, remaining_grant_seconds=3600.0, remaining_budget=100, sustained=True)
            self.assertEqual(d['action'], 'CONTINUE')
        d3 = ctrl.record_outcome(None, mono_now=103.0, now_utc=NOW, remaining_grant_seconds=3600.0, remaining_budget=100, sustained=True)
        self.assertEqual(d3['action'], 'WAIT')
        self.assertEqual(d3['reason'], 'TRANSPORT_OUTAGE_CIRCUIT_BREAKER')
        self.assertGreaterEqual(d3['wait_seconds'], 5.0)
        # 200 OK resets consecutive transport error counter
        d_ok = ctrl.record_outcome(200, mono_now=120.0, now_utc=NOW, remaining_grant_seconds=3600.0, remaining_budget=99, sustained=True)
        self.assertEqual(d_ok['action'], 'CONTINUE')
        self.assertEqual(ctrl.consecutive_transport_errors, 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
