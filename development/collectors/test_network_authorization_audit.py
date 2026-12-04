"""Adversarial network-entry, permit-ledger, time, and budget authorization audit tests (Stage 4 Section 7).

Scope note:
- In-process CPython sockets are guarded by sys.addaudithook (0 external socket calls allowed).
- Native PE binary isolation is verified independently via MSVC dumpbin /imports (0 network DLLs).
- This offline suite does NOT prove OS kernel firewall isolation for arbitrary third-party tools.
"""

from contextlib import ExitStack
from datetime import timedelta
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from development.assembly import verified_rest_view
from development.collectors import (
    crypto_collector,
    crypto_warmup,
    macro_collector,
    rest_http_client,
    rest_live_permit as permits,
    rest_trial,
)


REPO = Path(__file__).resolve().parents[2]


class NetworkAuthorizationAuditTests(unittest.TestCase):
    def test_all_direct_collector_and_cli_entries_refuse_network_fail_closed(self):
        # 1. Direct crypto_collector.PublicTransport.get
        t_crypto = crypto_collector.PublicTransport('ANY-STRING-LABEL')
        with self.assertRaisesRegex(PermissionError, 'DIRECT_PUBLIC_TRANSPORT_DISABLED_REQUIRES_LIVE_PERMIT'):
            t_crypto.get('TRADE', 'BTC-USDT-SWAP', None, None)

        # 2. Direct crypto_warmup.Transport.get
        t_warmup = crypto_warmup.Transport('ANY-HIST-LABEL')
        with self.assertRaisesRegex(PermissionError, 'DIRECT_WARMUP_TRANSPORT_DISABLED_REQUIRES_LIVE_PERMIT'):
            t_warmup.get('BARS', 'BTC-USDT-SWAP', '1H', None)

        # 3. Direct macro_collector.PublicTransport.get
        t_macro = macro_collector.PublicTransport('ANY-MACRO-LABEL')
        with self.assertRaisesRegex(PermissionError, 'DIRECT_MACRO_TRANSPORT_DISABLED_REQUIRES_LIVE_PERMIT'):
            t_macro.get('vix', crypto_collector.utcnow())

        # 4. Direct rest_http_client.read_http without claimed token
        with self.assertRaisesRegex(PermissionError, 'LIVE_HTTP_AUTHORIZATION_REQUIRED'):
            rest_http_client.read_http('/api/v5/market/ticker?instId=BTC-USDT-SWAP', lambda _: None, lambda: None)

        # 5. Direct rest_trial.worker without active LIVE ledger
        with patch.object(rest_trial, 'LIVE', None):
            with self.assertRaisesRegex(ValueError, 'NEW_LIVE_AUTHORIZATION_REQUIRED'):
                rest_trial.worker(1)

        # 6. CLI direct entrypoints refuse real collection
        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'cli_audit.sqlite'
            for mod, cli_args in (
                ('development.collectors.crypto_collector', ['run', '--db', str(db_path), '--approval-record', 'TEST-1']),
                ('development.collectors.macro_collector', ['run', '--db', str(db_path), '--approval-record', 'TEST-1', '--feeds', 'vix']),
                ('development.collectors.crypto_warmup', ['--db', str(db_path), '--history-approval-record', 'TEST-1', '--max-requests', '1']),
            ):
                proc = subprocess.run(
                    [sys.executable, '-B', '-X', 'utf8', '-m', mod, *cli_args],
                    cwd=str(REPO),
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertNotEqual(proc.returncode, 0, f'{mod} should refuse direct CLI run')
                self.assertIn('DISABLED', proc.stderr + proc.stdout)

    def test_ws_connector_and_ws_smoke_refuse_direct_real_network(self):
        from development.assembly import market_observation as obs
        obs._ensure_offline_websockets_shim()
        from development.step10 import ws_connector, ws_smoke

        with TemporaryDirectory() as tmp:
            db = crypto_collector.bus.Bus(Path(tmp) / 'ws.sqlite')
            db.initialize()
            import asyncio
            with self.assertRaisesRegex(PermissionError, 'DIRECT_WSS_DISABLED_REQUIRES_LIVE_PERMIT'):
                asyncio.run(ws_connector.run(db, seconds=1, mode=ws_connector.REAL))
            with self.assertRaisesRegex(PermissionError, 'DIRECT_WSS_SMOKE_DISABLED_REQUIRES_LIVE_PERMIT'):
                asyncio.run(ws_smoke.collect({}))

    def test_verified_rest_view_audit_hook_blocks_external_sockets(self):
        with self.assertRaisesRegex(PermissionError, 'VERIFIED_CAPTURE_VIEW_OFFLINE_ONLY'):
            verified_rest_view.forbid_network('socket.connect', (('www.okx.com', 443),))
        with self.assertRaisesRegex(PermissionError, 'VERIFIED_CAPTURE_VIEW_OFFLINE_ONLY'):
            verified_rest_view.forbid_network('socket.getaddrinfo', ('www.okx.com', 443))

    def test_permit_expiry_revocation_and_budget_exhaustion_stop_slots(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(patch.multiple(permits, ROOT=root, GRANTS=root / 'grants', RUNS=root / 'captures', FEEDS=root / 'feeds'))
            stack.enter_context(patch.object(permits, 'ordinary_desktop'))
            grant = permits.issue('TEST-BUDGET-AUDIT', 60, 18, probe_policy='strict', run_scope='candles-only')
            ledger = permits.Ledger(grant['grant_id'], create=True)
            ledger.register('supervisor', 100)
            ledger.register('collector', 101, parent=100)

            target = '/api/v5/market/history-candles?instId=BTC-USDT-SWAP&bar=1H'
            for i in range(1, 19):
                seq = ledger.reserve('BARS', 'BTC-USDT-SWAP', target, 101)
                self.assertEqual(seq, i)
                ledger.claim(seq, target, 101)

            # 19th slot exceeds budget -> hard fail REQUEST_LIMIT
            with self.assertRaisesRegex(ValueError, 'REQUEST_LIMIT'):
                ledger.reserve('BARS', 'BTC-USDT-SWAP', target, 101)

            # Expired time fails LIVE_WINDOW_CLOSED
            gate_exp = ledger.live_gate_status(now=ledger.end + timedelta(seconds=1))
            self.assertFalse(gate_exp['ok'])
            self.assertEqual(gate_exp['reason'], 'LIVE_WINDOW_CLOSED')

            # Operator revocation fails LIVE_GRANT_CANCELLED
            permits.safe_child(permits.GRANTS, ledger.id + '.cancelled').touch()
            gate_rev = ledger.live_gate_status()
            self.assertFalse(gate_rev['ok'])
            self.assertEqual(gate_rev['reason'], 'LIVE_GRANT_CANCELLED')


if __name__ == '__main__':
    unittest.main(verbosity=2)
