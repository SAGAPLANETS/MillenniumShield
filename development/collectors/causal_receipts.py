"""Receipt-bounded visibility for reviewed local records; does not certify PIT."""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import crypto_collector as crypto
from crypto_collector import bus

TABLES=('market_snapshots','market_bars','derivatives','external_macro','macro_events',
        'supplemental_observations')
FAST={'TRADE','MARK','OI','PREDICTED_FUNDING'}


def as_known(db,table,cutoff,approved_receipts,*,include_research=False):
    """approved_receipts maps independently reviewed receipt keys to body SHA256.

    Each attested receipt must carry captured start/receive clocks. Retroactive
    archives, even with approved body hashes, are never prospective evidence.
    """
    bus.check(table in TABLES,'CAUSAL_TABLE')
    at=bus.stamp(cutoff)
    with db.read() as r:
        rows=r.execute(f"""SELECT d.*,r.receipt_key,r.sha256,r.body,r.request_json,r.http_status,
                           r.system_received_at AS receipt_time,r.source_type AS raw_type,r.source
                           FROM {table} d JOIN raw_payloads r ON d.raw_id=r.id
                           WHERE d.system_received_at<=? AND d.event_time<=?
                           ORDER BY d.record_key,d.revision""",(at,at))
    selected={}
    for row in rows:
        if approved_receipts.get(row['receipt_key'])!=row['sha256'] or row['raw_type']==crypto.MOCK:
            continue
        request=json.loads(row['request_json'])
        received=bus.stamp(row['receipt_time'])
        bus.check(row['system_received_at']==received and bus.digest(row['body'])==row['sha256'],
                  'CAUSAL_RECEIPT_MISMATCH')
        start=bus.stamp(request.get('started_at',request.get('start')))
        bus.check(start<=received and (row['first_published_at'] is None or row['first_published_at']<=received),
                  'CAUSAL_RECEIPT_CLOCK')
        live=(row['raw_type']==crypto.REAL and row['source']=='OKX' and row['http_status']==200
              and request.get('method')=='GET' and request.get('host')==crypto.HOST
              and request.get('kind') in FAST and request.get('ingest_role','DIRECT')=='DIRECT'
              and request.get('error') is None and request.get('bounded_body_complete') is True)
        if live or include_research:
            public={k:row[k] for k in row.keys() if k not in ('body','request_json')}
            selected[row['record_key']]=dict(public,evidence_role='DIRECT_RECEIPT' if live else 'RESEARCH_AS_RECEIVED',
                                             PIT_VALID=0)
    return list(selected.values())
