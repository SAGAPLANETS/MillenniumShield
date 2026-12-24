import hashlib
import json
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import macro_collector as m
b=m.bus
NOW=datetime(2026,11,12,18,tzinfo=timezone.utc)
UTC=timezone.utc
VIX=b'DATE,OPEN,HIGH,LOW,CLOSE\n11/10/2026,18,22,16,19.5\n'
WTI=b'observation_date,DCOILWTICO\n2026-11-10,75.50\n'
CPI=b'<table><tr><td>October 2026</td><td>Nov. 10, 2026</td><td>08:30 AM</td></tr></table>'
NFP=b'<table><tr><td>October 2026</td><td>Nov. 6, 2026</td><td>08:30 AM</td></tr></table>'
PCE=b'<table><tr><td>November 25 8:30 AM</td><td>Personal Income and Outlays, October 2026</td></tr></table>'
FED=b'<h4>2026 FOMC Meetings</h4><div class="fomc-meeting__month">October</div><div class="fomc-meeting__date">27-28</div>'
STATEMENT=b'<h3>Federal Reserve issues FOMC statement</h3><p>October 28, 2026</p><p>maintain the target range for the federal funds rate at 3-1/2 to 3-3/4 percent.</p>'
YIELDS=b'''<feed xmlns="http://www.w3.org/2005/Atom"
 xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata"
 xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices">
 <entry><content><m:properties><d:NEW_DATE>2026-11-10T00:00:00</d:NEW_DATE>
 <d:BC_2YEAR>3.50</d:BC_2YEAR><d:BC_10YEAR>4.20</d:BC_10YEAR></m:properties></content></entry></feed>'''


def actual(id,value,month='M10'):
    return json.dumps(dict(status='REQUEST_SUCCEEDED',Results=dict(series=[
        dict(seriesID=id,data=[dict(year='2026',period=month,value=value)])]))).encode()


class Mock:
    mode=m.crypto.MOCK
    def __init__(self, responses=()):
        self.responses=list(responses)
        self.calls=[]
    def get(self,key,now,release=None):
        self.calls.append(m.target(key,now,release))
        r=self.responses.pop(0)
        return m.Response(200,r) if isinstance(r,bytes) else r


class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=b.Bus(Path(tmp.name)/'test.sqlite')
        self.db.initialize()
        self.now=NOW

    def getter(self,*responses):
        mock=Mock(responses)
        engine=m.Collector(self.db,mock,clock=lambda:self.now,sleep=lambda _:None)
        return engine,mock

    def sql(self,query,*args):
        with self.db.read() as r:
            return r.execute(query,args)

    def test_official_contract_shapes_quotes_and_revision(self):
        engine,_=self.getter(YIELDS,WTI,VIX,VIX,VIX.replace(b'19.5',b'19.9'))
        self.assertEqual([engine.once(key)['inserted'] for key in ('treasury','wti','vix','vix','vix')],[2,1,1,0,1])
        self.assertEqual([tuple(r) for r in self.sql("SELECT value,revision FROM external_macro WHERE series='VIX' ORDER BY revision")],
                         [('19.5',1),('19.9',2)])
        with self.db.read() as r:
            rows=list(b.as_of(r,'external_macro',m.stamp(self.now)))
        self.assertEqual(len(rows),4)
        self.assertTrue(all(r['first_published_at'] is None for r in rows))
        ev=os.environ.get('STEP03_EVIDENCE')
        if ev:
            ev=Path(ev)
            self.db.checkpoint()
            with closing(sqlite3.connect(self.db.path)) as src, closing(sqlite3.connect(ev/'mock.sqlite')) as dst, dst:
                src.backup(dst)
                schema=b.schema_hash(src)
                self.assertEqual(src.execute('PRAGMA integrity_check').fetchone(),('ok',))
                self.assertEqual(src.execute('PRAGMA foreign_key_check').fetchall(),[])
            receipts=[]
            for row in self.sql('SELECT * FROM raw_payloads'):
                d=dict(row);raw=d.pop('body')
                self.assertEqual(hashlib.sha256(raw).hexdigest(),d['sha256'])
                d['body_utf8']=raw.decode()
                receipts.append(d)
            (ev/'mock_evidence.json').write_text(json.dumps(dict(schema_sha256=schema,
                migrations={i:b.migration_hash(i) for i in b.MIGRATIONS},integrity='ok',market_gets=0,
                receipts=receipts),indent=2)+'\n')

    def test_all_calendar_parsers_and_actual_series(self):
        engine,mock=self.getter(CPI,NFP,PCE,FED,actual('CUSR0000SA0','324.7'),
                                actual('CES0000000001','159242'),STATEMENT,
                                b'observation_date,PCEPI\n2026-10-01,132.1\n',
                                b'observation_date,PCEPI\n2026-10-01,132.1\n')
        for k in ('cpi_calendar','nfp_calendar','pce_calendar','fomc_calendar','cpi_actual','nfp_actual','fomc_actual'):
            self.assertIsNone(engine.once(k)['error'],k)
        self.assertIn('monetary20261028a.htm',mock.calls[-1][1])
        self.assertEqual(engine.once('pce_actual')['error'],'ACTUAL_BEFORE_SCHEDULE')
        self.now=datetime(2026,11,25,14,tzinfo=UTC)
        self.assertIsNone(engine.once('pce_actual')['error'])
        self.assertEqual(len(self.sql("SELECT * FROM macro_events WHERE kind='ACTUAL'")),4)
        self.assertEqual(len(self.sql("SELECT * FROM macro_events WHERE first_published_at IS NOT NULL")),0)
        self.assertEqual(m.surprise(self.db,'CPI','2026-10',self.now,actual_provider='BLS',consensus_provider='X')['state'],
                         'UNAVAILABLE')

    def test_schedule_revision_no_lookahead(self):
        engine,_=self.getter(CPI,CPI.replace(b'10, 2026',b'12, 2026'))
        engine.once('cpi_calendar')
        self.now+=timedelta(minutes=2)
        engine.once('cpi_calendar')
        self.assertEqual(len(self.sql("SELECT * FROM macro_events")),2)
        self.assertNotEqual(m.schedule_at(self.db,NOW,m.crypto.MOCK),m.schedule_at(self.db,self.now,m.crypto.MOCK))
        self.assertEqual(m.schedule_at(self.db,self.now,m.crypto.REAL),{})

    def test_weekend_holiday_early_close_and_independent_outage(self):
        dates=[(datetime(2026,11,14,19,tzinfo=UTC),'CLOSED'),
               (datetime(2026,11,26,19,tzinfo=UTC),'CLOSED'),
               (datetime(2026,11,27,18,tzinfo=UTC),'CLOSED'),
               (datetime(2026,11,27,17,59,tzinfo=UTC),'OPEN'),
               (datetime(2028,11,23,17,tzinfo=UTC),'UNKNOWN')]
        old=dict(system_received_at=m.stamp(NOW),result='OK')
        # The original heartbeat function ages first; macro must not inherit that behavior.
        self.assertEqual(b.freshness(dict(old,ttl_seconds=120,market_state='CLOSED',
                           health='OK',last_success_at=m.stamp(NOW)),m.stamp(dates[0][0])),'BLIND')
        for t,state in dates:
            self.assertEqual(m.session(t,'NASDAQ_CORE'),state)
        self.assertEqual(m.availability(dates[0][0],'NASDAQ_CORE',old,None,1,1),('CLOSED','CLOSED'))
        self.assertEqual(m.availability(dates[0][0],'NASDAQ_CORE',dict(old,result='ERROR'),None,1,1),('CLOSED','BLIND'))
        self.assertEqual(m.availability(dates[3][0],'NASDAQ_CORE',old,None,1,1),('OPEN','BLIND'))
        self.assertEqual(m.availability(NOW,'NASDAQ_CORE',old,m.stamp(NOW-timedelta(hours=1)),1,1),('OPEN','STALE'))
        self.assertEqual(m.status(self.db,NOW)['DXY']['state'],'UNAVAILABLE')

    def test_retry_partial_timeout_recovery_and_no_redirect(self):
        engine,mock=self.getter(m.Response(None,error='TimeoutError'),m.Response(429,b'limited'),
                               m.Response(200,VIX[:10],error='PARTIAL_BODY'),VIX,m.Response(302,b''))
        self.assertEqual(engine.once('vix')['error'],'HTTP_STATUS')
        self.assertEqual(m.status(self.db,NOW)['vix:VIX']['state'],'BLIND')
        self.assertEqual(engine.once('vix')['error'],'PARTIAL_BODY')
        self.assertEqual(engine.once('vix')['inserted'],1)
        self.assertEqual(m.status(self.db,NOW)['vix:VIX']['state'],'UNKNOWN') # no verified VIX session
        self.assertEqual(engine.once('vix')['error'],'HTTP_STATUS')
        self.assertEqual(len(mock.calls),5)
        self.assertEqual(self.sql('SELECT body FROM raw_payloads WHERE body=?',VIX[:10])[0][0],VIX[:10])

    def test_malformed_future_conflict_no_partial_rows(self):
        future=VIX.replace(b'11/10/2026',b'11/13/2026')
        conflicting=VIX+b'11/10/2026,18,22,16,20\n'
        eng,_=self.getter(b'<!DOCTYPE foo><foo/>',future,conflicting)
        for key in ('treasury','vix','vix'):
            self.assertIsNotNone(eng.once(key)['error'])
        self.assertFalse(self.sql('SELECT * FROM external_macro'))
        self.assertEqual(len(self.sql('SELECT * FROM raw_payloads')),3)

    def test_real_source_gate_and_clock_skew(self):
        with patch.dict(os.environ,{'CODEX_PRIMARY_RUNTIME_ROOT':'managed'}):
            with self.assertRaisesRegex(ValueError,'BLOCKED_REAL_SOURCE'):
                m.PublicTransport('unit-test-never-used')
        with self.assertRaisesRegex(ValueError,'SOURCE_NOT_ALLOWLISTED'):
            m.target('/private',NOW)
        eng,mock=self.getter(m.Response(200,VIX,'Thu, 12 Nov 2026 17:50:00 GMT'))
        mock.mode=m.crypto.REAL
        self.assertEqual(eng.once('vix')['error'],'HTTP_DATE_CLOCK')
        self.assertFalse(self.sql('SELECT * FROM external_macro'))

    def test_atomic_normalization_preserves_raw(self):
        eng,_=self.getter(YIELDS)
        append=m.append_observation
        def failing(*args):
            if args[3].series=='US10Y':
                raise ValueError('forced')
            return append(*args)
        with patch.object(m,'append_observation',side_effect=failing):
            self.assertIn('NORMALIZATION_TRANSACTION',eng.once('treasury')['error'])
        self.assertFalse(self.sql("SELECT * FROM external_macro"))
        self.assertEqual(self.sql("SELECT body FROM raw_payloads")[0][0],YIELDS)

    def event(self,provider,o,received):
        with self.db.submit() as w:
            raw=w.raw(receipt_key=m.uuid.uuid4().hex,source=provider,source_type=m.crypto.MOCK,request={},
                      http_status=200,system_received_at=m.stamp(received),sha256=b.digest(b'audit'),body=b'audit')
            m.append_observation(w,raw,provider,o,received)

    def test_surprise_requires_pre_release_and_uses_first_revision(self):
        for j in range(13):
            scheduled=datetime(2025+j//12,j%12+1,15,13,30,tzinfo=UTC)
            early=scheduled-timedelta(minutes=1)
            period=scheduled.strftime('%Y-%m')
            self.event('consensus',m.Observation('CPI',period,'EXPECTED',early,scheduled,'100','INDEX'),early)
            self.event('BLS',m.Observation('CPI',period,'ACTUAL',scheduled,scheduled,str(101+j%3),'INDEX',scheduled),scheduled)
        kwargs=dict(actual_provider='BLS',consensus_provider='consensus')
        before=m.surprise(self.db,'CPI',period,scheduled-timedelta(seconds=1),**kwargs)
        self.assertEqual(before['reason'],'NO_VERIFIED_FIRST_RELEASE')
        first=m.surprise(self.db,'CPI',period,scheduled,**kwargs)
        self.assertEqual(first['sample_size'],12)
        self.assertAlmostEqual(float(first['surprise_z']),0.0+1/(8/11)**.5)
        after=scheduled+timedelta(days=1)
        with self.assertRaisesRegex(ValueError,'CONSENSUS_AFTER_SCHEDULE'):
            self.event('consensus',m.Observation('CPI',period,'EXPECTED',after,scheduled,'110','INDEX'),after)
        self.event('BLS',m.Observation('CPI',period,'ACTUAL',after,scheduled,'999','INDEX',scheduled),after)
        self.assertEqual(first,m.surprise(self.db,'CPI',period,after,**kwargs))

    def test_v2_v3_failed_migration_rolls_back(self):
        p=self.db.path.parent/'v2.sqlite'
        with closing(sqlite3.connect(p)) as conn, conn:
            conn.execute('PRAGMA journal_mode=WAL')
            for i in (1,2):
                for ddl in b.MIGRATIONS[i]:
                    conn.execute(ddl)
                conn.execute('INSERT INTO schema_migrations VALUES (?,?)',(i,b.migration_hash(i)))
            conn.execute(f'PRAGMA application_id={b.APP_ID}')
            conn.execute('PRAGMA user_version=2')
        self.assertEqual(b.migration_hash(1),'2265359b9aec344ee6e08b9e89ba7f7f885e362a617248028d02b76e92e67a7d')
        self.assertEqual(b.migration_hash(2),'0b4f8fc9bacd9c7b33962e1f61810a980ce29116eeba292972608ef071841fef')
        with patch.dict(b.MIGRATIONS,{3:(*b.MIGRATIONS[3],'INVALID SQL')}):
            with self.assertRaises(sqlite3.OperationalError):
                b.Bus(p).initialize()
        with closing(sqlite3.connect(p)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone(),(2,))
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_schema WHERE name='macro_events'").fetchone())
        db=b.Bus(p)
        db.initialize()
        db.initialize()
        with db.read() as r:
            self.assertEqual(r.execute('PRAGMA user_version')[0][0],b.VERSION)


if __name__=='__main__':
    unittest.main(verbosity=2)
