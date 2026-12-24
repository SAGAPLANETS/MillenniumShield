import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import crypto_collector as c
b=c.bus
ETH,BTC=c.ASSETS
NOW=c.datetime(2026,9,1,12,1,tzinfo=c.timezone.utc)

def wire(*rows):
    return json.dumps({'code':'0','data':list(rows)},separators=(',',':')).encode()
def kline(opened,confirm='1'):
    return [str(c.millis(opened)),'100','105','95','102','4','0.4','40',confirm]
def quote(inst,t,field,value='101'):
    return dict(instId=inst,ts=str(c.millis(t)),**{field:value})
class Mock:
    mode=c.MOCK
    def __init__(self):self.queue=[];self.calls=[]
    def get(self,*args):
        self.calls.append(args)
        response=self.queue.pop(0)
        if isinstance(response,Exception):raise response
        return (200,response,None) if isinstance(response,bytes) else response

class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.db=b.Bus(Path(tmp.name)/'test.sqlite');self.db.initialize()
        self.t=NOW;self.mock=Mock()
        self.runr=c.Collector(self.db,self.mock,clock=lambda:self.t,sleep=lambda _:None,monotonic=lambda:1)
    def query(self,sql,*args):
        with self.db.read() as r:return r.execute(sql,args)
    def quotes(self,t):
        return [wire(quote(i,t,f)) for i in c.ASSETS for f in ('last','markPx')]
    def test_fast_identity_and_duplicate_does_not_restore(self):
        body=self.quotes(self.t)
        self.mock.queue.extend(body);self.runr.fast()
        self.assertEqual(len(self.query('SELECT * FROM market_snapshots')),4)
        self.assertEqual({tuple(r) for r in self.query('SELECT DISTINCT price_basis,field_path FROM market_snapshots')},
                         {('TRADE','last'),('MARK','markPx')})
        self.t+=timedelta(minutes=3);self.mock.queue.extend(body);self.runr.fast()
        self.assertEqual(c.status(self.db,self.t)[ETH+'|TRADE']['state'],'BLIND')
        self.assertEqual(len(self.query('SELECT * FROM market_snapshots')),4)
        self.mock.queue.extend(self.quotes(self.t));self.runr.fast()
        self.assertEqual(c.status(self.db,self.t)[ETH+'|MARK']['state'],'FRESH')
        self.assertEqual(len(self.query('SELECT * FROM market_snapshots')),8)
        with closing(sqlite3.connect(self.db.path)) as r:
            self.assertEqual(r.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertEqual(r.execute('PRAGMA foreign_key_check').fetchall(),[])
            self.assertEqual(r.execute('PRAGMA journal_mode').fetchone()[0],'wal')
            ev=os.environ.get('STEP02_EVIDENCE')
            if ev:
                raws=[dict(row) for row in self.query('SELECT * FROM raw_payloads ORDER BY id')]
                for raw in raws:
                    body=raw.pop('body')
                    self.assertEqual(hashlib.sha256(body).hexdigest(),raw['sha256'])
                    raw['body_utf8']=body.decode('utf-8')
                evidence=dict(source=c.MOCK,public_market_gets=0,schema_sha256=b.schema_hash(r),
                    v1_migration_sha256=b.migration_hash(1),v2_migration_sha256=b.migration_hash(2),
                    integrity='ok',foreign_key_errors=[],journal='wal',status=c.status(self.db,self.t),raws=raws)
                (Path(ev)/'mock_receipts.json').write_text(json.dumps(evidence,indent=2)+'\n',encoding='utf-8')
    def test_disconnect_recovery_separate_ttl(self):
        self.mock.queue.extend(self.quotes(self.t))
        self.runr.fast()
        at=c.when(c.boundary(self.t,'15m'))
        self.mock.queue.append(wire(kline(at-timedelta(minutes=15)),kline(at-timedelta(minutes=45))))
        self.runr.bars(ETH,'15m')
        self.t+=timedelta(minutes=3)
        self.mock.queue.extend([TimeoutError() for _ in range(8)])
        self.runr.fast()
        health=c.status(self.db,self.t)
        self.assertEqual(health[ETH+'|MARK']['state'],'BLIND')
        self.assertEqual(health[ETH+'|BARS|15m']['state'],'FRESH')
        self.assertEqual(len(self.query('SELECT * FROM raw_payloads WHERE http_status IS NULL')),8)
        self.mock.queue.extend(self.quotes(self.t));self.runr.fast()
        self.assertEqual(c.status(self.db,self.t)[BTC+'|TRADE']['state'],'FRESH')
    def test_backfill_bootstrap_and_restart_gap(self):
        end=c.when(c.boundary(self.t,'15m'));step=timedelta(minutes=15)
        self.mock.queue.append(wire(kline(end,'0'),kline(end-step),kline(end-step),kline(end-2*step),
                                    kline(end-4*step)))
        self.assertEqual(len(self.runr.bars(ETH,'15m')),1)
        self.assertEqual(len(self.query('SELECT * FROM market_bars')),2)
        self.assertEqual(c.status(self.db,self.t)[ETH+'|BARS|15m']['missing_bars'],1)
        restart=c.Collector(self.db,self.mock,clock=lambda:self.t,sleep=lambda _:None,monotonic=lambda:1)
        self.mock.queue.extend([wire(kline(end-step)),wire(kline(end-3*step),kline(end-2*step))])
        self.assertEqual(restart.bars(ETH,'15m'),[])
        self.assertEqual(self.mock.calls[-1][-1],c.millis(end-step))
        self.assertEqual(len(self.query('SELECT * FROM market_bars')),3)
        self.assertEqual(len(self.query('SELECT * FROM collection_gaps')),1)
        self.assertEqual(c.status(self.db,self.t)[ETH+'|BARS|15m']['missing_bars'],0)
    def test_bounded_unrecoverable_gap_and_open_only(self):
        self.runr.pages=1
        end=c.when(c.boundary(self.t,'1H'))
        self.mock.queue.append(wire(kline(end,'0')))
        self.assertEqual(len(self.runr.bars(ETH,'1H')),1)
        self.assertEqual(len(self.query('SELECT * FROM market_bars')),0)
        self.assertEqual(c.status(self.db,self.t)[ETH+'|BARS|1H']['missing_bars'],3)
    def test_funding_oi_units_and_schedule(self):
        due=self.t+timedelta(minutes=15); due_ms=str(c.millis(due))
        projected=quote(ETH,self.t,'fundingRate','0.003');projected['fundingTime']=due_ms
        self.mock.queue.append(wire(projected))
        self.runr.heartbeat(ETH+'|PREDICTED_FUNDING',self.runr.once('PREDICTED_FUNDING',ETH),1800)
        self.t+=timedelta(minutes=31)
        old_due=str(c.millis(due-timedelta(hours=1)))
        self.mock.queue.append(wire(dict(instId=ETH,fundingTime=old_due,realizedRate='-0.001',fundingRate='0.2')))
        r=self.runr.once('SETTLED_FUNDING',ETH)
        self.runr.heartbeat(ETH+'|SETTLED_FUNDING',r,1800,advanced=c.iso(self.t))
        self.assertEqual(c.status(self.db,self.t)[ETH+'|SETTLED_FUNDING']['state'],'STALE')
        self.mock.queue.extend([wire(dict(instId=ETH,fundingTime=due_ms,realizedRate='0.001',fundingRate='0.2')),
                                wire(quote(ETH,self.t,'oi','42'))])
        r=self.runr.once('SETTLED_FUNDING',ETH)
        self.runr.heartbeat(ETH+'|SETTLED_FUNDING',r,1800,advanced=c.iso(self.t))
        self.runr.once('OI',ETH)
        self.assertEqual(c.status(self.db,self.t)[ETH+'|SETTLED_FUNDING']['state'],'FRESH')
        self.assertEqual({tuple(r) for r in self.query('SELECT kind,value,unit FROM derivatives')},
            {('PREDICTED_FUNDING','0.003','RATE_FRACTION'),('SETTLED_FUNDING','-0.001','RATE_FRACTION'),
             ('SETTLED_FUNDING','0.001','RATE_FRACTION'),('OI','42','CONTRACTS')})
        self.mock.queue.append(wire(dict(instId=ETH,fundingTime=due_ms,fundingRate='0.7')))
        self.assertIsNotNone(self.runr.once('SETTLED_FUNDING',ETH)[-1])
    def test_clock_and_two_daily_boundaries(self):
        d=c.datetime(2026,9,1,0,0,tzinfo=c.timezone.utc)
        tz8=d-timedelta(hours=8)
        for bar,at in (('1D',tz8),('1Dutc',d)):
            self.assertEqual(c.boundary(d,bar),c.millis(at)//1000)
            c.decode(wire(kline(at-timedelta(days=1))), 'BARS',ETH,bar,d)
        with self.assertRaisesRegex(ValueError,'BAR_ALIGNMENT'):
            c.decode(wire(kline(tz8-timedelta(days=1))), 'BARS',ETH,'1Dutc',d)
        with self.assertRaisesRegex(ValueError,'CLOSED_FROM_FUTURE'):
            c.decode(wire(kline(d)), 'BARS',ETH,'1Dutc',d)
        self.mock.queue.append(wire(quote(ETH,self.t+timedelta(seconds=1),'last')))
        self.assertEqual(self.runr.once('TRADE',ETH)[-1],'FUTURE_MARKET_EVENT')
    def test_anomalous_and_exclusive_cursor_no_partial_derived_write(self):
        at=c.when(c.boundary(self.t,'15m'))-timedelta(minutes=15)
        a=kline(at);x=kline(at);x[4]='103'
        for raw,code in ((wire(a,x),'CONFLICTING_RESPONSE_ROWS'),(wire(),'EMPTY_OR_BAD_DATA'),
                         (wire(a,['x']),'BAR_FIELDS'),(b'{"code":"0","code":"0"}','DUPLICATE_JSON_KEY')):
            self.mock.queue.append(raw)
            self.assertEqual(self.runr.once('BARS',ETH,'15m')[-1],code)
        self.mock.queue.append(wire(a))
        self.assertEqual(self.runr.once('BARS',ETH,'15m',c.millis(at))[-1],'PAGINATION_NOT_EXCLUSIVE')
        self.assertFalse(self.query('SELECT * FROM market_bars'))
        self.assertEqual(len(self.query('SELECT * FROM raw_payloads')),5)
    def test_public_scope_no_redirect_no_private(self):
        for k,i in (('TRADE','ETH-USDT'),('/api/v5/trade/order',ETH),('ACCOUNT',ETH)):
            with self.assertRaisesRegex(ValueError,'PUBLIC_SCOPE_ONLY'):c.request_path(k,i)
        with patch.dict(os.environ,{'CODEX_PRIMARY_RUNTIME_ROOT':'managed'}):
            with self.assertRaisesRegex(ValueError,'BLOCKED_REAL_SOURCE'):
                c.PublicTransport('TEST-RECORD')
        self.mock.queue.append((307,b'redirect',None))
        self.assertEqual(self.runr.once('TRADE',ETH)[-1],'HTTP_STATUS')
        self.assertEqual(len(self.mock.calls),1)
    def test_v1_to_v2_transaction_rollback(self):
        p=self.db.path.parent/'original.sqlite'
        with closing(sqlite3.connect(p)) as db, db:
            db.execute('PRAGMA journal_mode=WAL')
            for sql in b.MIGRATIONS[1]:db.execute(sql)
            db.execute('INSERT INTO schema_migrations VALUES (?,?)',(1,b.migration_hash(1)))
            db.execute(f'PRAGMA application_id={b.APP_ID}');db.execute('PRAGMA user_version=1')
        self.assertEqual(b.migration_hash(1),'2265359b9aec344ee6e08b9e89ba7f7f885e362a617248028d02b76e92e67a7d')
        with patch.dict(b.MIGRATIONS,{2:(*b.MIGRATIONS[2],'INVALID SQL')}):
            with self.assertRaises(sqlite3.OperationalError):b.Bus(p).initialize()
        with closing(sqlite3.connect(p)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(),(1,))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_schema WHERE name='market_snapshots'").fetchone())
        upgraded=b.Bus(p);upgraded.initialize();upgraded.initialize()
        with upgraded.read() as r:self.assertEqual(r.execute('PRAGMA user_version')[0][0],b.VERSION)

if __name__=='__main__':unittest.main(verbosity=2)
