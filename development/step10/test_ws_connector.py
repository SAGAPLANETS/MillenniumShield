"""Offline fixtures and archived-real replay; no market connections."""
import asyncio
from datetime import datetime,timedelta,timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,AsyncMock
from . import ws_connector as c
from . import sentinel

T=datetime(2026,11,21,6,47,tzinfo=timezone.utc)


def frame(key,at=T,ident='1',price='100'):
    inst,ch=key
    row=dict(instId=inst,ts=str(int(at.timestamp()*1000)))
    row.update(dict(px=price,tradeId=ident,sz='2') if ch=='trades' else dict(markPx=price))
    return json.dumps(dict(arg=dict(instId=inst,channel=ch),data=[row]))


def ack(key):
    return json.dumps(dict(event='subscribe',arg=dict(instId=key[0],channel=key[1])))


class BusTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.db=c.bus.Bus(Path(self.temp.name)/'wss.sqlite');self.db.initialize()
        self.s=c.Sink(self.db,mode='SYNTHETIC_REPLAY');self.s.reset(connected=True)

    def rows(self,table):
        with self.db.read() as r:return r.execute('SELECT * FROM '+table)

    def populate(self,at=T,mono=1):
        for key in sorted(c.STREAMS):
            self.s.ingest(ack(key),at,mono)
            self.s.ingest(frame(key,at),at,mono)

    def test_four_tracks_to_real_bus_and_raw_bytes(self):
        self.populate()
        self.assertEqual(self.s.health(T,1)['state'],'FRESH')
        snapshots=self.rows('market_snapshots');self.assertEqual(len(snapshots),4)
        self.assertEqual({r['price_basis'] for r in snapshots},{'TRADE','MARK'})
        self.assertTrue(all(r['source_type']=='SYNTHETIC_REPLAY' and r['first_published_at'] is None for r in snapshots))
        for r in self.rows('raw_payloads'):
            self.assertEqual(hashlib.sha256(r['body']).hexdigest(),r['sha256'])
            self.assertIsNone(r['http_status'])
        dto=self.s.research_observations();self.assertEqual(len(dto),4)
        self.assertTrue(all(d['price']=='100' and d['raw_id'] and d['PIT_VALID']==0 for d in dto))

    def test_120_seconds_blind_per_stream_and_recovery(self):
        self.populate()
        self.assertEqual(self.s.health(T+timedelta(seconds=120),121)['state'],'FRESH')
        self.assertEqual(self.s.health(T+timedelta(seconds=121),122)['state'],'BLIND')
        key=sorted(c.STREAMS)[0]
        self.s.ingest(frame(key,T+timedelta(seconds=121),'new'),T+timedelta(seconds=121),122)
        h=self.s.health(T+timedelta(seconds=121),122)
        self.assertEqual(list(h['tracks'].values()).count('FRESH'),1)
        for k in sorted(c.STREAMS)[1:]:
            self.s.ingest(frame(k,T+timedelta(seconds=121),'new'),T+timedelta(seconds=121),122)
        self.assertEqual(self.s.health(T+timedelta(seconds=121),122)['state'],'FRESH')

    def test_disconnect_and_reconnect_require_four_new_acks_and_data(self):
        self.populate();self.s.connected=False
        self.assertEqual(self.s.checkpoint(T,1)['state'],'BLIND')
        self.s.reset(connected=True)
        for key in sorted(c.STREAMS):self.s.ingest(ack(key),T+timedelta(seconds=1),2)
        self.assertEqual(self.s.health(T+timedelta(seconds=1),2)['state'],'BLIND')
        for key in sorted(c.STREAMS):self.s.ingest(frame(key,T+timedelta(seconds=1),'new'),T+timedelta(seconds=1),2)
        self.assertEqual(self.s.health(T+timedelta(seconds=1),2)['state'],'FRESH')

    def test_duplicate_does_not_refresh_clocks(self):
        self.populate()
        key=sorted(c.STREAMS)[0]
        self.assertEqual(self.s.ingest(frame(key),T+timedelta(seconds=100),101)['rows'],0)
        self.assertEqual(len(self.rows('market_snapshots')),4)
        self.assertEqual(self.s.health(T+timedelta(seconds=121),122)['state'],'BLIND')

    def test_same_millisecond_distinct_trades_are_not_lost(self):
        key=('ETH-USDT-SWAP','trades')
        doc=json.loads(frame(key));other=dict(doc['data'][0],tradeId='2',px='101');doc['data'].append(other)
        self.assertEqual(self.s.ingest(json.dumps(doc),T,1)['rows'],2)
        self.assertEqual(len(self.rows('market_snapshots')),2)

    def test_p1_02_same_millisecond_multi_trade_cross_frame_and_duplicate_latest_price_order(self):
        key=('BTC-USDT-SWAP','trades')
        self.s.ingest(ack(key),T,1)
        # 1. Same frame, same millisecond: trade 1 has px='99' (lexicographically > '100'), trade 2 has px='100'
        doc=json.loads(frame(key,T,ident='1001',price='99'))
        doc['data'].append(dict(doc['data'][0],tradeId='1002',px='100'))
        self.assertEqual(self.s.ingest(json.dumps(doc),T,1)['rows'],2)
        self.assertEqual(self.s.latest[key][3],'100')
        self.assertEqual(self.s.latest[key][5],'WSS|BTC-USDT-SWAP|trades|1002')
        # 2. Cross-frame, same millisecond: trade 3 has px='88' (lexicographically < '99' and < '100')
        self.assertEqual(self.s.ingest(frame(key,T,ident='1003',price='88'),T,1)['rows'],1)
        self.assertEqual(self.s.latest[key][3],'88')
        self.assertEqual(self.s.latest[key][5],'WSS|BTC-USDT-SWAP|trades|1003')
        # 3. Duplicate trade in same or later batch (tradeId='1001', px='99') must not overwrite latest price '88'
        dup_batch=json.loads(frame(key,T,ident='1001',price='99'))
        self.assertEqual(self.s.ingest(json.dumps(dup_batch),T,2)['rows'],0)
        self.assertEqual(self.s.latest[key][3],'88')
        self.assertEqual(self.s.latest[key][5],'WSS|BTC-USDT-SWAP|trades|1003')
        # 4. Mixed batch: duplicate old trade ('1002', px='100') followed by new trade ('1004', px='77')
        mixed=json.loads(frame(key,T,ident='1002',price='100'))
        mixed['data'].append(dict(mixed['data'][0],tradeId='1004',px='77'))
        self.assertEqual(self.s.ingest(json.dumps(mixed),T,2)['rows'],1)
        self.assertEqual(self.s.latest[key][3],'77')
        self.assertEqual(self.s.latest[key][5],'WSS|BTC-USDT-SWAP|trades|1004')

    def test_p1_01_clock_rollback_invalidates_session_and_rejects_old_acks_and_data(self):
        self.populate(T,100)
        self.assertEqual(self.s.health(T,100)['state'],'FRESH')
        # Clock rollback invalidates session and clears old ACKs and latest data
        self.assertEqual(self.s.health(T,99)['state'],'BLIND')
        self.assertFalse(self.s.connected)
        self.assertTrue(self.s.invalidated)
        self.assertEqual(len(self.s.acks),0)
        self.assertEqual(len(self.s.latest),0)
        # Ingesting new data on the invalidated session without reset(connected=True) and 4 new ACKs is rejected
        key=sorted(c.STREAMS)[0]
        with self.assertRaisesRegex(ValueError,'SESSION_REQUIRED'):
            self.s.ingest(frame(key,T,ident='post-rb'),T,101)
        self.assertEqual(self.s.health(T,101)['state'],'BLIND')

    def test_bad_second_row_atomic_reject_keeps_raw(self):
        doc=json.loads(frame(('ETH-USDT-SWAP','trades')))
        doc['data'].append(dict(doc['data'][0],tradeId='2',instId='BTC-USDT-SWAP'))
        with self.assertRaisesRegex(ValueError,'INSTRUMENT'):self.s.ingest(json.dumps(doc),T,1)
        self.assertEqual(len(self.rows('market_snapshots')),0)
        self.assertEqual(len(self.rows('raw_payloads')),1)
        self.assertEqual(self.s.health(T,1)['state'],'BLIND')

    def test_conflict_rolls_back_other_rows(self):
        key=('ETH-USDT-SWAP','trades');self.s.ingest(frame(key),T,1)
        doc=json.loads(frame(key,ident='new'));doc['data'].append(dict(doc['data'][0],tradeId='1',px='101'))
        with self.assertRaisesRegex(ValueError,'CONFLICTING_EVENT_ID'):self.s.ingest(json.dumps(doc),T,1)
        self.assertEqual(len(self.rows('market_snapshots')),1)

    def test_future_stale_nan_and_server_error(self):
        for raw in (frame(('ETH-USDT-SWAP','trades'),T+timedelta(seconds=1)),
                    frame(('ETH-USDT-SWAP','trades'),T-timedelta(seconds=121)),
                    frame(('ETH-USDT-SWAP','trades'),price='NaN'),'{"event":"error","code":"bad"}'):
            with self.subTest(raw=raw):
                self.s.reset(connected=True)
                with self.assertRaises((ValueError,KeyError)):self.s.ingest(raw,T,1)
        self.assertEqual(len(self.rows('market_snapshots')),0)

    def test_control_messages_never_become_prices(self):
        for k in c.STREAMS:self.s.ingest(ack(k),T,1)
        self.assertEqual(self.s.ingest('pong',T,1)['kind'],'PONG')
        self.assertEqual(len(self.rows('market_snapshots')),0)
        self.assertEqual(self.s.health(T,1)['state'],'BLIND')

    def test_restart_does_not_adopt_old_healthy_state(self):
        self.populate();self.s.checkpoint(T,1)
        restarted=c.Sink(self.db,mode='SYNTHETIC_REPLAY');restarted.reset()
        self.assertEqual(restarted.checkpoint(T+timedelta(seconds=1),2)['state'],'BLIND')
        self.assertTrue(all(r['last_success_at'] is not None for r in self.rows('track_heartbeats')[-4:]))

    def test_wall_or_monotonic_rollback_blinds(self):
        self.populate();self.s.health(T,100)
        self.assertEqual(self.s.health(T,99)['state'],'BLIND')

    def test_source_modes_isolated_and_step10a_unchanged(self):
        self.populate()
        with self.assertRaisesRegex(ValueError,'SEPARATE_DATABASE'):c.Sink(self.db,mode=c.REAL)
        o=sentinel.Observation('ETH-USDT-SWAP','TRADE','100',T.isoformat(),T.isoformat(),'x',c.REAL)
        with self.assertRaisesRegex(ValueError,'REAL_SOURCE_NOT_ADMITTED'):
            sentinel.OfflineSentinel().ingest(o,decision_at=T.isoformat())

    def test_database_integrity_and_foreign_keys(self):
        self.populate();self.s.checkpoint(T,1)
        with self.db.read() as r:
            self.assertEqual(r.execute('PRAGMA integrity_check')[0][0],'ok')
            self.assertEqual(r.execute('PRAGMA foreign_key_check'),[])

    def test_archived_official_samples_replay_is_not_live(self):
        fixture=json.loads((Path(__file__).with_name('ws_smoke_samples.json')).read_text())
        with tempfile.TemporaryDirectory() as td:
            db=c.bus.Bus(Path(td)/'replay.sqlite');db.initialize()
            s=c.Sink(db,mode='RESEARCH_IMPORT_UNVERIFIED');s.reset(connected=True)
            for sample in fixture['samples'].values():
                self.assertEqual(hashlib.sha256(sample['raw'].encode()).hexdigest(),sample['sha256'])
                self.assertEqual(s.ingest(sample['raw'],c.when(sample['received_at_utc']),1)['rows'],1)
            with db.read() as r:
                rows=r.execute('SELECT * FROM market_snapshots')
                self.assertEqual(len(rows),4)
                self.assertTrue(all(x['source_type']=='RESEARCH_IMPORT_UNVERIFIED' for x in rows))
            self.assertFalse(s.health(T+timedelta(seconds=1),2)['live_candidate'])


class RuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def test_actual_runner_socket_ownership_reconnect_resubscribe(self):
        # Offline socket test double; explicitly not an OKX connection.
        with tempfile.TemporaryDirectory() as td:
            db=c.bus.Bus(Path(td)/'run.sqlite');db.initialize()
            sockets=[]
            class Socket:
                async def __aenter__(self):return self
                async def __aexit__(self,*_):pass
                async def send(self,data):self.sent.append(data)
                async def recv(self):
                    if not self.incoming:raise OSError('OFFLINE_DISCONNECT')
                    return self.incoming.pop(0)
                def __init__(self):
                    at=c.utcnow();self.sent=[]
                    self.incoming=[a for k in sorted(c.STREAMS) for a in (ack(k),frame(k,at,ident=str(len(sockets))))]
            def connection(url,**kw):
                self.assertEqual(url,c.URL);self.assertIsNone(kw['proxy'])
                self.assertTrue(kw['ssl'].check_hostname)
                s=Socket();sockets.append(s);return s
            with patch.object(c,'NoRedirect',side_effect=connection),patch.object(c.asyncio,'sleep',new=AsyncMock()):
                r=await c.run(db,seconds=2,max_connections=2,mode='SYNTHETIC_REPLAY')
            self.assertEqual(r['attempts'],2)
            self.assertTrue(r['ever_four_stream_fresh'])
            self.assertEqual(c.exit_code(r),0)
            self.assertEqual(r['status'],'BLIND')
            for s in sockets:self.assertEqual(json.loads(s.sent[0]),dict(op='subscribe',args=c.SUBS))

    async def test_global_budget_not_reset_by_reconnect(self):
        with tempfile.TemporaryDirectory() as td:
            db=c.bus.Bus(Path(td)/'run.sqlite');db.initialize()
            class Socket:
                async def __aenter__(self):return self
                async def __aexit__(self,*_):pass
                async def send(self,data):pass
                async def recv(self):return ack(sorted(c.STREAMS)[0])
            with patch.object(c,'NoRedirect',return_value=Socket()):
                r=await c.run(db,seconds=2,max_connections=3,max_frames=1,mode='SYNTHETIC_REPLAY')
            self.assertEqual(r['frames'],1);self.assertEqual(r['attempts'],1)
            self.assertEqual(c.exit_code(r),2)
            self.assertEqual(r['status'],'BLIND')

    async def test_p1_01_clock_rollback_triggers_disconnect_reconnect_and_four_stream_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            db=c.bus.Bus(Path(td)/'p1_01_run.sqlite');db.initialize()
            sockets=[];rolled=[False];now_ref=[T]
            class Socket:
                async def __aenter__(self):return self
                async def __aexit__(self,*_):pass
                async def send(self,data):self.sent.append(data)
                async def recv(self):
                    if not self.incoming:raise OSError('EOF')
                    msg=self.incoming.pop(0)
                    if len(sockets)==1 and len(self.incoming)==4 and not rolled[0]:
                        rolled[0]='ARMED'
                    return msg
                def __init__(self):
                    self.sent=[];idx=len(sockets)
                    if idx==0:
                        # Socket 1 has 8 valid frames (4 ACKs + 4 data), plus 4 stale frames that must NEVER be consumed after rollback
                        self.incoming=[a for k in sorted(c.STREAMS) for a in (ack(k),frame(k,T,ident='s1-1',price='100'))]+[
                            frame(k,T,ident='s1-should-not-consume',price='105') for k in sorted(c.STREAMS)]
                    else:
                        # Socket 2 sends 4 new ACKs + 4 new data frames at T+2s and then stays alive until end
                        t2=T+timedelta(seconds=2)
                        self.incoming=[a for k in sorted(c.STREAMS) for a in (ack(k),frame(k,t2,ident='s2-1',price='200'))]
            def fake_utcnow():
                if rolled[0]=='ARMED':
                    rolled[0]='ROLLBACK_NOW'
                    return T
                if rolled[0]=='ROLLBACK_NOW':
                    rolled[0]='RECOVERED_CLOCK'
                    return T-timedelta(seconds=5)
                if rolled[0]=='RECOVERED_CLOCK':
                    return T+timedelta(seconds=2)
                return T
            def connection(url,**kw):
                s=Socket();sockets.append(s);return s
            with patch.object(c,'NoRedirect',side_effect=connection), \
                 patch.object(c,'utcnow',side_effect=fake_utcnow), \
                 patch.object(c.asyncio,'sleep',new=AsyncMock()):
                r=await c.run(db,seconds=3,max_connections=2,mode='SYNTHETIC_REPLAY')
            # Socket 1 exited immediately after frame 8 when rollback occurred, leaving its 4 trailing frames unconsumed!
            self.assertEqual(len(sockets),2)
            self.assertEqual(len(sockets[0].incoming),4)
            self.assertEqual(r['attempts'],2)
            self.assertEqual(r['frames'],16)
            self.assertTrue(any(e['message']=='SESSION_INVALIDATED' for e in r['errors']))
            for s in sockets:self.assertEqual(json.loads(s.sent[0]),dict(op='subscribe',args=c.SUBS))
            with db.read() as r_db:
                snaps=r_db.execute('SELECT price FROM market_snapshots')
                self.assertEqual([x['price'] for x in snaps[-4:]],['200']*4)

    async def test_p1_03_independent_timer_enforces_120s_blind_under_silence_single_stream_and_half_open(self):
        # Covers: (1) single-stream silence while 3 streams update, (2) total silence, (3) 120s/121s boundary, (4) half-open connection ping/pong timeout
        with tempfile.TemporaryDirectory() as td:
            db=c.bus.Bus(Path(td)/'p1_03_timer.sqlite');db.initialize()
            mono=[1.0];cp_log=[];wait_calls=[]
            class TimedSocket:
                async def __aenter__(self):return self
                async def __aexit__(self,*_):pass
                async def send(self,data):self.sent.append(data)
                def __init__(self):
                    self.sent=[];self.phase=0
                    self.init=[a for k in sorted(c.STREAMS) for a in (ack(k),frame(k,T+timedelta(seconds=1),ident='1',price='100'))]
                async def recv(self):
                    if self.init:return self.init.pop(0)
                    self.phase+=1
                    if self.phase in (1,2,3):
                        # At t=105.0s, refresh 3 streams while stream[3] stays at t=1.0s (expires at t=121.0s)
                        mono[0]=105.0
                        k=sorted(c.STREAMS)[self.phase-1]
                        return frame(k,T+timedelta(seconds=105),ident='2',price='101')
                    if self.phase==4:
                        # Jump to 120.0s so the 1.0s timer lands at exact 120s boundary (t=121.0s)
                        mono[0]=120.0
                        raise asyncio.TimeoutError()
                    if self.phase==5:
                        # Next 1.0s timer tick lands at t=122.0s (121.0s age > 120s TTL -> BLIND!)
                        raise asyncio.TimeoutError()
                    if self.phase==6:
                        # Advance to 20s since last_rx (105+20=125s) so half-open ping is sent
                        mono[0]=124.0
                        raise asyncio.TimeoutError()
                    if self.phase==7:
                        # Advance 20s after ping_sent (125+20=145s) so PONG_TIMEOUT aborts connection
                        mono[0]=144.0
                        raise asyncio.TimeoutError()
                    raise OSError('DONE')
            async def fake_wait_for(coro,timeout):
                wait_calls.append((round(mono[0],3),round(timeout,3)))
                try:return await coro
                except asyncio.TimeoutError:
                    mono[0]+=timeout
                    raise
            orig_cp=c.Sink.checkpoint
            def spy_cp(sink_self,now,m):
                st=orig_cp(sink_self,now,m)
                cp_log.append((round(m,3),st['state'],dict(st['tracks'])))
                return st
            sock=TimedSocket()
            with patch.object(c,'NoRedirect',return_value=sock), \
                 patch.object(c.time,'monotonic',side_effect=lambda:mono[0]), \
                 patch.object(c,'utcnow',side_effect=lambda:T+timedelta(seconds=mono[0])), \
                 patch.object(c.asyncio,'wait_for',side_effect=fake_wait_for), \
                 patch.object(c.Sink,'checkpoint',spy_cp), \
                 patch.object(c.asyncio,'sleep',return_value=None):
                r=await c.run(db,seconds=165,max_connections=1,mode='SYNTHETIC_REPLAY')
            # 1. Every wait_for timeout is bounded to <= 1.0s (never blocking for 20s across the 120s boundary)
            self.assertTrue(all(t<=1.0 for _,t in wait_calls))
            # 2. At t=121.0s (exact 120.0s age for stream[3] ingested at t=1.0s), state is still FRESH
            at_121=[st for m,st,_ in cp_log if m==121.0]
            self.assertEqual(at_121,['FRESH'])
            # 3. Within <= 1.0s scheduling tolerance after 120s TTL (at t=122.0s), single silent stream[3] drives state to BLIND while other 3 tracks remain FRESH
            at_122=[(st,tr) for m,st,tr in cp_log if m==122.0]
            self.assertEqual(len(at_122),1)
            self.assertEqual(at_122[0][0],'BLIND')
            self.assertEqual(list(at_122[0][1].values()).count('FRESH'),3)
            self.assertEqual(list(at_122[0][1].values()).count('BLIND'),1)
            # 4. Under continued half-open silence, connector sends 'ping' after 20s silence and aborts with PONG_TIMEOUT after 20s without pong
            self.assertIn('ping',sock.sent)
            self.assertTrue(any(e['message']=='PONG_TIMEOUT' for e in r['errors']))


if __name__=='__main__':unittest.main()
