"""Small public WSS -> frozen Bus adapter; no accounts, signals or notifier."""
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import ssl
import time
import uuid

from ..bus import schema as bus
from .ws_smoke import URL, SUBS

STREAMS = {(a['instId'], a['channel']) for a in SUBS}
REAL = 'REAL_OBSERVED_UNVERIFIED'
TTL = timedelta(seconds=120)
SAFETY = dict(PIT_VALID=0, FORMAL_TRADE_PERMISSION='DENY', AUTO_TRADE='PROHIBITED')


def utcnow():
    return datetime.now(timezone.utc)


def when(value):
    return datetime.fromisoformat(bus.stamp(value))


def unique(pairs):
    out = {}
    for k, v in pairs:
        if k in out: raise ValueError('DUPLICATE_JSON_KEY')
        out[k] = v
    return out


class Sink:
    """Trusted process boundary, not a provenance signature or arbitrary-source oracle.

    Offline callers must explicitly select SYNTHETIC_REPLAY or historical import.
    Each call retains raw bytes; all normalized rows in a frame commit together.
    """
    def __init__(self, db, *, mode):
        if mode not in bus.SOURCES: raise ValueError('SOURCE_MODE')
        self.db, self.mode = db, mode
        with db.read() as r:
            if any(row[0]!=mode for row in r.execute("SELECT DISTINCT source_type FROM raw_payloads WHERE source='OKX'")):
                raise ValueError('SEPARATE_DATABASE_PER_SOURCE_MODE')
        self.session = None
        self.sequence = 0
        self.order = 0
        self.acks, self.latest = set(), {}
        self.connected = False
        self.invalidated = False
        self.last_clock = None

    def reset(self, connected=False):
        self.session = uuid.uuid4().hex
        self.sequence = 0
        self.order = 0
        self.acks, self.latest = set(), {}
        self.connected = connected
        self.invalidated = False

    def invalidate(self):
        self.connected = False
        self.invalidated = True
        self.acks, self.latest = set(), {}

    def health(self, now, monotonic):
        fresh = {}
        rollback = self.last_clock is not None and (now < self.last_clock[0] or monotonic < self.last_clock[1])
        if rollback: self.invalidate()
        self.last_clock = (now, monotonic)
        for key in sorted(STREAMS):
            row = self.latest.get(key)
            fresh['|'.join(key)] = ('FRESH' if self.connected and not self.invalidated and key in self.acks and row and
                timedelta(0) <= now-row[0] <= TTL and timedelta(0) <= now-row[1] <= TTL and
                0 <= monotonic-row[2] <= 120 else 'BLIND')
        return dict(state='FRESH' if all(v=='FRESH' for v in fresh.values()) else 'BLIND',
                    tracks=fresh, source_type=self.mode, live_candidate=self.mode==REAL,
                    session=self.session, **SAFETY)

    def ingest(self, raw, received, monotonic):
        if not self.session or self.invalidated or not self.connected:
            raise ValueError('SESSION_REQUIRED')
        received = when(received.isoformat())
        if self.last_clock is not None and (received < self.last_clock[0] or monotonic < self.last_clock[1]):
            self.last_clock = (received, monotonic)
            self.invalidate()
            raise ValueError('CLOCK_ROLLBACK')
        if type(raw) is not str or len(raw.encode())>262144: raise ValueError('FRAME_SIZE_OR_TYPE')
        self.sequence += 1
        body = raw.encode('utf-8')
        # Evidence survives subsequent parsing/normalization rejection.
        with self.db.submit() as w:
            rid = w.raw(receipt_key=f'WSS|{self.session}|{self.sequence}', source_type=self.mode,
                source='OKX', request=dict(transport='WSS',host='ws.okx.com',path='/ws/v5/public',
                method='SUBSCRIBE',session=self.session,sequence=self.sequence,endpoint=URL,
                ingest_role='DIRECT_WSS' if self.mode==REAL else
                'SYNTHETIC_FIXTURE' if self.mode=='SYNTHETIC_REPLAY' else 'HISTORICAL_REPLAY'),
                http_status=None, system_received_at=bus.stamp(received.isoformat()),
                sha256=hashlib.sha256(body).hexdigest(), body=body)
        try:
            if raw=='pong': return dict(kind='PONG',raw_id=rid,rows=0)
            doc=json.loads(raw,object_pairs_hook=unique,parse_constant=lambda _:bus.check(False,'NONFINITE'))
            if type(doc) is not dict: raise ValueError('MESSAGE_OBJECT_REQUIRED')
            if doc.get('event')=='error': raise ValueError('SERVER_ERROR')
            arg=doc.get('arg',{})
            key=(arg.get('instId'),arg.get('channel'))
            if key not in STREAMS: raise ValueError('UNREQUESTED_STREAM')
            if doc.get('event')=='subscribe':
                self.acks.add(key)
                return dict(kind='ACK',raw_id=rid,rows=0)
            if 'event' in doc: raise ValueError('UNEXPECTED_EVENT')
            data=doc.get('data')
            if type(data) is not list or not data: raise ValueError('EMPTY_DATA')
            field='px' if key[1]=='trades' else 'markPx'
            staged={}
            for row in data:
                if type(row) is not dict or row.get('instId')!=key[0]: raise ValueError('INSTRUMENT')
                ts=row.get('ts')
                if type(ts) is not str or len(ts)!=13 or not ts.isascii() or not ts.isdecimal():
                    raise ValueError('TIMESTAMP_MS')
                event=datetime(1970,1,1,tzinfo=timezone.utc)+timedelta(milliseconds=int(ts))
                if not timedelta(0)<=received-event<=TTL: raise ValueError('STALE_OR_FUTURE_EVENT')
                if bus.number(row[field])<=0: raise ValueError('PRICE')
                ident=row.get('tradeId') if key[1]=='trades' else ts
                if type(ident) is not str or not ident: raise ValueError('TRADE_ID')
                record='|'.join(('WSS',key[0],key[1],ident))
                value=(event,row[field])
                if record in staged and staged[record]!=value: raise ValueError('CONFLICTING_BATCH')
                staged[record]=value
            advanced=[]
            with self.db.submit() as w:
                for record,(event,price) in staged.items():
                    old=w.latest('market_snapshots',record)
                    if old:
                        if old['event_time']!=bus.stamp(event.isoformat()) or bus.number(old['price'])!=bus.number(price):
                            raise ValueError('CONFLICTING_EVENT_ID')
                        continue
                    w.append('market_snapshots',record_key=record,revision=1,raw_id=rid,
                        event_time=bus.stamp(event.isoformat()),first_published_at=None,
                        system_received_at=bus.stamp(received.isoformat()),exchange='OKX',instrument=key[0],
                        price_basis='TRADE' if key[1]=='trades' else 'MARK',price=price,field_path='data[].'+field)
                    self.order+=1
                    advanced.append((event,self.order,price,record))
            if advanced:
                # Select purely by (event_time, arrival_order) — never by lexicographical price string.
                event,order,price,record=max(advanced,key=lambda item:(item[0],item[1]))
                previous=self.latest.get(key)
                prev_order=previous[6] if previous and len(previous)>6 else -1
                if previous is None or (event,order)>(previous[0],prev_order):
                    self.latest[key]=(event,received,monotonic,price,rid,record,order)
            return dict(kind='DATA',raw_id=rid,rows=len(advanced))
        except Exception:
            self.invalidate()
            raise

    def checkpoint(self, now, monotonic):
        status=self.health(now,monotonic)
        body=json.dumps(status,sort_keys=True).encode()
        with self.db.submit() as w:
            rid=w.raw(receipt_key='WSS_HEALTH|'+uuid.uuid4().hex,source_type=self.mode,source='OKX',
                request=dict(transport='LOCAL_HEALTH',session=self.session),http_status=None,
                system_received_at=bus.stamp(now.isoformat()),sha256=bus.digest(body),body=body)
            for track,state in status['tracks'].items():
                name='WSS|'+track
                old=w.latest('track_heartbeats',name)
                success=self.latest.get(tuple(track.split('|')))
                last=bus.stamp(success[1].isoformat()) if success else (old['last_success_at'] if old else None)
                w.append('track_heartbeats',record_key=name,revision=old['revision']+1 if old else 1,
                    raw_id=rid,event_time=bus.stamp(now.isoformat()),first_published_at=None,
                    system_received_at=bus.stamp(now.isoformat()),track=name,market_state='OPEN',
                    health='OK' if state=='FRESH' else 'ERROR',last_success_at=last,ttl_seconds=120)
        return status

    def research_observations(self):
        """Independent real-input DTO; NEVER feeds/relabels frozen OfflineSentinel."""
        return [dict(instrument=k[0],channel='TRADE' if k[1]=='trades' else 'MARK',
                     event_at=bus.stamp(v[0].isoformat()),received_at=bus.stamp(v[1].isoformat()),
                     price=v[3],raw_id=v[4],record_key=v[5],source_type=self.mode,
                     sentinel_admission='NOT_INTEGRATED',observation_only=True,**SAFETY)
                for k,v in sorted(self.latest.items())]


def _disabled_connection(*args, **kwargs):
    raise PermissionError('DIRECT_WSS_DISABLED_REQUIRES_LIVE_PERMIT')


# The frozen offline tests replace this stub with an in-memory connection.
NoRedirect = _disabled_connection


def exit_code(summary):
    return 0 if summary['ever_four_stream_fresh'] else 2


async def run(db, *, seconds=60, max_connections=3, max_frames=100000, max_bytes=67108864, mode=REAL):
    """Public sessions are disabled. The offline harness can supply a replay socket."""
    if mode != 'SYNTHETIC_REPLAY' or NoRedirect is _disabled_connection:
        raise PermissionError('DIRECT_WSS_DISABLED_REQUIRES_LIVE_PERMIT')
    if not (0<seconds<=3600 and 1<=max_connections<=10 and max_frames>0 and max_bytes>0):
        raise ValueError('RUN_BUDGET')
    sink=Sink(db,mode=mode)
    end=time.monotonic()+seconds
    summary=dict(attempts=0,frames=0,bytes=0,errors=[],status='BLIND',**SAFETY)
    summary['ever_four_stream_fresh']=False
    while time.monotonic()<end and summary['attempts']<max_connections:
        sink.reset()
        sink.checkpoint(utcnow(),time.monotonic())
        summary['attempts']+=1
        try:
            async with NoRedirect(URL,ssl=ssl.create_default_context(),proxy=None,open_timeout=12,
                                  close_timeout=3,ping_interval=None,max_size=262144) as ws:
                sink.reset(connected=True)
                await ws.send(json.dumps(dict(op='subscribe',args=SUBS)))
                ping_sent=None
                last_rx=time.monotonic()
                checkpoint_at=0
                while time.monotonic()<end:
                    # Reserve one maximum-sized message before receiving it.
                    if summary['frames']>=max_frames or summary['bytes']+262144>max_bytes:
                        raise RuntimeError('REQUEST_BUDGET_EXHAUSTED')
                    now_m=time.monotonic()
                    if now_m-checkpoint_at>=1:
                        health=sink.checkpoint(utcnow(),now_m)
                        summary['ever_four_stream_fresh'] |= health['state']=='FRESH'
                        checkpoint_at=time.monotonic()
                        if not sink.connected or sink.invalidated:
                            raise RuntimeError('SESSION_INVALIDATED')
                    now_m=time.monotonic()
                    rem=end-now_m
                    if rem<=0: break
                    next_cp=max(0.0,checkpoint_at+1.0-now_m)
                    expiries=[
                        min((row[0]+TTL-utcnow()).total_seconds(),
                            (row[1]+TTL-utcnow()).total_seconds(),
                            row[2]+120.0-now_m)
                        for row in sink.latest.values()
                    ]
                    pos_exp=[e for e in expiries if e>0]
                    wait_sec=min([1.0,rem,next_cp]+pos_exp) if checkpoint_at>0 else min([1.0,rem]+pos_exp)
                    try: raw=await asyncio.wait_for(ws.recv(),max(0.001,min(wait_sec,rem)))
                    except asyncio.TimeoutError:
                        now_m=time.monotonic()
                        health=sink.checkpoint(utcnow(),now_m)
                        summary['ever_four_stream_fresh'] |= health['state']=='FRESH'
                        checkpoint_at=now_m
                        if not sink.connected or sink.invalidated:
                            raise RuntimeError('SESSION_INVALIDATED')
                        if ping_sent is not None:
                            if now_m-ping_sent>=20: raise TimeoutError('PONG_TIMEOUT')
                        elif now_m-last_rx>=20:
                            await ws.send('ping');ping_sent=now_m
                        continue
                    if ping_sent is not None and time.monotonic()-ping_sent>20: raise TimeoutError('PONG_TIMEOUT')
                    size=len(raw.encode()) if type(raw) is str else len(raw)
                    if summary['frames']>=max_frames or summary['bytes']+size>max_bytes:
                        raise RuntimeError('REQUEST_BUDGET_EXHAUSTED')
                    summary['frames']+=1;summary['bytes']+=size
                    last_rx=time.monotonic()
                    result=sink.ingest(raw,utcnow(),last_rx)
                    health=sink.health(utcnow(),time.monotonic())
                    summary['ever_four_stream_fresh'] |= health['state']=='FRESH'
                    if not sink.connected or sink.invalidated:
                        raise RuntimeError('SESSION_INVALIDATED')
                    if result['kind']=='PONG': ping_sent=None
        except Exception as exc:
            summary['errors'].append(dict(at=utcnow().isoformat(),type=type(exc).__name__,message=str(exc)))
            if str(exc)=='REQUEST_BUDGET_EXHAUSTED': break
        finally:
            sink.connected=False
            sink.checkpoint(utcnow(),time.monotonic())
        if time.monotonic()<end: await asyncio.sleep(min(1,end-time.monotonic()))
    summary['status']=sink.health(utcnow(),time.monotonic())['state']
    return summary


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run-public-wss',action='store_true')
    p.add_argument('--db',type=Path,required=True)
    p.add_argument('--seconds',type=int,default=60)
    args=p.parse_args()
    if not args.run_public_wss: p.error('Explicit --run-public-wss required; obey execution-domain rules')
    raise SystemExit('DIRECT_WSS_DISABLED_REQUIRES_LIVE_PERMIT')
