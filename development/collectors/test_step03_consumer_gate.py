"""Offline Step 03 consumer-boundary regressions, no external clients."""
from dataclasses import replace
from datetime import timedelta
from email.utils import format_datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import step03_consumer_gate as g
from test_step03_causal import TREASURY, VIX, WTI, NOW, ACT
from test_macro_collector import Mock

m=g.macro
b=g.bus
US2='treasury:US2Y'
US10='treasury:US10Y'
CPI='cpi_calendar:CPI'
BEA='pce_calendar:PCE'
NFP='nfp_calendar:NFP'
UPCOMING=b'<table><tr><td>October 2026</td><td>Nov. 12, 2026</td><td>08:30 AM</td></tr></table>'


class Replay:
    mode=m.crypto.REAL
    def __init__(self,body,status=200,error=None):
        self.body,self.status,self.error=body,status,error

    def get(self,key,now,release=None):
        if self.status is None:
            raise TimeoutError('offline simulated timeout')
        return m.Response(self.status,self.body,format_datetime(now,usegmt=True),self.error)


class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'fixture.sqlite'
        self.db=b.Bus(self.path)
        self.db.initialize()
        self.at=NOW
        self.pins={}
        for target in ('socket.create_connection','socket.socket.connect'):
            guard=patch(target,side_effect=AssertionError('NO_NETWORK_IN_FIXTURE'))
            guard.start()
            self.addCleanup(guard.stop)

    def review(self,result):
        if result['raw_id'] is not None:
            with self.db.read() as r:
                row=r.execute('SELECT receipt_key,sha256 FROM raw_payloads WHERE id=?',(result['raw_id'],))[0]
            self.pins[row['receipt_key']]=row['sha256']

    def collect(self,feed,body,status=200,review=True,synthetic=False):
        t=Mock([body]) if synthetic else Replay(body,status)
        outcome=m.Collector(self.db,t,clock=lambda:self.at,sleep=lambda _:None).once(feed)
        if review:
            self.review(outcome)
        return outcome

    def probe(self,modes,at=None):
        return g.evaluate(self.db,m.stamp(at or self.at),modes,self.pins)

    def row(self,key,mode='OPTIONAL'):
        return self.probe({key:mode})['sources'][key]

    def test_empty_and_unknown_default_deny(self):
        self.assertEqual(self.row(US2)['reason'],'NO_RECEIPT')
        self.assertEqual(self.probe({US2:'REQUIRED'})['features'],None)
        for modes in ({},{US2:'ALLOW'},{US2:[]},{'FUTURE_FEED':'OPTIONAL'}):
            with patch.object(self.db,'read',side_effect=AssertionError('read')):
                self.assertEqual(self.probe(modes)['reason'],'UNKNOWN_OR_EMPTY_CONFIG')

    def test_two_dependency_profiles_never_fill_or_leak(self):
        self.assertIsNone(self.collect('treasury',TREASURY)['error'])
        optional=self.probe({US2:'REQUIRED',BEA:'OPTIONAL',NFP:'OPTIONAL',US10:'DISABLED'})
        self.assertEqual(optional['status'],'DEGRADED')
        self.assertEqual(optional['features'],{US2:'3.5'})
        self.assertEqual(optional['sources'][BEA]['reason'],'BLOCKED_POLICY_UNVERIFIED')
        self.assertEqual(optional['sources'][NFP]['reason'],'BLOCKED_REAL_SOURCE')
        self.assertIsNone(optional['sources'][BEA]['value'])
        self.assertIsNone(optional['sources'][US10]['receipt_key'])
        required=self.probe({US2:'REQUIRED',BEA:'REQUIRED'})
        self.assertEqual(required['status'],'BLOCKED')
        self.assertIsNone(required['features'])
        self.assertTrue(all(r['value'] is None for r in required['sources'].values()))
        if os.environ.get('STEP03_GATE_EVIDENCE'):
            folder=Path(os.environ['STEP03_GATE_EVIDENCE'])
            self.db.checkpoint()
            with sqlite3.connect(self.path) as sql:
                self.assertEqual(sql.execute('pragma integrity_check').fetchone(),('ok',))
                self.assertEqual(sql.execute('pragma foreign_key_check').fetchall(),[])
                with sqlite3.connect(folder/'consumer_fixture.sqlite') as copy:
                    sql.backup(copy)
                r=sql.execute('select body,sha256 from raw_payloads').fetchone()
                self.assertEqual(hashlib.sha256(r[0]).hexdigest(),r[1])
            (folder/'consumer_summary.json').write_text(json.dumps(dict(
                evidence='SYNTHETIC_FIXTURE',real_gets=0,integrity='ok',foreign_key_errors=[],
                optional=optional,required=required,ddl_hashes={i:b.migration_hash(i) for i in (1,2,3,4)}),
                indent=2)+'\n')

    def test_failures_never_admit_pre_failure_value(self):
        for status,body,want in ((403,b'no','HTTP_403'),(429,b'busy','HTTP_429'),
                                (None,b'','TimeoutError'),(200,b'<html/>','TREASURY_XML')):
            with self.subTest(status=status):
                self.at+=timedelta(seconds=1)
                self.collect('treasury',TREASURY.replace(b'3.50',f'{self.at.second}.51'.encode()))
                self.assertEqual(self.row(US2)['status'],'AVAILABLE')
                self.at+=timedelta(seconds=1)
                raw=self.collect('treasury',body,status,review=False)
                result=self.row(US2)
                self.assertEqual(result['status'],'BLIND')
                self.assertIn(want,result['reason'])
                self.assertIsNone(result['value'])
                self.assertIsNotNone(result['receipt_sha256'])

    def test_ingest_rollback_and_unverified_latest_are_fail_closed(self):
        self.collect('treasury',TREASURY)
        self.assertEqual(self.row(US2)['status'],'AVAILABLE')
        self.at+=timedelta(seconds=1)
        with patch.object(m,'append_observation',side_effect=ValueError('forced write rejection')):
            self.collect('treasury',TREASURY)
        self.assertEqual(self.row(US2)['reason'],'INGEST_FAILED')
        self.at+=timedelta(seconds=1)
        self.collect('treasury',TREASURY.replace(b'3.50',b'3.70'),review=False)
        self.assertEqual(self.row(US2)['reason'],'UNREVIEWED_RECEIPT')

    def test_raw_only_ok_does_not_inherit_an_old_observation(self):
        self.collect('treasury',TREASURY)
        self.at+=timedelta(seconds=1)
        with patch.object(m,'append_observation',return_value=False):
            self.collect('treasury',TREASURY.replace(b'3.50',b'3.60'))
        self.assertEqual(self.row(US2)['reason'],'NO_MATCHING_INGESTED_ROW')

    def test_stale_closed_and_blind_separate(self):
        self.collect('treasury',TREASURY)
        before=self.at
        self.at+=timedelta(hours=1,seconds=1)
        self.assertEqual(self.row(US2)['reason'],'RECEIPT_TTL')
        self.at=before+timedelta(days=4)  # Saturday (ET) for the fixture date.
        self.collect('treasury',b'403',403)
        state=self.probe({US2:'OPTIONAL','QQQ':'OPTIONAL'})['sources']
        self.assertEqual(state[US2]['source_health'],'BLIND')
        self.assertEqual((state['QQQ']['market'],state['QQQ']['status']),('CLOSED','UNAVAILABLE'))
        self.at+=timedelta(seconds=1)
        self.collect('treasury',TREASURY.replace(b'3.50',b'3.90').replace(b'2026-11-09',b'2026-10-09'))
        self.assertEqual(self.row(US2)['reason'],'OBSERVATION_TTL')

    def test_unformed_daily_close_and_unknown_formation_are_disabled(self):
        self.collect('vix',VIX)
        self.collect('wti',WTI.replace(b'2026-11-09',b'2026-11-10'))
        for k in ('vix:VIX','wti:WTI'):
            self.assertEqual(self.row(k,'DISABLED')['reason'],'CLOSE_FORMATION_UNVERIFIED')
            self.assertEqual(self.row(k)['reason'],'CLOSE_FORMATION_UNVERIFIED')
            self.assertIsNone(self.row(k)['value'])
            self.assertEqual(self.probe({k:'REQUIRED'})['status'],'BLOCKED')
        with patch.object(self.db,'read',side_effect=AssertionError('disabled source read')):
            self.assertEqual(self.probe({'vix:VIX':'DISABLED'})['status'],'DISABLED')
        self.collect('treasury',TREASURY.replace(b'2026-11-09',b'2026-11-10'))
        self.assertEqual(self.row(US2)['reason'],'DAILY_FORMATION_UNVERIFIED')

    def test_revision_time_and_null_publication(self):
        at=self.at
        self.collect('treasury',TREASURY)
        self.at+=timedelta(seconds=2)
        self.collect('treasury',TREASURY.replace(b'3.50',b'3.60'))
        self.assertEqual(self.probe({US2:'REQUIRED'},at-timedelta(microseconds=1))['status'],'BLOCKED')
        self.assertEqual(self.probe({US2:'REQUIRED'},at)['features'][US2],'3.5')
        row=self.row(US2)
        self.assertEqual(row['value'],'3.6')
        self.assertIsNone(row['first_published_at'])
        self.assertEqual((row['evidence_role'],row['publication_status'],row['PIT_VALID']),
                         ('DIRECT_RECEIPT','UNVERIFIED',0))
        self.assertEqual(row['system_received_at'],m.stamp(self.at))
        self.assertNotEqual(row['system_received_at'],row['event_time'])

    def test_fixtures_research_and_forged_values_cannot_promote(self):
        self.collect('treasury',TREASURY,synthetic=True)
        self.assertEqual(self.row(US2)['reason'],'SYNTHETIC_REJECTED')
        self.assertEqual(self.row(US2)['evidence_role'],'SYNTHETIC_FIXTURE')
        # Separate DB per immutable provider source mode.
        for edits,want in (({'ingest_role':'HISTORICAL_IMPORT'},'RESEARCH_REJECTED'),
                           ({'path':'/forged'},'CAUSAL_RECEIPT_REJECTED'),
                           ({},'CAUSAL_RECEIPT_REJECTED'),({'unit':'FAKE'},'UNIT_MISMATCH')):
            with self.subTest(edits=edits):
                self.setUp()
                provider=m.FEEDS['treasury'].provider
                host,path=m.target('treasury',self.at)
                obs=m.parse('treasury',TREASURY,self.at,{})[0]
                meta=dict(host=host,path=path,method='GET',feed='treasury',error=None,start=m.stamp(self.at),
                          http_date=format_datetime(self.at,usegmt=True))
                meta.update({k:v for k,v in edits.items() if k!='unit'})
                with self.db.submit() as w:
                    h=b.digest(TREASURY)
                    w.raw(receipt_key='custom',source_type=m.crypto.REAL,source=provider,request=meta,
                          system_received_at=m.stamp(self.at),http_status=200,sha256=h,body=TREASURY)
                    m.append_observation(w,1,provider,replace(obs,value='123',unit=edits.get('unit',obs.unit)),self.at)
                self.pins['custom']=h
                self.assertEqual(self.row(US2)['reason'],want)
                self.assertIsNone(self.row(US2)['value'])

    def test_schedule_is_typed_and_never_actual(self):
        self.assertIsNone(self.collect('cpi_calendar',UPCOMING)['error'])
        self.assertEqual(self.row(CPI)['kind'],'SCHEDULE')
        self.assertIsNone(self.row(CPI)['first_published_at'])
        self.assertIsNone(self.row(CPI)['unit'])
        self.assertIn('T13:30',self.row(CPI)['value'])
        self.at+=timedelta(days=3)
        self.assertIsNone(self.collect('cpi_actual',ACT)['error'])
        actual=self.row('cpi_actual:CPI')
        self.assertEqual((actual['kind'],actual['reason'],actual['value']),('ACTUAL','UNVERIFIED_SOURCE',None))
        self.collect('cpi_calendar',UPCOMING)
        self.assertEqual(self.row(CPI)['status'],'UNAVAILABLE')


if __name__=='__main__':
    unittest.main(verbosity=2)
