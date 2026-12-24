"""Strict offline supplementary source contracts; no live adapters authorized."""
from datetime import datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import crypto_collector as crypto
from crypto_collector import bus

KINDS=('LIQUIDATION_SUMMARY','ETF_NET_FLOW','STABLECOIN_SUPPLY_CHANGE')


def need(ok,code):
    if not ok:
        raise ValueError(code)


def status():
    return {k:dict(state='UNAVAILABLE',live_verification='BLOCKED_REAL_SOURCE',
                   reason='NO_APPROVED_PROVIDER') for k in KINDS}


def parse(body, received):
    d=json.loads(body,object_pairs_hook=crypto.unique_pairs)
    need(isinstance(d,dict) and set(d)=={'kind','subject','window_start_at','window_end_at','scope','values'},
         'SUPPLEMENTAL_FIELDS')
    kind,subject=d['kind'],d['subject']
    need(kind in KINDS and isinstance(subject,str) and re.fullmatch('[A-Z0-9_-]{1,32}',subject),'IDENTITY')
    start,end=map(bus.stamp,(d['window_start_at'],d['window_end_at']))
    need(start<end<=bus.stamp(received),'INCOMPLETE_OR_FUTURE_WINDOW')
    span=datetime.fromisoformat(end)-datetime.fromisoformat(start)
    scope,values=d['scope'],d['values']
    need(isinstance(scope,dict) and isinstance(values,dict),'OBJECT_REQUIRED')
    details={'LIQUIDATION_SUMMARY':('venue_ids','coverage'),'ETF_NET_FLOW':('fund_ids','market'),
             'STABLECOIN_SUPPLY_CHANGE':('chain_ids','supply_basis')}[kind]
    need(set(scope)=={'methodology','unit',*details} and
         isinstance(scope['methodology'],str) and 0<len(scope['methodology'].strip())<=300,'METHODOLOGY')
    ids=scope[details[0]]
    need(isinstance(ids,list) and 0<len(ids)<=128 and all(isinstance(i,str) and re.fullmatch(r'[A-Z0-9_.:-]{1,48}',i) for i in ids)
         and len(ids)==len(set(ids)),'COVERAGE_IDENTIFIERS')
    scope=dict(scope,**{details[0]:sorted(ids)})
    if kind=='LIQUIDATION_SUMMARY':
        need(scope['coverage'] in ('PARTIAL_FEED','VENUE_SUBSET') and scope['unit']=='USD'
             and set(values)=={'long_usd','short_usd'},'NO_GLOBAL_COVERAGE')
        a,b=(bus.number(values[k]) for k in ('long_usd','short_usd'))
        need(a>=0 and b>=0,'NEGATIVE_LIQUIDATIONS')
        total=a+b
        metrics=dict(values,long_share=str(a/total) if total else None,
                     short_share=str(b/total) if total else None)
    elif kind=='ETF_NET_FLOW':
        need(subject in ('BTC','ETH') and span==timedelta(days=1) and scope['unit']=='USD' and
             isinstance(scope['market'],str) and re.fullmatch('[A-Z0-9_-]{1,24}',scope['market']) and
             set(values)=={'net_usd'},'ETF_DAILY_SCOPE')
        bus.number(values['net_usd'])
        metrics=values
    else:
        need(span==timedelta(days=30) and scope['unit']=='TOKEN_UNITS' and
             scope['supply_basis'] in ('CIRCULATING','OUTSTANDING') and
             set(values)=={'opening_supply','closing_supply'},'SUPPLY_30D_SCOPE')
        a,b=(bus.number(values[k]) for k in ('opening_supply','closing_supply'))
        need(a>=0 and b>=0,'NEGATIVE_SUPPLY')
        metrics=dict(values,change_units=str(b-a),change_fraction=str((b-a)/a) if a else None)
    return dict(kind=kind,subject=subject,window_start_at=start,window_end_at=end,
                scope_json=bus.json_text(scope),metrics_json=bus.json_text(metrics))


def ingest_mock(db,body,received,provider):
    """No production ingestion is enabled before a provider-specific authorization."""
    received=bus.stamp(received)
    fields=parse(body,received)
    identity=bus.digest(bus.json_text([provider,*(fields[k] for k in fields if k!='metrics_json')]).encode())
    raw_hash=bus.digest(body)
    with db.submit() as w:
        rid=w.raw(receipt_key='s3-supplement-fixture:'+bus.digest(bus.json_text([provider,received,raw_hash]).encode()),
                  source_type=crypto.MOCK,source=provider,request={'ingest_role':'FIXTURE'},http_status=None,
                  system_received_at=received,sha256=raw_hash,body=body)
        old=w.latest('supplemental_observations',identity)
        if old and old['metrics_json']==fields['metrics_json']:
            return old['id']
        return w.append('supplemental_observations',record_key=identity,revision=old['revision']+1 if old else 1,
                        raw_id=rid,event_time=fields['window_end_at'],first_published_at=None,
                        system_received_at=received,provider=provider,**fields)
