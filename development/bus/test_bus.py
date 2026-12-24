import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent))
import schema as s

A='2026-09-01T00:00:00Z'
B='2026-09-01T00:01:00Z'
C='2026-09-01T00:02:00Z'
D='2026-09-01T00:03:00Z'
E='2026-09-01T00:04:00Z'

def raw(w,key='r',t=B,**changes):
    body=b'{"fixture":true}'
    return w.raw(**(dict(receipt_key=key,source_type='SYNTHETIC_REPLAY',source='test',request={'method':'MOCK'},
                         http_status=None,system_received_at=t,sha256=s.digest(body),body=body)|changes))

def append(w,table,raw_id,key='k',t=B,event=B,rev=1,**fields):
    published=fields.pop('first_published_at',None)
    return w.append(table,record_key=key,raw_id=raw_id,revision=rev,event_time=event,
                    first_published_at=published,system_received_at=t,**fields)

def bar(w,r,t=B,event=B,rev=1,**changes):
    fields=dict(exchange='test',instrument='ETH',interval='1m',price_basis='TRADE',open_at=A,close_at=B,
                open='10',high='12',low='9',close='11',volume='2',closed=1)
    return append(w,'market_bars',r,t=t,event=event,rev=rev,**(fields|changes))

class Tests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup)
        self.p=Path(d.name)/'millennium_shield.sqlite'
        self.bus=s.Bus(self.p,busy_timeout_ms=110)
        self.bus.initialize()

    def test_identity_and_receipts(self):
        with self.bus.submit() as w:
            r=raw(w);self.assertEqual(r,raw(w))
            self.assertEqual(bar(w,r),bar(w,r))
            with self.assertRaisesRegex(ValueError,'IDEMPOTENCY_CONFLICT'):bar(w,r,close='10')
            with self.assertRaisesRegex(ValueError,'RAW_SHA'):raw(w,sha256='0'*64)
            with self.assertRaisesRegex(ValueError,'TIME_WITH_OFFSET'):raw(w,system_received_at=None)
            with self.assertRaisesRegex(ValueError,'RAW_REFERENCE'):bar(w,999)
        with self.bus.read() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM raw_payloads')[0][0],1)
            self.assertEqual(c.execute('PRAGMA foreign_keys')[0][0],1)
            self.assertEqual(c.execute('PRAGMA busy_timeout')[0][0],110)
            with self.assertRaises(sqlite3.DatabaseError):c.execute('ATTACH DATABASE ? AS other',(str(self.p.parent/'not-created'),))
            self.assertFalse((self.p.parent/'not-created').exists())

    def test_revisions_and_asof(self):
        with self.bus.submit() as w:
            bar(w,raw(w))
            bar(w,raw(w,'later',C),t=C,rev=2,close='12')
            with self.assertRaisesRegex(ValueError,'REVISION_SEQUENCE'):bar(w,raw(w,'gap',D),t=D,rev=4)
        with self.bus.read() as c:
            self.assertEqual(s.as_of(c,'market_bars',B)[0]['close'],'11')
            self.assertIsNone(s.as_of(c,'market_bars',B)[0]['first_published_at'])
            self.assertEqual(s.as_of(c,'market_bars',C)[0]['close'],'12')
        with closing(sqlite3.connect(self.p)) as c, c, self.assertRaisesRegex(sqlite3.IntegrityError,'APPEND_ONLY'):
            c.execute('UPDATE market_bars SET close=99')

    def test_unclosed_and_receipt_clock(self):
        with self.bus.submit() as w:
            r=raw(w,t=A)
            with self.assertRaisesRegex(ValueError,'UNCLOSED_HISTORY'):bar(w,r,t=A,event=A)
            with self.assertRaisesRegex(ValueError,'SOURCE_CLOCK'):bar(w,r)
            bar(w,r,t=A,event=A,closed=0)
            bar(w,raw(w,'closed'),rev=2)
        with self.bus.read() as c:
            self.assertEqual(s.as_of(c,'market_bars',A,closed_only=True),[])
            self.assertEqual(s.as_of(c,'market_bars',B,closed_only=True)[0]['closed'],1)

    def test_wal_snapshot_busy_and_checkpoint(self):
        with self.bus.submit() as w:
            raw(w)
            with self.assertRaisesRegex(sqlite3.OperationalError,'locked'):
                with self.bus.submit():self.fail('second writer entered')
        with self.bus.read() as r1,self.bus.read() as r2:
            self.assertEqual(r1.execute('SELECT count(*) FROM raw_payloads')[0][0],1)
            self.assertEqual(r2.execute('SELECT count(*) FROM raw_payloads')[0][0],1)
            errors=[]
            def writer():
                try:
                    with self.bus.submit() as w:raw(w,'second')
                except Exception as err:errors.append(err)
            t=threading.Thread(target=writer);t.start();t.join(timeout=5)
            self.assertFalse(t.is_alive());self.assertEqual(errors,[])
            for r in (r1,r2):self.assertEqual(r.execute('SELECT count(*) FROM raw_payloads')[0][0],1)
            _,frames,done=self.bus.checkpoint()
            self.assertGreater(frames,done)
            print(f'WAL pinned readers: frames={frames} checkpointed={done}')
        with self.bus.read() as r:self.assertEqual(r.execute('SELECT count(*) FROM raw_payloads')[0][0],2)
        _,frames,done=self.bus.checkpoint()
        self.assertEqual(frames,done)

    def test_rollback_and_process_interruption(self):
        with self.bus.submit() as w:raw(w)
        with self.assertRaisesRegex(RuntimeError,'stop'):
            with self.bus.submit() as w:
                raw(w,'rollback')
                raise RuntimeError('stop')
        child=subprocess.run([sys.executable,'-B',__file__,'--crash',str(self.p)],capture_output=True,timeout=10)
        self.assertEqual(child.returncode,71,child.stderr)
        print('crash subprocess exit:',child.returncode)
        with self.bus.read() as c:self.assertEqual([r[0] for r in c.execute('SELECT receipt_key FROM raw_payloads')],['r'])
        with self.bus.submit() as w:raw(w,'recovered')
        with self.bus.read() as c:
            self.assertEqual(c.execute('PRAGMA integrity_check')[0][0],'ok')
            self.assertEqual(c.execute('PRAGMA foreign_key_check'),[])

    def test_fast_slow_market_closed(self):
        with self.bus.submit() as w:
            r=raw(w)
            for name,ttl,market in [('fast',120,'OPEN'),('slow',3600,'OPEN'),('macro',3600,'CLOSED')]:
                append(w,'track_heartbeats',r,key=name,track=name,market_state=market,health='OK',
                       last_success_at=A,ttl_seconds=ttl)
        with self.bus.read() as c:
            rows={r['track']:r for r in s.as_of(c,'track_heartbeats',B)}
        ages={k:s.freshness(v,E) for k,v in rows.items()}
        self.assertEqual(ages,{'fast':'BLIND','slow':'FRESH','macro':'CLOSED'})
        self.assertEqual(s.freshness(rows['macro'],'2026-09-02T00:00:00Z'),'BLIND')

    def test_vintage_maturity_and_immutable_issue(self):
        with self.bus.submit() as w:
            r=raw(w)
            append(w,'vintages',r,vintage_id='k',issued_at=B,horizon_seconds=120,forecast_json='{}')
            with self.assertRaisesRegex(ValueError,'IMMUTABLE_VINTAGE'):
                append(w,'vintages',raw(w,'rev',C),t=C,event=C,rev=2,vintage_id='k',
                       issued_at=C,horizon_seconds=120,forecast_json='{}')
            with self.assertRaisesRegex(ValueError,'VINTAGE_NOT_MATURE'):
                append(w,'vintage_results',raw(w,'early',C),t=C,event=C,vintage_id='k',result_json='{}')
            append(w,'vintage_results',raw(w,'due',D),t=D,event=D,vintage_id='k',result_json='{}')
        with self.bus.read() as c:
            self.assertEqual(s.as_of(c,'vintage_results',C),[])
            self.assertEqual(len(s.as_of(c,'vintage_results',D)),1)

    def test_macro_and_funding_boundaries(self):
        with self.bus.submit() as w:
            rid=raw(w)
            append(w,'external_macro',rid,key='cal',provider='test',series='event',kind='SCHEDULE',
                   scheduled_at=E,value=None,unit=None)
            with self.assertRaisesRegex(ValueError,'MACRO_VALUE_CLOCK'):
                append(w,'external_macro',rid,event=E,provider='test',series='event',kind='ACTUAL',
                       scheduled_at=E,value='3',unit='percent')
            for kind,target,value in [('OI',None,'100'),('PREDICTED_FUNDING',E,'0.001'),('SETTLED_FUNDING',B,'0.002')]:
                append(w,'derivatives',rid,key=kind,exchange='test',instrument='ETH',kind=kind,
                       value=value,unit='fixture',settlement_at=target)
        with self.bus.read() as c:self.assertEqual(len(s.as_of(c,'derivatives',B)),3)

    def test_migration_and_integrity(self):
        self.bus.initialize()
        with self.bus.read() as c:
            self.assertEqual(c.execute('PRAGMA user_version')[0][0],s.VERSION)
            self.assertEqual(c.execute('PRAGMA journal_mode')[0][0],'wal')
            self.assertEqual(c.execute('PRAGMA integrity_check')[0][0],'ok')
            self.assertEqual(c.execute('PRAGMA foreign_key_check'),[])
            print('schema_sha256='+s.schema_hash(c), 'migration_sha256='+s.migration_hash(1), 'integrity_check=ok', 'foreign_key_check=[]')
        with closing(sqlite3.connect(self.p)) as c, c:c.execute('PRAGMA user_version=999')
        with self.assertRaisesRegex(ValueError,'UNSUPPORTED_SCHEMA'):self.bus.initialize()

    def test_migration_failure_rolls_back_and_unknown_schema_denied(self):
        from unittest.mock import patch
        other=s.Bus(self.p.parent/'rollback.sqlite')
        with patch.dict(s.MIGRATIONS,{1:s.MIGRATIONS[1]+('INVALID SQL',)}):
            with self.assertRaises(sqlite3.OperationalError):other.initialize()
        with closing(sqlite3.connect(other.path)) as c:
            self.assertEqual(s.state(c),(0,0))
            self.assertFalse(c.execute('SELECT name FROM sqlite_schema').fetchall())
        other.initialize()
        with closing(sqlite3.connect(other.path)) as c, c:
            c.execute('CREATE TABLE unexpected(id INTEGER)')
        with self.assertRaisesRegex(ValueError,'SCHEMA_DRIFT'):
            with other.read():self.fail('unknown schema admitted')

    def test_grid_and_alert_identity(self):
        with self.bus.submit() as w:
            r=raw(w)
            append(w,'grid_runs',r,key='short-1',run_id='short-1',instrument='ETH',side='SHORT',config_json='{}')
            append(w,'grid_runs',r,key='short-2',run_id='short-2',instrument='ETH',side='SHORT',config_json='{}')
            append(w,'alerts',r,alert_id='k',track='fast',delivery_status='NOT_SENT',detail_json='{}')
            with self.assertRaisesRegex(ValueError,'DELIVERY_NOT_VERIFIED'):
                append(w,'alerts',r,rev=2,alert_id='k',track='fast',delivery_status='DELIVERED',detail_json='{}')
        with self.bus.read() as c:self.assertEqual(len(s.as_of(c,'grid_runs',B)),2)

if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--crash':
        with s.Bus(sys.argv[2]).submit() as w:
            raw(w,'crash')
            os._exit(71)
    unittest.main(verbosity=2)
