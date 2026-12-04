from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from datetime import timedelta
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import crypto_warmup as h
import supplemental as s
from causal_receipts import as_known
from test_crypto_collector import NOW,kline,wire
c=h.c
b=h.bus
INST='ETH-USDT-SWAP'
NOW=c.when(c.boundary(NOW,'1H'))+timedelta(minutes=1)


class Mock:
    mode=c.MOCK
    def __init__(self,*payloads):
        self.queue=list(payloads); self.calls=[]
    def get(self,*args):
        self.calls.append(h.target(*args))
        return 200,self.queue.pop(0),None,None


class Tests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup)
        self.db=b.Bus(Path(d.name)/'s.sqlite');self.db.initialize()
    def query(self,sql):
        with self.db.read() as r:return r.execute(sql)
    def runner(self,*pages,limit=42):
        t=Mock(*pages)
        return h.Backfill(self.db,t,clock=lambda:NOW,sleep=lambda _:None,limit=limit),t

    def test_152_closed_bars_cross_page_and_replay_idempotence(self):
        end=c.when(c.boundary(NOW,'1H'))
        step=timedelta(hours=1)
        a=wire(kline(end,'0'),*(kline(end-step*i) for i in range(1,100)))
        z=wire(*(kline(end-step*i) for i in range(100,153)))
        run,transport=self.runner(a,z)
        r=run.series('BARS',INST,'1H')
        self.assertEqual((r['state'],r['integer_points']),('COMPLETE',152))
        self.assertIn('limit=300',transport.calls[0])
        self.assertIn('after='+str(c.millis(end-step*99)),transport.calls[1])
        run,_=self.runner(a,z)
        self.assertEqual(run.series('BARS',INST,'1H')['missing_at'],[])
        self.assertEqual(self.query('SELECT count(*) FROM market_bars')[0][0],152)
        ev=os.environ.get('STEP03_REMEDIATION_EVIDENCE')
        if ev:
            ev=Path(ev)
            self.db.checkpoint()
            with closing(sqlite3.connect(self.db.path)) as src, closing(sqlite3.connect(ev/'warmup_mock.sqlite')) as dst, dst:
                src.backup(dst)
                self.assertEqual(src.execute('PRAGMA integrity_check').fetchone(),('ok',))
                self.assertEqual(src.execute('PRAGMA foreign_key_check').fetchall(),[])
                doc=dict(integrity='ok',schema_sha256=b.schema_hash(src),
                         ddl={n:b.migration_hash(n) for n in b.MIGRATIONS},
                         coverage=r,live_gets=0,source=c.MOCK,
                         raw_sha256=[x[0] for x in src.execute('select sha256 from raw_payloads')])
                (ev/'remediation_summary.json').write_text(json.dumps(doc,indent=2)+'\n')

    def test_300_bar_response_and_unclosed_or_missing_candle(self):
        end=c.when(c.boundary(NOW,'1H'))
        step=timedelta(hours=1)
        data=wire(kline(end,'0'),*(kline(end-step*i) for i in range(1,301) if i!=30))
        run,_=self.runner(data)
        r=run.series('BARS',INST,'1H')
        self.assertEqual(r['state'],'GAPPED_OR_UNPROVEN')
        self.assertEqual(r['missing_at'],[c.iso(end-step*30)])
        self.assertEqual(self.query('SELECT count(*) FROM history_coverage')[0][0],1)

    def test_w3_window_all_existing_intervals_and_assets(self):
        for inst in c.ASSETS:
            for bar,seconds in c.WIDTH.items():
                end=c.when(c.boundary(NOW,bar))
                step=timedelta(seconds=seconds)
                run,_=self.runner(wire(*(kline(end-step*i) for i in range(1,153))))
                self.assertEqual(run.series('BARS',inst,bar)['state'],'COMPLETE',(inst,bar))
        self.assertEqual(self.query('SELECT count(*) FROM market_bars')[0][0],1520)

    def test_oi_history_is_not_snapshot_and_48_hour_gap(self):
        t=c.when(c.boundary(NOW,'1H'))
        rows=[[str(c.millis(t-timedelta(hours=i))),'12','0.12','300'] for i in range(49) if i!=12]
        run,tr=self.runner(wire(*rows))
        r=run.series('OI_1H',INST)
        self.assertEqual(r['integer_points'],47)
        self.assertEqual(r['missing_at'],[c.iso(t-timedelta(hours=12))])
        self.assertIn('/rubik/stat/contracts/open-interest-history?',tr.calls[0])
        self.assertIn('period=1H',tr.calls[0])
        self.assertTrue(all('|OI_1H|' in row[0] for row in self.query('SELECT record_key FROM derivatives')))
        with self.assertRaisesRegex(ValueError,'OI_HISTORY_SHAPE'):
            h.decode(wire({'instId':INST,'oi':'3','ts':str(c.millis(NOW))}),'OI_1H',INST,None,NOW,None)
        run,_=self.runner(wire(*rows,[str(c.millis(t-timedelta(hours=12))),'12','0.12','300']))
        self.assertEqual(run.series('OI_1H',INST)['state'],'COMPLETE')

    def test_actual_funding_retains_irregular_settlement_clock_and_gap(self):
        def f(hour):
            return dict(instId=INST,instType='SWAP',fundingTime=str(c.millis(NOW-timedelta(hours=hour))),
                        fundingRate='0.002',realizedRate='-0.001')
        run,_=self.runner(wire(f(3),f(7),f(23),f(55)))
        r=run.series('SETTLED_FUNDING',INST)
        self.assertEqual((r['state'],r['integer_points']),('ARCHIVE_WINDOW_SCANNED',3))
        self.assertEqual(r['funding_schedule_complete'],'UNPROVEN')
        rows=self.query('SELECT value,event_time,settlement_at FROM derivatives')
        self.assertTrue(all(x[0]=='-0.001' and x[1]==x[2] for x in rows))
        run,_=self.runner(wire(f(3)),wire())
        self.assertEqual(run.series('SETTLED_FUNDING',INST)['state'],'GAPPED_OR_UNPROVEN')
        bad=f(3);del bad['realizedRate']
        with self.assertRaises(KeyError):
            h.decode(wire(bad),'SETTLED_FUNDING',INST,None,NOW,None)

    def test_nonexclusive_oi_funding_cursor_and_request_budget(self):
        ts=c.millis(NOW-timedelta(minutes=1))
        with self.assertRaisesRegex(ValueError,'NONEXCLUSIVE_CURSOR'):
            h.decode(wire([str(ts),'1','2','3']),'OI_1H',INST,None,NOW,ts)
        run,_=self.runner(wire(kline(c.when(c.boundary(NOW,'1H'))-timedelta(hours=1))),limit=1)
        self.assertIn('HISTORY_BUDGET_EXHAUSTED',run.series('BARS',INST,'1H')['errors'])

    def fixture(self,kind,subject,days,details,values):
        end=NOW-timedelta(days=1)
        return dict(kind=kind,subject=subject,window_start_at=c.iso(end-timedelta(days=days)),
                    window_end_at=c.iso(end),scope=dict(methodology='fixture methodology',**details),values=values)

    def test_liquidations_coverage_and_shares(self):
        d=self.fixture('LIQUIDATION_SUMMARY','ETH',1,dict(unit='USD',venue_ids=['OKX'],coverage='PARTIAL_FEED'),
                       dict(long_usd='75',short_usd='25'))
        f=s.parse(json.dumps(d),c.iso(NOW))
        self.assertEqual(json.loads(f['metrics_json'])['long_share'],'0.75')
        d['scope']['coverage']='GLOBAL'
        with self.assertRaisesRegex(ValueError,'NO_GLOBAL'):
            s.parse(json.dumps(d),c.iso(NOW))
        self.assertEqual(s.status()['LIQUIDATION_SUMMARY']['state'],'UNAVAILABLE')

    def test_etf_and_30d_supply_revisions(self):
        def put(x,dt):
            return s.ingest_mock(self.db,json.dumps(x).encode(),c.iso(dt),'TEST_PROVIDER')
        x=self.fixture('ETF_NET_FLOW','BTC',1,dict(unit='USD',market='US',fund_ids=['DEMO']),
                       dict(net_usd='-12'))
        first=put(x,NOW); self.assertEqual(first,put(x,NOW))
        x['values']['net_usd']='-11'
        self.assertNotEqual(first,put(x,NOW+timedelta(seconds=1)))
        x['subject']='ETH'; put(x,NOW+timedelta(seconds=2))
        d=self.fixture('STABLECOIN_SUPPLY_CHANGE','USDT',30,
                       dict(unit='TOKEN_UNITS',chain_ids=['CHAIN'],supply_basis='CIRCULATING'),
                       dict(opening_supply='10',closing_supply='8'))
        put(d,NOW)
        self.assertEqual(len(self.query('SELECT * FROM supplemental_observations')),4)
        self.assertEqual(json.loads(s.parse(json.dumps(d),c.iso(NOW))['metrics_json'])['change_units'],'-2')

    def quote(self,key,received,start,role,value,*,derived=None):
        body=value.encode(); source=c.REAL if role=='DIRECT' else 'RESEARCH_IMPORT_UNVERIFIED'
        with self.db.submit() as w:
            rid=w.raw(receipt_key=key,source_type=source,source='OKX',http_status=200,
                      request=dict(started_at=start,host=c.HOST,kind='TRADE',method='GET',ingest_role=role,
                                   bounded_body_complete=True),body=body,system_received_at=received,
                      sha256=b.digest(body))
            old=w.latest('market_snapshots','same' if role=='DIRECT' else key)
            w.append('market_snapshots',raw_id=rid,record_key='same' if role=='DIRECT' else key,
                     revision=old['revision']+1 if old else 1,event_time=c.iso(NOW-timedelta(minutes=30)),
                     system_received_at=received if derived is None else derived,first_published_at=None,
                     exchange='OKX',instrument=INST,price_basis='TRADE',price=value,field_path='last')
        return b.digest(body)

    def test_causal_null_publication_real_as_received_and_research_never_backdated(self):
        start=c.iso(NOW-timedelta(seconds=1)); received=c.iso(NOW)
        pins={'a':self.quote('a',received,start,'DIRECT','100')}
        later=c.iso(NOW+timedelta(minutes=1))
        pins['b']=self.quote('b',later,received,'DIRECT','110')
        pins['archive']=self.quote('archive',later,received,'HISTORICAL_IMPORT','120')
        self.assertEqual(as_known(self.db,'market_snapshots',start,pins,include_research=True),[])
        before=as_known(self.db,'market_snapshots',received,pins,include_research=True)
        self.assertEqual([(r['price'],r['first_published_at'],r['PIT_VALID']) for r in before],[('100',None,0)])
        self.assertEqual([r['price'] for r in as_known(self.db,'market_snapshots',later,pins)],['110'])
        self.assertEqual(len(self.query('SELECT * FROM market_snapshots')),3)
        self.assertEqual({r['evidence_role'] for r in as_known(self.db,'market_snapshots',later,pins,include_research=True)},
                         {'DIRECT_RECEIPT','RESEARCH_AS_RECEIVED'})
        self.assertEqual(as_known(self.db,'market_snapshots',later,{'a':'incorrect'}),[])

    def test_invalid_receipt_missing_time_mismatch_and_clock_reversal(self):
        for invalid in (None,'bad'):
            with self.assertRaisesRegex(ValueError,'TIME_WITH_OFFSET_REQUIRED'):
                self.quote('x',invalid,c.iso(NOW),'DIRECT','100')
        with self.assertRaisesRegex(ValueError,'SOURCE_CLOCK'):
            self.quote('x',c.iso(NOW),c.iso(NOW),'DIRECT','100',derived=c.iso(NOW-timedelta(minutes=1)))
        pin=self.quote('x',c.iso(NOW),c.iso(NOW+timedelta(seconds=1)),'DIRECT','100')
        with self.assertRaisesRegex(ValueError,'CAUSAL_RECEIPT_CLOCK'):
            as_known(self.db,'market_snapshots',c.iso(NOW),{'x':pin})

    def test_v3_v4_upgrade_failed_transaction_and_reopen(self):
        q=self.db.path.parent/'v3.sqlite'
        with closing(sqlite3.connect(q)) as conn, conn:
            conn.execute('PRAGMA journal_mode=WAL')
            for n in (1,2,3):
                for ddl in b.MIGRATIONS[n]:conn.execute(ddl)
                conn.execute('INSERT INTO schema_migrations VALUES (?,?)',(n,b.migration_hash(n)))
            conn.execute(f'PRAGMA application_id={b.APP_ID}')
            conn.execute('PRAGMA user_version=3')
            conn.execute('INSERT INTO raw_payloads VALUES (1,?, ?, ?, ?, ?, ?, ?, ?)',
                         ('old',c.MOCK,'test','{}',None,c.iso(NOW),b.digest(b'old'),b'old'))
        self.assertEqual([b.migration_hash(n) for n in (1,2,3)],[
            '2265359b9aec344ee6e08b9e89ba7f7f885e362a617248028d02b76e92e67a7d',
            '0b4f8fc9bacd9c7b33962e1f61810a980ce29116eeba292972608ef071841fef',
            'e9b75d0ff6a23931c7ba7bd77071780096b69bf497d76c92dbcf8779c377f841'])
        with patch.dict(b.MIGRATIONS,{4:(*b.MIGRATIONS[4],'BAD SQL')}):
            with self.assertRaises(sqlite3.OperationalError):b.Bus(q).initialize()
        with closing(sqlite3.connect(q)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone(),(3,))
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_schema WHERE name='history_coverage'").fetchone())
        b.Bus(q).initialize()
        db=b.Bus(q); db.initialize()
        with db.read() as r:
            self.assertEqual(r.execute('PRAGMA user_version')[0][0],b.VERSION)
            self.assertEqual(r.execute('SELECT body FROM raw_payloads')[0][0],b'old')


if __name__=='__main__':
    unittest.main(verbosity=2)
