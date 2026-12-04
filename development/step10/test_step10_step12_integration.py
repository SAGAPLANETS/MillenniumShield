"""Offline end-to-end tests wiring Step10 rest_alert_monitor into Step12 verified_rest_view & C++ decoder."""

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from development.assembly import verified_rest_view as view
from development.collectors import rest_live_permit as permits
from development.step10 import rest_alert_monitor as monitor


NOW = datetime(2026, 12, 5, 5, 0, 0, tzinfo=timezone.utc)
REPO = Path(__file__).resolve().parents[2]
STAGE4_BIN = REPO.parent / 'MS_UNIFIED_STAGE4_20261205' / 'bin'
DECODE_EXE = STAGE4_BIN / 'test_step12_decode.exe'
NATIVE_EXE = STAGE4_BIN / 'MillenniumShieldCommandCenter.exe'


def _sample_analysis(gate='DEGRADED'):
    feats = {}
    for inst in permits.ASSETS:
        for period in permits.PERIODS:
            feats[f'{inst}|{period}'] = {
                'window_bars': 152,
                'last_close_at': NOW.isoformat(),
                'classification': {'code': 'R1'},
            }
    return {
        'gate_status': gate,
        'asof_time': NOW.isoformat(),
        'macro': {'status': 'DEGRADED'},
        'reason': None,
        'blocked_track': None,
        'features': feats,
    }


def _sample_tracks():
    return {
        f'{inst}|{period}': {'bars': 152, 'classification': 'R1'}
        for inst in permits.ASSETS
        for period in permits.PERIODS
    }


def _fast_health(mode='FRESH'):
    keys = [f'{a}|{k}' for a in permits.ASSETS for k in ('TRADE', 'MARK', 'OI')]
    tracks = {}
    fresh, blind = [], []
    for k in keys:
        if mode == 'FRESH' or (mode == 'DEGRADED' and k.startswith(permits.ASSETS[0])):
            tracks[k] = {'state': 'FRESH', 'last_success_at': NOW.isoformat()}
            fresh.append(k)
        else:
            tracks[k] = {'state': 'BLIND', 'last_success_at': None}
            blind.append(k)
    return {
        'state': mode,
        'tracks': tracks,
        'fresh_tracks': fresh,
        'blind_tracks': blind,
        'reason': None if mode == 'FRESH' else ('PARTIAL_FAST_TRACKS_BLIND' if mode == 'DEGRADED' else 'ALL_FAST_TRACKS_BLIND'),
    }


class Step10Step12IntegrationTests(unittest.TestCase):
    def test_read_alert_summary_strictly_separates_current_vs_historical_alerts(self):
        with TemporaryDirectory() as tmp:
            jpath = Path(tmp) / 'live-alerts.sqlite'
            j = monitor.Journal(jpath)
            run_old = 'old' * 10 + '11'
            run_cur = 'cur' * 10 + '22'
            res_payload = {
                'last_close_at': (NOW - timedelta(minutes=1)).isoformat(),
                'signals': {'SHORT_DROP': True, 'HIGH_VOLATILITY': False},
                'change_percent': '-2.50',
                'range_percent': '2.60',
            }
            # Prior-run alert (still active=1 in episodes for old run) -> MUST stay HISTORICAL_NOT_CURRENT!
            j.record(run_old, permits.ASSETS[0], res_payload, NOW - timedelta(minutes=10))
            # Current-run alert -> CURRENT_VALID when live_gate_ok=True
            j.record(run_cur, permits.ASSETS[0], res_payload, NOW - timedelta(minutes=2))
            # Current-run outage alert
            j.record_health(run_cur, [{'instrument': permits.ASSETS[1], 'rail': 'ticker', 'reasons': ['BLIND']}], NOW - timedelta(minutes=1))
            j.db.close()

            # 1) Active live gate: current alerts visible under active_alerts, old run ONLY in historical_alerts
            s_live = monitor.read_alert_summary(
                run_cur, NOW, journal_path=jpath, live_gate_ok=True, fast_health=_fast_health('DEGRADED'),
            )
            self.assertEqual(s_live['alerts_status'], 'DATA_OUTAGE')
            self.assertEqual(len(s_live['active_alerts']), 2)
            self.assertTrue(all(a['validity'] == 'CURRENT_VALID' and a['run_id'] == run_cur for a in s_live['active_alerts']))
            self.assertEqual(len(s_live['historical_alerts']), 1)
            self.assertEqual(s_live['historical_alerts'][0]['run_id'], run_old)
            self.assertEqual(s_live['historical_alerts'][0]['validity'], 'HISTORICAL_NOT_CURRENT')
            self.assertEqual(s_live['per_asset_health'][permits.ASSETS[0]], 'FRESH')
            self.assertEqual(s_live['per_asset_health'][permits.ASSETS[1]], 'BLIND')

            # 2) Revoked / expired live gate: active_alerts MUST be EMPTY, all alerts moved to historical_alerts!
            s_revoked = monitor.read_alert_summary(
                run_cur, NOW, journal_path=jpath, live_gate_ok=False, fast_health=_fast_health('BLIND'),
            )
            self.assertEqual(s_revoked['alerts_status'], 'HISTORICAL_ONLY')
            self.assertEqual(s_revoked['active_alerts'], [])
            self.assertEqual(len(s_revoked['historical_alerts']), 3)
            self.assertTrue(all(a['validity'] == 'HISTORICAL_NOT_CURRENT' for a in s_revoked['historical_alerts']))

    def test_native_cpp_live_rest_json_decode_across_seven_cases(self):
        self.assertTrue(DECODE_EXE.is_file(), f'Missing compiled decoder harness {DECODE_EXE}')
        self.assertTrue(NATIVE_EXE.is_file(), f'Missing native exe {NATIVE_EXE}')
        analysis_ok = _sample_analysis('DEGRADED')
        analysis_blk = {'gate_status': 'BLOCKED', 'asof_time': None, 'features': None, 'reason': 'LIVE_WINDOW_CLOSED', 'blocked_track': None}
        tracks_ok = _sample_tracks()
        audit_ok = {
            'run_id': 'a' * 32,
            'evidence_hash': 'b' * 64,
            'source_label': 'OKX 独立授权实采',
            'closed_bars': 912,
            'request_slots': 12,
            'bar_receipts': 6,
        }
        hist_alert = {
            'id': 'h' * 64,
            'run_id': 'c' * 32,
            'kind': 'MARKET_ALERT',
            'instrument': permits.ASSETS[0],
            'condition': 'SHORT_DROP',
            'observed_at': (NOW - timedelta(minutes=20)).isoformat(),
            'evaluated_close_at': (NOW - timedelta(minutes=21)).isoformat(),
            'source': 'OKX_PUBLIC_REST',
            'delivery': 'QUEUED',
            'validity': 'HISTORICAL_NOT_CURRENT',
        }
        cur_alert = dict(hist_alert, id='d' * 64, run_id='a' * 32, validity='CURRENT_VALID')

        cases = []
        # 1. Normal FRESH + active MARKET_ALERT
        cases.append(('fresh_active', 'expect_ok', view.format_view(
            analysis_ok, audit_ok, tracks_ok,
            live_health=_fast_health('FRESH'),
            alert_summary={
                'alerts_status': 'ALERT_ACTIVE',
                'active_alerts': [cur_alert],
                'historical_alerts': [hist_alert],
                'per_asset_health': {permits.ASSETS[0]: 'FRESH', permits.ASSETS[1]: 'FRESH'},
                'alert_source': 'OKX_PUBLIC_REST',
                'checked_at': NOW.isoformat(),
            },
        )))
        # 2. Partial track blindness DEGRADED + DATA_OUTAGE
        cases.append(('degraded_outage', 'expect_ok', view.format_view(
            analysis_ok, audit_ok, tracks_ok,
            live_health=_fast_health('DEGRADED'),
            alert_summary={
                'alerts_status': 'DATA_OUTAGE',
                'active_alerts': [dict(cur_alert, kind='DATA_BLIND', condition='REST_FEED_OUTAGE')],
                'historical_alerts': [],
                'per_asset_health': {permits.ASSETS[0]: 'FRESH', permits.ASSETS[1]: 'BLIND'},
                'alert_source': 'OKX_PUBLIC_REST',
                'checked_at': NOW.isoformat(),
            },
        )))
        # 3. Expired grant + retained historical feed + historical alerts only
        cases.append(('expired_historical', 'expect_ok', view.format_view(
            analysis_blk,
            dict(audit_ok, closed_bars=0, historical_retained=True, historical_as_of=(NOW - timedelta(minutes=20)).isoformat()),
            {},
            live_health=_fast_health('BLIND'),
            alert_summary={
                'alerts_status': 'HISTORICAL_ONLY',
                'active_alerts': [],
                'historical_alerts': [hist_alert],
                'per_asset_health': {permits.ASSETS[0]: 'BLIND', permits.ASSETS[1]: 'BLIND'},
                'alert_source': 'OKX_PUBLIC_REST',
                'checked_at': NOW.isoformat(),
            },
        )))
        # 4. Revoked grant + no active alerts
        cases.append(('revoked_blocked', 'expect_ok', view.format_view(
            dict(analysis_blk, reason='SUSTAINED_OPERATOR_CANCELLED'),
            dict(audit_ok, closed_bars=0),
            {},
            live_health=_fast_health('BLIND'),
            alert_summary={
                'alerts_status': 'HISTORICAL_ONLY',
                'active_alerts': [],
                'historical_alerts': [hist_alert],
                'per_asset_health': {permits.ASSETS[0]: 'BLIND', permits.ASSETS[1]: 'BLIND'},
                'alert_source': 'OKX_PUBLIC_REST',
                'checked_at': NOW.isoformat(),
            },
        )))
        # 5. All tracks BLIND
        cases.append(('all_blind', 'expect_ok', view.format_view(
            analysis_ok, audit_ok, tracks_ok,
            live_health=_fast_health('BLIND'),
            alert_summary={
                'alerts_status': 'MONITORING',
                'active_alerts': [],
                'historical_alerts': [],
                'per_asset_health': {permits.ASSETS[0]: 'BLIND', permits.ASSETS[1]: 'BLIND'},
                'alert_source': 'OKX_PUBLIC_REST',
                'checked_at': NOW.isoformat(),
            },
        )))
        # 6. Tampered safety gate -> MUST fail C++ decode
        tampered = view.format_view(analysis_ok, audit_ok, tracks_ok, live_health=_fast_health('FRESH'))
        tampered['FORMAL_TRADE_PERMISSION'] = 'ALLOW'
        cases.append(('tampered_gate', 'expect_fail', tampered))
        # 7. Corrupt JSON -> MUST fail C++ decode
        cases.append(('corrupt_json', 'expect_fail', '{not valid json'))

        with TemporaryDirectory() as tmp:
            for name, expect, payload in cases:
                p = Path(tmp) / f'{name}.json'
                raw = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
                p.write_text(raw, encoding='utf-8')
                proc = subprocess.run([str(DECODE_EXE), str(p), expect], capture_output=True, text=True, encoding='utf-8', timeout=10)
                self.assertEqual(proc.returncode, 0, f'{name} failed: {proc.stdout}\n{proc.stderr}')
                if name == 'expired_historical':
                    self.assertIn('历史数据保留', proc.stdout)
                    self.assertIn('历史告警（非当前有效）', proc.stdout)
                    self.assertIn('无当前有效告警', proc.stdout)
                if name == 'fresh_active':
                    self.assertIn('[CURRENT]', proc.stdout)
                    self.assertIn('CURRENT_VALID', proc.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
