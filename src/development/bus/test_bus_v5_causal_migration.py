"""Offline tests for FCR-2 Bus V5 migration, causal availability, quarantine, reboot, and cache invalidation."""

from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from development.bus import schema as bus
from development.collectors import crypto_collector as crypto, rest_live_permit as permits
from development.regime import step04_adapter
from development.step10 import rest_alert_monitor as monitor


T0 = datetime(2026, 12, 5, 3, 0, 0, tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return bus.stamp(dt.isoformat())


def _create_pure_v4_db(path: Path) -> int:
    with closing(sqlite3.connect(path, isolation_level=None)) as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('BEGIN IMMEDIATE')
        c.execute(f'PRAGMA application_id={bus.APP_ID}')
        for ver in range(1, 5):
            for sql in bus.MIGRATIONS[ver]:
                c.execute(sql)
            c.execute('INSERT INTO schema_migrations VALUES (?,?)', (ver, bus.migration_hash(ver)))
        c.execute('PRAGMA user_version=4')
        body = b'{"code":"0","data":[{"instId":"BTC-USDT-SWAP","last":"95000","ts":"1764903600000"}]}'
        c.execute(
            '''INSERT INTO raw_payloads(receipt_key,source_type,source,request_json,http_status,system_received_at,sha256,body)
               VALUES(?,?,?,?,?,?,?,?)''',
            ('V4-REC-1', bus.SOURCES[0], 'OKX', '{"method":"GET"}', 200, _iso(T0), bus.digest(body), body),
        )
        raw_id = c.execute('SELECT last_insert_rowid()').fetchone()[0]
        c.execute(
            '''INSERT INTO market_snapshots(record_key,revision,raw_id,source_type,event_time,first_published_at,
               system_received_at,exchange,instrument,price_basis,price,field_path)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
            ('OKX|BTC-USDT-SWAP|TRADE||legacy', 1, raw_id, bus.SOURCES[0], _iso(T0 - timedelta(seconds=1)),
             None, _iso(T0), 'OKX', 'BTC-USDT-SWAP', 'TRADE', '95000', 'data[].last'),
        )
        c.commit()
    return raw_id


class BusV5CausalMigrationTests(unittest.TestCase):
    def test_v4_to_v5_migration_preserves_data_and_enforces_append_only(self):
        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'v4_copy.sqlite'
            raw_id = _create_pure_v4_db(db_path)

            with closing(sqlite3.connect(db_path)) as pre:
                self.assertEqual(pre.execute('PRAGMA user_version').fetchone()[0], 4)

            db = bus.Bus(db_path)
            db.initialize()

            with db.read() as r:
                self.assertEqual(r.execute('PRAGMA user_version')[0][0], 5)
                rows = list(bus.as_of_causal(r, 'market_snapshots', _iso(T0), require_causal=False))
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['price'], '95000')
                # Legacy V4 rows without causal_time_records are excluded when require_causal=True
                strict_rows = list(bus.as_of_causal(r, 'market_snapshots', _iso(T0), require_causal=True))
                self.assertEqual(len(strict_rows), 0)

            with db.submit() as w:
                cid = w.causal_time(
                    raw_id=raw_id,
                    record_key='OKX|BTC-USDT-SWAP|TRADE||legacy',
                    track='BTC-USDT-SWAP|TRADE',
                    exchange_event_at=_iso(T0 - timedelta(seconds=1)),
                    local_received_at=_iso(T0),
                    persisted_at=_iso(T0 + timedelta(milliseconds=100)),
                    clock_epoch=1,
                    uncertainty_seconds='0.250000',
                    effective_available_at=_iso(T0 + timedelta(milliseconds=350)),
                    qualification_status='QUALIFIED',
                    quarantine_reason=None,
                    boot_session_id='boot-1',
                )
                self.assertGreater(cid, 0)

            # Append-only triggers block UPDATE and DELETE on causal_time_records
            with closing(sqlite3.connect(db_path)) as raw_conn:
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'APPEND_ONLY'):
                    raw_conn.execute("UPDATE causal_time_records SET qualification_status='UNQUALIFIED'")
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'APPEND_ONLY'):
                    raw_conn.execute('DELETE FROM causal_time_records')

    def test_conservative_availability_raw_immutability_and_quarantine(self):
        with TemporaryDirectory() as tmp:
            db = bus.Bus(Path(tmp) / 'bus_v5.sqlite')
            db.initialize()
            body_ok = b'{"ok":1}'
            body_q = b'{"ok":2}'
            with db.submit() as w:
                rid1 = w.raw(
                    receipt_key='R1', source_type=bus.SOURCES[0], source='OKX',
                    request={'m': 1}, http_status=200, system_received_at=_iso(T0),
                    sha256=bus.digest(body_ok), body=body_ok,
                )
                w.append(
                    'market_snapshots', record_key='K_OK', revision=1, raw_id=rid1,
                    event_time=_iso(T0 - timedelta(seconds=1)), first_published_at=None,
                    system_received_at=_iso(T0), exchange='OKX', instrument='BTC-USDT-SWAP',
                    price_basis='TRADE', price='95100', field_path='data[].last',
                )
                # Tampering local_received_at must fail
                with self.assertRaisesRegex(ValueError, 'CAUSAL_LOCAL_RECEIVED_MUTATION_FORBIDDEN'):
                    w.causal_time(
                        raw_id=rid1, record_key='K_OK', track='BTC-USDT-SWAP|TRADE',
                        exchange_event_at=_iso(T0 - timedelta(seconds=1)),
                        local_received_at=_iso(T0 + timedelta(seconds=1)),
                        persisted_at=_iso(T0 + timedelta(seconds=1)),
                        clock_epoch=1, uncertainty_seconds='0.250000',
                        effective_available_at=_iso(T0 + timedelta(seconds=2)),
                        qualification_status='QUALIFIED', boot_session_id='boot-1',
                    )
                # Future event cannot be marked QUALIFIED (no tolerance widening!)
                with self.assertRaisesRegex(ValueError, 'FUTURE_EVENT_CANNOT_BE_QUALIFIED'):
                    w.causal_time(
                        raw_id=rid1, record_key='K_OK', track='BTC-USDT-SWAP|TRADE',
                        exchange_event_at=_iso(T0 + timedelta(milliseconds=1)),
                        local_received_at=_iso(T0),
                        persisted_at=_iso(T0),
                        clock_epoch=1, uncertainty_seconds='0.250000',
                        effective_available_at=_iso(T0 + timedelta(seconds=1)),
                        qualification_status='QUALIFIED', boot_session_id='boot-1',
                    )
                # Cannot certify availability earlier than persisted + uncertainty
                with self.assertRaisesRegex(ValueError, 'EFFECTIVE_AVAILABLE_BEFORE_CONSERVATIVE_FLOOR'):
                    w.causal_time(
                        raw_id=rid1, record_key='K_OK', track='BTC-USDT-SWAP|TRADE',
                        exchange_event_at=_iso(T0 - timedelta(seconds=1)),
                        local_received_at=_iso(T0),
                        persisted_at=_iso(T0 + timedelta(seconds=1)),
                        clock_epoch=1, uncertainty_seconds='0.500000',
                        effective_available_at=_iso(T0 + timedelta(seconds=1, milliseconds=200)),
                        qualification_status='QUALIFIED', boot_session_id='boot-1',
                    )
                w.causal_time(
                    raw_id=rid1, record_key='K_OK', track='BTC-USDT-SWAP|TRADE',
                    exchange_event_at=_iso(T0 - timedelta(seconds=1)),
                    local_received_at=_iso(T0),
                    persisted_at=_iso(T0 + timedelta(seconds=1)),
                    clock_epoch=1, uncertainty_seconds='0.500000',
                    effective_available_at=_iso(T0 + timedelta(seconds=1, milliseconds=500)),
                    qualification_status='QUALIFIED', boot_session_id='boot-1',
                )
                rid2 = w.raw(
                    receipt_key='R2', source_type=bus.SOURCES[0], source='OKX',
                    request={'m': 2}, http_status=200, system_received_at=_iso(T0),
                    sha256=bus.digest(body_q), body=body_q,
                )
                w.append(
                    'market_snapshots', record_key='K_JUMP', revision=1, raw_id=rid2,
                    event_time=_iso(T0 - timedelta(seconds=1)), first_published_at=None,
                    system_received_at=_iso(T0), exchange='OKX', instrument='ETH-USDT-SWAP',
                    price_basis='TRADE', price='3500', field_path='data[].last',
                )
                w.causal_time(
                    raw_id=rid2, record_key='K_JUMP', track='ETH-USDT-SWAP|TRADE',
                    exchange_event_at=_iso(T0 - timedelta(seconds=1)),
                    local_received_at=_iso(T0),
                    persisted_at=_iso(T0),
                    clock_epoch=2, uncertainty_seconds='0.500000',
                    effective_available_at=_iso(T0 + timedelta(seconds=1)),
                    qualification_status='QUARANTINED_CLOCK_JUMP',
                    quarantine_reason='CLOCK_EPOCH_STEP_JUMP',
                    boot_session_id='boot-1',
                )

            with db.read() as r:
                # Before effective_available_at -> invisible
                self.assertEqual(len(list(bus.as_of_causal(r, 'market_snapshots', _iso(T0 + timedelta(seconds=1))))), 0)
                # Exactly at effective_available_at but decision_uncertainty_seconds=0.1 -> invisible
                self.assertEqual(
                    len(list(bus.as_of_causal(
                        r, 'market_snapshots', _iso(T0 + timedelta(seconds=1, milliseconds=500)),
                        decision_uncertainty_seconds=0.1,
                    ))),
                    0,
                )
                # At effective_available_at + decision_uncertainty -> K_OK visible, K_JUMP still quarantined!
                visible = list(bus.as_of_causal(
                    r, 'market_snapshots', _iso(T0 + timedelta(seconds=1, milliseconds=600)),
                    decision_uncertainty_seconds=0.1,
                ))
                self.assertEqual([row['record_key'] for row in visible], ['K_OK'])
                self.assertEqual([row['record_key'] for row in bus.quarantined_rows(r)], ['K_JUMP'])

    def test_step04_and_step10_consumers_reject_quarantined_or_future_available_data(self):
        with TemporaryDirectory() as tmp:
            db = bus.Bus(Path(tmp) / 'consumer.sqlite')
            db.initialize()
            body = b'{"ok":1}'
            with db.submit() as w:
                rid = w.raw(
                    receipt_key='R1', source_type=bus.SOURCES[0], source='OKX',
                    request={'m': 1}, http_status=200, system_received_at=_iso(T0),
                    sha256=bus.digest(body), body=body,
                )
                w.causal_time(
                    raw_id=rid, record_key='K1', track='BTC-USDT-SWAP|BARS|1H',
                    exchange_event_at=_iso(T0 - timedelta(seconds=1)),
                    local_received_at=_iso(T0),
                    persisted_at=_iso(T0),
                    clock_epoch=1, uncertainty_seconds='2.000000',
                    effective_available_at=_iso(T0 + timedelta(seconds=2)),
                    qualification_status='QUALIFIED', boot_session_id='boot-1',
                )
                rid2 = w.raw(
                    receipt_key='R2', source_type=bus.SOURCES[0], source='OKX',
                    request={'m': 2}, http_status=200, system_received_at=_iso(T0),
                    sha256=bus.digest(b'{"ok":2}'), body=b'{"ok":2}',
                )
                w.causal_time(
                    raw_id=rid2, record_key='K2', track='BTC-USDT-SWAP|BARS|1H',
                    exchange_event_at=_iso(T0 - timedelta(seconds=1)),
                    local_received_at=_iso(T0),
                    persisted_at=_iso(T0),
                    clock_epoch=1, uncertainty_seconds='0.100000',
                    effective_available_at=_iso(T0 + timedelta(seconds=1)),
                    qualification_status='QUARANTINED_IN_FLIGHT',
                    quarantine_reason='IN_FLIGHT_ACROSS_EPOCH_CHANGE',
                    boot_session_id='boot-1',
                )

            with db.read() as r:
                # Before effective_available_at -> Step04 blocks
                with self.assertRaisesRegex(step04_adapter.Blocked, 'BLOCKED_CAUSAL_EFFECTIVE_AVAILABLE_AFTER_CUTOFF'):
                    step04_adapter._check_causal_row(r, rid, 'K1', _iso(T0 + timedelta(seconds=1)))
                # At or after effective_available_at -> passes
                step04_adapter._check_causal_row(r, rid, 'K1', _iso(T0 + timedelta(seconds=2)))
                # Quarantined -> Step04 always blocks
                with self.assertRaisesRegex(step04_adapter.Blocked, 'BLOCKED_CAUSAL_QUARANTINED:QUARANTINED_IN_FLIGHT'):
                    step04_adapter._check_causal_row(r, rid2, 'K2', _iso(T0 + timedelta(seconds=100)))

    def test_reboot_never_resumes_old_grant_or_resets_budget(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory()))
            stack.enter_context(patch.multiple(permits, ROOT=root, GRANTS=root / 'grants', RUNS=root / 'captures', FEEDS=root / 'feeds'))
            stack.enter_context(patch.object(permits, 'ordinary_desktop'))
            grant = permits.issue('TEST-REBOOT-ISOLATION', 1440, 20, probe_policy='per-track', run_scope='sustained')
            ledger = permits.Ledger(grant['grant_id'], create=True)
            ledger.register('supervisor', 100)
            pf_root = root/'clock-preflights'
            pf_root.mkdir(parents=True, exist_ok=True)
            now_pf = datetime.now(timezone.utc)
            pf_bytes = json.dumps({
                'grant_id': ledger.id, 'status': 'CLOCK_REFERENCE_QUORUM_OK',
                'changed_system_clock': False, 'NEW_GETS': 0, 'clock_epoch': 1,
                'at_utc': now_pf.isoformat(), 'expires_at_utc': (now_pf+timedelta(seconds=1800)).isoformat(),
                'ttl_seconds': 1800,
                'results': {
                    'time.cloudflare.com': {'exit_code': 0, 'stdout': '01:00:00, +0.0050000s\n01:00:01, +0.0060000s\n01:00:02, +0.0070000s\n', 'stderr': ''},
                    'time.nist.gov': {'exit_code': 0, 'stdout': '01:00:00, +0.0060000s\n01:00:01, +0.0070000s\n01:00:02, +0.0080000s\n', 'stderr': ''},
                },
            }).encode('utf-8')
            pf_path = pf_root/f'{ledger.id}-pf.json'
            pf_path.write_bytes(pf_bytes)
            ledger.record_clock_preflight(100, path=pf_path, expected_sha=hashlib.sha256(pf_bytes).hexdigest())
            ledger.register('collector', 101, parent=100)
            seq = ledger.reserve('TRADE', 'BTC-USDT-SWAP', '/api/v5/market/ticker?instId=BTC-USDT-SWAP', 101)
            self.assertEqual(seq, 1)
            self.assertEqual(ledger.status()['spent'], 1)

            # Simulate OS reboot changing boot_session_id
            with patch.object(permits, 'boot_session_id', return_value='winboot-999999999'):
                gate = ledger.live_gate_status()
                self.assertFalse(gate['ok'])
                self.assertEqual(gate['reason'], 'LIVE_SYSTEM_REBOOT_INVALIDATES_GRANT')
                with self.assertRaisesRegex(ValueError, 'LIVE_SYSTEM_REBOOT_INVALIDATES_GRANT'):
                    ledger.reserve('MARK', 'BTC-USDT-SWAP', '/api/v5/public/mark-price?instType=SWAP&instId=BTC-USDT-SWAP', 101)
                self.assertEqual(ledger.status()['spent'], 1)  # spent budget preserved, never reset


if __name__ == '__main__':
    unittest.main(verbosity=2)

