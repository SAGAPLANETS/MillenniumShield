"""Offline Step 03 read-only dependency gate. No collection or trading entry point."""
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
from types import MappingProxyType

sys.path.insert(0,str(Path(__file__).resolve().parent))
import causal_receipts as receipts
from causal_receipts import bus, crypto, macro

MODES=frozenset(('REQUIRED','OPTIONAL','DISABLED'))


@dataclass(frozen=True)
class Source:
    feed: str
    series: str
    kind: str
    field: str
    unit: str | None
    reason: str | None=None


def _catalog():
    # The allowlist denotes evidence eligible for this read-only gate, not request permission.
    sources={}
    for feed,entry in macro.FEEDS.items():
        for series in entry.series:
            kind='SCHEDULE' if feed.endswith('_calendar') else 'ACTUAL' if feed.endswith('_actual') else 'QUOTE'
            unit={'cpi_actual':'INDEX_1982_84_100_SA','pce_actual':'INDEX_2017_100_SA',
                  'nfp_actual':'THOUSAND_JOBS_SA','fomc_actual':'TARGET_UPPER_PERCENT'}.get(feed,
                  {'US2Y':'PERCENT','US10Y':'PERCENT','VIX':'INDEX_POINTS','WTI':'USD_PER_BARREL'}.get(series))
            policy={'nfp_calendar':'BLOCKED_REAL_SOURCE','pce_calendar':'BLOCKED_POLICY_UNVERIFIED',
                    'vix':'CLOSE_FORMATION_UNVERIFIED','wti':'CLOSE_FORMATION_UNVERIFIED'}
            reason=None if feed in ('treasury','cpi_calendar','fomc_calendar') else policy.get(feed,'UNVERIFIED_SOURCE')
            sources[f'{feed}:{series}']=Source(feed,series,kind,'scheduled_at' if kind=='SCHEDULE' else 'value',unit,reason)
    for name in ('DXY','QQQ','SOXX','GOLD','CONSENSUS','SURPRISE','LIQUIDATION_SUMMARY','ETF_NET_FLOW',
                 'STABLECOIN_SUPPLY_CHANGE','OKX_EXTENDED_HISTORY'):
        sources[name]=Source(name,name,'UNAVAILABLE','value',None,'UNVERIFIED_SOURCE')
    return sources


CATALOG=MappingProxyType(_catalog())
DEFAULT_MODES=MappingProxyType({k:('OPTIONAL' if v.reason is None else 'DISABLED') for k,v in CATALOG.items()})


class Snapshot:
    def __init__(self,reader):
        self.reader=reader

    @contextmanager
    def read(self):
        yield self.reader


def _base(spec,mode,decision):
    feed=macro.FEEDS.get(spec.feed)
    return dict(source=feed.provider if feed else spec.feed,feed=spec.feed,series=spec.series,
                kind=spec.kind,field=spec.field,unit=spec.unit,mode=mode,status='UNAVAILABLE',reason=None,
                market=macro.session(decision,macro.MARKETS.get(spec.series)),source_health='UNKNOWN',
                value=None,source_type=None,receipt_key=None,receipt_sha256=None,event_time=None,
                system_received_at=None,first_published_at=None,evidence_role=None,PIT_VALID=0)


def _marked(out,status,reason,health=None):
    out.update(status=status,reason=reason)
    if health is not None:
        out['source_health']=health
    return out


def _metadata(out,r,*,health_receipt=False):
    out.update(source_type=r['source_type'],receipt_key=r['receipt_key'],receipt_sha256=r['sha256'],
               system_received_at=r['system_received_at'],
               event_time=None if health_receipt else r['event_time'],
               first_published_at=None if health_receipt else r['first_published_at'])
    return out


def _read_source(reader,snapshot,spec,mode,at,decision,pins,cache):
    out=_base(spec,mode,decision)
    if mode=='DISABLED':
        return _marked(out,'DISABLED',spec.reason or 'CONFIG_DISABLED')
    if spec.reason:
        return _marked(out,'UNAVAILABLE',spec.reason,'UNAVAILABLE')
    table='external_macro' if spec.kind=='QUOTE' else 'macro_events'
    # Read cap is the decision cutoff; no query can see a later receipt/check.
    seen=reader.execute("""SELECT raw.*, c.result AS check_result
         FROM raw_payloads raw LEFT JOIN macro_source_checks c ON raw.id=c.raw_id AND c.feed=?
         WHERE raw.source=? AND raw.system_received_at<=? AND json_valid(raw.request_json)
               AND json_extract(raw.request_json,'$.feed')=?
         ORDER BY raw.system_received_at DESC,raw.id DESC LIMIT 1""",
         (spec.feed,out['source'],at,spec.feed))
    if not seen:
        return _marked(out,'UNAVAILABLE','NO_RECEIPT','UNAVAILABLE')
    last=seen[0]
    _metadata(out,last,health_receipt=True)
    request=json.loads(last['request_json'])
    out['evidence_role']='SYNTHETIC_FIXTURE' if last['source_type']==crypto.MOCK else 'SOURCE_ATTEMPT'
    err=request.get('error')
    http=last['http_status']
    if http in (403,429) or (http is not None and http!=200):
        return _marked(out,'BLIND',f'HTTP_{http}','BLIND')
    if err:
        return _marked(out,'BLIND',err if isinstance(err,str) else 'INVALID_ERROR_METADATA','BLIND')
    if http is None:
        return _marked(out,'BLIND','NO_HTTP_RESPONSE','BLIND')
    if last['check_result'] not in (None,'OK'):
        return _marked(out,'BLIND','INGEST_FAILED','BLIND')
    if last['source_type']==crypto.MOCK:
        out['evidence_role']='SYNTHETIC_FIXTURE'
        return _marked(out,'UNAVAILABLE','SYNTHETIC_REJECTED','UNAVAILABLE')
    if last['source_type']!=crypto.REAL or request.get('ingest_role','DIRECT')!='DIRECT':
        out['evidence_role']='RESEARCH_AS_RECEIVED'
        return _marked(out,'UNAVAILABLE','RESEARCH_REJECTED','UNAVAILABLE')
    if (pins.get(last['receipt_key'])!=last['sha256'] or bus.digest(last['body'])!=last['sha256']):
        return _marked(out,'UNAVAILABLE','UNREVIEWED_RECEIPT','UNAVAILABLE')
    feed=macro.FEEDS[spec.feed]
    if (decision-datetime.fromisoformat(last['system_received_at'])).total_seconds()>feed.transport_ttl:
        return _marked(out,'STALE','RECEIPT_TTL','STALE')
    # No source substitution. An older admitted row cannot mask a latest raw-only result.
    query=f"""SELECT d.*,r.receipt_key,r.sha256 FROM {table} d JOIN raw_payloads r ON r.id=d.raw_id
              WHERE d.raw_id=? AND d.provider=? AND d.series=? AND d.kind=?
                    AND d.system_received_at<=? AND d.event_time<=?"""
    rows=reader.execute(query,(last['id'],out['source'],spec.series,spec.kind,at,at))
    if not rows:
        return _marked(out,'UNAVAILABLE','NO_MATCHING_INGESTED_ROW','UNAVAILABLE')
    if spec.kind=='SCHEDULE':
        rows=[r for r in rows if r['scheduled_at'] is not None and r['scheduled_at']>=at]
        if not rows:
            return _marked(out,'UNAVAILABLE','NO_UPCOMING_SCHEDULE','OK')
        row=min(rows,key=lambda r:(r['scheduled_at'],r['record_key']))
    else:
        row=max(rows,key=lambda r:(r['event_time'],r['revision'],r['record_key']))
    _metadata(out,row)
    if row['unit']!=spec.unit:
        return _marked(out,'UNAVAILABLE','UNIT_MISMATCH','UNAVAILABLE')
    event=datetime.fromisoformat(row['event_time'])
    if feed.observation_ttl and (decision-event).total_seconds()>feed.observation_ttl:
        return _marked(out,'STALE','OBSERVATION_TTL','STALE')
    if spec.feed=='treasury' and macro.today(event)>=macro.today(datetime.fromisoformat(row['system_received_at'])):
        return _marked(out,'UNAVAILABLE','DAILY_FORMATION_UNVERIFIED','UNAVAILABLE')
    if table not in cache:
        cache[table]={r['id'] for r in receipts.as_known(snapshot,table,at,pins,include_research=False)}
    if row['id'] not in cache[table]:
        return _marked(out,'UNAVAILABLE','CAUSAL_RECEIPT_REJECTED','UNAVAILABLE')
    out.update(value=row[spec.field],evidence_role='DIRECT_RECEIPT',publication_status=(
        'UNVERIFIED' if row['first_published_at'] is None else 'RECORDED'))
    return _marked(out,'AVAILABLE',None,'OK')


def evaluate(db,decision_asof,config,approved_receipts):
    """Evaluate an explicit subset of registered source/series/field keys.

    Omitted sources are disabled. Returns a diagnostic list plus dependably
    usable features; missing REQUIRED suppresses the entire feature mapping.
    Pins are reviewed raw receipt keys → SHA256, not caller source claims.
    """
    at=bus.stamp(decision_asof)
    decision=datetime.fromisoformat(at)
    if (not isinstance(config,Mapping) or not config or
        any(k not in CATALOG or not isinstance(v,str) or v not in MODES for k,v in config.items())):
        return dict(status='BLOCKED',reason='UNKNOWN_OR_EMPTY_CONFIG',sources={},features=None,PIT_VALID=0)
    if not isinstance(approved_receipts,Mapping):
        return dict(status='BLOCKED',reason='INVALID_RECEIPT_MAP',sources={},features=None,PIT_VALID=0)
    pins=dict(approved_receipts)
    config=dict(config)
    diagnostics={}
    pending=[(k,mode) for k,mode in config.items() if mode!='DISABLED' and CATALOG[k].reason is None]
    for k,mode in config.items():
        spec=CATALOG[k]
        if mode=='DISABLED' or spec.reason is not None:
            diagnostics[k]=_marked(_base(spec,mode,decision),'DISABLED' if mode=='DISABLED' else 'UNAVAILABLE',
                                    spec.reason or 'CONFIG_DISABLED','UNAVAILABLE' if mode!='DISABLED' else None)
    if pending:
        try:
            with db.read() as r:
                cache={}
                for k,mode in pending:
                    diagnostics[k]=_read_source(r,Snapshot(r),CATALOG[k],mode,at,decision,pins,cache)
        except (ValueError,TypeError,AttributeError,KeyError,sqlite3.Error):
            return dict(status='BLOCKED',reason='READ_OR_EVIDENCE_ERROR',sources={},features=None,PIT_VALID=0)
    blocked=any(d['mode']=='REQUIRED' and d['status']!='AVAILABLE' for d in diagnostics.values())
    features=None if blocked else {k:d['value'] for k,d in diagnostics.items() if d['status']=='AVAILABLE'}
    if blocked:
        # Values cannot leak through the diagnostic channel when the dependency path is blocked.
        for d in diagnostics.values():
            d['value']=None
    status='BLOCKED' if blocked else ('DEGRADED' if any(d['mode']=='OPTIONAL' and d['status']!='AVAILABLE'
                                                        for d in diagnostics.values()) else 'READY')
    if not pending and all(d['mode']=='DISABLED' for d in diagnostics.values()):
        status='DISABLED'
    return dict(status=status,reason='REQUIRED_SOURCE_UNAVAILABLE' if blocked else None,
                sources=diagnostics,features=features,PIT_VALID=0)
