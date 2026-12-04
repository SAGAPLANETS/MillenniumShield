"""Real loopback HTTP integration; archived evidence, Step 02->04 coverage/regime, Step 10-B observations, and explicit toy inputs."""
import copy
import email.utils
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
import math
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import HTTPServer
from unittest.mock import patch

from . import adapter, app
from . import historical_regime as hist
from . import market_observation as obs


class AssemblyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.state=adapter.prepare(Path(cls.tmp.name)/'research')
        cls.server=HTTPServer(('127.0.0.1',0),app.handler(cls.state))
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True)
        cls.thread.start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.thread.join();cls.server.server_close();cls.tmp.cleanup()
    def request(self,path='/',method='GET',host=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=15)
        conn.request(method,path,headers={} if host is None else {'Host':host})
        response=conn.getresponse();status=response.status;body=response.read();conn.close()
        return status,body
    def data(self,path='/api/status'):
        status,body=self.request(path);self.assertEqual(status,200);return json.loads(body)
    def test_01_original_w6_render_is_called(self):
        with patch.object(app.w6,'render',wraps=app.w6.render) as called:
            status,body=self.request();self.assertEqual(status,200);called.assert_called_once()
            self.assertIn('SYNTHETIC_TEST_ONLY'.encode(),body)
            self.assertIn('千禧年之盾'.encode(),body)
    def test_02_six_real_archive_tracks(self):
        m=self.data()['modules']['market']
        self.assertEqual(m['total_bars'],594);self.assertEqual(len(m['tracks']),6)
        self.assertTrue(all(t['count']==99 for t in m['tracks']))
        self.assertTrue(all(t['price_basis']=='TRADE' for t in m['tracks']))
        self.assertTrue(all(t['first_published_at'] is None for t in m['tracks']))
    def test_03_regime_not_bypassed(self):
        m=self.data()['modules']['market']
        self.assertEqual(m['archive_regime']['reason'],'BLOCKED_BAR_GAP_DETECTED')
        self.assertIsNone(m['archive_regime']['features'])
        self.assertNotEqual(m['current_regime']['gate_status'],'READY')
    def test_04_nine_horizons_and_no_real_issue(self):
        d=self.data();f=d['modules']['forecast']
        self.assertEqual(len(f['rows']),18);self.assertEqual(f['real_vintage_count'],0)
        self.assertTrue(all(r['status']=='ABSTAIN' and r['probabilities'] is None for r in f['rows']))
        self.assertEqual(d['modules']['real_direction']['decision'],'WAIT')
    def test_05_full_existing_five_actions(self):
        d=self.data()['modules']['scenario']
        self.assertEqual(d['status'],'SYNTHETIC_TEST_ONLY')
        self.assertEqual(set(d['five_actions']['actions']),{'CONTINUE','STOP_ADD','REDUCE','EXIT_NOW','EXIT_REARM'})
        self.assertEqual(d['five_actions']['actions']['EXIT_REARM']['status'],'BLOCKED_UNVERIFIED_REARM')
        self.assertFalse(d['five_actions']['executable'])
    def test_06_long_short_interaction_and_independent_queries(self):
        a=self.data('/api/status?case=LONG&target=1880')['modules']['scenario']
        b=self.data('/api/status?case=SHORT&target=1880')['modules']['scenario']
        c=self.data('/api/status?case=LONG&target=1880')['modules']['scenario']
        self.assertEqual(a,c);self.assertNotEqual(a['input_sha256'],b['input_sha256'])
        self.assertEqual(a['direction']['decision'],'LONG_GRID')
        self.assertEqual(b['direction']['decision'],'SHORT_GRID')
        self.assertEqual(a['equity']['marked_equity'],a['five_actions']['actions']['CONTINUE']['marked_equity'])
    def test_07_neutral_and_range_candidate(self):
        d=self.data('/api/status?case=NEUTRAL&target=1750')['modules']['scenario']
        self.assertEqual(d['direction']['decision'],'NEUTRAL_GRID')
        self.assertFalse(d['range']['executable'])
    def test_08_bad_input(self):
        for query in ('case=REAL','target=nan','target=-2','target=100001','case=LONG&case=SHORT','source=LIVE'):
            with self.subTest(query=query):self.assertEqual(self.request('/api/status?'+query)[0],400)
    def test_09_host_and_methods(self):
        self.assertEqual(self.request(host='evil.example')[0],403)
        for method in ('POST','PUT','DELETE','PATCH'):
            with self.subTest(method=method):self.assertEqual(self.request('/api/status',method)[0],405)
        self.assertEqual(self.request('/../inputs/step02-original.zip')[0],404)
    def test_10_safety_and_no_notifications(self):
        d=self.data()
        self.assertEqual(d['PIT_VALID'],0);self.assertEqual(d['FORMAL_TRADE_PERMISSION'],'DENY')
        self.assertEqual(d['AUTO_TRADE'],'PROHIBITED');self.assertEqual(d['real_account'],'NONE')
        s=d['modules']['sentinel'];self.assertEqual(s['delivery'],'NOT_SENT')
        self.assertEqual(s['real_health'],'BLIND_NO_LIVE_INPUT');self.assertTrue(s['alerts'])
    def test_11_body_sha_and_original_immutable(self):
        path=adapter.HERE/'inputs/step02-original.zip'
        before=adapter.sha(path);self.data();self.assertEqual(adapter.sha(path),before)
        self.assertEqual(before,'c8b3f604876f7b8aab6f66ff8ff1ea31e6d5707b22fc424dd2f111dae9cb81fa')
    def test_12_integrity_and_foreign_keys(self):
        m=self.data()['modules']['market'];self.assertEqual(m['integrity'],'ok');self.assertEqual(m['foreign_keys'],[])
    def test_13_source_failure_blocks_outputs(self):
        with patch.object(adapter,'verify_sources',side_effect=ValueError('SOURCE_SHA_MISMATCH')):
            d=self.data();self.assertEqual(d['modules']['integrity']['status'],'BLOCKED')
            self.assertNotIn('scenario',d['modules'])
            self.assertEqual(self.request()[0],200)
    def test_14_missing_market_does_not_kill_scenario(self):
        with patch.object(adapter,'market',side_effect=FileNotFoundError('missing')):
            d=self.data();self.assertEqual(d['modules']['market']['status'],'UNAVAILABLE')
            self.assertEqual(d['modules']['scenario']['status'],'SYNTHETIC_TEST_ONLY')
    def test_15_no_overwrite_or_symlink(self):
        with self.assertRaisesRegex(ValueError,'STATE_ALREADY_EXISTS'):adapter.prepare(self.state)
        link=Path(self.tmp.name)/'link'
        try:
            link.symlink_to(self.state,target_is_directory=True)
        except OSError as exc:
            if os.name!='nt' or getattr(exc,'winerror',None)!=1314:
                raise
            # Non-admin Windows lacks SeCreateSymbolicLinkPrivilege; exercise NTFS directory junction rejection.
            subprocess.run(['cmd','/c','mklink','/J',str(link),str(self.state)],check=True,capture_output=True)
        with self.assertRaisesRegex(ValueError,'SYMLINK'):adapter.prepare(link/'child')
    def test_16_network_guard(self):
        with self.assertRaises(PermissionError):app.offline_guard('socket.connect',(None,('www.okx.com',443)))
        with self.assertRaises(PermissionError):app.offline_guard('socket.getaddrinfo',('www.okx.com',443))
        app.offline_guard('socket.connect',(None,('127.0.0.1',8766)))
    def test_17_existing_engines_really_called(self):
        with patch.object(adapter.sandbox,'simulate_five_actions',wraps=adapter.sandbox.simulate_five_actions) as actions, patch.object(adapter.optimizer,'evaluate_net_equity',wraps=adapter.optimizer.evaluate_net_equity) as equity, patch.object(adapter.router,'route',wraps=adapter.router.route) as route:
            self.data();actions.assert_called_once();equity.assert_called_once();self.assertGreaterEqual(route.call_count,1)
    def test_18_research_db_tampering_rejected(self):
        target=Path(self.tmp.name)/'tampered';shutil.copytree(self.state,target)
        p=target/'research.sqlite';p.write_bytes(p.read_bytes()+b'changed')
        d=adapter.snapshot(target)
        self.assertEqual(d['modules']['market']['status'],'UNAVAILABLE')
        self.assertEqual(d['modules']['forecast']['status'],'ABSTAIN')

    def test_19_step10b_three_way_provenance_and_live_block(self):
        d=self.data()
        mo=d['modules']['market_observation']
        self.assertEqual(mo['gateway_module'],'development/step10/ws_connector.py')
        self.assertEqual(mo['gateway_sha256'],'e912d10f4c17fd1838204370826dfbbaedcba192cec33157501f114441c0ffa2')
        self.assertEqual(mo['network_requests'],0)
        self.assertFalse(mo['step04_gate_bypassed'])
        self.assertFalse(mo['step05_gate_bypassed'])
        live=mo['live_observation']
        self.assertEqual(live['provenance_category'],'LIVE_OBSERVATION')
        self.assertEqual(live['status'],'BLOCKED_LIVE_NOT_AUTHORIZED_OFFLINE')
        self.assertEqual(live['current_health_state'],'BLIND')
        self.assertFalse(live['connected'])
        self.assertFalse(live['live_candidate'])
        arch=mo['archived_observation']
        self.assertEqual(arch['provenance_category'],'ARCHIVED_HISTORY_OBSERVATION')
        self.assertEqual(arch['source_type'],'RESEARCH_IMPORT_UNVERIFIED')
        self.assertEqual(arch['source_run'],44877162049)
        self.assertEqual(arch['source_artifact'],14696457044)
        self.assertTrue(arch['four_streams_populated'])
        self.assertEqual(arch['reception_time_health_state'],'FRESH')
        self.assertEqual(arch['current_health_state'],'BLIND')
        self.assertFalse(arch['live_candidate'])
        self.assertEqual(arch['streams']['BTC-USDT-SWAP']['TRADE'],'57339.4')
        self.assertEqual(arch['streams']['BTC-USDT-SWAP']['MARK'],'57323.3')
        self.assertEqual(arch['streams']['ETH-USDT-SWAP']['TRADE'],'1625')
        self.assertEqual(arch['streams']['ETH-USDT-SWAP']['MARK'],'1624.73')
        drill=mo['synthetic_drill']
        self.assertEqual(drill['provenance_category'],'SYNTHETIC_DRILL')
        self.assertEqual(drill['source_type'],'SYNTHETIC_REPLAY')
        self.assertNotEqual(arch['database_sha256'],drill['database']['database_sha256'])
        self.assertEqual([t['health_state'] for t in drill['transitions']],['BLIND','FRESH','FRESH','BLIND','BLIND'])

    def test_20_step10b_receipts_and_html_workbench_rendering(self):
        status,body=self.request('/')
        self.assertEqual(status,200)
        text=body.decode('utf-8')
        self.assertIn('Step 10-B 只读行情管道 · 市场观测接入层',text)
        self.assertIn('LIVE_OBSERVATION',text)
        self.assertIn('ARCHIVED_HISTORY_OBSERVATION',text)
        self.assertIn('SYNTHETIC_DRILL',text)
        self.assertIn('57339.4 [归档实采回放（非实时） · BLIND]',text)
        self.assertIn('1624.73 [归档实采回放（非实时） · BLIND]',text)
        self.assertIn('b83231584de25392253466ebd7fc91c2dea8dc456ec8a23ee30c52dda12086c6',text)

    def test_21_step10b_gateway_data_flows_into_v1_with_inspectable_state_transitions(self):
        # All five stages are SYNTHETIC_REPLAY; archived real source is separate/immutable.
        flow_dir=Path(self.tmp.name)/'synthetic_flow_test'
        flow_state=adapter.prepare(flow_dir/'state')
        archive_db=flow_state/'step10b_observations.sqlite'
        archive_sha=hashlib.sha256(archive_db.read_bytes()).hexdigest()
        session_db=flow_dir/'synthetic_session.sqlite'
        session=obs.Step10BObservationSession(
            session_db,mode='SYNTHETIC_REPLAY',provenance_category='SYNTHETIC_DRILL',initialize=True)
        t0=datetime(2026,11,21,6,47,0,306000,tzinfo=timezone.utc)
        ctx=dict(as_of=t0.isoformat(),active_session=session)
        srv=HTTPServer(('127.0.0.1',0),app.handler(flow_state,session_provider=lambda:ctx))
        th=threading.Thread(target=srv.serve_forever,daemon=True);th.start()
        try:
            def get_json():
                c=http.client.HTTPConnection('127.0.0.1',srv.server_port,timeout=15)
                c.request('GET','/api/status');r=c.getresponse();self.assertEqual(r.status,200)
                payload=json.loads(r.read());c.close();return payload
            def get_html():
                c=http.client.HTTPConnection('127.0.0.1',srv.server_port,timeout=15)
                c.request('GET','/');r=c.getresponse();self.assertEqual(r.status,200)
                html_text=r.read().decode('utf-8');c.close();return html_text
            def state():
                layer=get_json()['modules']['market_observation']
                self.assertEqual(layer['archived_observation']['total_snapshots'],4)
                self.assertEqual(layer['archived_observation']['source_type'],'RESEARCH_IMPORT_UNVERIFIED')
                self.assertEqual(layer['archived_observation']['current_health_state'],'BLIND')
                self.assertEqual(layer['synthetic_drill']['source_type'],'SYNTHETIC_REPLAY')
                self.assertEqual(hashlib.sha256(archive_db.read_bytes()).hexdigest(),archive_sha)
                drill=layer['synthetic_drill']['database']
                self.assertTrue(all(x['source_type']=='SYNTHETIC_REPLAY' for x in drill['receipts']))
                return drill

            session.start_session(connected=False,at=t0,monotonic=0.0)
            d0=state()
            self.assertEqual(d0['current_health_state'],'BLIND')
            self.assertEqual(d0['total_snapshots'],0)

            session.sink.reset(connected=True)
            session.ingest_all_acks(received=t0,monotonic=1.0)
            initial={
                ('BTC-USDT-SWAP','trades'):('58100.5','SYN-A'),
                ('BTC-USDT-SWAP','mark-price'):('58095.2','SYN-A'),
                ('ETH-USDT-SWAP','trades'):('1680.25','SYN-B'),
                ('ETH-USDT-SWAP','mark-price'):('1679.90','SYN-B'),
            }
            for (inst,ch),(px,tid) in sorted(initial.items()):
                session.ingest_raw(obs.data_frame(inst,ch,price=px,ts_ms=int(t0.timestamp()*1000),trade_id=tid),
                                   received=t0,monotonic=1.0)
            session.checkpoint(now=t0,monotonic=1.0,label='SYNTHETIC_INGEST')
            d1=state()
            self.assertEqual(d1['current_health_state'],'FRESH')
            self.assertEqual(d1['total_snapshots'],4)
            self.assertEqual(d1['streams']['BTC-USDT-SWAP']['TRADE'],'58100.5')
            self.assertIn('58100.5',get_html())

            t1=t0+timedelta(seconds=10)
            updated={
                ('BTC-USDT-SWAP','trades'):('58250.0','SYN-C'),
                ('BTC-USDT-SWAP','mark-price'):('58240.8','SYN-C'),
                ('ETH-USDT-SWAP','trades'):('1695.50','SYN-D'),
                ('ETH-USDT-SWAP','mark-price'):('1694.80','SYN-D'),
            }
            for (inst,ch),(px,tid) in sorted(updated.items()):
                session.ingest_raw(obs.data_frame(inst,ch,price=px,ts_ms=int(t1.timestamp()*1000),trade_id=tid),
                                   received=t1,monotonic=11.0)
            session.checkpoint(now=t1,monotonic=11.0,label='SYNTHETIC_PRICE_UPDATED')
            ctx['as_of']=t1.isoformat()
            d2=state()
            self.assertEqual(d2['current_health_state'],'FRESH')
            self.assertEqual(d2['total_snapshots'],8)
            self.assertEqual(d2['streams']['BTC-USDT-SWAP']['TRADE'],'58250.0')
            self.assertEqual(d2['streams']['ETH-USDT-SWAP']['MARK'],'1694.80')
            self.assertIn('58250.0',get_html())
            whole=get_json()
            self.assertNotEqual(whole['modules']['market']['current_regime']['gate_status'],'READY')
            self.assertEqual(whole['modules']['forecast']['status'],'ABSTAIN')
            self.assertEqual(whole['modules']['forecast']['real_vintage_count'],0)
            self.assertEqual(whole['FORMAL_TRADE_PERMISSION'],'DENY')

            t2=t1+timedelta(seconds=121)
            session.checkpoint(now=t2,monotonic=132.0,label='TTL_EXPIRED')
            ctx['as_of']=t2.isoformat()
            d3=state()
            self.assertEqual(d3['current_health_state'],'BLIND')
            self.assertTrue(all(v=='BLIND' for v in d3['current_tracks'].values()))

            t3=t2+timedelta(seconds=1)
            session.disconnect(now=t3,monotonic=133.0,label='DISCONNECTED')
            ctx['as_of']=t3.isoformat()
            d4=state()
            self.assertEqual(d4['current_health_state'],'BLIND')
            self.assertFalse(d4['connected'])
            db=obs.bus.Bus(session_db)
            with db.read() as r:
                counts=[tuple(row) for row in r.execute('SELECT source_type,COUNT(*) FROM market_snapshots GROUP BY source_type')]
            self.assertEqual(counts,[('SYNTHETIC_REPLAY',8)])
        finally:
            srv.shutdown();th.join();srv.server_close()

    def test_22_step10b_db_tampering_and_cross_mode_mixing_rejected(self):
        target=Path(self.tmp.name)/'tampered_step10b';shutil.copytree(self.state,target)
        p=target/'step10b_observations.sqlite';p.write_bytes(p.read_bytes()+b'corrupt')
        d=adapter.snapshot(target)
        self.assertEqual(d['modules']['market_observation']['status'],'UNAVAILABLE')
        clean_db=obs.bus.Bus(self.state/'step10b_observations.sqlite')
        with self.assertRaisesRegex(ValueError,'SEPARATE_DATABASE_PER_SOURCE_MODE'):
            obs.wss.Sink(clean_db,mode=obs.wss.REAL)

    def test_23_step02_to_step04_inventory_continuity_and_deficit_audit(self):
        m=self.data()['modules']['market']
        self.assertEqual(m['replay_marker'],'HISTORICAL_REPLAY_NOT_LIVE')
        self.assertEqual(m['realtime_status'],'STALE_ARCHIVE_NOT_LIVE')
        self.assertEqual(m['originally_stored_total_bars'],18)
        self.assertEqual(m['recovered_from_raw_receipts_total_bars'],594)
        self.assertEqual(m['excluded_unclosed_total_bars'],6)
        self.assertEqual(m['required_bars_per_track'],152)
        self.assertEqual(m['required_total_bars_6_tracks'],912)
        self.assertEqual(m['missing_bars_per_track'],53)
        self.assertEqual(m['total_missing_bars_6_tracks'],318)
        self.assertEqual(m['unauthorized_requests_needed_count'],6)
        self.assertEqual(m['network_requests_executed'],0)
        self.assertFalse(m['sidecar_written'])
        for t in m['tracks']:
            self.assertEqual(t['originally_stored_in_v2_live_sqlite'],3)
            self.assertEqual(t['recovered_closed_from_raw_receipts'],99)
            self.assertEqual(t['excluded_unclosed_from_raw_receipts'],1)
            self.assertEqual(t['missing_for_step04'],53)
            self.assertFalse(t['meets_step04_152_bar_window'])
            self.assertFalse(t['contains_synthetic_test_data'])
            self.assertTrue(t['continuity']['contiguous_within_saved_window'])
            self.assertEqual(t['continuity']['internal_gap_count'],0)
            self.assertEqual(t['continuity']['misaligned_bars'],0)
            req=t['unauthorized_backfill_request']
            self.assertIsNotNone(req)
            self.assertEqual(req['status'],'UNAUTHORIZED_NOT_SENT')
            self.assertEqual(req['missing_closed_bars'],53)
            self.assertIn('/api/v5/market/history-candles?',req['warmup_endpoint_path'])
            self.assertIn(f"after={req['exclusive_after_cursor_ms']}",req['warmup_endpoint_path'])
        status,body=self.request('/')
        self.assertEqual(status,200)
        text=body.decode('utf-8')
        self.assertIn('真实归档与市场状态（Step 02 → Step 04 历史覆盖核验与状态引擎）',text)
        self.assertIn('UNAUTHORIZED_NOT_SENT',text)
        self.assertIn('BLOCKED_BAR_GAP_DETECTED',text)
        self.assertIn('BLOCKED_BAR_SOURCE_MISSING',text)

    def test_24_synthetic_152_bar_test_data_strictly_labeled_and_rejected_from_real_step04(self):
        # Requirement 4: Test-generated 152-bar data must be strictly marked as synthetic,
        # never disguised as real OKX receipts, and never admitted as real Step 04 evidence.
        ext_dir=Path(self.tmp.name)/'synthetic_152_rejection'
        ext_dir.mkdir(parents=True,exist_ok=True)
        ext_db_path=ext_dir/'synthetic_152_test_only.sqlite'
        db=hist.bus.Bus(ext_db_path);db.initialize()
        at=datetime(2026,11,17,0,0,tzinfo=timezone.utc)
        c=hist.regime.crypto
        for idx,(inst,period) in enumerate(hist.TRACK_LIST,1):
            width=c.WIDTH[period]
            end=c.boundary(at,period)
            starts=[c.when(end-(hist.REQUIRED_BARS_PER_TRACK-i)*width) for i in range(hist.REQUIRED_BARS_PER_TRACK)]
            chunks=[]
            for start in starts:
                center=1800 if inst=='ETH-USDT-SWAP' else 58000
                price=center+12.5*math.sin(c.millis(start)/1000/width/4)
                close=f'{price:.4f}'
                raw=[str(c.millis(start)),str(center),str(center+20),str(center-20),close,'15','15','1000','1']
                chunks.append((start,close,raw))
            body=json.dumps(dict(code='0',data=[p[2] for p in reversed(chunks)])).encode()
            key=f'SYNTHETIC_TEST_ONLY|152BAR|{idx}'
            sha=hist.bus.digest(body)
            with db.submit() as tx:
                raw_id=tx.raw(
                    receipt_key=key,
                    source_type='SYNTHETIC_REPLAY',
                    source='OKX',
                    body=body,
                    sha256=sha,
                    system_received_at=c.iso(at),
                    http_status=200,
                    request=dict(
                        host=c.HOST,
                        method='GET',
                        kind='BARS',
                        error=None,
                        ingest_role='SYNTHETIC_FIXTURE',
                        synthetic_test_only=True,
                        path=hist.regime.warmup.target('BARS',inst,period,None),
                        started_at=c.iso(at-timedelta(seconds=1)),
                    ),
                )
                for start,price,raw in chunks:
                    end_dt=start+timedelta(seconds=width)
                    fields=dict(
                        exchange='OKX',
                        instrument=inst,
                        price_basis='TRADE',
                        interval=period,
                        open_at=c.iso(start),
                        close_at=c.iso(end_dt),
                        open=raw[1],
                        high=raw[2],
                        low=raw[3],
                        close=price,
                        volume=raw[5],
                        closed=1,
                    )
                    record='|'.join(('OKX',inst,'BARS',period,c.iso(end_dt)))
                    tx.append(
                        'market_bars',
                        record_key=record,
                        revision=1,
                        raw_id=raw_id,
                        event_time=c.iso(end_dt),
                        first_published_at=None,
                        system_received_at=c.iso(at),
                        **fields,
                    )

        flow_state=adapter.prepare(ext_dir/'v1_state')
        snap=adapter.snapshot(flow_state,external_step02_db=ext_db_path,external_step02_asof=c.iso(at))
        m=snap['modules']['market']
        ext=m['attached_step02_database']
        self.assertIsNotNone(ext)
        self.assertTrue(ext['contains_synthetic'])
        self.assertEqual(ext['provenance_classification'],'SYNTHETIC_TEST_ONLY_NEVER_REAL_EVIDENCE')
        self.assertFalse(ext['all_tracks_meet_152'])
        self.assertEqual(ext['regime_at_asof']['gate_status'],'BLOCKED')
        self.assertEqual(ext['regime_at_asof']['reason'],'REJECTED_SYNTHETIC_TEST_DATA_NOT_REAL_OKX_RECEIPT')
        self.assertIsNone(ext['regime_at_asof']['features'])
        self.assertFalse(ext['sidecar_written'])
        self.assertIsNone(ext['sidecar_state_id'])
        disguised=dict(
            id=99,
            receipt_key='disguised-receipt',
            source_type=hist.regime.GRADE,
            source='OKX',
            http_status=200,
            system_received_at=c.iso(at),
            sha256=sha,
            request_json=json.dumps(dict(
                host=c.HOST,
                method='GET',
                kind='BARS',
                error=None,
                ingest_role='HISTORICAL_IMPORT',
                path=hist.regime.warmup.target('BARS', 'ETH-USDT-SWAP', '1H', None),
            )),
            body=body,
        )
        self.assertTrue(hist.is_synthetic_receipt(disguised))
        with self.assertRaisesRegex(ValueError,'SYNTHETIC_RECEIPT_REJECTED_FROM_REAL_STEP04'):
            hist.authenticate_real_bars_receipt(disguised,'ETH-USDT-SWAP','1H')

    def test_25_real_receipt_http_date_clock_rejects_forged_hour(self):
        # The verified archived receipt passes; altering only an untrusted request header must fail.
        db=hist.bus.Bus(self.state/'research.sqlite')
        with db.read() as rd:
            original=dict(rd.execute('SELECT * FROM raw_payloads WHERE id=1')[0])
        valid=hist.authenticate_real_bars_receipt(original,'ETH-USDT-SWAP','1H')
        self.assertLessEqual(valid['http_date_skew_seconds'],15)
        for hours in (-1,1):
            modified=dict(original)
            req=json.loads(modified['request_json'])
            parsed=email.utils.parsedate_to_datetime(req['http_date'])
            req['http_date']=email.utils.format_datetime(parsed+timedelta(hours=hours))
            modified['request_json']=json.dumps(req)
            with self.assertRaisesRegex(ValueError,'HTTP_DATE_CLOCK'):
                hist.authenticate_real_bars_receipt(modified,'ETH-USDT-SWAP','1H')
        modified=dict(original)
        req=json.loads(modified['request_json'])
        req['http_date']='not an HTTP date'
        modified['request_json']=json.dumps(req)
        with self.assertRaisesRegex(ValueError,'INVALID_OKX_HTTP_DATE_HEADER'):
            hist.authenticate_real_bars_receipt(modified,'ETH-USDT-SWAP','1H')

    def test_26_plan_b_six_track_collector_authorization_gate_and_budget_enforcement(self):
        plan_dir=Path(self.tmp.name)/'plan_b_gate_test'
        plan_dir.mkdir(parents=True,exist_ok=True)
        db_unauth=plan_dir/'unauthorized.sqlite'
        # 1. Without explicit authorization, 0 GETs are executed and PermissionError is raised
        with self.assertRaisesRegex(PermissionError,'PLAN_B_NOT_AUTHORIZED_BY_TEACHER_YET'):
            hist.collect_plan_b_six_tracks_and_evaluate(db_unauth,authorized=False,approval_record=None)
        self.assertFalse(db_unauth.exists())

        # 2. Verify Plan B request manifest has exactly 6 tracks, cursor=None, limit=300, max 4 MiB, and crypto_warmup.main is forbidden
        m=self.data()['modules']['market']['plan_b_collection_spec']
        self.assertEqual(m['max_total_requests'],6)
        self.assertEqual(m['max_requests_per_track'],1)
        self.assertEqual(m['max_cumulative_response_bytes'],4*1024*1024)
        self.assertEqual(m['limit_per_request'],300)
        self.assertIsNone(m['cursor'])
        self.assertTrue(m['crypto_warmup_main_forbidden'])
        self.assertEqual(len(m['requests']),6)
        self.assertEqual(
            {(r['instrument'],r['interval']) for r in m['requests']},
            {('BTC-USDT-SWAP','1H'),('BTC-USDT-SWAP','4H'),('BTC-USDT-SWAP','1D'),
             ('ETH-USDT-SWAP','1H'),('ETH-USDT-SWAP','4H'),('ETH-USDT-SWAP','1D')},
        )


    def test_27_plan_b_dns_gaierror_aborts_after_first_track_and_separates_transport_failures(self):
        import socket
        plan_dir=Path(self.tmp.name)/'plan_b_gaierror_test'
        plan_dir.mkdir(parents=True,exist_ok=True)
        db_gai=plan_dir/'gaierror_abort.sqlite'
        at=datetime(2026,11,24,0,0,tzinfo=timezone.utc)
        call_count=0

        class FakeGaierrorTransport:
            mode=hist.regime.crypto.REAL
            def __init__(self,approval):
                self.approval=approval
            def get(self,kind,inst,bar,cursor):
                nonlocal call_count
                call_count+=1
                raise socket.gaierror(-3,'Temporary failure in name resolution')

        res=hist.collect_plan_b_six_tracks_and_evaluate(
            db_gai,
            authorized=True,
            approval_record='TEST_APPROVED_GAIERROR_ABORT',
            transport_factory=FakeGaierrorTransport,
            clock=lambda:at,
            sleep=lambda s:None,
            evaluation_now=hist.regime.crypto.iso(at),
        )
        self.assertEqual(res['status'],'PLAN_B_BLOCKED_OR_INCOMPLETE')
        # Must abort immediately after 1st failed DNS resolution instead of exhausting all 6 tracks
        self.assertEqual(call_count,1)
        self.assertEqual(res['requests_sent'],1)
        self.assertTrue(res['aborted_early'])
        self.assertEqual(res['abort_reason'],'ABORTED_SAME_HOST_DNS_UNRESOLVABLE_GAIERROR')
        self.assertEqual(len(res['skipped_tracks']),5)
        self.assertEqual(len(res['track_receipts']),0)
        self.assertEqual(len(res['http_response_error_receipts']),0)
        self.assertEqual(len(res['transport_failure_receipts']),1)
        tf=res['transport_failure_receipts'][0]
        self.assertEqual(tf['track'],'BTC-USDT-SWAP|1H')
        self.assertIsNone(tf['http_status'])
        self.assertEqual(tf['error'],'gaierror')
        self.assertEqual(tf['receipt_category'],'TRANSPORT_FAILURE_NO_HTTP_RESPONSE')
        self.assertEqual(res['network_environment_diagnosis']['dns_status'],'DNS_UNRESOLVABLE_GAIERROR_ON_FIRST_TRACK')
        self.assertEqual(res['regime_at_reception']['gate_status'],'BLOCKED')
        self.assertEqual(res['regime_at_reception']['reason'],'BLOCKED_BAR_SOURCE_MISSING')
        self.assertEqual(res['step05_real_forecast'],'ABSTAIN')
        self.assertEqual(res['real_direction'],'WAIT')
        self.assertEqual(res['FORMAL_TRADE_PERMISSION'],'DENY')

    def test_28_plan_b_streaming_4mib_budget_cutoff_and_http_vs_transport_error_distinction(self):
        import io
        plan_dir=Path(self.tmp.name)/'plan_b_stream_budget_test'
        plan_dir.mkdir(parents=True,exist_ok=True)
        db_stream=plan_dir/'stream_4mib_cutoff.sqlite'
        at=datetime(2026,11,24,0,0,tzinfo=timezone.utc)
        http_date_str=email.utils.format_datetime(at)

        class OversizedStream(io.BytesIO):
            def __init__(self,total_bytes):
                super().__init__(b'x'*total_bytes)
                self.bytes_delivered=0
            def read(self,size=-1):
                chunk=super().read(size)
                self.bytes_delivered+=len(chunk)
                return chunk

        streams=[]
        class FakeStreamingTransport:
            mode=hist.regime.crypto.REAL
            per_response_cap=None
            def __init__(self,approval):
                self.approval=approval
            def get(self,kind,inst,bar,cursor):
                # Each stream offers 5 MiB, but streaming wrapper must cut off mid-stream at 4 MiB (4,194,304 bytes)
                st=OversizedStream(5*1024*1024)
                streams.append(st)
                return 200,st,http_date_str,None

        res=hist.collect_plan_b_six_tracks_and_evaluate(
            db_stream,
            authorized=True,
            approval_record='TEST_APPROVED_STREAM_4MIB',
            transport_factory=FakeStreamingTransport,
            clock=lambda:at,
            sleep=lambda s:None,
            evaluation_now=hist.regime.crypto.iso(at),
        )
        self.assertEqual(res['status'],'PLAN_B_BLOCKED_OR_INCOMPLETE')
        self.assertEqual(res['requests_sent'],1)
        self.assertTrue(res['aborted_early'])
        self.assertEqual(res['abort_reason'],'ABORTED_STREAM_4MIB_BUDGET_EXCEEDED')
        self.assertEqual(res['cumulative_response_bytes'],hist.PLAN_B_MAX_CUMULATIVE_BYTES)
        # Verify the stream was stopped mid-flight without reading the full 5 MiB
        self.assertLessEqual(streams[0].bytes_delivered,hist.PLAN_B_MAX_CUMULATIVE_BYTES+hist.PLAN_B_STREAM_CHUNK_BYTES)
        self.assertEqual(len(res['transport_failure_receipts']),0)
        self.assertEqual(len(res['http_response_error_receipts']),1)
        he=res['http_response_error_receipts'][0]
        self.assertEqual(he['http_status'],200)
        self.assertEqual(he['receipt_category'],'RECEIVED_HTTP_RESPONSE_REJECTED')
        self.assertEqual(he['error'],'PLAN_B_4MIB_STREAM_BUDGET_EXCEEDED')

        # Also verify mixed transient transport failure (TimeoutError) vs received HTTP 503 error distinction
        db_mixed=plan_dir/'mixed_errors.sqlite'
        class FakeMixedErrorTransport:
            mode=hist.regime.crypto.REAL
            def __init__(self,approval):
                self.approval=approval
                self.idx=0
            def get(self,kind,inst,bar,cursor):
                self.idx+=1
                if self.idx%2==1:
                    raise TimeoutError('socket read timed out')
                return 503,b'{"code":"50001","msg":"Service temporarily unavailable"}',http_date_str,None

        res_mixed=hist.collect_plan_b_six_tracks_and_evaluate(
            db_mixed,
            authorized=True,
            approval_record='TEST_APPROVED_MIXED_ERRORS',
            transport_factory=FakeMixedErrorTransport,
            clock=lambda:at,
            sleep=lambda s:None,
            evaluation_now=hist.regime.crypto.iso(at),
        )
        self.assertEqual(res_mixed['requests_sent'],6)
        self.assertFalse(res_mixed['aborted_early'])
        self.assertEqual(len(res_mixed['transport_failure_receipts']),3)
        self.assertEqual(len(res_mixed['http_response_error_receipts']),3)
        for tf in res_mixed['transport_failure_receipts']:
            self.assertIsNone(tf['http_status'])
            self.assertEqual(tf['receipt_category'],'TRANSPORT_FAILURE_NO_HTTP_RESPONSE')
            self.assertEqual(tf['error'],'TimeoutError')
        for he in res_mixed['http_response_error_receipts']:
            self.assertEqual(he['http_status'],503)
            self.assertEqual(he['receipt_category'],'RECEIVED_HTTP_RESPONSE_REJECTED')

    def test_29_end_to_end_plan_b_receipt_to_sqlite_to_step04_to_v1_api_and_html_and_safety_gates(self):
        plan_dir=Path(self.tmp.name)/'plan_b_e2e_test'
        plan_dir.mkdir(parents=True,exist_ok=True)
        db_e2e=plan_dir/'plan_b_e2e_six_tracks.sqlite'
        at=datetime(2026,11,24,0,0,tzinfo=timezone.utc)
        http_date_str=email.utils.format_datetime(at)
        c=hist.regime.crypto

        class FakeValidSixTrackTransport:
            mode=c.REAL
            def __init__(self,approval):
                self.approval=approval
            def get(self,kind,inst,bar,cursor):
                width=c.WIDTH[bar]
                end=c.boundary(at,bar)
                n_bars=160
                starts=[c.when(end-(n_bars-i)*width) for i in range(n_bars)]
                rows=[]
                for idx,start in enumerate(starts):
                    center=1900.0 if inst=='ETH-USDT-SWAP' else 62000.0
                    wave=18.0*math.sin(idx/5.0)+4.0*math.cos(idx/3.0)
                    open_p=center+wave
                    close_p=center+wave+(2.5 if idx%2==0 else -1.8)
                    high_p=max(open_p,close_p)+6.0
                    low_p=min(open_p,close_p)-5.0
                    vol=120.0+(idx%17)*11.0
                    rows.append([
                        str(c.millis(start)),
                        f'{open_p:.4f}',
                        f'{high_p:.4f}',
                        f'{low_p:.4f}',
                        f'{close_p:.4f}',
                        f'{vol:.2f}',
                        f'{vol:.2f}',
                        f'{vol*close_p:.2f}',
                        '1',
                    ])
                body=json.dumps(dict(code='0',msg='',data=list(reversed(rows)))).encode('utf-8')
                return 200,body,http_date_str,None

        res=hist.collect_plan_b_six_tracks_and_evaluate(
            db_e2e,
            authorized=True,
            approval_record='TEST_APPROVED_E2E_6_TRACKS',
            transport_factory=FakeValidSixTrackTransport,
            clock=lambda:at,
            sleep=lambda s:None,
            evaluation_now=c.iso(at),
        )
        self.assertEqual(res['status'],'PLAN_B_SIX_TRACK_STEP04_COMPUTED')
        self.assertEqual(res['requests_sent'],6)
        self.assertFalse(res['aborted_early'])
        self.assertEqual(len(res['track_receipts']),6)
        self.assertEqual(len(res['transport_failure_receipts']),0)
        self.assertEqual(len(res['http_response_error_receipts']),0)
        self.assertEqual(res['regime_at_reception']['gate_status'],'DEGRADED')
        self.assertIsNone(res['regime_at_reception']['reason'])
        self.assertIsNotNone(res['sidecar_state_id'])
        self.assertEqual(len(res['regime_feature_summary']),6)
        self.assertEqual(res['step05_real_forecast'],'ABSTAIN')
        self.assertEqual(res['real_direction'],'WAIT')
        self.assertEqual(res['FORMAL_TRADE_PERMISSION'],'DENY')
        self.assertEqual(res['AUTO_TRADE'],'PROHIBITED')

        # Now mount db_e2e into V1 snapshot & HTML and verify end-to-end dataflow
        e2e_state=adapter.prepare(plan_dir/'v1_state')
        snap=adapter.snapshot(e2e_state,external_step02_db=db_e2e,external_step02_asof=c.iso(at),as_of=c.iso(at))
        ext=snap['modules']['market']['attached_step02_database']
        self.assertFalse(ext['contains_synthetic'])
        self.assertEqual(ext['provenance_classification'],'AUTHENTICATED_REAL_OKX_HTTP_RECEIPTS')
        self.assertEqual(ext['total_bars'],160*6)
        self.assertTrue(ext['all_tracks_meet_152'])
        self.assertEqual(ext['regime_at_asof']['gate_status'],'DEGRADED')
        self.assertTrue(ext['sidecar_written'])
        self.assertEqual(ext['sidecar_state_id'],res['sidecar_state_id'])
        self.assertEqual(len(ext['regime_feature_summary']),6)
        page_html=app.render(snap)
        self.assertIn(res['sidecar_state_id'],page_html)
        self.assertIn('AUTHENTICATED_REAL_OKX_HTTP_RECEIPTS',page_html)
        self.assertEqual(snap['FORMAL_TRADE_PERMISSION'],'DENY')
        self.assertEqual(snap['AUTO_TRADE'],'PROHIBITED')


    def test_30_formal_capabilities_a_and_b_wired_toggleable_and_fail_closed_in_v1(self):
        d=self.data()
        cf=d['modules']['capital_flow_detector']
        ee=d['modules']['external_event_quantifier']
        js=d['modules']['joint_research_synthesis']
        self.assertTrue(cf['enabled'])
        self.assertEqual(cf['status'],'ABSTAIN')
        self.assertIn('MISSING_REQUIRED_INPUT:SPOT_FLOW',cf['ABSTAIN_REASON'])
        self.assertTrue(ee['enabled'])
        self.assertEqual(ee['status'],'ABSTAIN')
        self.assertTrue(ee['direct_kline_addition_forbidden'])
        self.assertTrue(ee['fixed_cross_market_beta_forbidden'])
        self.assertEqual(js['synthesis']['formal_output_direction'],'WAIT')
        self.assertEqual(len(js['ownership_and_maturity_matrix']['capabilities']),3)

        # Toggle both off and verify independent disable behavior
        d_off=adapter.snapshot(self.state,capital_flow_enabled=False,external_event_enabled=False)
        self.assertFalse(d_off['modules']['capital_flow_detector']['enabled'])
        self.assertEqual(d_off['modules']['capital_flow_detector']['status'],'DISABLED_ABSTAIN')
        self.assertFalse(d_off['modules']['external_event_quantifier']['enabled'])
        self.assertEqual(d_off['modules']['external_event_quantifier']['status'],'DISABLED_ABSTAIN')

        status,body=self.request('/')
        self.assertEqual(status,200)
        text=body.decode('utf-8')
        self.assertIn('新增正式研究组件（功能 A 内部大资金行为侦测 · 功能 B 外部事件增量影响量化 · 综合研判节点 · RESEARCH_INTERFACE_ONLY_NOT_LIVE）',text)
        self.assertIn('RESEARCH_ONLY_OFFLINE_CONTRACT_NOT_LIVE',text)
        self.assertIn('CAPABILITY_A_INTERNAL_CAPITAL_FLOW_DETECTOR',text)
        self.assertIn('CAPABILITY_B_EXTERNAL_EVENT_INCREMENTAL_QUANTIFIER',text)


    def test_31_single_response_exceeding_262144_cap_has_exact_cumulative_byte_count_zero_1byte_error(self):
        import io
        # 1. Direct unit test of _read_bounded_stream_chunks / PlanBStreamingBudgetTransport around 262,144-byte CAP
        cap=hist.regime.crypto.CAP  # 262,144 bytes
        self.assertEqual(cap,262144)

        # Case A: Stream of 300,000 bytes (> 262,144 CAP) read in 16 KiB chunks
        stream_a=io.BytesIO(b'A'*300000)
        data_a,err_a,cum_a,exceeded_a=hist._read_bounded_stream_chunks(
            stream_a.read,
            cumulative_bytes_read=0,
            max_cumulative_bytes=hist.PLAN_B_MAX_CUMULATIVE_BYTES,
            chunk_size=hist.PLAN_B_STREAM_CHUNK_BYTES,
            per_response_cap=cap,
        )
        self.assertEqual(err_a,'HISTORY_HTTP_OR_SIZE')
        self.assertFalse(exceeded_a)
        self.assertEqual(len(data_a),cap+1)  # 262,145 bytes
        # CRITICAL REGRESSION CHECK (GitHub Issue #23 item 1): cumulative_bytes_read MUST equal len(data_a) (262,145), NOT 262,144!
        self.assertEqual(cum_a,len(data_a))
        self.assertEqual(cum_a,262145)

        # Case B: Unchunked mock callable returning 300,000 bytes in one call when len(buf)==0
        data_b,err_b,cum_b,exceeded_b=hist._read_bounded_stream_chunks(
            lambda step:b'B'*300000,
            cumulative_bytes_read=1000,
            max_cumulative_bytes=hist.PLAN_B_MAX_CUMULATIVE_BYTES,
            chunk_size=hist.PLAN_B_STREAM_CHUNK_BYTES,
            per_response_cap=cap,
        )
        self.assertEqual(err_b,'HISTORY_HTTP_OR_SIZE')
        self.assertFalse(exceeded_b)
        self.assertEqual(len(data_b),262145)
        self.assertEqual(cum_b,1000+262145)

        # Case C: End-to-end collect_plan_b_six_tracks_and_evaluate with responses exceeding 262,144 bytes
        plan_dir=Path(self.tmp.name)/'plan_b_cap_262144_regression'
        plan_dir.mkdir(parents=True,exist_ok=True)
        db_cap=plan_dir/'cap_262144_exact_count.sqlite'
        at=datetime(2026,11,24,0,0,tzinfo=timezone.utc)
        http_date_str=email.utils.format_datetime(at)

        class FakeOversizedPerResponseTransport:
            mode=hist.regime.crypto.REAL
            def __init__(self,approval):
                self.approval=approval
                self.call_idx=0
            def get(self,kind,inst,bar,cursor):
                self.call_idx+=1
                # Odd tracks exceed 262,144 bytes (300,000 bytes -> clipped to 262,145 bytes with HISTORY_HTTP_OR_SIZE)
                # Even tracks are exactly 262,144 bytes
                size=300000 if self.call_idx%2==1 else 262144
                return 200,io.BytesIO(b'Z'*size),http_date_str,None

        res=hist.collect_plan_b_six_tracks_and_evaluate(
            db_cap,
            authorized=True,
            approval_record='TEST_APPROVED_262144_CAP_COUNT',
            transport_factory=FakeOversizedPerResponseTransport,
            clock=lambda:at,
            sleep=lambda s:None,
            evaluation_now=hist.regime.crypto.iso(at),
        )
        self.assertEqual(res['requests_sent'],6)
        # 3 odd tracks * 262,145 + 3 even tracks * 262,144 = 1,572,867 bytes
        expected_total=3*262145+3*262144
        self.assertEqual(res['cumulative_response_bytes'],expected_total)
        db=hist.bus.Bus(db_cap)
        with db.read() as rd:
            stored_sum=rd.execute('SELECT sum(length(body)) FROM raw_payloads')[0][0]
            odd_row=dict(rd.execute('SELECT length(body) AS n, request_json FROM raw_payloads WHERE id=1')[0])
        self.assertEqual(stored_sum,expected_total)
        self.assertEqual(res['cumulative_response_bytes'],stored_sum)
        self.assertEqual(odd_row['n'],262145)
        self.assertEqual(json.loads(odd_row['request_json'])['error'],'HISTORY_HTTP_OR_SIZE')


if __name__=='__main__':unittest.main()
