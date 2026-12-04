"""Adversarial & regression tests for sustained time qualification, publication gate, and D2-A health (0 real GETs)."""

from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from development.assembly import rest_analysis_feed, verified_rest_view
from development.collectors import crypto_collector as crypto
from development.collectors import rest_clock_preflight as preflight
from development.collectors import rest_live_permit as permits


ETH, BTC = permits.ASSETS


def _write_preflight(root: Path, grant_id: str, *, instance_id='inst-1', clock_epoch=1,
                     at_dt=None, ttl_seconds=1800, offset='+0.005', status_override=None,
                     changed_clock=False, new_gets=0, target_dir='clock-preflights'):
    at_dt = at_dt or datetime.now(timezone.utc)
    exp_dt = at_dt + timedelta(seconds=ttl_seconds)
    out_dir = root / target_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    results = {
        peer: dict(
            at=at_dt.isoformat(),
            exit_code=0,
            stdout='\n'.join(f'08:00:0{i}, {offset}s' for i in range(5)),
            stderr='',
        )
        for peer in preflight.PEERS
    }
    status, peers = preflight.assess(results)
    if status_override is not None:
        status = status_override
    path = out_dir / f'{grant_id}-preflight.json'
    payload = dict(
        grant_id=grant_id,
        instance_id=instance_id,
        clock_epoch=clock_epoch,
        status=status,
        peers=peers,
        results=results,
        at_utc=at_dt.isoformat(),
        expires_at_utc=exp_dt.isoformat(),
        ttl_seconds=ttl_seconds,
        changed_system_clock=changed_clock,
        NEW_GETS=new_gets,
    )
    raw = json.dumps(payload, indent=2).encode('utf-8')
    path.write_bytes(raw)
    return path, sha256(raw).hexdigest()


def _write_synthetic_step04_report(ledger, *, gate_status='DEGRADED', state_id=None, trigger='candle-poll'):
    analysis_dir = ledger.run / 'step04-analysis'
    analysis_dir.mkdir(parents=True, exist_ok=True)
    asof = datetime.now(timezone.utc).isoformat()
    features = None
    if gate_status != 'BLOCKED':
        features = {
            f'{asset}|{period}': {
                'window_bars': 152,
                'last_close_at': asof,
                'classification': {'code': 'R4' if period == '1H' else None},
                'fixture_grade': 'SYNTHETIC_TEST_ONLY',
            }
            for asset in permits.ASSETS
            for period in ('1H', '4H', '1D')
        }
    body_payload = {
        'asof_time': asof,
        'gate_status': gate_status,
        'features': features,
        'macro': {'status': 'DEGRADED'},
        'reason': 'TEST_BLOCKED' if gate_status == 'BLOCKED' else None,
        'blocked_track': None,
        'PIT_VALID': 0,
        'FORMAL_TRADE_PERMISSION': 'DENY',
        'AUTO_TRADE': 'PROHIBITED',
    }
    if gate_status != 'BLOCKED':
        canonical = json.dumps(body_payload, ensure_ascii=False, sort_keys=True)
        state_id = state_id or sha256(canonical.encode('utf-8')).hexdigest()
        sidecar = analysis_dir / 'step04-states.sqlite'
        with closing(sqlite3.connect(sidecar)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS regime_states (state_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL)')
            db.execute('INSERT OR REPLACE INTO regime_states(state_id, payload_json) VALUES(?,?)', (state_id, canonical))
        step04_doc = dict(body_payload, state_id=state_id, capture_bar_receipts_verified=12)
    else:
        step04_doc = dict(body_payload, state_id=None)

    report_path = analysis_dir / f'{trigger}.json'
    report_path.write_text(json.dumps(dict(run_id=ledger.id, trigger=trigger, step04=step04_doc)), encoding='utf-8')
    return report_path


def _populate_fast_heartbeats(ledger, fresh_tracks, *, now_dt):
    bus_path = ledger.run / 'step02.sqlite'
    bus = crypto.bus.Bus(bus_path)
    bus.initialize()
    iso_now = crypto.iso(now_dt)
    stale_iso = crypto.iso(now_dt - timedelta(seconds=2400))
    with bus.submit() as w:
        raw_id = w.raw(
            receipt_key='synth-fast-1',
            source_type=crypto.REAL,
            source='OKX',
            request={'path': '/api/v5/market/ticker'},
            http_status=200,
            system_received_at=iso_now,
            sha256=sha256(b'{}').hexdigest(),
            body=b'{}',
        )
        for asset in permits.ASSETS:
            for kind in ('TRADE', 'MARK', 'OI'):
                key = f'{asset}|{kind}'
                ttl = 1800 if kind == 'OI' else 120
                ts = iso_now if key in fresh_tracks else stale_iso
                w.append(
                    'track_heartbeats',
                    record_key=key,
                    revision=1,
                    raw_id=raw_id,
                    event_time=ts,
                    first_published_at=None,
                    system_received_at=iso_now,
                    track=key,
                    market_state='OPEN',
                    health='OK',
                    last_success_at=ts,
                    ttl_seconds=ttl,
                )


class SustainedPublicationAdversarialTests(unittest.TestCase):
    def _setup_sustained(self, stack: ExitStack):
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(
            patch.multiple(permits, ROOT=root, GRANTS=root / 'grants', RUNS=root / 'captures', FEEDS=root / 'feeds')
        )
        stack.enter_context(patch.object(permits, 'ordinary_desktop'))
        grant = permits.issue('TEST-SUST-ADV-01', 1440, 12500, probe_policy='per-track', run_scope='sustained')
        ledger = permits.Ledger(grant['grant_id'], create=True)
        ledger.register('supervisor', 1001, instance_id='inst-1')
        ledger.register('collector', 1002, parent=1001)
        return root, ledger

    def test_sustained_without_preflight_remains_blocked_and_blind(self):
        with ExitStack() as stack:
            _, ledger = self._setup_sustained(stack)
            report = _write_synthetic_step04_report(ledger)
            feed_dir = permits.FEEDS / ledger.id
            with self.assertRaisesRegex(ValueError, 'LIVE_PUBLICATION_TIME_QUALIFICATION_REQUIRED:CLOCK_PREFLIGHT_MISSING'):
                rest_analysis_feed.publish(ledger.run, report, feed=feed_dir)
            health = verified_rest_view.fast_health(ledger, ledger.status())
            self.assertEqual(health['state'], 'BLIND')
            view = verified_rest_view.current_view(feed_dir, live_mode=True)
            self.assertEqual(view['market']['status'], 'BLOCKED')
            self.assertEqual(view['market']['reason'], 'CLOCK_PREFLIGHT_MISSING')
            self.assertEqual(view['market']['fast_state'], 'BLIND')
            self.assertFalse(ledger.status()['qualified'])

    def test_untrusted_path_wrong_grant_instance_epoch_and_spoofed_status_rejected(self):
        with ExitStack() as stack:
            root, ledger = self._setup_sustained(stack)
            # 1) Outside trusted clock-preflights dir
            bad_path, bad_sha = _write_preflight(root, ledger.id, target_dir='untrusted-dir')
            with self.assertRaisesRegex(ValueError, 'LIVE_CLOCK_PREFLIGHT_INVALID'):
                ledger.record_clock_preflight(1001, path=bad_path, expected_sha=bad_sha, instance_id='inst-1')

            # 2) Wrong grant_id
            bad_g, bad_g_sha = _write_preflight(root, '0' * 32)
            with self.assertRaisesRegex(ValueError, 'LIVE_CLOCK_PREFLIGHT_INVALID:CLOCK_PREFLIGHT_CLAIM_INVALID'):
                ledger.record_clock_preflight(1001, path=bad_g, expected_sha=bad_g_sha, instance_id='inst-1')

            # 3) Wrong instance_id
            bad_i, bad_i_sha = _write_preflight(root, ledger.id, instance_id='other-instance')
            with self.assertRaisesRegex(ValueError, 'LIVE_CLOCK_PREFLIGHT_INVALID:CLOCK_PREFLIGHT_INSTANCE_MISMATCH'):
                ledger.record_clock_preflight(1001, path=bad_i, expected_sha=bad_i_sha, instance_id='inst-1')

            # 4) Wrong clock_epoch
            bad_e, bad_e_sha = _write_preflight(root, ledger.id, clock_epoch=99)
            with self.assertRaisesRegex(ValueError, 'LIVE_CLOCK_PREFLIGHT_INVALID:CLOCK_PREFLIGHT_EPOCH_MISMATCH'):
                ledger.record_clock_preflight(1001, path=bad_e, expected_sha=bad_e_sha, instance_id='inst-1')

            # 5) Spoofed status=OK when offsets actually exceed 250ms
            spoof, spoof_sha = _write_preflight(
                root, ledger.id, offset='+0.400', status_override='CLOCK_REFERENCE_QUORUM_OK'
            )
            with self.assertRaisesRegex(ValueError, 'CLOCK_PREFLIGHT_ASSESS_FAILED:CLOCK_OFFSET_EXCEEDS_250MS'):
                ledger.record_clock_preflight(1001, path=spoof, expected_sha=spoof_sha, instance_id='inst-1')
            self.assertFalse(ledger.verify_clock_preflight())

    def test_expired_preflight_stops_live_publication_and_blocks_view(self):
        with ExitStack() as stack:
            root, ledger = self._setup_sustained(stack)
            # Outside grant window rejected cleanly
            past = datetime.now(timezone.utc) - timedelta(seconds=1900)
            p_path, p_sha = _write_preflight(root, ledger.id, at_dt=past, ttl_seconds=1800)
            with self.assertRaisesRegex(ValueError, 'CLOCK_PREFLIGHT_OUTSIDE_GRANT_WINDOW'):
                ledger.record_clock_preflight(1001, path=p_path, expected_sha=p_sha, instance_id='inst-1')

            # Inside grant window, expires after TTL -> CLOCK_PREFLIGHT_EXPIRED
            now_dt = datetime.now(timezone.utc)
            p_ok, sha_ok = _write_preflight(root, ledger.id, at_dt=now_dt, ttl_seconds=60)
            with self.assertRaisesRegex(ValueError, 'CLOCK_PREFLIGHT_EXPIRED'):
                ledger.record_clock_preflight(
                    1001, path=p_ok, expected_sha=sha_ok, instance_id='inst-1', now=now_dt + timedelta(seconds=61)
                )
            ledger.record_clock_preflight(1001, path=p_ok, expected_sha=sha_ok, instance_id='inst-1', now=now_dt)
            self.assertTrue(ledger.verify_clock_preflight(now=now_dt + timedelta(seconds=10)))
            gate_future = ledger.live_gate_status(now=now_dt + timedelta(seconds=65))
            self.assertFalse(gate_future['ok'])
            self.assertEqual(gate_future['reason'], 'CLOCK_PREFLIGHT_EXPIRED')

    def test_historical_feed_retained_on_disk_but_never_shown_as_live_after_revoke_close_or_quarantine(self):
        with ExitStack() as stack:
            root, ledger = self._setup_sustained(stack)
            p_path, p_sha = _write_preflight(root, ledger.id)
            ledger.record_clock_preflight(1001, path=p_path, expected_sha=p_sha, instance_id='inst-1')
            _populate_fast_heartbeats(ledger, {f'{a}|{k}' for a in permits.ASSETS for k in ('TRADE', 'MARK', 'OI')},
                                      now_dt=datetime.now(timezone.utc))
            report = _write_synthetic_step04_report(ledger, gate_status='DEGRADED')
            feed_dir = permits.FEEDS / ledger.id
            self.assertTrue(rest_analysis_feed.publish(ledger.run, report, feed=feed_dir))

            # Confirm live works before revocation
            live_ok = verified_rest_view.current_view(feed_dir, live_mode=True)
            self.assertEqual(live_ok['market']['status'], 'DEGRADED')
            self.assertEqual(live_ok['market']['fast_state'], 'FRESH')
            self.assertFalse(ledger.status()['qualified'])  # Never forged!

            # Now quarantine clock epoch -> must immediately block live publication and view, while preserving history
            ledger.quarantine_clock_epoch('INTER_REQUEST_CLOCK_STEP')
            report2 = _write_synthetic_step04_report(ledger, gate_status='DEGRADED', trigger='candle-poll-2')
            with self.assertRaisesRegex(ValueError, 'LIVE_CLOCK_EPOCH_QUARANTINED'):
                rest_analysis_feed.publish(ledger.run, report2, feed=feed_dir)
            blocked_view = verified_rest_view.current_view(feed_dir, live_mode=True)
            self.assertEqual(blocked_view['market']['status'], 'BLOCKED')
            self.assertIn('LIVE_CLOCK_EPOCH_QUARANTINED', blocked_view['market']['reason'])
            self.assertEqual(blocked_view['market']['fast_state'], 'BLIND')
            self.assertTrue(blocked_view['audit'].get('historical_retained'))
            self.assertIsNotNone(blocked_view['audit'].get('historical_state_id'))
            # Historical SQLite publication row still retained safely
            hist = rest_analysis_feed.latest_historical(feed_dir)
            self.assertIsNotNone(hist)

            # Also verify cancellation stops live view cleanly
            permits.safe_child(permits.GRANTS, ledger.id + '.cancelled').touch()
            cancelled_view = verified_rest_view.current_view(feed_dir, live_mode=True)
            self.assertEqual(cancelled_view['market']['status'], 'BLOCKED')
            self.assertEqual(cancelled_view['market']['reason'], 'SUSTAINED_OPERATOR_CANCELLED')
            self.assertTrue(cancelled_view['audit'].get('historical_retained'))

    def test_corrupt_or_missing_preflight_and_feed_fail_closed_without_crashing(self):
        with ExitStack() as stack:
            root, ledger = self._setup_sustained(stack)
            p_path, p_sha = _write_preflight(root, ledger.id)
            ledger.record_clock_preflight(1001, path=p_path, expected_sha=p_sha, instance_id='inst-1')
            feed_dir = permits.FEEDS / ledger.id

            # Corrupt preflight JSON
            p_path.write_text('{corrupt json', encoding='utf-8')
            view1 = verified_rest_view.current_view(feed_dir, live_mode=True)
            self.assertEqual(view1['market']['status'], 'BLOCKED')
            self.assertEqual(view1['market']['reason'], 'CLOCK_PREFLIGHT_SHA256_MISMATCH')
            self.assertEqual(view1['market']['fast_state'], 'BLIND')

            # Delete preflight file completely
            p_path.unlink()
            view2 = verified_rest_view.current_view(feed_dir, live_mode=True)
            self.assertEqual(view2['market']['status'], 'BLOCKED')
            self.assertEqual(view2['market']['reason'], 'CLOCK_PREFLIGHT_FILE_MISSING')
            self.assertEqual(view2['market']['fast_state'], 'BLIND')

            # Corrupt step04-feed.sqlite while preflight is valid -> must return safe BLOCKED/BLIND without crashing
            p_ok, sha_ok = _write_preflight(root, ledger.id)
            ledger.record_clock_preflight(1001, path=p_ok, expected_sha=sha_ok, instance_id='inst-1')
            feed_dir.mkdir(parents=True, exist_ok=True)
            (feed_dir / 'step04-feed.sqlite').write_bytes(b'NOT_A_SQLITE_DATABASE_HEADER')
            view3 = verified_rest_view.current_view(feed_dir, live_mode=True)
            self.assertEqual(view3['market']['status'], 'BLOCKED')
            self.assertIn('LIVE_FEED_UNREADABLE', view3['market']['reason'])
            self.assertEqual(view3['market']['fast_state'], 'BLIND')

    def test_toctou_race_between_read_source_and_publish_commit_is_blocked(self):
        with ExitStack() as stack:
            root, ledger = self._setup_sustained(stack)
            p_path, p_sha = _write_preflight(root, ledger.id)
            ledger.record_clock_preflight(1001, path=p_path, expected_sha=p_sha, instance_id='inst-1')
            report = _write_synthetic_step04_report(ledger, gate_status='DEGRADED')
            feed_dir = permits.FEEDS / ledger.id

            orig_conn = rest_analysis_feed.connection

            def racy_connection(feed, *, write=False):
                conn = orig_conn(feed, write=write)
                if write:
                    # Simulate revocation arriving AFTER initial read_source check, BEFORE commit!
                    permits.safe_child(permits.GRANTS, ledger.id + '.cancelled').touch()
                return conn

            with patch.object(rest_analysis_feed, 'connection', side_effect=racy_connection):
                with self.assertRaisesRegex(ValueError, 'LIVE_PUBLICATION_TIME_QUALIFICATION_REQUIRED:SUSTAINED_OPERATOR_CANCELLED'):
                    rest_analysis_feed.publish(ledger.run, report, feed=feed_dir)
            self.assertIsNone(rest_analysis_feed.latest(feed_dir))

    def test_d2_a_degraded_fast_health_blocks_missing_downstream_track(self):
        with ExitStack() as stack:
            root, ledger = self._setup_sustained(stack)
            p_path, p_sha = _write_preflight(root, ledger.id)
            ledger.record_clock_preflight(1001, path=p_path, expected_sha=p_sha, instance_id='inst-1')
            all_keys = {f'{a}|{k}' for a in permits.ASSETS for k in ('TRADE', 'MARK', 'OI')}
            partial = all_keys - {'ETH-USDT-SWAP|OI'}
            _populate_fast_heartbeats(ledger, partial, now_dt=datetime.now(timezone.utc))
            report = _write_synthetic_step04_report(ledger, gate_status='DEGRADED')
            feed_dir = permits.FEEDS / ledger.id
            self.assertTrue(rest_analysis_feed.publish(ledger.run, report, feed=feed_dir))

            view = verified_rest_view.current_view(feed_dir, live_mode=True)
            self.assertEqual(view['market']['fast_state'], 'DEGRADED')
            self.assertEqual(view['market']['blind_tracks'], ['ETH-USDT-SWAP|OI'])
            self.assertEqual(len(view['market']['fresh_tracks']), 5)
            # Downstream consumer requiring ETH OI MUST still block even when overall fast_state is DEGRADED
            with self.assertRaisesRegex(ValueError, 'BLOCKED_MISSING_REQUIRED_TRACKS:ETH-USDT-SWAP\\|OI'):
                verified_rest_view.require_fast_tracks(
                    {'tracks': view['market']['fast_tracks']},
                    ['BTC-USDT-SWAP|OI', 'ETH-USDT-SWAP|OI'],
                )
            # Consumer requiring only BTC TRADE succeeds
            self.assertTrue(
                verified_rest_view.require_fast_tracks({'tracks': view['market']['fast_tracks']}, ['BTC-USDT-SWAP|TRADE'])
            )


if __name__ == '__main__':
    unittest.main(verbosity=2)
