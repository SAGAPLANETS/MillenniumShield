"""Isolated W8 research entry point. No network, credentials or trading.

Live input comes from a separately authorized and independently admitted capture.
The drill can only write SYNTHETIC_REPLAY entries.
"""
import argparse
import hashlib
import json
import os
import platform
import resource
import shutil
import sys
import time
from datetime import timedelta
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ONECLICK = 'bb600ab33cb394f853b2c584e6b4fc120cd2e45d61a0aad525fc22bdfa4fb5b7'
ROLES = 'c667274fb35f9ac8ba0b76c564112d48a8e1a92d8b6a09b2405a64a0364e4fcd'
DRILL_RECEIPT = '2026-09-16T01:00:20.123Z'
DRILL_ISSUE = '2026-09-16T01:00:30.123Z'
TITLE = '下一整点开始的未来1/3/6/12/24小时'
HOURS = (1, 3, 6, 12, 24)
ASSETS = ('ETH-USDT-SWAP', 'BTC-USDT-SWAP')

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def put(path, data):
    with Path(path).open('x', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())

def need(condition, message):
    if not condition:
        raise ValueError(message)

def runtime(archive, out):
    role = HERE.parent/'candidate/roles.py'
    need(sha(archive) == ONECLICK and sha(role) == ROLES, 'FROZEN_ENTRYPOINT_IDENTITY')
    with ZipFile(archive) as z:
        z.extractall(out)  # Entire ZIP digest pinned before extraction.
    root = (out/'W8_ONECLICK').resolve()
    target = root/'W8_DATA_02/roles.py'
    shutil.copyfile(role, target)
    sys.path.insert(0, str(target.parent))
    import local
    need(Path(local.roles.__file__).resolve() == target and sha(target) == ROLES, 'LOADED_ROLES_IDENTITY')
    bridge = root/'W8_BRIDGE_01_RELEASE/candidate'
    d, x, obs = local.dependencies(root/'W8_DATA_01', bridge)
    n = x.verify_frozen()
    need(n == 31 and tuple(x.HORIZONS) == HOURS, 'FROZEN_DEPENDENCY_COUNT')
    return d, x, obs, local.roles, dict(oneclick_sha256=ONECLICK, roles_sha256=ROLES,
        bridge_sha256=x.code_sha(), model_a_sha256=sha(x.a.__file__), model_b_sha256=sha(x.b.__file__),
        frozen_count=n, frozen_dependencies=x.PINS)

def reviewed_capture(path, review_path, review_sha, x, obs, *, purpose):
    # A digest is integrity only. The supplied pin must originate with the
    # independent reviewer; this program never creates approvals or reviews.
    need(review_path is not None and review_sha and sha(review_path) == review_sha,
         'MISSING_EXPLICIT_PERMISSION_OR_REVIEW_PIN')
    review = obs.strict(review_path.read_bytes())
    need(review.get('decision') == 'ACCEPT_LOCAL_CAPTURE_FOR_RESEARCH'
         and review.get('purpose') == purpose
         and all(isinstance(review.get(k), str) and review[k].strip()
                 for k in ('review_record_id','external_approval_record_id','executor_identity')),
         'INDEPENDENT_CAPTURE_REVIEW_REQUIRED')
    for name, key in [('MANIFEST.json','manifest_sha256'),('START.json','start_sha256')]:
        need(sha(direct_capture_file(path,name)) == review.get(key), 'REVIEWED_CAPTURE_IDENTITY')
    start = obs.strict(direct_capture_file(path,'START.json').read_bytes())
    manifest = obs.strict(direct_capture_file(path,'MANIFEST.json').read_bytes())
    need(review['executor_identity']==start.get('machine_claim') and
         isinstance(start.get('scope_sha256'),str) and
         start['scope_sha256']==manifest.get('scope_sha256')==review.get('scope_sha256'),
         'REVIEWED_EXECUTOR_OR_SCOPE_IDENTITY')
    acquired = [x.time(r['receipt']['response_received_utc']) for r in manifest['records']]
    need(len(acquired)==2 and x.time(start['started_utc'])<=min(acquired) and
         max(acquired)<=x.time(review['reviewed_at'])<=x.time(obs.NOW()), 'CAPTURE_REVIEW_CLOCK')
    need(all(x.time(start['started_utc'])<=x.time(r['receipt']['request_started_utc'])
             <=x.time(r['receipt']['response_received_utc']) for r in manifest['records']),
         'CAPTURE_ATTEMPT_CLOCK')
    return review

def direct_capture_file(path, relative):
    base = Path(path).absolute()
    file = base.joinpath(*relative.split('/'))
    need(not any(p.is_symlink() for p in (file,*file.parents)), 'CAPTURE_SYMLINK')
    return file

def checked_input(capture, out, d, x, obs, *, ingested, synthetic):
    manifest = obs.strict(direct_capture_file(capture,'MANIFEST.json').read_bytes())
    items = [r['item'] for r in manifest['records']]
    expected = [r for r in obs.parent.plan() if r['type'] == 'TRADE']
    need(len(items) == 2 and all(item in expected for item in items) and
         {r['instrument'] for r in items} == set(ASSETS), 'TWO_TRADE_RESPONSES_REQUIRED')
    for index in (1,2):
        raw=direct_capture_file(capture,f'{index}/response.bin').read_bytes()
        need(len(raw)<obs.parent.MAX_RESPONSE_BYTES,'BODY_LIMIT')
        rows=obs.strict(raw)['data']
        need(isinstance(rows,list) and 1<=len(rows)<=100,'PAGE_ROW_LIMIT')
        need(all(isinstance(r,list) and len(r)==9 and r[-1]=='1' for r in rows),
             'UNCLOSED_RAW_INPUT')
    by_asset, audit = d.import_capture(capture, out, x, obs, synthetic=synthetic, ingested_at=ingested)
    pair = [by_asset[a] for a in ASSETS]
    for ds in pair:
        d.verify_imported_source(ds, out, x, obs)
    return pair, audit

def fixture_history(x):
    from run_w8_bridge import fixture
    history = []
    for ds in fixture(1728)[:2]:
        for r in ds['records']:
            r.update(ingested_at='2026-09-15T01:00:00Z', available_at_claim=r['event_time'],
                     availability_basis='ASSUMED_AT_CLOSE', source_received_at_claim=None)
        history.append(x.w2.finalize_dataset(ds['source'], ds['records']))
    return history

def verify_current(pair, cutoff, x, roles):
    ready = roles.admitted_pair(x, pair, x.time(cutoff), roles.LIVE)
    need(all(len(d['records']) >= 99 and len(d['records']) == len(s['records'])
             and all(r['confirm']=='1' for r in d['records']) for d,s in zip(ready,pair)),
         'CURRENT_99_KNOWN_CLOSED_HOURS_REQUIRED')
    anchor = x.time(ready[0]['records'][-1]['event_time'])
    need(0 <= (x.time(cutoff)-anchor).total_seconds() <= 600, 'CURRENT_ANCHOR_STALE')
    need(anchor == x.time(cutoff).replace(minute=0,second=0,microsecond=0), 'LATEST_CLOSED_HOUR_REQUIRED')
    return anchor

def publish(out, x, obs, bundles, synthetic):
    stage = out/'ledger.pending.sqlite'
    issue = DRILL_ISSUE if synthetic else x.iso(x.time(obs.NOW()))
    mode = 'SYNTHETIC_REPLAY' if synthetic else 'RESEARCH_FORWARD_UNVERIFIED'
    forecasts = [x.make_forecast(x.finalize_issue_clock(b,issue),'B_ETH_BTC',mode=mode) for b in bundles]
    need(tuple(p['target']['duration_hours'] for p in forecasts)==HOURS, 'INCOMPLETE_FORECAST_SET')
    kwargs = {'clock':lambda:issue} if synthetic else {}
    ledger = x.W8VintageLedger(stage,x.c,create=True,**kwargs)
    try:
        for p in forecasts:
            # Recheck local wall time before each immutable append.
            if not synthetic:
                need(0 <= (x.time(obs.NOW())-x.time(issue)).total_seconds() <= 60
                     and (x.time(obs.NOW())-x.time(p['anchor_bar_time'])).total_seconds()<=600,
                     'APPEND_DEADLINE')
            need(ledger.append_forecast(p)==p['vintage_id'],'VINTAGE_ID_CONFLICT')
        checkpoint = ledger.verify()
    finally:
        ledger.close()
    reopened = x.W8VintageLedger(stage,x.c)
    try:
        need(reopened.verify(checkpoint)['head']==checkpoint['head'] and
             reopened.forecasts()==forecasts, 'LEDGER_READBACK')
    finally:
        reopened.close()
    if not synthetic:
        finish=x.time(obs.NOW())
        need(0 <= (finish-x.time(issue)).total_seconds() <= 60
             and (finish-x.time(forecasts[0]['anchor_bar_time'])).total_seconds()<=600,
             'PUBLICATION_DEADLINE')
    dest=out/'vintages.sqlite'
    os.link(stage,dest)  # atomic, no replacement; pending file never accepted by scoring
    stage.unlink()
    return forecasts,checkpoint,sha(dest)

def run(args):
    started=time.monotonic()
    out=args.out.absolute()
    need(not any(p.is_symlink() for p in (out,*out.parents)), 'OUTPUT_SYMLINK')
    out.mkdir(parents=True,exist_ok=False)
    report=dict(title=TITLE, status='ABSTAIN', mode=args.mode, direction='ABSTAIN',
        real_vintage_count=0, real_score_count=0, new_market_get=0,
        PIT_VALID=0, REAL_ACCOUNT_VALIDATED='NO', PREDICTIVE_EDGE='INSUFFICIENT_EVIDENCE',
        FORMAL_TRADE_PERMISSION='DENY',AUTO_TRADE='PROHIBITED',
        horizons=[dict(hours=h,status='ABSTAIN',vintage_id=None,issued_at=None,target=None) for h in HOURS])
    try:
        d,x,obs,roles,report['identity']=runtime(args.archive,out/'runtime')
        if args.mode=='probe':
            try:
                obs.native_gate()
            except PermissionError as exc:
                report['native_observer']=str(exc)
            report.update(status='BLOCKED',reason='MISSING_EXPLICIT_PERMISSION',
                network='NO_EXTERNAL_ACCESS',
                network_basis='Work allowlist excludes the OKX endpoint; no network probe',
                planned_trade=[i for i in obs.parent.plan() if i['type']=='TRADE'],
                maximum_body_bytes=2*obs.parent.MAX_RESPONSE_BYTES,
                platform=platform.platform(),python=sys.version,http_attempts=0,
                public_endpoint_http_status=None)
        elif args.mode=='score':
            book=x.W8VintageLedger(args.ledger,x.c)
            try:
                rows=[p for p in book.forecasts() if p['vintage_id']==args.vintage]
            finally:
                book.close()
            need(len(rows)==1 and args.ledger.name=='vintages.sqlite','PUBLISHED_VINTAGE_REQUIRED')
            p=rows[0]
            now=obs.NOW()
            if x.time(now)<x.time(p['target']['end']):
                report.update(status='NOT_MATURE',target=p['target'],vintage_id=args.vintage)
            else:
                need(p['mode']=='RESEARCH_FORWARD_UNVERIFIED','REAL_VINTAGE_REQUIRED')
                review=reviewed_capture(args.capture,args.review,args.review_sha,x,obs,purpose='FUTURE_TRUTH')
                pair,audit=checked_input(args.capture,out/'normalized',d,x,obs,ingested=obs.NOW(),synthetic=False)
                need(audit['manifest_sha256']==review['manifest_sha256'],'REVIEWED_MANIFEST_CHANGED')
                score=roles.truth_score(x,d,obs,p,pair[0],out/'normalized',obs.NOW())
                need(score.get('forward_score_admitted') is False,'UNEXPECTED_SCORING_AUTHORITY')
                put(out/'candidate_score.json',score)
                report.update(status='CANDIDATE_SCORE_ONLY',forward_score_admitted=False)
        else:
            synthetic=args.mode=='drill'
            ingest=DRILL_RECEIPT if synthetic else obs.NOW()
            if synthetic:
                capture=HERE.parent/'evidence/work_20261114/synthetic/current_capture'
            else:
                if args.capture is None:
                    raise ValueError('MISSING_ORIGINAL_RECEIPT')
                capture=args.capture
                report['capture_review']=reviewed_capture(capture,args.review,args.review_sha,x,obs,purpose='FORWARD_INPUT')
            t=time.monotonic()
            pair,audit=checked_input(capture,out/'normalized',d,x,obs,ingested=ingest,synthetic=synthetic)
            if not synthetic:
                need(audit['manifest_sha256']==report['capture_review']['manifest_sha256'], 'REVIEWED_MANIFEST_CHANGED')
            report.update(input_manifest_sha256=audit['manifest_sha256'],data01_seconds=time.monotonic()-t)
            cutoff=DRILL_RECEIPT if synthetic else x.iso(x.time(obs.NOW()))
            verify_current(pair,cutoff,x,roles)
            t=time.monotonic()
            history=fixture_history(x) if synthetic else x.b.data()[:2]
            # Keep archived receipt/ingestion claims exactly as supplied.
            bundles=roles.build(x,history,pair,cutoff,cutoff)
            report['fit_seconds']=time.monotonic()-t
            if not synthetic:
                for h,b in zip(report['horizons'],bundles):
                    h['reason']=x.prediction(b,'B_ETH_BTC').get('reason')
                need(all(not h['reason'] for h in report['horizons']),'FIVE_HORIZON_TRAINING_REQUIRED')
            t=time.monotonic()
            forecasts,cp,digest=publish(out,x,obs,bundles,synthetic)
            report.update(status='SYNTHETIC_REPLAY_PASS' if synthetic else 'RESEARCH_ISSUED_PENDING_CHAT',
                          issue_ledger_seconds=time.monotonic()-t,checkpoint=cp,ledger_sha256=digest,
                          real_vintage_count=0 if synthetic else 5)
            report['horizons']=[dict(hours=p['target']['duration_hours'],issued_at=p['issued_at'],
                   target=p['target'],vintage_id=p['vintage_id'],direction='ABSTAIN',
                   prediction=p['report']['prediction'],source_mode=p['mode']) for p in forecasts]
            if not synthetic:
                report['future_truth_binding']=[dict(vintage_id=p['vintage_id'],target_key=p['target_key'],
                    target=p['target'],matures_at=p['target']['end'],status='NOT_MATURE',
                    input='INDEPENDENT_REVIEWED_FUTURE_TRADE_CAPTURE_REQUIRED') for p in forecasts]
    except Exception as exc:
        if (out/'vintages.sqlite').exists() and 'checkpoint' not in report:
            report['status']='PUBLICATION_REVIEW_REQUIRED'
        report['reason']=f'{type(exc).__name__}:{exc}'
        if (out/'ledger.pending.sqlite').exists():
            report['pending_ledger']='QUARANTINE_NOT_PUBLISHED'
        print(report['reason'],file=sys.stderr)
    usage=resource.getrusage(resource.RUSAGE_SELF)
    report.update(wall_seconds=time.monotonic()-started,user_cpu_seconds=usage.ru_utime,
                  system_cpu_seconds=usage.ru_stime,max_rss_linux_kib=usage.ru_maxrss)
    put(out/'REPORT.json',report)
    print(json.dumps({k:report[k] for k in ('status','mode','direction','real_vintage_count','wall_seconds')},ensure_ascii=False))
    return 2 if report['status'] in ('ABSTAIN','BLOCKED','PUBLICATION_REVIEW_REQUIRED') else 0

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=['probe','drill','issue','score'])
    for name in ('archive','out','capture','review','ledger'):
        p.add_argument('--'+name,type=Path,required=name in ('archive','out'))
    p.add_argument('--review-sha')
    p.add_argument('--vintage')
    sys.exit(run(p.parse_args()))

if __name__=='__main__':
    main()
