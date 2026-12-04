from contextlib import closing
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from email.utils import format_datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import causal_receipts as bridge
import supplemental as supplement
import supplemental_reader as typed
from causal_receipts import bus,crypto
import macro_collector as macro

NOW=datetime(2026,11,10,15,tzinfo=timezone.utc)
VIX=b'DATE,OPEN,HIGH,LOW,CLOSE\n11/10/2026,18,22,16,19.5\n'
WTI=b'observation_date,DCOILWTICO\n2026-11-09,75.50\n'
CPI=b'<table><tr><td>October 2026</td><td>Nov. 10, 2026</td><td>08:30 AM</td></tr></table>'
ACT=b'{"status":"REQUEST_SUCCEEDED","Results":{"series":[{"seriesID":"CUSR0000SA0","data":[{"year":"2026","period":"M10","value":"324.7"}]}]}}'
TREASURY=b'''<feed xmlns="http://www.w3.org/2005/Atom"
 xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata"
 xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices">
 <entry><content><m:properties><d:NEW_DATE>2026-11-09T00:00:00</d:NEW_DATE>
 <d:BC_2YEAR>3.50</d:BC_2YEAR><d:BC_10YEAR>4.20</d:BC_10YEAR></m:properties></content></entry></feed>'''


class TransportFixture:
    """Forges the shape only inside an isolated test DB; has no network method."""
    mode=crypto.REAL
    def __init__(self,body): self.body=body
    def get(self,key,now,release=None):
        return macro.Response(200,self.body,format_datetime(now,usegmt=True))


class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.db=bus.Bus(Path(tmp.name)/'audit.sqlite'); self.db.initialize()
        self.pins={}

    def collect(self,k,body,at=NOW):
        result=macro.Collector(self.db,TransportFixture(body),clock=lambda:at,sleep=lambda _:None).once(k)
        self.assertIsNone(result['error'])
        with self.db.read() as r:
            entry=r.execute('SELECT receipt_key,sha256 FROM raw_payloads WHERE id=?',(result['raw_id'],))[0]
        self.pins[entry[0]]=entry[1]

    def known(self,table,at=NOW,**kwargs):
        return bridge.as_known(self.db,table,macro.stamp(at),self.pins,**kwargs)

    def test_treasury_vix_wti_real_shaped_receipts_at_boundary(self):
        for k,v in (('vix',VIX),('wti',WTI),('treasury',TREASURY)):
            self.collect(k,v)
        self.assertEqual(self.known('external_macro',NOW-timedelta(microseconds=1)),[])
        by={r['series']:r for r in self.known('external_macro')}
        self.assertEqual(set(by),{'VIX','WTI','US2Y','US10Y'})
        self.assertTrue(all(x['evidence_role']=='DIRECT_RECEIPT' and x['first_published_at'] is None
                        and x['publication_status']=='UNVERIFIED' and x['PIT_VALID']==0 for x in by.values()))
        stale=NOW+timedelta(hours=1,microseconds=1)
        self.assertEqual(self.known('external_macro',stale),[])
        self.assertEqual({r['evidence_role'] for r in self.known('external_macro',stale,include_research=True)},
                         {'RESEARCH_AS_RECEIVED'})
        if os.environ.get('STEP03_CAUSAL_EVIDENCE'):
            path=Path(os.environ['STEP03_CAUSAL_EVIDENCE'])
            # No REAL-shaped test database is published as a source receipt.
            doc={'source':'SYNTHETIC_REAL_SHAPED_FIXTURE','actual_network_gets':0,
                 'received_count':len(by),'before_receipt_count':0,'pit_valid':0,
                 'body_sha256':sorted(self.pins.values()),'ddl':{n:bus.migration_hash(n) for n in bus.MIGRATIONS}}
            (path/'causal_receipt_summary.json').write_text(json.dumps(doc,indent=2)+'\n')

    def test_calendar_actual_requires_reviewed_schedule_and_no_early_use(self):
        self.collect('cpi_calendar',CPI,NOW-timedelta(minutes=5))
        schedule_pins=set(self.pins)
        self.collect('cpi_actual',ACT)
        self.assertFalse(any(r['kind']=='ACTUAL' for r in self.known('macro_events',NOW-timedelta(microseconds=1))))
        row=next(r for r in self.known('macro_events') if r['kind']=='ACTUAL')
        self.assertIsNone(row['first_published_at'])
        self.assertEqual(row['event_time'],row['scheduled_at'])
        for key in schedule_pins:
            del self.pins[key]
        self.assertEqual(self.known('macro_events'),[])

    def test_revision_visibility(self):
        self.collect('vix',VIX)
        later=NOW+timedelta(minutes=2)
        self.collect('vix',VIX.replace(b'19.5',b'20.1'),later)
        self.assertEqual([(x['value'],x['revision']) for x in self.known('external_macro')],[('19.5',1)])
        self.assertEqual([(x['value'],x['revision']) for x in self.known('external_macro',later)],[('20.1',2)])

    def put_quote(self,change,*,source='Cboe',mode=crypto.REAL,body=VIX,value='19.5',event=None):
        host,path=macro.target('vix',NOW)
        request=dict(host=host,path=path,method='GET',feed='vix',error=None,
                     start=macro.stamp(NOW),http_date=format_datetime(NOW,usegmt=True))
        request.update(change)
        key='receipt'
        with self.db.submit() as w:
            rid=w.raw(receipt_key=key,source_type=mode,source=source,request=request,http_status=200,
                      system_received_at=macro.stamp(NOW),sha256=bus.digest(body),body=body)
            macro.append_observation(w,rid,'Cboe',macro.Observation('VIX','2026-11-10','QUOTE',
                  event or macro.eastern(NOW.date()),value=value,unit='INDEX_POINTS'),NOW)
        self.pins[key]=bus.digest(body)

    def test_forged_source_request_payload_and_bad_freshness_fail_closed(self):
        cases=[({'host':'cdn.cboe.com.invalid'},{}),({'path':'/unreviewed'},{}),({'method':'POST'},{}),
               ({'feed':'wti'},{}),({}, {'source':'unreviewed'}),({}, {'mode':crypto.MOCK}),
               ({'bounded_body_complete':False},{}),({'error':'TIMEOUT'},{}),
               ({'http_date':format_datetime(NOW-timedelta(minutes=3),usegmt=True)},{}),
               ({},{'value':'99'}),({}, {'event':NOW-timedelta(seconds=1)}),({}, {'body':b'wrong'})]
        for changes,values in cases:
            with self.subTest(changes=changes,values=values):
                self.setUp()
                self.put_quote(changes,**values)
                self.assertEqual(self.known('external_macro',include_research=True),[])

    def test_late_archive_receipt_never_direct_even_with_official_path(self):
        self.put_quote({'ingest_role':'HISTORICAL_IMPORT'})
        self.assertEqual(self.known('external_macro'),[])
        self.assertEqual(self.known('external_macro',NOW-timedelta(seconds=1),include_research=True),[])
        self.assertEqual(self.known('external_macro',include_research=True)[0]['evidence_role'],'RESEARCH_AS_RECEIVED')

    def test_stale_quote_observation_is_not_direct(self):
        self.collect('vix',VIX.replace(b'11/10/2026',b'10/10/2026'))
        self.assertEqual(self.known('external_macro'),[])
        self.assertEqual(self.known('external_macro',include_research=True)[0]['evidence_role'],'RESEARCH_AS_RECEIVED')

    def test_typed_contract_all_three_and_revision_boundary(self):
        specs=[
            ('LIQUIDATION_SUMMARY','ETH',1,dict(unit='USD',venue_ids=['OKX'],coverage='PARTIAL_FEED'),
             dict(long_usd='0',short_usd='0'),typed.LiquidationSummary,'long_share',None),
            ('ETF_NET_FLOW','BTC',1,dict(unit='USD',market='US',fund_ids=['FIXTURE']),
             dict(net_usd='-10'),typed.ETFNetFlow,'net_usd',Decimal('-10')),
            ('STABLECOIN_SUPPLY_CHANGE','USDT',30,dict(unit='TOKEN_UNITS',chain_ids=['CHAIN'],supply_basis='CIRCULATING'),
             dict(opening_supply='100',closing_supply='125'),typed.StablecoinSupplyChange,'change_fraction',Decimal('.25')),
        ]
        for kind,subject,days,scope,values,cls,field,expected in specs:
            end=NOW-timedelta(days=1)
            doc=dict(kind=kind,subject=subject,window_start_at=macro.stamp(end-timedelta(days=days)),
                     window_end_at=macro.stamp(end),scope=dict(scope,methodology='fixture'),values=values)
            raw=json.dumps(doc).encode()
            supplement.ingest_mock(self.db,raw,macro.stamp(NOW),'FIXTURE')
            self.assertEqual(typed.read_as_of(self.db,kind,macro.stamp(NOW)),())
            self.assertEqual(typed.read_as_of(self.db,kind,macro.stamp(NOW-timedelta(microseconds=1)),
                                             include_synthetic=True),())
            row,=typed.read_as_of(self.db,kind,macro.stamp(NOW),subject=subject,include_synthetic=True)
            self.assertIsInstance(row,cls)
            self.assertEqual(getattr(row,field),expected)
            self.assertEqual((row.sha256,row.provider,row.revision,row.pit_valid),
                             (bus.digest(raw),'FIXTURE',1,0))
            self.assertEqual(row.event_time,row.window_end_at)
            if kind=='ETF_NET_FLOW':
                later=NOW+timedelta(seconds=2); doc['values']['net_usd']='12'
                supplement.ingest_mock(self.db,json.dumps(doc).encode(),macro.stamp(later),'FIXTURE')
                self.assertEqual(typed.read_as_of(self.db,kind,macro.stamp(NOW),include_synthetic=True)[0].net_usd,Decimal('-10'))
                new,=typed.read_as_of(self.db,kind,macro.stamp(later),include_synthetic=True)
                self.assertEqual((new.revision,new.net_usd),(2,Decimal(12)))
        with closing(sqlite3.connect(self.db.path)) as sql:
            self.assertEqual(sql.execute('PRAGMA integrity_check').fetchone(),('ok',))
            self.assertEqual(sql.execute('PRAGMA foreign_key_check').fetchall(),[])
            self.assertEqual(sql.execute('PRAGMA user_version').fetchone(),(bus.VERSION,))


if __name__=='__main__':
    unittest.main(verbosity=2)
