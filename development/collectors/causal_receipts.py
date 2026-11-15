"""Receipt-bounded visibility for reviewed local records; does not certify PIT."""
from datetime import date, datetime
from email.utils import parsedate_to_datetime
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0,str(Path(__file__).resolve().parent))
import crypto_collector as crypto
import macro_collector as macro
from crypto_collector import bus

TABLES=('market_snapshots','market_bars','derivatives','external_macro','macro_events',
        'supplemental_observations')
FAST={'TRADE','MARK','OI','PREDICTED_FUNDING'}
MACRO=('external_macro','macro_events')


def _rows(reader,table,at,*,schedules=False):
    return reader.execute(f"""SELECT d.*,r.receipt_key,r.sha256,r.body,r.request_json,r.http_status,
                           r.system_received_at AS receipt_time,r.source_type AS raw_type,r.source
                           FROM {table} d JOIN raw_payloads r ON d.raw_id=r.id
                           WHERE d.system_received_at<=? AND d.event_time<=?
                           {"AND d.kind='SCHEDULE'" if schedules else ""}
                           ORDER BY d.record_key,d.revision""",(at,at))


def _receipt(row,pins):
    if pins.get(row['receipt_key'])!=row['sha256'] or row['raw_type']==crypto.MOCK:
        return None
    received=bus.stamp(row['receipt_time'])
    event=bus.stamp(row['event_time'])
    bus.check(row['system_received_at']==received and row['source_type']==row['raw_type']
              and bus.digest(row['body'])==row['sha256'],'CAUSAL_RECEIPT_MISMATCH')
    request=json.loads(row['request_json'])
    start=bus.stamp(request.get('started_at',request.get('start')))
    bus.check(start<=received and event<=received
              and (row['first_published_at'] is None or bus.stamp(row['first_published_at'])<=received),
              'CAUSAL_RECEIPT_CLOCK')
    return request,datetime.fromisoformat(start),datetime.fromisoformat(received)


def _macro_payload(row,request,start,received,schedules,cache):
    """Match the frozen collector contract and re-derive rows from pinned bytes."""
    try:
        key=request.get('feed')
        feed=macro.FEEDS.get(key)
        if not (feed and row['raw_type']==crypto.REAL and row['source']==row['provider']==feed.provider
                and row['series'] in feed.series and request.get('method')=='GET'
                and row['http_status']==200 and 'error' in request and request['error'] is None
                and request.get('bounded_body_complete',True) is True
                and 0<len(row['body'])<=macro.CAP):
            return None
        if request.get('ingest_role','DIRECT')!='DIRECT':
            return None
        release=None
        if key=='fomc_actual':
            m=re.fullmatch(r'/newsevents/pressreleases/monetary(\d{8})a\.htm',request.get('path',''))
            if not m:
                return None
            release=date.fromisoformat(m[1])
            due=[datetime.fromisoformat(v) for (s,_),v in schedules.items()
                 if s=='FOMC' and datetime.fromisoformat(v)<=start]
            if not due or macro.today(max(due))!=release:
                return None
        if (request.get('host'),request.get('path'))!=macro.target(key,start,release):
            return None
        remote=parsedate_to_datetime(request.get('http_date'))
        if abs((macro.utc(remote)-received).total_seconds())>120:
            return None
        rid=row['raw_id']
        if rid not in cache:
            cache[rid]={
                '|'.join(('STEP03',feed.provider,o.series,o.kind,o.period)):o
                for o in macro.parse(key,row['body'],received,schedules,release)
            }
        o=cache[rid].get(row['record_key'])
        if o and macro.same_observation_value(o.value,row['value']) and (o.series,o.kind,o.unit,macro.stamp(o.event),
                  macro.stamp(o.scheduled) if o.scheduled else None,
                  macro.stamp(o.published) if o.published else None)==(
                      row['series'],row['kind'],row['unit'],row['event_time'],
                      row['scheduled_at'],row['first_published_at']) and (
                          'period' not in row.keys() or row['period']==o.period):
            return feed
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,
            ArithmeticError,RecursionError,ET.ParseError):
        pass
    return None


def as_known(db,table,cutoff,approved_receipts,*,include_research=False):
    """Read only independently reviewed receipt keys → body SHA256.

    Review must also bind receipt capture, clocks and import role. For macro
    quotes and announcements, both source-observation and receipt age must
    satisfy the frozen feed contract. No receipt fills in official publication.
    """
    bus.check(table in TABLES,'CAUSAL_TABLE')
    at=bus.stamp(cutoff)
    decision=datetime.fromisoformat(at)
    with db.read() as r:
        rows=_rows(r,table,at)
        schedules=_rows(r,'macro_events',at,schedules=True) if table=='macro_events' else ()
    cache={}
    reviewed_schedules=[]
    for row in schedules:
        receipt=_receipt(row,approved_receipts)
        if receipt and _macro_payload(row,*receipt,{},cache):
            reviewed_schedules.append(row)
    selected={}
    for row in rows:
        receipt=_receipt(row,approved_receipts)
        if not receipt:
            continue
        request,start,received=receipt
        live=False
        if table in MACRO:
            explicit_research=(row['raw_type']=='RESEARCH_IMPORT_UNVERIFIED'
                               or request.get('ingest_role')=='HISTORICAL_IMPORT')
            if not explicit_research:
                historical={(s['series'],s['period']):s['scheduled_at'] for s in reviewed_schedules
                            if (s['system_received_at'],s['raw_id'])<(row['receipt_time'],row['raw_id'])}
                feed=_macro_payload(row,*receipt,historical,cache)
                if not feed:
                    continue  # forged source/path or payload is not a research fallback
                live=((decision-received).total_seconds()<=feed.transport_ttl
                      and (not feed.observation_ttl or
                           (decision-datetime.fromisoformat(row['event_time'])).total_seconds()<=feed.observation_ttl))
        else:
            live=(row['raw_type']==crypto.REAL and row['source']=='OKX' and row['http_status']==200
                  and request.get('method')=='GET' and request.get('host')==crypto.HOST
                  and request.get('kind') in FAST and request.get('ingest_role','DIRECT')=='DIRECT'
                  and request.get('error') is None and request.get('bounded_body_complete') is True)
        if live or include_research:
            public={k:row[k] for k in row.keys() if k not in ('body','request_json')}
            selected[row['record_key']]=dict(public,evidence_role='DIRECT_RECEIPT' if live else 'RESEARCH_AS_RECEIVED',
                publication_status='UNVERIFIED' if row['first_published_at'] is None else 'RECORDED',PIT_VALID=0)
    return list(selected.values())
