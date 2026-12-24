"""Bounded OKX public GET polling, explicit source mode, no account surface."""
import argparse
import email.utils
import hashlib
import http.client
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'bus'))
import schema as bus

HOST='www.okx.com'
ASSETS=('ETH-USDT-SWAP','BTC-USDT-SWAP')
PATH={
 'TRADE':'/api/v5/market/ticker','MARK':'/api/v5/public/mark-price',
 'BARS':'/api/v5/market/history-candles','OI':'/api/v5/public/open-interest',
 'PREDICTED_FUNDING':'/api/v5/public/funding-rate',
 'SETTLED_FUNDING':'/api/v5/public/funding-rate-history',
}
WIDTH={'15m':900,'1H':3600,'4H':14400,'1D':86400,'1Dutc':86400}
PAGE=100
CAP=262144
MAX_FAST_SKEW_SECONDS=0.250
MOCK='SYNTHETIC_REPLAY'
REAL='REAL_OBSERVED_UNVERIFIED'
SAFETY=dict(PIT_VALID=0,REAL_ACCOUNT_VALIDATED='NO',PREDICTIVE_EDGE='INSUFFICIENT_EVIDENCE',
            FORMAL_TRADE_PERMISSION='DENY',AUTO_TRADE='PROHIBITED')
def need(b,code):
    if not b:raise ValueError(code)
def utcnow():return datetime.now(timezone.utc)
def iso(t):return bus.stamp(t.isoformat())
def millis(t):
    return (t-datetime(1970,1,1,tzinfo=timezone.utc))//timedelta(milliseconds=1)
def epoch(s):
    need(isinstance(s,str) and re.fullmatch(r'[0-9]{13}',s),'TIMESTAMP_MS_REQUIRED')
    return datetime(1970,1,1,tzinfo=timezone.utc)+timedelta(milliseconds=int(s))
def boundary(now,bar):
    shifted=millis(now)//1000+(28800 if bar=='1D' else 0)
    return shifted//WIDTH[bar]*WIDTH[bar]-(28800 if bar=='1D' else 0)
def when(sec):return datetime(1970,1,1,tzinfo=timezone.utc)+timedelta(seconds=sec)
def request_path(kind,inst,bar=None,after=None):
    need(kind in PATH and inst in ASSETS,'PUBLIC_SCOPE_ONLY')
    p={'instId':inst}
    if kind in ('MARK','OI'):p['instType']='SWAP'
    if kind=='BARS':
        need(bar in WIDTH,'INVALID_BAR')
        p.update(bar=bar,limit=PAGE)
        if after is not None:
            need(type(after)is int and 10**12<=after<10**13,'INVALID_CURSOR')
            p['after']=after
    else:
        need(bar is None and after is None,'INVALID_REQUEST_SCOPE')
        if kind=='SETTLED_FUNDING':p['limit']=PAGE
    return PATH[kind]+'?'+urlencode(p)

class PublicTransport:
    mode=REAL
    def __init__(self,approval):
        # Deployment owner must independently authorize host, execution domain
        # and local network policy. A label is audit metadata, not authorization.
        need(isinstance(approval,str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}',approval),'APPROVAL_RECORD_REQUIRED')
        need(not any(k in os.environ for k in ('CODEX_PRIMARY_RUNTIME_ROOT','CODEX_NETWORK_PROXY_ACTIVE',
             'CODEX_SANDBOX_NETWORK_DISABLED','HTTPS_PROXY','https_proxy','ALL_PROXY','all_proxy',
             'HTTP_PROXY','http_proxy')),'BLOCKED_REAL_SOURCE_MANAGED_OR_PROXY')
        self.approval=approval

    def get(self,kind,inst,bar,after):
        target=request_path(kind,inst,bar,after)
        raise PermissionError('DIRECT_PUBLIC_TRANSPORT_DISABLED_REQUIRES_LIVE_PERMIT:'+target)

def unique_pairs(pairs):
    d=dict(pairs);need(len(d)==len(pairs),'DUPLICATE_JSON_KEY');return d
def decode(raw,kind,inst,bar,receipt,after=None,*,max_fast_skew_seconds=0.0):
    need(isinstance(max_fast_skew_seconds,(int,float)) and not isinstance(max_fast_skew_seconds,bool)
         and 0.0<=float(max_fast_skew_seconds)<=MAX_FAST_SKEW_SECONDS,'FAST_SKEW_RANGE')
    d=json.loads(raw,object_pairs_hook=unique_pairs,parse_constant=lambda _:need(False,'NONFINITE'))
    need(isinstance(d,dict) and d.get('code')=='0','OKX_API_ERROR')
    values=d.get('data')
    limit=PAGE if kind in ('BARS','SETTLED_FUNDING') else 1
    need(isinstance(values,list) and 0<len(values)<=limit,'EMPTY_OR_BAD_DATA')
    results={}
    cursor=[]
    for x in values:
        if kind=='BARS':
            need(isinstance(x,list) and len(x)==9,'BAR_FIELDS')
            start=epoch(x[0]);sec=millis(start)//1000
            need(millis(start)%1000==0 and sec==boundary(start,bar) and start<=receipt,'BAR_ALIGNMENT_OR_CLOCK')
            cursor.append(millis(start))
            close=start+timedelta(seconds=WIDTH[bar])
            need(x[8] in ('0','1'),'CONFIRM_FIELD')
            o,h,l,c=map(bus.number,x[1:5])
            need(0<l<=min(o,c)<=max(o,c)<=h and all(bus.number(v)>=0 for v in x[5:8]),'OHLCV')
            if x[8]=='0':continue
            need(close<=receipt,'CLOSED_FROM_FUTURE')
            t=close
            f=dict(exchange='OKX',instrument=inst,interval=bar,price_basis='TRADE',open_at=iso(start),
                   close_at=iso(close),open=x[1],high=x[2],low=x[3],close=x[4],volume=x[5],closed=1)
            table='market_bars'
        else:
            need(isinstance(x,dict) and x.get('instId')==inst and x.get('instType','SWAP')=='SWAP','INSTRUMENT_IDENTITY')
            t=epoch(x['fundingTime'] if kind=='SETTLED_FUNDING' else x['ts'])
            if kind in ('TRADE','MARK'):
                field='last' if kind=='TRADE' else 'markPx'
                need(bus.number(x[field])>0,'PRICE_REQUIRED')
                f=dict(exchange='OKX',instrument=inst,price_basis=kind,price=x[field],field_path=field)
                table='market_snapshots'
            else:
                field={'OI':'oi','PREDICTED_FUNDING':'fundingRate','SETTLED_FUNDING':'realizedRate'}[kind]
                value=bus.number(x[field])
                settlement=None if kind=='OI' else epoch(x['fundingTime'])
                need(kind!='OI' or value>=0,'OI_NEGATIVE')
                if kind=='PREDICTED_FUNDING':need(settlement>t,'FUNDING_TARGET_CLOCK')
                f=dict(exchange='OKX',instrument=inst,kind=kind,value=x[field],unit='CONTRACTS' if kind=='OI' else 'RATE_FRACTION',
                       settlement_at=iso(settlement) if settlement else None)
                table='derivatives'
        skew_limit=float(max_fast_skew_seconds) if kind in ('TRADE','MARK','OI') else 0.0
        need((t-receipt).total_seconds()<=skew_limit,'FUTURE_MARKET_EVENT')
        key=(table,iso(t))
        need(key not in results or results[key]==f,'CONFLICTING_RESPONSE_ROWS')
        results[key]=f
    need(after is None or all(t<after for t in cursor),'PAGINATION_NOT_EXCLUSIVE')
    return [(table,t,f) for (table,t),f in sorted(results.items())],min(cursor,default=None)

class Collector:
    def __init__(self,db,transport,*,clock=utcnow,sleep=time.sleep,monotonic=time.monotonic,
                 pages=4,bootstrap=3):
        need(1<=pages<=20 and 1<=bootstrap<=100,'BACKFILL_BUDGET')
        self.db=db;self.transport=transport;self.mode=transport.mode
        need(self.mode in (REAL,MOCK),'SOURCE_MODE')
        self.clock=clock;self.sleep=sleep;self.mono=monotonic
        self.pages=pages;self.bootstrap=bootstrap;self.next_request=0
        with db.read() as r:
            seen=r.execute("SELECT DISTINCT source_type FROM raw_payloads WHERE source='OKX'")
        need(all(row[0]==self.mode for row in seen),'USE_SEPARATE_DATABASE_PER_SOURCE_MODE')

    def latest(self,table,key):
        with self.db.read() as r:
            rows=r.execute(f'SELECT * FROM {table} WHERE record_key=? ORDER BY revision DESC LIMIT 1',(key,))
        return rows[0] if rows else None

    def _fast_skew_cap(self, now=None):
        fn=getattr(self.transport,'fast_skew_cap_seconds',None)
        if not callable(fn):
            return 0.0
        raw_val=fn() if now is None else fn(now=now)
        if not isinstance(raw_val,(int,float)) or isinstance(raw_val,bool):
            return 0.0
        val=float(raw_val)
        need(0.0<=val<=MAX_FAST_SKEW_SECONDS,'FAST_SKEW_RANGE')
        return val

    def once(self,kind,inst,bar=None,after=None,*,bounds=None):
        target=request_path(kind,inst,bar,after)
        for attempt in range(2):
            self.sleep(max(0,self.next_request-self.mono()))
            start=self.clock()
            self.next_request=self.mono()+0.25
            error=None;status=None;data=b'';server_date=None;rows=[];cursor=None
            try:
                response=self.transport.get(kind,inst,bar,after)
                status,data,server_date=response[:3]
                if len(response)==4:error=response[3]
            except (OSError,http.client.HTTPException) as exc:
                error=type(exc).__name__
            received=self.clock()
            skew_cap=self._fast_skew_cap(received) if kind in ('TRADE','MARK','OI') else 0.0
            if error is None:
                try:
                    need(status==200,'HTTP_STATUS')
                    need(len(data)<=CAP,'BODY_LIMIT')
                    if self.mode==REAL:
                        remote=email.utils.parsedate_to_datetime(server_date)
                        need(remote.tzinfo is not None and abs((remote-received).total_seconds())<=15,'HTTP_DATE_CLOCK')
                    need(start<=received,'RECEIVE_CLOCK_BACKWARDS')
                    rows,cursor=decode(data,kind,inst,bar,received,after,max_fast_skew_seconds=skew_cap)
                    if bounds is not None:
                        rows=[r for r in rows if bounds[0]<=r[2]['open_at']<bounds[1]]
                except (ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError) as exc:
                    error=str(exc) if type(exc) is ValueError else type(exc).__name__
            meta=dict(method='GET',path=target,host=HOST,kind=kind,started_at=iso(start),http_date=server_date,
                bounded_body_complete=len(data)<=CAP and status is not None and error!='INCOMPLETE_HTTP_BODY',error=error,
                approval_record=getattr(self.transport,'approval',None),
                timestamp_field={'TRADE':'ts','MARK':'ts','BARS':'data[][0] + interval','OI':'ts',
                                 'PREDICTED_FUNDING':'ts','SETTLED_FUNDING':'fundingTime'}[kind],
                volume_field='data[][5] (SWAP contracts)' if kind=='BARS' else None)
            if skew_cap>0.0:
                meta['fast_skew_cap_seconds']=skew_cap
            with self.db.submit() as w:
                need(all(mode==self.mode for mode in w.source_types('OKX')),'USE_SEPARATE_DATABASE_PER_SOURCE_MODE')
                rid=w.raw(receipt_key=uuid.uuid4().hex,source_type=self.mode,source='OKX',
                    request=meta,http_status=status,system_received_at=iso(received),sha256=bus.digest(data),body=data)
            if not error:
                with self.db.submit() as w:
                    persisted_now=max(received,self.clock())
                    causal_fn=getattr(self.transport,'causal_metadata',None)
                    for table,event,fields in rows:
                        identity='|'.join(('OKX',inst,kind,bar or '',event))
                        # Compare-and-insert under the same writer lock, using the bus API.
                        latest=w.latest(table,identity)
                        if latest and all(latest[k]==v for k,v in fields.items()):continue
                        w.append(table,record_key=identity,revision=latest['revision']+1 if latest else 1,
                            raw_id=rid,event_time=event,first_published_at=None,system_received_at=iso(received),
                            allowed_fast_skew_seconds=skew_cap,**fields)
                        if callable(causal_fn):
                            cm=causal_fn(table,identity,f'{inst}|{kind}' if not bar else f'{inst}|{kind}|{bar}',event,received,persisted_now)
                            if cm is not None:
                                w.causal_time(raw_id=rid,record_key=identity,**cm)
                return rid,received,rows,cursor,None
            if attempt==0 and (status is None or status==429 or status>=500):
                self.sleep(2)
            else:break
        return rid,received,[],None,error

    def heartbeat(self,track,result,ttl,*,advanced=None):
        raw,t,rows,_,err=result
        skew_cap=self._fast_skew_cap(t) if track.endswith(('|TRADE','|MARK','|OI')) else 0.0
        with self.db.submit() as w:
            old=w.latest('track_heartbeats',track)
            last=old['last_success_at'] if old else None
            # On recurring identical event times, successful HTTP does not advance market freshness.
            if advanced is None:advanced=max((event for _,event,_ in rows),default=None)
            last=max(filter(None,(last,advanced)),default=None)
            w.append('track_heartbeats',record_key=track,revision=old['revision']+1 if old else 1,
                raw_id=raw,event_time=iso(t),first_published_at=None,system_received_at=iso(t),
                allowed_fast_skew_seconds=skew_cap,track=track,market_state='OPEN',
                health='OK' if last is not None else 'UNAVAILABLE',last_success_at=last,ttl_seconds=ttl)

    def fast(self):
        for i in ASSETS:
            for k in ('TRADE','MARK'):
                self.heartbeat(i+'|'+k,self.once(k,i),120)

    def bars(self,inst,bar,tick=lambda:None):
        step=WIDTH[bar]; end=boundary(self.clock(),bar)
        # Bound discovery even if a crashed deployment has been down for months.
        # Persistent original range start ensures older gaps remain visible.
        track=inst+'|BARS|'+bar
        with self.db.read() as r:
            stored=r.execute("""SELECT min(open_at),max(open_at) FROM market_bars WHERE
                exchange='OKX' AND instrument=? AND interval=? AND price_basis='TRADE' AND closed=1""",(inst,bar))[0]
        prior=self.latest('collection_scans',track)
        start=int(datetime.fromisoformat(prior['range_start_at']).timestamp()) if prior else (
            int(datetime.fromisoformat(stored[0]).timestamp()) if stored[0] else end-self.bootstrap*step)
        if prior and iso(when(end))<prior['range_end_at']:
            raise ValueError('CLOCK_REGRESSED_BEHIND_LAST_SCAN')
        recent=max(start,end-self.pages*PAGE*step)
        after=None; successful=[]
        for _ in range(self.pages):
            tick()
            result=self.once('BARS',inst,bar,after,bounds=(iso(when(start)),iso(when(end))))
            _,_,rows,cursor,error=result
            if not error:successful.extend(rows)
            if error or cursor is None or cursor<=recent*1000:break
            after=cursor
        rid,t,_,_,error=result
        with self.db.read() as r:
            have={int(datetime.fromisoformat(x[0]).timestamp()) for x in r.execute("""SELECT DISTINCT open_at FROM market_bars
                 WHERE exchange='OKX' AND instrument=? AND interval=? AND price_basis='TRADE' AND closed=1
                 AND open_at>=? AND open_at<?""",(inst,bar,iso(when(start)),iso(when(end))))}
        previous=start
        gaps=[]
        for found in sorted(have|{end}):
            if found>previous:gaps.append((previous,found))
            previous=found+step
        with self.db.submit() as w:
            old=w.latest('collection_scans',track)
            w.append('collection_scans',record_key=track,revision=old['revision']+1 if old else 1,raw_id=rid,
                event_time=iso(t),system_received_at=iso(t),first_published_at=None,exchange='OKX',
                instrument=inst,interval=bar,range_start_at=iso(when(start)),range_end_at=iso(when(end)),
                missing_bars=sum((b-a)//step for a,b in gaps))
            for a,b in gaps:
                w.append('collection_gaps',record_key=f'{rid}|{track}|{a}',revision=1,raw_id=rid,
                    event_time=iso(t),system_received_at=iso(t),first_published_at=None,exchange='OKX',
                    instrument=inst,interval=bar,gap_open_at=iso(when(a)),gap_end_at=iso(when(b)),
                    missing_bars=(b-a)//step)
        self.heartbeat(track,(rid,t,successful,None,error),step+900)
        return gaps

    def slow(self,tick=lambda:None):
        for i in ASSETS:
            for bar in WIDTH:self.bars(i,bar,tick)
            for k in ('OI','PREDICTED_FUNDING','SETTLED_FUNDING'):
                tick()
                result=self.once(k,i)
                # Settlements have dynamic due times; receipt heartbeat here is
                # transport only. status() independently checks known due targets.
                advanced=iso(result[1]) if k=='SETTLED_FUNDING' and result[2] else None
                self.heartbeat(i+'|'+k,result,1800,advanced=advanced)

def status(db,now):
    with db.read() as r:
        hearts=bus.as_of(r,'track_heartbeats',iso(now))
        out={}
        for h in hearts:
            track=h['track']; value=bus.freshness(h,iso(now))
            if track.endswith('|SETTLED_FUNDING') and value=='FRESH':
                inst=track.split('|')[0]
                due=r.execute("""SELECT max(settlement_at) FROM derivatives WHERE exchange='OKX'
                    AND instrument=? AND kind='PREDICTED_FUNDING' AND system_received_at<=? AND settlement_at<=?""",
                    (inst,iso(now),iso(now-timedelta(minutes=15))))[0][0]
                actual=r.execute("""SELECT max(settlement_at) FROM derivatives WHERE exchange='OKX'
                    AND instrument=? AND kind='SETTLED_FUNDING' AND system_received_at<=?""",(inst,iso(now)))[0][0]
                value=('DUE_SCHEDULE_UNKNOWN' if due is None else
                    'STALE' if actual is None or due>actual else 'FRESH')
            if track.endswith(('|TRADE','|MARK')) and value!='FRESH':value='BLIND'
            out[track]=dict(state=value,last_success_at=h['last_success_at'],source_type=h['source_type'])
        for scan in bus.as_of(r,'collection_scans',iso(now)):
            track=scan['record_key']
            gaps=r.execute('SELECT gap_open_at,gap_end_at,missing_bars FROM collection_gaps WHERE raw_id=? ORDER BY gap_open_at',(scan['raw_id'],))
            out.setdefault(track,dict(state='UNAVAILABLE')).update(
                coverage_start=scan['range_start_at'],coverage_end=scan['range_end_at'],
                missing_bars=scan['missing_bars'],gaps=[dict(g) for g in gaps])
        for inst in ASSETS:
            for kind in ('TRADE','MARK','OI','PREDICTED_FUNDING','SETTLED_FUNDING',*('BARS|'+b for b in WIDTH)):
                out.setdefault(inst+'|'+kind,dict(state='BLIND' if kind in ('TRADE','MARK') else 'UNAVAILABLE',last_success_at=None,source_type=None))
        return out

def schedule(c,cycles=None):
    fast=slow=0
    n=0
    def fast_tick():
        nonlocal n,fast
        now=c.mono()
        if now>=fast and (cycles is None or n<cycles):
            fast=now+60
            c.fast()
            n+=1
    while cycles is None or n<cycles:
        fast_tick()
        now=c.mono()
        if now>=slow:
            slow=now+900
            c.slow(fast_tick)
        if cycles is None or n<cycles:
            c.sleep(max(0,min(fast,slow)-c.mono()))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=('run','status'))
    p.add_argument('--db',type=Path,default=Path('millennium_shield.sqlite'))
    p.add_argument('--approval-record')
    p.add_argument('--cycles',type=int)
    a=p.parse_args()
    try:
        db=bus.Bus(a.db)
        if a.mode=='status':
            print(json.dumps(dict(tracks=status(db,utcnow()),**SAFETY),sort_keys=True))
            return 0
        raise PermissionError('DIRECT_CLI_COLLECTION_DISABLED_USE_PERMIT_LEDGER')
    except KeyboardInterrupt:return 0
    except (ValueError,OSError) as exc:
        print(str(exc),file=sys.stderr)
        return 2
if __name__=='__main__':sys.exit(main())
