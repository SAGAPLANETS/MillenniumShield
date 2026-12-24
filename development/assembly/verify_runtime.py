"""Reproducible actual offline server start/HTTP/stop/restart plus Step 02->04 and Step 10-B evidence."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import platform
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from . import adapter
from . import app as assembly_app
from . import historical_regime as hist
from . import market_observation as obs


def capture_step10b_state_transitions(out):
    """Demonstrate V1 data flow on an isolated synthetic session, not in the archived source DB."""
    flow_dir = out / 'step10b_dataflow'
    flow_dir.mkdir(parents=True, exist_ok=False)
    state = adapter.prepare(flow_dir / 'v1_state')
    archive_db = state / 'step10b_observations.sqlite'
    original_archive_sha = hashlib.sha256(archive_db.read_bytes()).hexdigest()

    # The four archived-real frames were already materialized in adapter.prepare().
    # This independently driven five-stage drill is wholly SYNTHETIC_REPLAY.
    session_db = flow_dir / 'synthetic_observation_session.sqlite'
    session = obs.Step10BObservationSession(
        session_db, mode='SYNTHETIC_REPLAY',
        provenance_category='SYNTHETIC_DRILL', initialize=True,
    )
    t_rx = obs.wss.when('2026-11-21T06:47:00.306+00:00')
    stages = []

    def record_stage(name, now_dt):
        snap = adapter.snapshot(state, as_of=now_dt.isoformat(), active_session=session)
        page_html = assembly_app.render(snap)
        snap_bytes = (json.dumps(snap, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        html_bytes = page_html.encode('utf-8')
        (flow_dir / f'{name}.status.json').write_bytes(snap_bytes)
        (flow_dir / f'{name}.page.html').write_bytes(html_bytes)
        layer = snap['modules']['market_observation']
        synthetic = layer['synthetic_drill']
        drill = synthetic['database']
        archived = layer['archived_observation']
        assert synthetic['source_type'] == 'SYNTHETIC_REPLAY'
        assert drill['source_type'] in (None, 'SYNTHETIC_REPLAY')
        assert all(r['source_type'] == 'SYNTHETIC_REPLAY' for r in drill['receipts'])
        assert all(r['source_type'] == 'RESEARCH_IMPORT_UNVERIFIED' for r in archived['receipts'])
        assert archived['total_snapshots'] == 4
        assert archived['current_health_state'] == 'BLIND'
        assert hashlib.sha256(archive_db.read_bytes()).hexdigest() == original_archive_sha
        stages.append(dict(
            stage=name, as_of=snap['as_of'],
            source_type=synthetic['source_type'],
            provenance_category=synthetic['provenance_category'],
            connected=drill['connected'],
            current_health_state=drill['current_health_state'],
            current_tracks=drill['current_tracks'],
            total_raw_receipts=drill['total_raw_receipts'],
            total_snapshots=drill['total_snapshots'],
            streams=drill['streams'],
            archived_source_type=archived['source_type'],
            archived_snapshots=archived['total_snapshots'],
            w6_s1_projection=layer['w6_s1_projection'],
            status_json_sha256=hashlib.sha256(snap_bytes).hexdigest(),
            page_html_sha256=hashlib.sha256(html_bytes).hexdigest(),
        ))

    session.start_session(connected=False, at=t_rx, monotonic=0.0)
    record_stage('01_initial_blind', t_rx)
    assert stages[-1]['current_health_state'] == 'BLIND'
    assert stages[-1]['total_snapshots'] == 0

    session.sink.reset(connected=True)
    session.ingest_all_acks(received=t_rx, monotonic=1.0)
    initial = {
        ('BTC-USDT-SWAP', 'trades'): ('58100.5', 'SYN-1001'),
        ('BTC-USDT-SWAP', 'mark-price'): ('58095.2', 'SYN-1001'),
        ('ETH-USDT-SWAP', 'trades'): ('1680.25', 'SYN-1002'),
        ('ETH-USDT-SWAP', 'mark-price'): ('1679.90', 'SYN-1002'),
    }
    ts0_ms = int(t_rx.timestamp() * 1000)
    for (inst_id, ch), (px, tid) in sorted(initial.items()):
        raw = obs.data_frame(inst_id, ch, price=px, ts_ms=ts0_ms, trade_id=tid)
        session.ingest_raw(raw, received=t_rx, monotonic=1.0)
    session.checkpoint(now=t_rx, monotonic=1.0, label='SYNTHETIC_4_STREAM_FRESH')
    record_stage('02_ingested_synthetic_four_streams_fresh', t_rx)
    assert stages[-1]['current_health_state'] == 'FRESH'
    assert stages[-1]['total_snapshots'] == 4
    assert stages[-1]['streams']['BTC-USDT-SWAP']['TRADE'] == '58100.5'
    assert stages[-1]['streams']['ETH-USDT-SWAP']['MARK'] == '1679.90'

    t_upd = t_rx + timedelta(seconds=10)
    ts_upd_ms = int(t_upd.timestamp() * 1000)
    updated = {
        ('BTC-USDT-SWAP', 'trades'): ('58250.0', 'SYN-1003'),
        ('BTC-USDT-SWAP', 'mark-price'): ('58240.8', 'SYN-1003'),
        ('ETH-USDT-SWAP', 'trades'): ('1695.50', 'SYN-1004'),
        ('ETH-USDT-SWAP', 'mark-price'): ('1694.80', 'SYN-1004'),
    }
    for (inst_id, ch), (px, tid) in sorted(updated.items()):
        raw = obs.data_frame(inst_id, ch, price=px, ts_ms=ts_upd_ms, trade_id=tid)
        session.ingest_raw(raw, received=t_upd, monotonic=11.0)
    session.checkpoint(now=t_upd, monotonic=11.0, label='SYNTHETIC_PRICE_UPDATED_FRESH')
    record_stage('03_synthetic_price_updated_fresh', t_upd)
    assert stages[-1]['current_health_state'] == 'FRESH'
    assert stages[-1]['total_snapshots'] == 8
    assert stages[-1]['streams']['BTC-USDT-SWAP']['TRADE'] == '58250.0'
    assert stages[-1]['streams']['ETH-USDT-SWAP']['MARK'] == '1694.80'

    t_exp = t_upd + timedelta(seconds=121)
    session.checkpoint(now=t_exp, monotonic=132.0, label='SYNTHETIC_TTL_EXPIRED_BLIND')
    record_stage('04_ttl_expired_blind', t_exp)
    assert stages[-1]['current_health_state'] == 'BLIND'

    t_disc = t_exp + timedelta(seconds=1)
    session.disconnect(now=t_disc, monotonic=133.0, label='SYNTHETIC_DISCONNECTED_BLIND')
    record_stage('05_disconnected_blind', t_disc)
    assert stages[-1]['current_health_state'] == 'BLIND'
    assert not stages[-1]['connected']

    # Store independent SQL evidence of both populations and their immutable origin tags.
    checks = {}
    for label, db_path in [('archive', archive_db), ('synthetic', session_db)]:
        db = obs.bus.Bus(db_path)
        with db.read() as r:
            sources = [dict(row) for row in r.execute(
                "SELECT source_type, COUNT(*) AS count FROM raw_payloads WHERE source='OKX' GROUP BY source_type")]
            snapshots = [dict(row) for row in r.execute(
                "SELECT source_type, COUNT(*) AS count FROM market_snapshots GROUP BY source_type")]
        checks[label] = dict(database=db_path.name, receipt_sources=sources,
                             snapshot_sources=snapshots, sha256=hashlib.sha256(db_path.read_bytes()).hexdigest())
    assert {x['source_type'] for x in checks['archive']['snapshot_sources']} == {'RESEARCH_IMPORT_UNVERIFIED'}
    assert {x['source_type'] for x in checks['synthetic']['snapshot_sources']} == {'SYNTHETIC_REPLAY'}
    assert checks['archive']['snapshot_sources'][0]['count'] == 4
    assert checks['synthetic']['snapshot_sources'][0]['count'] == 8
    assert checks['archive']['sha256'] == original_archive_sha
    (flow_dir / 'source-separation-sql-evidence.json').write_text(
        json.dumps(checks, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    summary = dict(schema='STEP10B_V1_SYNTHETIC_DATAFLOW_VERIFICATION_V2',
        gateway='development/step10/ws_connector.py',
        stages=stages, provenance_separation=checks, market_requests=0, **adapter.SAFETY)
    (flow_dir / 'dataflow-summary.json').write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return summary


def capture_step02_to_step04_evidence(out):
    """Capture complete Step 02 -> Step 04 coverage, continuity, receipt audit, and regime evidence."""
    s04_dir = out / 'step02_to_step04_evidence'
    s04_dir.mkdir(parents=True, exist_ok=False)
    state = adapter.prepare(s04_dir / 'v1_state')
    snap = adapter.snapshot(state, as_of='2026-11-23T10:30:00+00:00')
    page_html = assembly_app.render(snap)
    snap_bytes = (json.dumps(snap, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    html_bytes = page_html.encode('utf-8')
    (s04_dir / 'real_archive_step02_04.status.json').write_bytes(snap_bytes)
    (s04_dir / 'real_archive_step02_04.page.html').write_bytes(html_bytes)

    m = snap['modules']['market']
    assert m['total_bars'] == 594
    assert m['originally_stored_total_bars'] == 18
    assert m['recovered_from_raw_receipts_total_bars'] == 594
    assert m['excluded_unclosed_total_bars'] == 6
    assert m['required_bars_per_track'] == 152
    assert m['missing_bars_per_track'] == 53
    assert m['total_missing_bars_6_tracks'] == 318
    assert m['archive_regime']['gate_status'] == 'BLOCKED'
    assert m['archive_regime']['reason'] == 'BLOCKED_BAR_GAP_DETECTED'
    assert m['archive_regime']['state_id'] is None
    assert m['current_regime']['gate_status'] == 'BLOCKED'
    assert m['current_regime']['reason'] == 'BLOCKED_BAR_SOURCE_MISSING'
    assert m['sidecar_written'] is False
    assert m['unauthorized_requests_needed_count'] == 6
    assert m['network_requests_executed'] == 0

    evidence = dict(
        schema='STEP02_TO_STEP04_HISTORICAL_COVERAGE_AND_REGIME_EVIDENCE_V1',
        replay_marker=m['replay_marker'],
        data_timestamp_utc=m['data_timestamp_utc'],
        evaluation_wall_clock_utc=m['evaluation_wall_clock_utc'],
        realtime_status=m['realtime_status'],
        original_archive_sha256=m['original_archive_sha256'],
        original_database_sha256=m['original_database_sha256'],
        research_database_sha256=m['research_database_sha256'],
        step04_adapter_sha256=m['step04_adapter_sha256'],
        w3_regime_sha256=m['w3_regime_sha256'],
        saved_sources_inventory=m['saved_sources_inventory'],
        coverage_summary=dict(
            originally_stored_total_bars=m['originally_stored_total_bars'],
            recovered_from_raw_receipts_total_bars=m['recovered_from_raw_receipts_total_bars'],
            excluded_unclosed_total_bars=m['excluded_unclosed_total_bars'],
            required_bars_per_track=m['required_bars_per_track'],
            required_total_bars_6_tracks=m['required_total_bars_6_tracks'],
            missing_bars_per_track=m['missing_bars_per_track'],
            total_missing_bars_6_tracks=m['total_missing_bars_6_tracks'],
        ),
        tracks=[{k: v for k, v in t.items() if k not in ('closes', 'times')} for t in m['tracks']],
        step04_evaluation=dict(
            archive_anchor_evaluation=m['archive_regime'],
            current_time_evaluation=m['current_regime'],
            sidecar_written=m['sidecar_written'],
        ),
        unauthorized_backfill_requests=m['unauthorized_backfill_requests'],
        network_requests_executed=m['network_requests_executed'],
        step05_forecast_status=snap['modules']['forecast']['status'],
        step05_real_vintage_count=snap['modules']['forecast']['real_vintage_count'],
        real_direction_decision=snap['modules']['real_direction']['decision'],
        status_json_sha256=hashlib.sha256(snap_bytes).hexdigest(),
        page_html_sha256=hashlib.sha256(html_bytes).hexdigest(),
        **adapter.SAFETY,
    )
    (s04_dir / 'step02_to_step04_summary.json').write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )
    return evidence


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args();out=args.out.absolute();out.mkdir(parents=True,exist_ok=False)
    (out/'environment.json').write_text(json.dumps(dict(python=sys.version,sqlite=sqlite3.sqlite_version,
       platform=platform.platform(),windows_native='NOT_RUN' if os.name!='nt' else 'LOCAL_EXECUTION',
       market_requests=0,notification_posts=0,**adapter.SAFETY),indent=2)+'\n')
    results=[]
    for cycle in (1,2):
        stdout=(out/f'cycle{cycle}.stdout').open('w');stderr=(out/f'cycle{cycle}.stderr').open('w')
        command=[sys.executable,'-m','development.assembly.app','--port','0','--state-root',str(out/'runs')]
        proc=subprocess.Popen(command,cwd=adapter.ROOT,stdout=stdout,stderr=stderr)
        try:
            first=None
            for _ in range(150):
                lines=(out/f'cycle{cycle}.stdout').read_text().splitlines()
                if lines:first=json.loads(lines[0]);break
                if proc.poll() is not None:raise RuntimeError('SERVER_EXIT_BEFORE_LISTEN')
                time.sleep(.1)
            if first is None:raise RuntimeError('START_TIMEOUT')
            url=first['url']
            for label,path in [('status','/api/status'),('page','/'),('long','/api/status?case=LONG&target=1880'),('short','/api/status?case=SHORT&target=1880'),('neutral','/api/status?case=NEUTRAL&target=1750')]:
                with urllib.request.urlopen(url+path,timeout=15) as response:
                    raw=response.read();(out/f'cycle{cycle}.{label}').write_bytes(raw)
                    results.append(dict(cycle=cycle,label=label,http_status=response.status,bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest()))
                    assert response.status==200
            data=json.loads((out/f'cycle{cycle}.status').read_bytes())
            assert data['modules']['market']['total_bars']==594
            assert data['modules']['market']['missing_bars_per_track']==53
            assert data['modules']['market']['total_missing_bars_6_tracks']==318
            assert data['modules']['market']['unauthorized_requests_needed_count']==6
            assert data['FORMAL_TRADE_PERMISSION']=='DENY'
            assert data['modules']['forecast']['real_vintage_count']==0
            obs_mod=data['modules']['market_observation']
            assert obs_mod['live_observation']['status']=='BLOCKED_LIVE_NOT_AUTHORIZED_OFFLINE'
            assert obs_mod['archived_observation']['four_streams_populated'] is True
            assert obs_mod['archived_observation']['reception_time_health_state']=='FRESH'
            assert obs_mod['archived_observation']['current_health_state']=='BLIND'
            assert obs_mod['synthetic_drill']['database']['four_streams_populated'] is True
        finally:
            proc.send_signal(signal.SIGINT)
            exitcode=proc.wait(timeout=10)
            stdout.close();stderr.close()
            (out/f'cycle{cycle}.exit').write_text(str(exitcode)+'\n')
            results.append(dict(cycle=cycle,command=command,exitcode=exitcode))
        if exitcode!=0:raise RuntimeError('NONZERO_EXIT')
    dataflow=capture_step10b_state_transitions(out)
    step02_04=capture_step02_to_step04_evidence(out)
    (out/'http-results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(dict(status='ACTUAL_LOCALHOST_START_HTTP_STOP_RESTART_STEP02_04_AND_STEP10B_PASS',
                          cycles=2,http_requests=10,step10b_stages=len(dataflow['stages']),
                          step02_04_total_bars=step02_04['coverage_summary']['recovered_from_raw_receipts_total_bars'],
                          step02_04_missing_bars=step02_04['coverage_summary']['total_missing_bars_6_tracks'],
                          market_requests=0,**adapter.SAFETY)))


if __name__=='__main__':main()
