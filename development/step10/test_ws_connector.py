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
            with self.subTest(raw=raw),self.assertRaises((ValueError,KeyError)):self.s.ingest(raw,T,1)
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


if __name__=='__main__':unittest.main()
