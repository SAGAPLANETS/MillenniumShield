"""Opt-in Step 02 history maintenance. Only fixed, bounded public OKX GETs."""
import argparse
import email.utils
import http.client
import json
from pathlib import Path
import sqlite3
import sys
import time
from datetime import timedelta
from urllib.parse import urlencode

sys.path.insert(0,str(Path(__file__).resolve().parent))
import crypto_collector as c
from crypto_collector import bus

WARMUP = 152
HOURS = 48
PAGES = 3
LIMITS = {'BARS':300,'OI_1H':100,'SETTLED_FUNDING':100}
PATHS = {**c.PATH,'OI_1H':'/api/v5/rubik/stat/contracts/open-interest-history'}


def target(kind,inst,bar,cursor):
    c.need(inst in c.ASSETS and kind in LIMITS,'HISTORY_SCOPE')
    c.need((kind=='BARS' and bar in c.WIDTH) or (kind!='BARS' and bar is None),'BAR_SCOPE')
    args = {'instId':inst,'limit':LIMITS[kind]}
    if kind=='BARS':
        args['bar']=bar
    if kind=='OI_1H':
        args['period']='1H'
    if cursor is not None:
        c.need(type(cursor) is int and 10**12<=cursor<10**13,'CURSOR_SCOPE')
        args['end' if kind=='OI_1H' else 'after']=cursor
    return PATHS[kind]+'?'+urlencode(args)


class Transport(c.PublicTransport):
    def get(self,kind,inst,bar,cursor):
        path=target(kind,inst,bar,cursor)
        conn=http.client.HTTPSConnection(c.HOST,443,timeout=5)
        try:
            conn.request('GET',path,headers={'Accept':'application/json','Accept-Encoding':'identity'})
            res=conn.getresponse()
            try:
                data=res.read(c.CAP+1)
            except http.client.IncompleteRead as e:
                return res.status,e.partial,res.getheader('Date'),'INCOMPLETE_HTTP_BODY'
            error=('INCOMPLETE_HTTP_BODY' if res.length not in (None,0) else None)
            return res.status,data,res.getheader('Date'),error
        finally:
            conn.close()


def decode(raw,kind,inst,bar,received,cursor):
    payload=json.loads(raw,object_pairs_hook=c.unique_pairs)
    rows=payload.get('data')
    c.need(payload.get('code')=='0' and isinstance(rows,list) and len(rows)<=LIMITS[kind],'HISTORY_ENVELOPE')
    values={}; stamps=[]
    if kind=='OI_1H':
        for row in rows:
            c.need(isinstance(row,list) and len(row)==4,'OI_HISTORY_SHAPE')
            t=c.epoch(row[0])
            c.need(c.millis(t)%3600000==0 and t<=received,'OI_HISTORY_TIMESTAMP')
            c.need(all(bus.number(x)>=0 for x in row[1:]),'OI_HISTORY_VALUES')
            fields=dict(exchange='OKX',instrument=inst,kind='OI',value=row[1],unit='CONTRACTS',settlement_at=None)
            point=c.iso(t)
            c.need(point not in values or values[point]==(fields,row),'HISTORY_CONFLICT')
            values[point]=(fields,row)
            stamps.append(c.millis(t))
        obs=[('derivatives',t,f) for t,(f,_) in values.items()]
    else:
        obs_dict={}
        for index in range(0,len(rows),c.PAGE):
            group,candle_cursor=c.decode(json.dumps({'code':'0','data':rows[index:index+c.PAGE]}).encode(),
                                          kind,inst,bar,received,cursor if kind=='BARS' else None)
            if candle_cursor is not None:
                stamps.append(candle_cursor)
            for table,point,fields in group:
                c.need(point not in obs_dict or obs_dict[point]==(table,fields),'HISTORY_CONFLICT')
                obs_dict[point]=table,fields
                if kind=='SETTLED_FUNDING':
                    stamps.append(c.millis(c.datetime.fromisoformat(point)))
        obs=[(table,point,f) for point,(table,f) in obs_dict.items()]
    c.need(cursor is None or all(ts<cursor for ts in stamps),'NONEXCLUSIVE_CURSOR')
    return obs,min(stamps,default=None)


class Backfill:
    def __init__(self,db,transport,clock=c.utcnow,sleep=time.sleep,limit=42):
        c.need(transport.mode in (c.REAL,c.MOCK) and type(limit)is int and 1<=limit<=42,'HISTORY_BUDGET')
        self.db,self.transport,self.clock,self.sleep=db,transport,clock,sleep
        self.remaining=limit
        self.requests=0

    def page(self,kind,inst,bar,cursor):
        c.need(self.remaining>0,'HISTORY_BUDGET_EXHAUSTED')
        if self.requests:
            self.sleep(1)
        self.requests+=1
        self.remaining-=1
        path=target(kind,inst,bar,cursor)
        started=self.clock()
        try:
            status,body,server,error=self.transport.get(kind,inst,bar,cursor)
        except (OSError,http.client.HTTPException) as exc:
            status,body,server,error=None,b'',None,type(exc).__name__
        received=self.clock()
        obs=[];older=None
        if not error:
            try:
                c.need(status==200 and len(body)<=c.CAP,'HISTORY_HTTP_OR_SIZE')
                c.need(started<=received,'HISTORY_RECEIPT_CLOCK')
                if self.transport.mode==c.REAL:
                    date=email.utils.parsedate_to_datetime(server)
                    c.need(date.tzinfo is not None and abs((date-received).total_seconds())<=15,'HTTP_DATE_CLOCK')
                obs,older=decode(body,kind,inst,bar,received,cursor)
            except (ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError) as exc:
                error=str(exc)
        with self.db.submit() as w:
            c.need(all(t==self.transport.mode for t in w.source_types('OKX')),'ISOLATE_SOURCE_MODE')
            rid=w.raw(receipt_key=c.uuid.uuid4().hex,source='OKX',source_type=self.transport.mode,
                      request=dict(host=c.HOST,path=path,method='GET',started_at=c.iso(started),http_date=server,
                                   kind=kind,ingest_role='HISTORICAL_IMPORT',error=error,
                                   approval_record=getattr(self.transport,'approval',None)),
                      http_status=status,system_received_at=c.iso(received),sha256=bus.digest(body),body=body)
        return rid,received,obs,older,error

    def series(self,kind,inst,bar=None):
        started=self.clock()
        step = c.WIDTH[bar] if kind=='BARS' else 3600
        end = c.when(c.boundary(started,bar or '1H')) if kind!='SETTLED_FUNDING' else started
        start = end-timedelta(seconds=step*(WARMUP if kind=='BARS' else HOURS))
        cursor=None; points=set(); scanned=False; errors=[]; receipts=[]
        observed_at=c.iso(started)
        for _ in range(PAGES):
            if not self.remaining:
                errors.append('HISTORY_BUDGET_EXHAUSTED')
                break
            rid,received,obs,older,error=self.page(kind,inst,bar,cursor)
            receipts.append(rid); observed_at=c.iso(received)
            if error:
                errors.append(error)
                break
            with self.db.submit() as w:
                for table,event,fields in obs:
                    position=fields['open_at'] if kind=='BARS' else event
                    if not c.iso(start)<=position<c.iso(end):
                        continue
                    # Keep past OI samples distinct from instantaneous OI, even at the same timestamp.
                    key='|'.join(('OKX',inst,kind,bar or '',event))
                    old=w.latest(table,key)
                    if not old or any(old[k]!=v for k,v in fields.items()):
                        w.append(table,record_key=key,revision=old['revision']+1 if old else 1,
                                 raw_id=rid,event_time=event,first_published_at=None,
                                 system_received_at=observed_at,**fields)
                    points.add(position)
            if older is None:
                errors.append('ARCHIVE_EMPTY_OR_TRUNCATED')
                break
            if older<=c.millis(start):
                scanned=True
                break
            cursor=older
        if kind=='SETTLED_FUNDING':
            with self.db.read() as r:
                due={row[0] for row in r.execute("""SELECT DISTINCT settlement_at FROM derivatives
                   WHERE exchange='OKX' AND instrument=? AND kind='PREDICTED_FUNDING'
                   AND settlement_at>=? AND settlement_at<? AND system_received_at<=?""",
                    (inst,c.iso(start),c.iso(end),observed_at))}
            missing=sorted(due-points)
            state='ARCHIVE_WINDOW_SCANNED' if scanned and points and not missing and not errors else 'GAPPED_OR_UNPROVEN'
        else:
            expected={c.iso(start+timedelta(seconds=step*n)) for n in range(WARMUP if kind=='BARS' else HOURS)}
            missing=sorted(expected-points)
            state='COMPLETE' if not missing and not errors else 'GAPPED_OR_UNPROVEN'
        coverage=dict(state=state,window_start_at=c.iso(start),window_end_at=c.iso(end),integer_points=len(points),
                      missing_at=missing,errors=errors,receipts=receipts,
                      funding_schedule_complete='UNPROVEN' if kind=='SETTLED_FUNDING' else None)
        if receipts and observed_at>=c.iso(end):
            with self.db.submit() as w:
                series=kind+(':'+bar if bar else '')
                key='|'.join(('OKX',inst,series,c.iso(start),c.iso(end)))
                old=w.latest('history_coverage',key)
                w.append('history_coverage',record_key=key,revision=old['revision']+1 if old else 1,
                         raw_id=receipts[-1],event_time=observed_at,first_published_at=None,
                         system_received_at=observed_at,exchange='OKX',instrument=inst,series=series,
                         window_start_at=c.iso(start),window_end_at=c.iso(end),coverage_json=bus.json_text(coverage))
        return coverage


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',type=Path,required=True)
    p.add_argument('--history-approval-record',required=True)
    p.add_argument('--max-requests',type=int,required=True)
    a=p.parse_args()
    try:
        # Prior Step 02 approval never covers the extended scope by implication.
        t=Transport(a.history_approval_record)
        db=bus.Bus(a.db); db.initialize()
        fill=Backfill(db,t,limit=a.max_requests)
        results=[]
        for inst in c.ASSETS:
            for kind,bar in [*(('BARS',x) for x in c.WIDTH),('OI_1H',None),('SETTLED_FUNDING',None)]:
                row=fill.series(kind,inst,bar)
                print(json.dumps(dict(instrument=inst,kind=kind,bar=bar,**row)),flush=True)
                results.append(row)
        return int(any(r['state']=='GAPPED_OR_UNPROVEN' for r in results))
    except (ValueError,OSError,sqlite3.Error) as exc:
        print(str(exc),file=sys.stderr)
        return 2


if __name__=='__main__':
    sys.exit(main())
