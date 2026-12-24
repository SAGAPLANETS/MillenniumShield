"""Offline materialization and feasibility. No network, forecasts or PIT grants."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile
from zipfile import ZipFile

from . import step05_offline as forecast
from .evidence.step05_phase4 import verify_archive as archive
from ..regime import step04_adapter as regime

bus, crypto = regime.bus, regime.crypto
TRACKS = tuple((i,p) for i in crypto.ASSETS for p in regime.PERIODS)
SAFETY = dict(forecast.SAFETY, STEP05_REAL_FORECAST='ABSTAIN', STEP06='NOT_AUTHORIZED')


def digest(value):
    return hashlib.sha256(forecast.encode(value).encode()).hexdigest()


def load_manifest(path, expected_sha256):
    path = Path(path)
    data = path.read_bytes()
    forecast.require(forecast.sha(expected_sha256) and hashlib.sha256(data).hexdigest() == expected_sha256,
                     'MANIFEST_DIGEST_MISMATCH')
    spec = json.loads(data)
    forecast.require(spec['horizons_hours'] == {k:int(v.total_seconds()/3600) for k,v in forecast.HORIZONS.items()},
                     'MANIFEST_HORIZONS')
    root = Path(__file__).resolve().parents[2]
    for name, sha in spec['frozen_sources'].items():
        p = root/name
        forecast.require(p.resolve().is_relative_to(root) and hashlib.sha256(p.read_bytes()).hexdigest()==sha,
                         'MANIFEST_SOURCE_MISMATCH')
    return spec


def compute_witness_chain_digest(manifest_sha256, prev_vintage_sha256, raw_receipt_sha256, vintage_payload):
    forecast.require(all(forecast.sha(x) for x in (manifest_sha256,raw_receipt_sha256)) and
                     (prev_vintage_sha256 is None or forecast.sha(prev_vintage_sha256)), 'CHAIN_DIGEST_REQUIRED')
    return digest(dict(domain='STEP05_WITNESS_CHAIN_V1',model_manifest_sha256=manifest_sha256,
                       previous=prev_vintage_sha256,raw_receipt_sha256=raw_receipt_sha256,
                       vintage=vintage_payload))


def check_review_separation(model_manifest_sha256, trusted_review_sha256):
    forecast.require(forecast.sha(trusted_review_sha256) and trusted_review_sha256!=model_manifest_sha256,
                     'MANIFEST_IS_NOT_REVIEW_ROOT')
    # Distinct hashes do not establish that either was independently approved.
    return 'INDEPENDENT_APPROVAL_STILL_REQUIRED'


def materialize(zip_path, destination):
    """Use fixed v4 Bus; never migrate or write the input. Refuse any existing output."""
    zip_path = Path(zip_path)
    summary = archive.inspect(zip_path, include_mapping=True)
    data = zip_path.read_bytes()
    forecast.require(hashlib.sha256(data).hexdigest()==archive.ZIP_SHA,'ARCHIVE_CHANGED')
    target = bus.local_path(destination)
    forecast.require(target!=zip_path.resolve() and not target.exists() and
                     not any(Path(str(target)+s).exists() for s in ('-wal','-shm','-journal')),
                     'RESEARCH_DESTINATION_EXISTS')
    fd = os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY|getattr(os,'O_NOFOLLOW',0),0o600)
    os.close(fd)
    try:
        db = bus.Bus(target)
        db.initialize()
        with ZipFile(zip_path) as z, tempfile.TemporaryDirectory() as t:
            raw_db = Path(t)/'live.sqlite'
            raw_db.write_bytes(z.read('live.sqlite'))
            source = sqlite3.connect(raw_db.as_uri()+'?mode=ro&immutable=1',uri=True)
            source.row_factory = sqlite3.Row
            try:
                pins={}
                with db.submit() as w:
                    for track in summary['tracks']:
                        r=source.execute('SELECT * FROM raw_payloads WHERE id=?',(track['raw_id'],)).fetchone()
                        pins[r['receipt_key']]=r['sha256']
                        rid=w.raw(receipt_key=r['receipt_key'],source_type=r['source_type'],source=r['source'],
                                  request=json.loads(r['request_json']),http_status=r['http_status'],
                                  system_received_at=r['system_received_at'],sha256=r['sha256'],body=r['body'])
                        rows,_=crypto.decode(r['body'],'BARS',track['instrument'],track['interval'],
                                             crypto.datetime.fromisoformat(r['system_received_at']))
                        forecast.require(len(rows)==99,'MATERIALIZATION_CLOSED_COUNT')
                        for table,event,fields in rows:
                            stored=source.execute('SELECT * FROM market_bars WHERE raw_id=? AND open_at=?',
                                                  (r['id'],fields['open_at'])).fetchone()
                            if stored:
                                forecast.require(all(stored[k]==v for k,v in fields.items()) and
                                                 stored['event_time']==event,'STORED_MAPPING_MISMATCH')
                            key=stored['record_key'] if stored else '|'.join(('PHASE5',track['instrument'],track['interval'],event))
                            w.append(table,record_key=key,revision=stored['revision'] if stored else 1,raw_id=rid,
                                     event_time=event,first_published_at=None,
                                     system_received_at=r['system_received_at'],**fields)
                forecast.require(hashlib.sha256(raw_db.read_bytes()).hexdigest()==archive.DB_SHA,'INPUT_DB_CHANGED')
            finally:
                source.close()
        at=summary['archive_anchor_utc']
        result=regime.evaluate(db,at,pins)
        forecast.require(result['gate_status']=='BLOCKED' and result['reason']=='BLOCKED_BAR_GAP_DETECTED'
                         and result['features'] is None,'UNEXPECTED_REGIME_RESULT')
        with db.read() as rd:
            counts=[dict(instrument=r[0],period=r[1],count=r[2]) for r in rd.execute(
                'SELECT instrument,interval,count(*) FROM market_bars GROUP BY instrument,interval ORDER BY 1,2')]
            forecast.require(len(counts)==6 and all(r['count']==99 for r in counts),'OUTPUT_COUNT')
            integrity=rd.execute('PRAGMA integrity_check')[0][0]
            fk=[list(r) for r in rd.execute('PRAGMA foreign_key_check')]
        db.checkpoint()
        forecast.require(hashlib.sha256(zip_path.read_bytes()).hexdigest()==archive.ZIP_SHA,'INPUT_ZIP_CHANGED')
        return dict(counts=counts,total_bars=594,raw_receipts=6,original_receipt_hashes=pins,
                    preserved_stored_rows=18,excluded_unclosed=6,source_role='RETROSPECTIVE_ARCHIVE_REPLAY_ONLY',
                    no_health_heartbeat_generated=True,original_source_grade='REAL_OBSERVED_UNVERIFIED',
                    asof=at,regime=result,schema_version=4,application_id=0x4D534255,
                    integrity=integrity,foreign_keys=fk,database_sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
                    input_database_sha256=archive.DB_SHA,input_archive_sha256=archive.ZIP_SHA,**SAFETY)
    except Exception:
        # Keep a failed isolated output for inspection; never delete or reuse an old input.
        raise


def evaluate_cohort_feasibility(records):
    """Structural replay opportunities only. No external PIT verifier is installed.

    Records use instrument, interval, open_at, close_at, system_received_at, closed.
    Hypothetical refill must remain explicitly labelled; never create OHLC values.
    """
    grouped={key:[] for key in TRACKS}
    for r in records:
        key=(r['instrument'],r['interval'])
        forecast.require(key in grouped and r['closed']==1,'INVALID_FEASIBILITY_TRACK')
        op,cl,received=(forecast.stamp(r[k]) for k in ('open_at','close_at','system_received_at'))
        width=crypto.WIDTH[key[1]]
        forecast.require(cl-op==forecast.timedelta(seconds=width) and received>=cl and
                         crypto.boundary(op,key[1])==int(op.timestamp()),'FEASIBILITY_CLOCK')
        grouped[key].append((op,cl,received))
    for key,rows in grouped.items():
        rows.sort()
        forecast.require(all(x[1]==y[0] for x,y in zip(rows,rows[1:])), 'FEASIBILITY_GAP_OR_DUPLICATE')
    per_track={i+'|'+p:dict(count=len(v),individual_warm_windows=max(0,len(v)-151)) for (i,p),v in grouped.items()}
    anchors=sorted(set(x[1] for x in grouped[(crypto.ASSETS[0],'1H')]) &
                   set(x[1] for x in grouped[(crypto.ASSETS[1],'1H')]))
    structural=[];visible=[]
    for at in anchors:
        tails={key:[x for x in rows if x[1]<=at][-152:] for key,rows in grouped.items()}
        if all(len(v)==152 and (at-v[-1][1]).total_seconds()<=2*crypto.WIDTH[k[1]]+180
               for k,v in tails.items()):
            structural.append(at)
            if all(all(x[2]<=at for x in tail) for tail in tails.values()): visible.append(at)
    horizons={}
    for name,duration in forecast.HORIZONS.items():
        eligible=[]
        for at in structural:
            # Same next-complete-hour convention as the forecast ledger.
            start=at+forecast.timedelta(hours=1);end=start+duration
            if all(sum(start<=x[0] and x[1]<=end for x in grouped[(inst,'1H')])==int(duration.total_seconds()/3600)
                   for inst in crypto.ASSETS): eligible.append((start,end))
        dedup=[]
        for start,end in eligible:
            if not dedup or start>=dedup[-1][1]:dedup.append((start,end))
        # Scenario estimates describe structure, not grants or exact fetch budgets.
        span_hours=50*int(duration.total_seconds()/3600)+1
        requirements={p:dict(min_contiguous_bars_for_30_20_candidate=152+math.ceil(span_hours/(crypto.WIDTH[p]/3600)),
                            minimum_pages_at_most_100_rows=math.ceil((152+math.ceil(span_hours/(crypto.WIDTH[p]/3600)))/100))
                      for p in regime.PERIODS}
        horizons[name]=dict(structural_truth_windows=len(eligible),nonoverlap_candidate_windows=len(dedup),
                            qualified_training=0,qualified_calibration=0,qualified_future_scoring=0,
                            candidate_span_estimates=requirements,network_quota='NOT_DETERMINED',
                            exclusions=['NO_ISSUANCE_WITNESS','NO_APPROVED_REVIEW_ROOT','NO_FROZEN_FIT_EVIDENCE'])
    return dict(tracks=per_track,common_structural_decision_times=[forecast.iso(t) for t in structural],
                common_structural_count=len(structural),receipt_visible_decision_count=len(visible),
                qualified_historical_pit_samples=0,horizons=horizons,
                structural_evidence_separation='REPLAY_OPPORTUNITIES_ARE_NOT_ISSUED_FORECASTS',
                page_estimate_limits='Lower-bound scenario only: no seams, retries, unclosed rows, embargo or review latency included; never a GET grant.',
                **SAFETY)


def scenario_records(count):
    """Hypothetical timestamps only, NOT market prices or evidence."""
    end=forecast.stamp('2026-11-15T01:00:00Z')
    received=forecast.stamp('2026-11-15T01:10:59.127001Z')
    rows=[]
    for inst,period in TRACKS:
        width=crypto.WIDTH[period]
        boundary=crypto.when(crypto.boundary(end,period))
        for j in range(count):
            close=boundary-forecast.timedelta(seconds=width*j)
            rows.append(dict(instrument=inst,interval=period,open_at=forecast.iso(close-forecast.timedelta(seconds=width)),
                             close_at=forecast.iso(close),system_received_at=forecast.iso(received),closed=1,
                             scenario='HYPOTHETICAL_BACKFILL_TIMESTAMPS_ONLY'))
    return rows


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive',required=True,type=Path);p.add_argument('--output',required=True,type=Path)
    args=p.parse_args()
    args.output.mkdir(exist_ok=False,parents=True)
    manifest_path=Path(__file__).with_name('model_spec_manifest.json')
    manifest_sha=hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    manifest=load_manifest(manifest_path,manifest_sha)
    report=materialize(args.archive,args.output/'research_v4.sqlite')
    report['model_manifest_sha256']=manifest_sha
    report['manifest_identity_note']='LOCAL_CONTENT_PIN_NOT_INDEPENDENT_REVIEW_OR_TIME_WITNESS'
    (args.output/'materialization.json').write_text(json.dumps(report,indent=2,sort_keys=True))
    with bus.Bus(args.output/'research_v4.sqlite').read() as r:
        records=[dict(x) for x in r.execute('SELECT * FROM market_bars')]
    for label,rows in [('actual99',records),('hypothetical199',scenario_records(199))]:
        result=evaluate_cohort_feasibility(rows)
        result['scenario']=label
        (args.output/(label+'.json')).write_text(json.dumps(result,indent=2,sort_keys=True))
    print(json.dumps(dict(status='STEP05_PHASE5_OFFLINE_ENGINEERING_CANDIDATE',bars=report['total_bars'],
                         regime=report['regime']['reason'],**SAFETY)))


if __name__=='__main__':main()
