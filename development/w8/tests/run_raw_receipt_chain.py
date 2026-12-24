"""Offline real-code W8 round trip. All response bytes and clocks are synthetic."""
import copy
import email.utils
import json
import os
import resource
import sys
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(os.environ['AEGIS_W8_ROOT']).resolve()
OUT = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(ROOT/'W8_DATA_02'), str(ROOT/'W8_BRIDGE_01_RELEASE/candidate')]
import local
import roles
from run_w8_bridge import fixture

d01, x, obs = local.dependencies(ROOT/'W8_DATA_01',ROOT/'W8_BRIDGE_01_RELEASE/candidate')
assert Path(roles.__file__).resolve() == ROOT/'W8_DATA_02/roles.py'
assert x.sha(Path(roles.__file__).read_bytes()) == 'c667274fb35f9ac8ba0b76c564112d48a8e1a92d8b6a09b2405a64a0364e4fcd'
assert x.verify_frozen() == 31

def write(path,obj):
    path.write_text(json.dumps(obj,sort_keys=True,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')

def ms(t):
    return t.isoformat(timespec='milliseconds').replace('+00:00','Z')

def capture(name, pair, base_receive):
    root = OUT/(name+'_capture')
    root.mkdir()
    records = []
    for n, ds in enumerate(pair,1):
        item = next(p for p in obs.parent.plan()
                    if p['type']=='TRADE' and p['instrument']==ds['source']['instrument'])
        rows = [[str(int(x.time(r['open_time']).timestamp()*1000)),
                 *[str(r[k]) for k in ('open','high','low','close','volume')],
                 '10','100','1'] for r in reversed(ds['records'])]
        raw = json.dumps(dict(code='0',msg='',data=rows),separators=(',',':')).encode()
        received=base_receive+timedelta(seconds=2*(n-1))
        receipt = dict(request_url=item['url'],request_started_utc=ms(received-timedelta(milliseconds=25)),
                       response_received_utc=ms(received),http_status=200, body_complete=True,
                       error=None,body_rx_bytes=len(raw),body_sha256=x.sha(raw),
                       selected_response_headers={'Date':email.utils.format_datetime(received,usegmt=True),
                                                  'Content-Type':'application/json'})
        folder=root/str(n)
        folder.mkdir()
        (folder/'response.bin').write_bytes(raw)
        write(folder/'receipt.json',receipt)
        records.append(dict(item=item,receipt=receipt,status='OFFICIAL_BODY_RECEIVED_PENDING_SOURCE_ADMISSION'))
    write(root/'MANIFEST.json',dict(schema='OBSERVER_WINDOWS_CAPTURE_V0_2',records=records))
    imported=OUT/(name+'_import')
    by_asset,mapping=d01.import_capture(root,imported,x,obs,synthetic=True,
                                        ingested_at=ms(base_receive+timedelta(seconds=4)))
    ds=[by_asset[k] for k in roles.ASSETS]
    proof=[]
    for d in ds:
        proof.append(d01.verify_imported_source(d,imported,x,obs))
        assert all(r['available_at_claim']==r['source_received_at_claim'] and
                   r['available_at'] is None and r['confirm']=='1' for r in d['records'])
    print(name,[(d['dataset_id'],len(d['records']),p['raw_sha256']) for d,p in zip(ds,proof)],flush=True)
    return ds,imported

def reject(code,call):
    try:
        call()
    except ValueError as e:
        if code not in str(e):
            raise
        print('EXPECTED_REJECTION',code,flush=True)
    else:
        raise AssertionError('UNEXPECTED_ACCEPTANCE:'+code)

def subset(source,start,stop):
    return [x.w2.finalize_dataset(ds['source'],ds['records'][start:stop]) for ds in source]

def main():
    OUT.mkdir()
    start=time.monotonic()
    ru=resource.getrusage(resource.RUSAGE_SELF)
    source=fixture(1875)[:2]
    anchor=x.time(source[0]['records'][1849]['event_time'])
    historical=[]
    for doc in subset(source,0,1728):
        for r in doc['records']:
            r.update(ingested_at=x.iso(anchor-timedelta(days=1)),available_at_claim=r['event_time'],
                     availability_basis='ASSUMED_AT_CLOSE',source_received_at_claim=None)
        historical.append(x.w2.finalize_dataset(doc['source'],doc['records']))
    curr,_=capture('current',subset(source,1751,1850),anchor+timedelta(seconds=5,milliseconds=123))
    cut=ms(anchor+timedelta(seconds=20,milliseconds=123))
    freeze=x.iso(anchor-timedelta(hours=1))
    fit_start=time.monotonic()
    bundles=roles.build(x,historical,curr,freeze,cut)
    fit_seconds=time.monotonic()-fit_start
    assert [b['h'] for b in bundles]==list(x.HORIZONS)
    reject('ANCHOR_STALE_AT_PUBLICATION',lambda:x.finalize_issue_clock(bundles[0],x.iso(anchor+timedelta(seconds=601))))
    ledger_path=OUT/'synthetic.sqlite'
    issue=ms(anchor+timedelta(seconds=30,milliseconds=123))
    reject('NO_SYNTHETIC_FORWARD_PROMOTION',lambda:x.make_forecast(x.finalize_issue_clock(bundles[0],issue),'B_ETH_BTC',mode='RESEARCH_FORWARD_UNVERIFIED'))
    assert not ledger_path.exists()
    summary=[]
    forecasts=[]
    book=x.W8VintageLedger(ledger_path,x.c,create=True,clock=lambda:issue)
    try:
        for b in bundles:
            b=x.finalize_issue_clock(b,issue)
            p=x.make_forecast(b,'B_ETH_BTC',mode='SYNTHETIC_REPLAY')
            assert x.prediction(b,'B_ETH_BTC')==p['report']['prediction']
            assert p['mode']=='SYNTHETIC_REPLAY' and p['first_seen_trusted'] is False
            assert x.time(p['issued_at'])<x.time(p['target']['start'])==anchor+timedelta(hours=1)
            for label in b['training_labels'].values():
                assert x.time(label['end'])-x.time(label['start'])==timedelta(hours=b['h'])
                assert x.time(label['truth_available_at'])<=x.time(freeze)<x.time(issue)
            assert x.time(p['target']['end'])-x.time(p['target']['start'])==timedelta(hours=b['h'])
            ident=book.append_forecast(p)
            assert book.append_forecast(p)==ident
            tampered=copy.deepcopy(p)
            tampered['report']['prediction']['status']='FORGED'
            reject('W8_FORECAST_CONTENT_OR_ESTIMAND_TAMPER',lambda:book.append_forecast(tampered))
            forecasts.append(p)
            x.w2.immutable_write(OUT/('forecast_%02d.json'%b['h']),p)
            summary.append(dict(h=b['h'],vintage_id=ident,issued_at=issue,target=p['target'],
                                prediction=p['report']['prediction'],mature_training_count=len(b['training_labels']),
                                trained_state_sha256=None if b['state'] is None else b['state']['content_sha256'],
                                forecast_sha256=x.sha((OUT/('forecast_%02d.json'%b['h'])).read_bytes())))
        assert book.forecasts()==forecasts
        checkpoint=book.verify()
    finally:
        book.close()
    reopened=x.W8VintageLedger(ledger_path,x.c)
    try:
        assert reopened.verify(checkpoint)['head']==checkpoint['head']
        assert reopened.forecasts()==forecasts
    finally:
        reopened.close()
    # Separate synthetic raw bodies: a fixture for the truth importer, never a real score.
    end=x.time(forecasts[-1]['target']['end'])
    truth,truth_dir=capture('truth',subset(source,1850,1875),end+timedelta(seconds=5,milliseconds=123))
    evaluate=ms(end+timedelta(seconds=15))
    for p,s in zip(forecasts,summary):
        early=x.iso(x.time(p['target']['end'])-timedelta(milliseconds=1))
        reject('TRUTH_NOT_NATURALLY_MATURE',lambda:d01.candidate_score(p,truth[0],early,x))
        if s['h']<24:
            reject('TRUTH_NOT_YET_AVAILABLE',lambda:d01.candidate_score(p,truth[0],p['target']['end'],x))
        score=d01.candidate_score(p,truth[0],evaluate,x,raw_import_dir=truth_dir,observer=obs)
        assert score['forward_score_admitted'] is False and score['W5B_REAL_SCORE_APPEND'] is False
        assert x.time(score['truth_first_locally_available_claim'])>x.time(issue)
        x.w2.immutable_write(OUT/('score_%02d.json'%s['h']),score)
        s.update(score_id=score['candidate_score_id'],score_status=score['status'],forward_score_admitted=False)
        print('HORIZON',s['h'],s['vintage_id'],s['prediction']['status'],s['score_status'],flush=True)
    raw_file=truth_dir/'raw'/(truth[0]['source']['raw_sha256']+'.response')
    # Tamper only a disposable copy, leaving original evidence intact.
    import shutil
    altered=OUT/'truth_tamper_control'
    shutil.copytree(truth_dir,altered)
    with (altered/'raw'/raw_file.name).open('ab') as fh:
        fh.write(b' ')
    reject('RAW_RESPONSE_SHA_OR_SIZE',lambda:d01.verify_imported_source(truth[0],altered,x,obs))
    final=resource.getrusage(resource.RUSAGE_SELF)
    write(OUT/'summary.json',dict(mode='SYNTHETIC_REPLAY',PIT_VALID=0,real_vintage=0,real_score=0,
                                  checkpoint=checkpoint,windows='RAW_WINDOWS_CAPTURE_NOT_ACCESSIBLE',
                                  fit_seconds=fit_seconds,wall_seconds=time.monotonic()-start,
                                  user_cpu_seconds=final.ru_utime-ru.ru_utime,system_cpu_seconds=final.ru_stime-ru.ru_stime,
                                  max_rss_linux_kib=final.ru_maxrss,horizons=summary))
    print('PASS_RAW_RECEIPT_CHAIN_5_HORIZONS',flush=True)

if __name__=='__main__':
    main()
