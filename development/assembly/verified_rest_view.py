"""Expose one independently verified real Step02–04 capture to the native viewer."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

from . import rest_analysis_feed as feed
from ..collectors import rest_live_permit as live
from ..collectors.rest_step04_handoff import ensure_market_timezone
from ..step10 import rest_alert_monitor as alert_monitor


REPO = Path(__file__).resolve().parents[2]
WORKSPACE = REPO.parent
OUT = WORKSPACE/'MS_RUN_LIVE_REFRESH_20261201'
RUN = WORKSPACE/'REST_TRIAL_RUNS'/'step02-step04-18get-20261201'
REVIEW = WORKSPACE/'MS_REST_SHORT_HANDOFF_20261201'/'verification.json'
MANIFEST_SHA = '8973250a645a68d7004d7a47a26c369b1078d37903786467c892964c9a567d17'
REVIEW_SHA = '3dec197f2e4acabb7fe7b86b54e993b1e82166b68325ea213598bd804809f3fa'
SAFETY = dict(AUTHORIZATION='AUTH_EXHAUSTED', NEW_GETS=0, PIT_VALID=0,
              STEP05_REAL_FORECAST='ABSTAIN', STEP06_REAL_ROUTE='WAIT',
              FORMAL_TRADE_PERMISSION='DENY', AUTO_TRADE='PROHIBITED')


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def compute_regime_v2_summary(db_path, as_of_iso):
    """Best-effort read-only P2 orthogonal regime (R1..R4 x BULL/BEAR/NEUTRAL) for Step 12."""
    from ..bus import schema as bus
    from ..regime import regime_math_v2 as rm2

    if not db_path or not Path(db_path).is_file() or not as_of_iso:
        return {}
    out = {}
    try:
        market_bus = bus.Bus(Path(db_path))
        with market_bus.read() as rd:
            rows = bus.as_of(rd, 'market_bars', as_of_iso, closed_only=True)
        for inst in ('BTC-USDT-SWAP', 'ETH-USDT-SWAP'):
            bars = sorted(
                [r for r in rows if r['instrument'] == inst and r['interval'] == '1H' and r['price_basis'] == 'TRADE'],
                key=lambda r: r['close_at'],
            )
            closes = [float(r['close']) for r in bars]
            if len(closes) >= 40:
                reg = rm2.analyze_regime_v2(closes)
                out[inst] = dict(
                    regime_code=reg['regime_code'],
                    trend_direction=reg['trend_direction'],
                    orthogonal_state=reg['orthogonal_state'],
                    ou_stationary=reg['features']['ou'].get('stationarity_supported'),
                    vr=reg['features']['variance_ratio'].get('vr'),
                )
    except (ValueError, KeyError, OSError, sqlite3.Error):
        return {}
    return out


def compute_step03_calendar_advisory(as_of_iso):
    """Best-effort zero-network Layer-1 public macro calendar advisory for Step 12."""
    from ..collectors import step03_public_calendar as s3cal

    if not as_of_iso:
        return None
    try:
        rep = s3cal.evaluate_default_calendar_window(as_of_iso)
        return dict(
            risk_window_state=rep['risk_window_state'],
            active_count=len(rep['active_events']),
            next_event=rep.get('next_scheduled_event'),
            blocks_track_a=False,
        )
    except (ValueError, KeyError, TypeError):
        return None


def format_view(analysis, audit, tracks, *, live_health=None, alert_summary=None, regime_v2=None, calendar_advisory=None):
    features = analysis.get('features') or {}
    last_close = min((row['last_close_at'] for name,row in features.items()
                     if name.endswith('|1H')), default=None)
    per_period_last_close = {}
    for period in ('1H', '4H', '1D'):
        closes = [row['last_close_at'] for name, row in features.items()
                  if name.endswith('|' + period) and row.get('last_close_at')]
        if closes:
            per_period_last_close[period] = min(closes)
    scope = 'LIVE_REST' if live_health is not None else 'SEALED_REST'
    if alert_summary is not None:
        risk = dict(
            equity_status='BLOCKED',
            alerts_status=alert_summary['alerts_status'],
            active_alerts=list(alert_summary['active_alerts']),
            historical_alerts=list(alert_summary['historical_alerts']),
            per_asset_health=dict(alert_summary['per_asset_health']),
            alert_source=alert_summary['alert_source'],
            alert_checked_at=alert_summary['checked_at'],
        )
    else:
        risk = dict(equity_status='BLOCKED', alerts_status='NOT_RUN')
    return dict(schema='MILLENNIUMSHIELD_STEP12_READ_ONLY_V1', scope=scope, **SAFETY,
                market=dict(status=analysis['gate_status'], as_of=analysis['asof_time'], tracks=tracks,
                            macro_status=(analysis.get('macro') or {}).get('status'),
                            macro_gate_mode=analysis.get('macro_gate_mode', 'REQUIRED'),
                            last_close_at=last_close,
                            per_period_last_close=per_period_last_close,
                            reason=analysis.get('reason'),
                            blocked_track=analysis.get('blocked_track'),
                            fast_state=(live_health or {}).get('state','BLIND'),
                            fast_tracks=(live_health or {}).get('tracks',{}),
                            fresh_tracks=(live_health or {}).get('fresh_tracks',[]),
                            blind_tracks=(live_health or {}).get('blind_tracks',[]),
                            fast_reason=(live_health or {}).get('reason'),
                            regime_v2=regime_v2 or {},
                            step03_calendar_advisory=calendar_advisory),
                grid=dict(forecast=SAFETY['STEP05_REAL_FORECAST'], route=SAFETY['STEP06_REAL_ROUTE']),
                risk=risk, audit=audit)


def capture_view(run):
    require(run.resolve()==RUN.resolve(), 'RUN_HAS_NO_INDEPENDENT_REVIEW')
    manifest = run/'SHA256SUMS.txt'
    require(digest(REVIEW)==REVIEW_SHA and digest(manifest)==MANIFEST_SHA, 'REVIEW_PIN_MISMATCH')
    audit = load(REVIEW)
    files = {}
    for line in manifest.read_text(encoding='utf-8').splitlines():
        pin, name = line.split('  ', 1)
        path = (run/name).resolve()
        require(path.is_relative_to(run.resolve()) and digest(path)==pin, 'CAPTURE_ARTIFACT_MISMATCH:'+name)
        files[name] = path
    result = load(files['result.json'])
    require(all(result.get(key)==value for key,value in SAFETY.items()), 'CAPTURE_SAFETY_MISMATCH')
    require(result['run_id']==audit['run_id']
            and result['handoff_verdict']==audit['verdict']=='STEP02_STEP04_HANDOFF_PASS',
            'CAPTURE_RUN_ID_MISMATCH')
    entry, = [item for item in result['step04_analysis'] if item['state_id']==audit['analysis_state_id']]
    report = load(files[entry['path']])
    analysis = report['step04']
    require(report['run_id']==audit['run_id'] and analysis['state_id']==audit['analysis_state_id']
            and analysis['feature_sha256']==audit['features_sha256']
            and analysis['asof_time']==audit['analysis_asof'] and analysis['gate_status']==audit['analysis_gate'],
            'CAPTURE_ANALYSIS_IDENTITY_MISMATCH')
    for key in ('PIT_VALID','FORMAL_TRADE_PERMISSION','AUTO_TRADE'):
        require(analysis[key]==SAFETY[key], 'CAPTURE_ANALYSIS_SAFETY_MISMATCH')
    tracks = {}
    for track, row in analysis['features'].items():
        classification = row.get('classification', {})
        require(row['window_bars']==audit['tracks'][track]['bars'], 'CAPTURE_TRACK_MISMATCH:'+track)
        tracks[track] = dict(bars=row['window_bars'], classification=classification.get('code'))
    require(len(tracks)==6 and set(tracks)==set(audit['tracks'])
            and sum(row['bars'] for row in tracks.values())==audit['closed_bars'], 'CAPTURE_TRACK_COUNT_MISMATCH')
    return format_view(analysis, dict(run_id=audit['run_id'], evidence_hash=analysis['state_id'],
                       source_label='OKX 真实封存回包', successful_gets=audit['public_gets'],
                       closed_bars=audit['closed_bars']), tracks)


def fast_health(ledger, status, *, gate=None):
    from ..collectors import crypto_collector as crypto, rest_clock

    keys = [asset+'|'+kind for asset in live.ASSETS for kind in ('TRADE','MARK','OI')]
    gate = gate if gate is not None else ledger.live_gate_status()
    health = dict(state='BLIND', tracks={key:dict(state='BLIND',last_success_at=None) for key in keys},
                  fresh_tracks=[], blind_tracks=list(keys), reason=gate.get('reason'))
    if not gate['ok'] or status['closed_reason'] is not None or status['collector'] is None:
        return health
    if ledger.run_scope == 'candles-only':
        return health
    sample = rest_clock.capture()
    try:
        if ledger.run_scope != live.tracks.SUSTAINED:
            ledger.window(sample, status['anchor'])
        else:
            ledger.window(sample)
        now = live.utc(sample['utc'])
        db = live.safe_child(ledger.run,'step02.sqlite')
        tracks = crypto.status(crypto.bus.Bus(db),now)
    except (ValueError,OSError,sqlite3.Error):
        health['reason'] = 'FAST_HEALTH_DB_OR_CLOCK_ERROR'
        return health
    fresh = []
    blind = []
    for key in keys:
        row = tracks[key]
        is_fresh = (row['source_type']==crypto.REAL and row['last_success_at'] is not None and row['state']=='FRESH')
        if row['source_type']==crypto.REAL and row['last_success_at'] is not None:
            health['tracks'][key] = dict(state='FRESH' if is_fresh else 'BLIND',
                                        last_success_at=row['last_success_at'])
        if is_fresh:
            fresh.append(key)
        else:
            blind.append(key)
    health['fresh_tracks'] = fresh
    health['blind_tracks'] = blind
    # Approved D2-A semantics: all tracks FRESH -> FRESH, partial -> DEGRADED, none -> BLIND.
    if len(fresh) == len(keys):
        health['state'] = 'FRESH'
        health['reason'] = None
    elif fresh:
        health['state'] = 'DEGRADED'
        health['reason'] = 'PARTIAL_FAST_TRACKS_BLIND'
    else:
        health['state'] = 'BLIND'
        health['reason'] = 'ALL_FAST_TRACKS_BLIND'
    return health


def require_fast_tracks(health, required_tracks):
    """Fail-closed helper: downstream consumers requiring specific tracks still block under DEGRADED."""
    tracks_map = (health or {}).get('tracks') or {}
    missing = [t for t in required_tracks if (tracks_map.get(t) or {}).get('state') != 'FRESH']
    if missing:
        raise ValueError('BLOCKED_MISSING_REQUIRED_TRACKS:' + ','.join(sorted(missing)))
    return True


def _safe_historical_meta(directory):
    try:
        retained = feed.latest_historical(directory)
    except (ValueError, OSError, sqlite3.Error, json.JSONDecodeError):
        return None
    if not retained:
        return None
    item, analysis = retained
    return dict(historical_retained=True,
                historical_state_id=analysis.get('state_id') or item.get('sha256'),
                historical_as_of=analysis.get('asof_time'),
                historical_gate=analysis.get('gate_status'))


def current_view(directory, *, live_mode=False, alert_journal_path=None):
    ensure_market_timezone()
    if live_mode:
        require(directory.resolve().parent==live.FEEDS.resolve(), 'LIVE_VIEW_PATH_REQUIRED')
        now_utc = datetime.now(timezone.utc)
        try:
            ledger = live.Ledger(directory.name)
            state = ledger.status()
            gate = ledger.live_gate_status(now=now_utc)
        except (ValueError, OSError, sqlite3.Error, json.JSONDecodeError) as exc:
            err_health = dict(state='BLIND', tracks={}, fresh_tracks=[], blind_tracks=[], reason=str(exc))
            err_alerts = alert_monitor.read_alert_summary(
                directory.name, now_utc, journal_path=alert_journal_path, live_gate_ok=False, fast_health=err_health,
            )
            return format_view(dict(gate_status='BLOCKED', features=None, asof_time=None,
                                    reason='LIVE_STATE_UNREADABLE:'+str(exc)),
                               dict(run_id=directory.name, evidence_hash='0'*64, closed_bars=0,
                                    source_label='OKX 实时门禁异常（安全阻断）', request_slots=0),
                               {}, live_health=err_health, alert_summary=err_alerts)
        candles_only = ledger.run_scope=='candles-only'
        health = fast_health(ledger, state, gate=gate)
        alert_summary = alert_monitor.read_alert_summary(
            directory.name, now_utc, journal_path=alert_journal_path, live_gate_ok=gate['ok'], fast_health=health,
        )
        if not gate['ok']:
            hist = _safe_historical_meta(directory)
            audit = dict(run_id=ledger.id, evidence_hash=ledger.grant_sha, closed_bars=0,
                         source_label=('历史数据保留 · 当前实时门禁阻断' if hist else
                                       ('OKX 只读 K 线 · 实时门禁阻断' if candles_only else 'OKX 实采许可 · 实时门禁阻断')),
                         request_slots=state['spent'], clock_epoch=gate.get('clock_epoch'),
                         preflight_expires_at=gate.get('preflight_expires_at'))
            if hist:
                audit.update(hist)
            return format_view(dict(gate_status='BLOCKED', features=None, asof_time=None, reason=gate['reason']),
                               audit, {}, live_health=health, alert_summary=alert_summary)
        try:
            captured = feed.latest(directory)
        except (ValueError, OSError, sqlite3.Error, json.JSONDecodeError) as exc:
            err_health = dict(state='BLIND', tracks={}, fresh_tracks=[], blind_tracks=[], reason=str(exc))
            err_alerts = alert_monitor.read_alert_summary(
                directory.name, now_utc, journal_path=alert_journal_path, live_gate_ok=False, fast_health=err_health,
            )
            return format_view(dict(gate_status='BLOCKED', features=None, asof_time=None,
                                    reason='LIVE_FEED_UNREADABLE:'+str(exc)),
                               dict(run_id=ledger.id, evidence_hash=ledger.grant_sha, closed_bars=0,
                                    source_label='OKX 实时快照异常（安全阻断）', request_slots=state['spent']),
                               {}, live_health=err_health, alert_summary=err_alerts)
        if captured is None:
            reason = state['closed_reason'] or 'WAITING_STEP04'
            return format_view(dict(gate_status='BLOCKED', features=None, asof_time=None, reason=reason),
                               dict(run_id=ledger.id, evidence_hash=ledger.grant_sha, closed_bars=0,
                                    source_label='OKX 只读 K 线 · 等待已验证分析' if candles_only else 'OKX 实采许可 · 等待已验证分析',
                                    request_slots=state['spent'], clock_epoch=gate.get('clock_epoch'),
                                    preflight_expires_at=gate.get('preflight_expires_at')),
                               {}, live_health=health, alert_summary=alert_summary)
    else:
        captured = None
        alert_summary = None
    if directory.resolve().parent!=feed.FEED_ROOT.resolve():
        if not live_mode:
            return capture_view(directory)
    elif not live_mode:
        captured = feed.latest(directory)
    if captured is None:
        require(directory.resolve()==feed.LIVE_FEED.resolve(), 'NO_VERIFIED_PUBLICATION_YET')
        return capture_view(RUN)
    item, analysis = captured
    tracks = {track:dict(bars=row['window_bars'],classification=row.get('classification',{}).get('code'))
              for track,row in (analysis['features'] or {}).items()}
    audit = dict(run_id=item['run_id'], evidence_hash=analysis.get('state_id') or item['sha256'],
                 source_label='封存真实行情联调' if item['source']=='SEALED_REPLAY' else '采集器发布的已分析快照',
                 source_as_of=datetime.fromisoformat(analysis['asof_time']).astimezone(timezone.utc).isoformat(),
                 state_saved=analysis.get('state_id') is not None, closed_bars=sum(x['bars'] for x in tracks.values()),
                 bar_receipts=analysis.get('capture_bar_receipts_verified'),
                 trigger=item.get('trigger'))
    regime_v2 = None
    calendar_advisory = compute_step03_calendar_advisory(analysis.get('asof_time'))
    if live_mode:
        audit['request_slots'] = state['spent']
        audit['clock_epoch'] = gate.get('clock_epoch')
        audit['preflight_expires_at'] = gate.get('preflight_expires_at')
        audit['source_label'] = 'OKX 只读 K 线实采' if candles_only else 'OKX 独立授权实采'
        regime_v2 = compute_regime_v2_summary(ledger.run / 'step02.sqlite', analysis.get('asof_time'))
    return format_view(analysis,audit,tracks,live_health=health if live_mode else None,
                       alert_summary=alert_summary if live_mode else None,
                       regime_v2=regime_v2, calendar_advisory=calendar_advisory)


def forbid_network(event, _):
    if event in ('socket.connect','socket.sendto','socket.getaddrinfo','socket.gethostbyname',
                 'socket.gethostbyaddr','socket.getnameinfo'):
        raise PermissionError('VERIFIED_CAPTURE_VIEW_OFFLINE_ONLY')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--run-dir', type=Path)
    mode.add_argument('--live-dir', type=Path)
    mode.add_argument('--launch', action='store_true')
    args = parser.parse_args()
    sys.addaudithook(forbid_network)
    view = current_view(args.live_dir or args.run_dir or feed.LIVE_FEED, live_mode=args.live_dir is not None)
    if args.run_dir or args.live_dir:
        print(json.dumps(view,ensure_ascii=False,allow_nan=False))
        return 0
    executable = OUT/'bin'/'MillenniumShieldCommandCenter.exe'
    require(digest(executable)==(OUT/'dashboard-exe.sha256').read_text(encoding='ascii').strip(),
            'DASHBOARD_EXE_HASH_MISMATCH')
    arguments = [str(executable),'--repo',str(REPO),'--python',sys.executable,
                 '--state',str(feed.LIVE_FEED),'--sealed-rest']
    check = subprocess.run([*arguments,'--check-state'],cwd=REPO,timeout=20)
    require(check.returncode==0, 'NATIVE_CAPTURE_PREFLIGHT_FAILED:'+str(check.returncode))
    with subprocess.Popen(arguments,cwd=REPO) as process:
        print(f'Native dashboard PID: {process.pid}',flush=True)
        return process.wait()


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except (ValueError, KeyError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        print('START_FAILED',str(exc),file=sys.stderr)
        raise SystemExit(2)
