"""Read-only replay evidence for the pinned Step02 ZIP; no network or database writes.

Run from the fixed repo with: python .../verify_archive.py ARCHIVE.zip [--mapping]
Output is retrospective evidence, never an import into the operational bus.
"""
import argparse
import hashlib
import json
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

ZIP_SHA = 'c8b3f604876f7b8aab6f66ff8ff1ea31e6d5707b22fc424dd2f111dae9cb81fa'
DB_SHA = '771e75581c60b839bcf4109cb17a76612892df6ba9c64e73c9a98e2f4a123b8c'
ASSETS = ('ETH-USDT-SWAP','BTC-USDT-SWAP')
WIDTHS = {'1H':3600000,'4H':14400000,'1D':86400000}
EPOCH = datetime(1970,1,1,tzinfo=timezone.utc)


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',',':'),allow_nan=False).encode()


def stamp(value):
    time = datetime.fromisoformat(value)
    check(time.tzinfo is not None,'TIMEZONE_REQUIRED')
    return time.astimezone(timezone.utc)


def ms(value):
    return (stamp(value)-EPOCH)//timedelta(milliseconds=1)


def at(value):
    return (EPOCH+timedelta(milliseconds=value)).isoformat(timespec='microseconds')


def inspect(path, include_mapping=False):
    check(sha(path.read_bytes()) == ZIP_SHA,'ARCHIVE_SHA_MISMATCH')
    with ZipFile(path) as archive:
        check(archive.testzip() is None,'ZIP_CRC')
        check(archive.read('live.sqlite-wal') == b'','UNSEALED_WAL')
        payload = archive.read('live.sqlite')
    check(sha(payload)==DB_SHA,'DATABASE_SHA_MISMATCH')
    tracks, all_rows = [], []
    with tempfile.TemporaryDirectory() as temp:
        copy = Path(temp)/'live.sqlite'
        copy.write_bytes(payload)
        conn = sqlite3.connect(copy.as_uri()+'?mode=ro&immutable=1',uri=True)
        conn.row_factory = sqlite3.Row
        try:
            check(conn.execute('pragma integrity_check').fetchone()[0]=='ok','INTEGRITY')
            check(not conn.execute('pragma foreign_key_check').fetchall(),'FOREIGN_KEYS')
            schema = conn.execute('pragma user_version').fetchone()[0]
            counts = {name:conn.execute(f'SELECT count(*) FROM {name}').fetchone()[0]
                      for name in ('vintages','vintage_results')}
            macro_count = conn.execute('SELECT count(*) FROM external_macro').fetchone()[0]
            receipts = conn.execute('SELECT * FROM raw_payloads ORDER BY id').fetchall()
            check(len(receipts)==20 and all(sha(r['body'])==r['sha256'] for r in receipts),
                  'RAW_RECEIPT_DIGEST')
            anchor = max(stamp(r['system_received_at']) for r in receipts)
            for r in receipts:
                req = json.loads(r['request_json'])
                parts = urlsplit(req['path'])
                if parts.path!='/api/v5/market/history-candles':
                    continue
                params = parse_qs(parts.query,strict_parsing=True)
                inst, period = params['instId'][0], params['bar'][0]
                if inst not in ASSETS or period not in WIDTHS:
                    continue
                check(params=={'instId':[inst],'bar':[period],'limit':['100']} and not
                      (parts.scheme or parts.netloc or parts.fragment),'REQUEST_SCOPE')
                check(req['host']=='www.okx.com' and req['method']=='GET' and req['kind']=='BARS'
                      and req['bounded_body_complete'] is True and req['error'] is None
                      and r['http_status']==200 and r['source']=='OKX'
                      and r['source_type']=='REAL_OBSERVED_UNVERIFIED','RECEIPT_CONTRACT')
                start, received = stamp(req['started_at']), stamp(r['system_received_at'])
                http_date = parsedate_to_datetime(req['http_date'])
                skew=abs((http_date-received).total_seconds())
                check(start<=received and skew<=15,'RECEIPT_CLOCK')
                response=json.loads(r['body'])
                check(response['code']=='0' and len(response['data'])==100,'ENVELOPE')
                width=WIDTHS[period]
                bars={}
                for i,v in enumerate(response['data']):
                    check(isinstance(v,list) and len(v)==9 and v[-1] in ('0','1'),'BAR_SHAPE')
                    t=int(v[0])
                    check(t not in bars and (t+(28800000 if period=='1D' else 0))%width==0,
                          'DUPLICATE_OR_MISALIGNED_BAR')
                    o,h,l,c,vol=map(Decimal,v[1:6])
                    check(all(x.is_finite() for x in (o,h,l,c,vol)) and
                          0<l<=min(o,c)<=max(o,c)<=h and vol>=0,'BAR_OHLCV')
                    check(t<=ms(r['system_received_at']) and
                          (v[-1]!='1' or t+width<=ms(r['system_received_at'])),'BAR_CLOCK')
                    bars[t]=(i,v)
                rows=conn.execute('SELECT * FROM market_bars WHERE raw_id=? ORDER BY open_at',(r['id'],)).fetchall()
                mapped={}
                for row in rows:
                    t=ms(row['open_at'])
                    i,v=bars[t]
                    check(t not in mapped and v[-1]=='1' and row['closed']==1 and
                          row['exchange']=='OKX' and row['price_basis']=='TRADE' and
                          (row['instrument'],row['interval'])==(inst,period) and
                          row['source_type']==r['source_type'] and row['first_published_at'] is None and
                          row['system_received_at']==r['system_received_at'] and
                          ms(row['close_at'])==ms(row['event_time'])==t+width and
                          all(Decimal(row[k])==Decimal(v[j]) for k,j in
                              zip(('open','high','low','close','volume'),(1,2,3,4,5))),
                          'NORMALIZED_ROW_MISMATCH')
                    mapped[t]={'id':row['id'],'record_key':row['record_key'],'revision':row['revision']}
                closed=sorted(t for t,(_,v) in bars.items() if v[-1]=='1')
                check(len(closed)==99 and len(mapped)==3 and
                      all(b-a==width for a,b in zip(closed,closed[1:])), 'UNEXPECTED_ARCHIVE_COVERAGE')
                records=[{'raw_id':r['id'],'receipt_key':r['receipt_key'],'raw_index':i,
                          'raw_fields':v,'open_at':at(t),'close_at':at(t+width),
                          'stored_record':mapped.get(t),
                          'use':'UNVERIFIED_RESEARCH_REPLAY_ONLY' if v[-1]=='1' else 'UNCLOSED_EXCLUDED'}
                         for t,(i,v) in sorted(bars.items())]
                all_rows.extend(records)
                key = inst+'|BARS|'+period
                hb = conn.execute('SELECT * FROM track_heartbeats WHERE track=? AND system_received_at<=? '
                                  'ORDER BY system_received_at DESC, revision DESC, id DESC LIMIT 1',
                                  (key,anchor.isoformat(timespec='microseconds'))).fetchone()
                check(hb is not None and hb['raw_id']==r['id'] and hb['record_key']==key and
                      hb['source_type']==r['source_type'] and hb['event_time']==r['system_received_at']
                      and ms(hb['last_success_at'])==closed[-1]+width,'ARCHIVE_HEARTBEAT_MAPPING')
                hb_ok = (hb['health']=='OK' and hb['market_state']=='OPEN' and
                         0 <= (anchor-stamp(hb['system_received_at'])).total_seconds() <= hb['ttl_seconds'] and
                         0 <= (anchor-stamp(hb['last_success_at'])).total_seconds() <= hb['ttl_seconds'])
                tracks.append({'instrument':inst,'interval':period,'raw_id':r['id'],
                               'receipt_key':r['receipt_key'],'body_sha256':r['sha256'],
                               'source_grade':r['source_type'],'request_path':req['path'],
                               'approval_record_label':req.get('approval_record'),
                               'request_started_at':req['started_at'],'http_date':req['http_date'],
                               'system_received_at':r['system_received_at'],'http_date_abs_skew_seconds':skew,
                               'closed_raw':len(closed),'stored_closed':len(mapped),
                               'first_closed_open':at(closed[0]),'last_closed_close':at(closed[-1]+width),
                               'min_missing_raw_for_152':152-len(closed),
                               'older_page_after_ms':closed[0],
                               'archive_heartbeat_clock_fresh_only':hb_ok,
                               'heartbeat_ttl_seconds':hb['ttl_seconds'],
                               'step04_bar_ttl_seconds':2*(width//1000)+180,
                               'mapping_sha256':sha(canonical(records))})
            check(len(tracks)==6 and len({(x['instrument'],x['interval']) for x in tracks})==6,
                  'MISSING_REQUIRED_TRACK')
        finally:
            conn.close()
        check(sha(copy.read_bytes())==DB_SHA,'DATABASE_COPY_CHANGED')
    result={'zip_sha256':ZIP_SHA,'database_sha256':DB_SHA,'schema_version':schema,
            'receipt_bodies_verified':len(receipts),'vintage_counts':counts,'tracks':tracks,
            'archive_anchor_utc':anchor.isoformat(timespec='microseconds'),'external_macro_rows':macro_count,
            'all_rows_sha256':sha(canonical(all_rows)),'PIT_VALID':0}
    if include_mapping:
        result['mapping']=all_rows
    return result


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('archive',type=Path)
    cli.add_argument('--mapping',action='store_true')
    args=cli.parse_args()
    print(json.dumps(inspect(args.archive,args.mapping),sort_keys=True,indent=2))
