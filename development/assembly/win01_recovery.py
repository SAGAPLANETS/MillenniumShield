"""WIN01 evidence-bound, zero-GET diagnosis and gated missing-track repair.

Uses frozen Bus/Step04 and the existing bounded Plan B collector. No SQL
patches, klines table, schema migration or replacement market-data engine.
"""
from contextlib import contextmanager
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path,PurePosixPath
import shutil
import sqlite3
import sys
import tempfile
import traceback
import uuid
from zipfile import ZipFile,ZIP_DEFLATED

from . import historical_regime as hist
from . import real_data_ignition as ign

HERE=Path(__file__).resolve().parent
INPUT=HERE/'inputs/MS_WIN01_EVIDENCE.zip'
ZIP_SHA='1c81f15d88ab200872acc88a9586d7a7cb326068e295d71dc349191aa84bfc64'
DB_SHA='11c6d9c949844820f14d1703163e4c110d69ca958456571a3c1d010b7edbf5d8'
EXHAUSTED='TEACHER_APPROVED_6GET_20261124_WIN01'
MISSING=(('ETH-USDT-SWAP','1H'),('ETH-USDT-SWAP','1D'))


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def save(path,obj):Path(path).write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')


@contextmanager
def sealed_input(path=INPUT):
    path=Path(path).absolute()
    if path.is_symlink() or sha(path)!=ZIP_SHA:raise ValueError('WIN01_ARCHIVE_SHA_MISMATCH')
    with tempfile.TemporaryDirectory(prefix='win01-original-') as tmp, ZipFile(path) as z:
        if z.testzip() is not None:raise ValueError('WIN01_ZIP_CRC')
        if len(z.infolist())!=5 or sum(i.file_size for i in z.infolist())>4*1024*1024:raise ValueError('WIN01_ARCHIVE_SCOPE')
        records={}
        for item in z.infolist():
            rel=PurePosixPath(item.filename.replace('\\','/'))
            if rel.is_absolute() or '..' in rel.parts or len(rel.parts)!=2:raise ValueError('WIN01_ARCHIVE_PATH')
            data=z.read(item);p=Path(tmp)/rel.name
            if p.exists():raise ValueError('WIN01_DUPLICATE_MEMBER')
            p.write_bytes(data);records[rel.name]=dict(sha256=hashlib.sha256(data).hexdigest(),bytes=len(data))
        db=Path(tmp)/'plan_b_real_step02_04.sqlite'
        if sha(db)!=DB_SHA:raise ValueError('WIN01_DB_SHA_MISMATCH')
        meta=json.loads((Path(tmp)/'PLAN_B_STEP04_EXECUTION_RESULT.json').read_text(encoding='utf-8'))
        if meta['database_sha256']!=DB_SHA or meta['requests_sent']!=6 or meta['approval_record']!=EXHAUSTED:raise ValueError('WIN01_IDENTITY')
        yield db,meta,records
        if sha(db)!=DB_SHA or sha(path)!=ZIP_SHA:raise ValueError('WIN01_ORIGINAL_CHANGED')


def audit_database(db_path):
    """Read original bytes via immutable URI, no writes or migration."""
    c=sqlite3.connect(Path(db_path).resolve().as_uri()+'?mode=ro&immutable=1',uri=True)
    c.row_factory=sqlite3.Row
    try:
        if hist.bus.state(c)!=(hist.bus.APP_ID,4):raise ValueError('WIN01_SCHEMA_IDENTITY')
        if hist.bus.schema_hash(c)!=hist.bus.expected_schema_hash(4):raise ValueError('WIN01_SCHEMA_DRIFT')
        if [tuple(r) for r in c.execute('SELECT * FROM schema_migrations ORDER BY version')]!=[(i,hist.bus.migration_hash(i)) for i in range(1,5)]:raise ValueError('WIN01_MIGRATION_HASH')
        raw=[dict(r) for r in c.execute('SELECT * FROM raw_payloads ORDER BY id')]
        if len(raw)!=6:raise ValueError('WIN01_RECEIPT_COUNT')
        tracks=[];receipts=[]
        for r in raw:
            if hist.bus.digest(r['body'])!=r['sha256']:raise ValueError('WIN01_RAW_SHA')
            req=json.loads(r['request_json'])
            receipts.append(dict(receipt_key=r['receipt_key'],sha256=r['sha256'],bytes=len(r['body']),http_status=r['http_status'],request=req,system_received_at=r['system_received_at']))
            if r['http_status']!=200:continue
            parsed=hist.parse_qs(hist.urlsplit(req['path']).query)
            inst,period=parsed['instId'][0],parsed['bar'][0]
            auth=hist.authenticate_real_bars_receipt(r,inst,period)
            stored=[dict(row) for row in c.execute('SELECT * FROM market_bars WHERE raw_id=? ORDER BY open_at',(r['id'],))]
            expected={fields['open_at']:(event,fields) for _,event,fields in auth['parsed_rows']}
            if len(stored)!=299 or len(expected)!=299:raise ValueError('WIN01_BAR_COUNT')
            for row in stored:
                event,fields=expected[row['open_at']]
                if row['event_time']!=event or any(row[k]!=v for k,v in fields.items()) or row['first_published_at'] is not None:raise ValueError('WIN01_RAW_NORMALIZED_MISMATCH')
            if any(a['close_at']!=b['open_at'] for a,b in zip(stored,stored[1:])):raise ValueError('WIN01_BAR_GAP')
            tracks.append(dict(instrument=inst,interval=period,count=len(stored),raw_sha256=r['sha256'],receipt_key=r['receipt_key'],system_received_at=r['system_received_at'],http_date=auth['http_date'],first_open=stored[0]['open_at'],last_close=stored[-1]['close_at'],source_type=r['source_type']))
        got={(t['instrument'],t['interval']) for t in tracks}
        missing=[list(t) for t in hist.PLAN_B_TRACKS if t not in got]
        if len(tracks)!=4 or sum(t['count'] for t in tracks)!=1196 or {tuple(t) for t in missing}!=set(MISSING):raise ValueError('WIN01_TRACK_SCOPE')
        integrity=c.execute('PRAGMA integrity_check').fetchone()[0];fk=[list(r) for r in c.execute('PRAGMA foreign_key_check')]
        if integrity!='ok' or fk:raise ValueError('WIN01_DB_INTEGRITY')
        return dict(database_sha256=sha(db_path),integrity=integrity,foreign_keys=fk,raw_receipts=receipts,tracks=tracks,total_closed_bars=1196,missing_tracks=missing,
                    source_role='HISTORICAL_AS_RECEIVED_NOT_PIT_CERTIFIED',previous_gets=6,new_gets=0,authorization='AUTH_EXHAUSTED',**ign.adapter.SAFETY)
    finally:c.close()


def trace_step04(db_path,decision_asof,pins,*,reported_reason=None,sidecar_path=None):
    """Observe exceptions swallowed by frozen evaluate(); never edit its code."""
    events=[]
    def trace(frame,event,arg):
        if event=='exception' and any(x in frame.f_code.co_filename.replace('\\','/') for x in ('/development/bus/','/development/regime/','/development/collectors/')):
            kind,value,tb=arg
            if kind not in (GeneratorExit,StopIteration):
                events.append(dict(type=kind.__name__,message=str(value),file=frame.f_code.co_filename,line=frame.f_lineno,function=frame.f_code.co_name,
                                   traceback=''.join(traceback.format_exception(kind,value,tb))))
        return trace
    if sys.gettrace() is not None:raise RuntimeError('EXISTING_TRACE_NOT_REPLACED')
    before=sha(db_path)
    sys.settrace(trace)
    try:
        db=hist.bus.Bus(db_path)
        result=(hist.regime.evaluate_and_store(db,sidecar_path,decision_asof,pins)
                if sidecar_path is not None else hist.regime.evaluate(db,decision_asof,pins))
    except Exception as exc:
        result=dict(gate_status='BLOCKED',reason='BUS_OR_ENTRY_EXCEPTION',exception_type=type(exc).__name__,traceback=traceback.format_exc())
    finally:sys.settrace(None)
    return dict(result=result,exceptions=events,reported_reason=reported_reason,
                reproduced_reported_reason=(result.get('reason')==reported_reason),
                original_database_unchanged=before==sha(db_path),market_gets=0,
                platform=sys.platform,python=sys.version,sqlite=sqlite3.sqlite_version)


def audit(path=INPUT,out=None,*,live_database=None):
    ign.verify_79_frozen_files_and_manifest()
    with sealed_input(path) as (db,meta,members):
        try:
            report=dict(audit_database(db),data_audit_status='VERIFIED_AS_RECEIVED')
        except Exception as exc:
            # Still capture the frozen reader's real exception on this trusted,
            # byte-bound source. Never convert an audit failure into admission.
            report=dict(data_audit_status='BLOCKED',total_closed_bars=None,
                        audit_exception_type=type(exc).__name__,audit_exception=str(exc),
                        audit_traceback=traceback.format_exc(),new_gets=0)
        report['archive_sha256']=ZIP_SHA;report['original_members']=members
        # Copy only committed main DB (the submitted WAL is empty) for normal
        # frozen Bus reads; original archive and its SHM are never opened R/W.
        with tempfile.TemporaryDirectory(prefix='win01-zero-get-replay-') as tmp:
            copy=Path(tmp)/'replay.sqlite';shutil.copyfile(db,copy)
            report['step04_diagnostic']=trace_step04(copy,meta['reception_anchor_utc'],meta['approved_receipt_pins'],reported_reason=meta['regime_at_reception']['reason'])
        report['windows_original_path_diagnostic']=dict(status='NOT_RUN_WINDOWS_EXECUTOR_UNAVAILABLE')
        if sys.platform=='win32':
            live=Path(live_database) if live_database else Path(meta['database_path'])
            if live.is_file() and sha(live)==DB_SHA:
                wal=Path(str(live)+'-wal')
                if wal.exists() and wal.stat().st_size:
                    report['windows_original_path_diagnostic']=dict(status='BLOCKED_ACTIVE_WAL_DO_NOT_MUTATE_SOURCE')
                else:
                    report['windows_original_path_diagnostic']=trace_step04(live,meta['reception_anchor_utc'],meta['approved_receipt_pins'],reported_reason=meta['regime_at_reception']['reason'])
            else:report['windows_original_path_diagnostic']=dict(status='NOT_RUN_ORIGINAL_PATH_MISSING_OR_HASH_CHANGED',path=str(live))
    if out:save(out,report)
    return report


def merge_databases(sources,destination):
    """Re-materialize only raw_payloads/market_bars via frozen Writer contract."""
    destination=Path(destination)
    if destination.exists() or destination.is_symlink():raise ValueError('NEW_MERGE_DESTINATION_REQUIRED')
    target=hist.bus.Bus(destination);target.initialize();pins={}
    with target.submit() as writer:
        for path in sources:
            c=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro&immutable=1',uri=True);c.row_factory=sqlite3.Row
            try:
                mapping={}
                for r in c.execute('SELECT * FROM raw_payloads ORDER BY id'):
                    new_id=writer.raw(receipt_key=r['receipt_key'],source_type=r['source_type'],source=r['source'],request=json.loads(r['request_json']),http_status=r['http_status'],system_received_at=r['system_received_at'],sha256=r['sha256'],body=r['body'])
                    mapping[r['id']]=new_id
                    if r['http_status']==200:pins[r['receipt_key']]=r['sha256']
                for row in c.execute('SELECT * FROM market_bars ORDER BY record_key,revision'):
                    fields={k:row[k] for k in hist.bus.TABLES['market_bars']}
                    writer.append('market_bars',record_key=row['record_key'],revision=row['revision'],raw_id=mapping[row['raw_id']],event_time=row['event_time'],first_published_at=row['first_published_at'],system_received_at=row['system_received_at'],**fields)
            finally:c.close()
    target.checkpoint()
    return target,pins


def recover_missing(path,out,*,authorized=False,approval_record=None,transport_factory=None,clock=hist.regime.crypto.utcnow,sleep=hist.time.sleep):
    # This gate is independent of the exhausted WIN01 approval. No request,
    # transport construction or output DB creation before a NEW explicit grant.
    if not authorized:raise PermissionError('AUTH_EXHAUSTED_NEW_TWO_GET_APPROVAL_REQUIRED')
    approval=ign.validate_authorization_and_approval_record(authorized,approval_record)
    report=audit(path)
    if report.get('data_audit_status')!='VERIFIED_AS_RECEIVED':
        raise ValueError('WIN01_SOURCE_AUDIT_BLOCKED_NO_COLLECTION')
    if transport_factory is None:
        precheck=ign.diagnose_multidimensional_connectivity()
        if not precheck['ready_for_authorized_live_okx_get']:raise PermissionError('NETWORK_OR_EXECUTOR_NOT_APPROVED_READY')
    out=ign.prepare_unique_run_directory(out)
    with sealed_input(path) as (original,meta,_):
        partial=hist.collect_plan_b_six_tracks_and_evaluate(out/'missing-two.sqlite',authorized=True,approval_record=approval,requested_tracks=MISSING,transport_factory=transport_factory,clock=clock,sleep=sleep)
        save(out/'missing-two-result.json',partial)
        db,pins=merge_databases([original,out/'missing-two.sqlite'],out/'combined.sqlite')
        with db.read() as reader:
            counts=[dict(instrument=r[0],interval=r[1],count=r[2]) for r in reader.execute('SELECT instrument,interval,count(*) FROM market_bars GROUP BY 1,2')]
        at=hist.regime.crypto.iso(clock())
        result=trace_step04(db.path,at,pins,sidecar_path=out/'combined-step04.sqlite')
        complete=(len(counts)==6 and all(x['count']>=152 for x in counts)
                  and not partial['track_errors'] and result['result'].get('gate_status') in ('READY','DEGRADED'))
        http=(ign.verify_v1_http_subprocess_with_step02_db(out,db.path,at,expected_state_id=result['result'].get('state_id'))
              if complete else dict(status='NOT_RUN_STEP04_OR_DATA_BLOCKED'))
        value=dict(status=('SYNTHETIC_DIRECTED_RECOVERY_TEST_ONLY' if transport_factory else
                           'DIRECTED_RECOVERY_LOCAL_COMPLETE_PENDING_REVIEW' if complete else 'DIRECTED_RECOVERY_BLOCKED_OR_INCOMPLETE'),
                   source_archive_sha256=ZIP_SHA,preserved_existing_bars=report['total_closed_bars'],previous_gets=6,new_requests=partial['requests_sent'],new_request_limit=2,
                   timeout_seconds=hist.PLAN_B_HTTP_TIMEOUT_SECONDS,counts=counts,step04=result,v1_http=http,data_complete=complete,
                   old_source_hash_preserved=True,**ign.adapter.SAFETY)
        save(out/'RECOVERY_RESULT.json',value)
        return value


def main():
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--evidence',type=Path,default=INPUT);p.add_argument('--out',type=Path)
    p.add_argument('--live-database',type=Path,help='Optional original Windows market DB; SHA must match sealed WIN01')
    p.add_argument('--collect-missing',action='store_true');p.add_argument('--new-approval-record',default='')
    args=p.parse_args()
    if args.collect_missing:
        # NOT AUTHORIZED by the current work order; only a separately approved
        # future invocation may explicitly enable this branch.
        value=recover_missing(args.evidence,args.out,authorized=bool(args.new_approval_record),approval_record=args.new_approval_record)
        print(json.dumps(value,ensure_ascii=False));return 0
    out=ign.prepare_unique_run_directory(args.out)
    failed=False
    try:
        report=audit(args.evidence,out/'WIN01_ZERO_GET_AUDIT.json',live_database=args.live_database)
        failed=report.get('data_audit_status')!='VERIFIED_AS_RECEIVED'
    except Exception as exc:
        failed=True
        report=dict(data_audit_status='BLOCKED',total_closed_bars=None,missing_tracks=[],
                    error_type=type(exc).__name__,error=str(exc),traceback=traceback.format_exc(),
                    step04_diagnostic=dict(result=dict(reason='AUDIT_ENTRY_FAILED'),reproduced_reported_reason=False))
        save(out/'WIN01_ZERO_GET_FAILURE.json',report)
    save(out/'ENVIRONMENT.json',dict(platform=sys.platform,python=sys.version,sqlite=sqlite3.sqlite_version,windows_native=(sys.platform=='win32'),new_gets=0))
    if args.evidence.is_file() and sha(args.evidence)==ZIP_SHA:
        shutil.copyfile(args.evidence,out/'MS_WIN01_EVIDENCE_ORIGINAL.zip')
    (out/'SHA256SUMS').write_text(''.join(sha(f)+'  '+f.name+'\n' for f in sorted(out.iterdir()) if f.is_file()),encoding='utf-8')
    bundle=Path(str(out)+'.zip')
    with ZipFile(bundle,'x',ZIP_DEFLATED) as z:
        for f in out.iterdir():
            if f.is_file():z.write(f,f.name)
    print(json.dumps(dict(status='ZERO_GET_AUDIT_FAILED' if failed else 'ZERO_GET_AUDIT_COMPLETED',source_bars=report['total_closed_bars'],missing=report.get('missing_tracks',[]),step04_reason=report['step04_diagnostic']['result']['reason'],reproduced_original_windows_generic=report['step04_diagnostic']['reproduced_reported_reason'],report=str(out/('WIN01_ZERO_GET_FAILURE.json' if failed and (out/'WIN01_ZERO_GET_FAILURE.json').exists() else 'WIN01_ZERO_GET_AUDIT.json')),bundle=str(bundle),new_gets=0,authorization='AUTH_EXHAUSTED'),ensure_ascii=False))
    return 2 if failed else 0


if __name__=='__main__':raise SystemExit(main())
