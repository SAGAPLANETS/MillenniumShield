"""S1 有界持续回放；真实源未准入，永不联网或发送通知。"""
import argparse,hashlib,importlib.util,json,os,re,signal,sys,tempfile,time
from datetime import datetime,timezone
from pathlib import Path
from zipfile import ZipFile

HERE=Path(__file__).resolve().parent
PACKAGE='a82dffe0ba42658685983f90f47082dde32a199caa17555ce01c1d657b8d5316'
CORE='268906c4ae990b5aed35ce2db089c4a2bb4b0fe731ec2087416d74cca68d10b0'
DETECTOR='d1734f64b0642b9a9951965b3cfa9ca49d93344a55529aa9a1d4e3846d9b1b40'
def encoded(d):return json.dumps(d,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def sha(b):return hashlib.sha256(b).hexdigest()
def now():return datetime.now(timezone.utc).isoformat()
def boot_process(pid):
    # Linux kernel process identity, separate from the producer's state claim.
    boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    fields=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
    if fields[0] in ('Z','X'):raise ValueError('PROCESS_NOT_LIVE')
    return boot+':'+fields[19]
def atomic(path,data):
    fd,name=tempfile.mkstemp(dir=path.parent,prefix='.state-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(encoded(data));f.flush();os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)
def load_core(package,temp):
    if sha(package.read_bytes())!=PACKAGE:raise ValueError('FROZEN_PACKAGE_MISMATCH')
    with ZipFile(package) as z:z.extractall(temp)
    p=Path(temp)/'S1_E2E_CANDIDATE/runtime'
    for n,h in [('aegis_s1.py',CORE),('aegis_s1_detector.py',DETECTOR)]:
        if sha((p/n).read_bytes())!=h:raise ValueError('FROZEN_CORE_MISMATCH')
    sys.path.insert(0,str(p))
    spec=importlib.util.spec_from_file_location('frozen_s1',p/'aegis_s1.py')
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    return m,json.loads((p/'S1_CONFIG.json').read_bytes())
def page(kind,bar,price,confirm):
    return encoded({'code':'0','data':[[str(bar),price,price,price,price,
        *(['1','1','1'] if kind=='TRADE' else []),confirm]]})
def run(a):
    if a.mode=='real':
        print(json.dumps(dict(status='BLOCKED',reason='REAL_SOURCE_NOT_ADMITTED',get_count=0,post_count=0)))
        return 2
    out=a.out.absolute()
    if any(p.is_symlink() for p in (out,*out.parents)):raise ValueError('OUTPUT_PATH')
    out.mkdir(mode=0o700,exist_ok=True)
    if any((out/n).is_symlink() for n in ('writer.lock','detector.sqlite','state.json','cycles.jsonl')):
        raise ValueError('OUTPUT_SYMLINK')
    script=(HERE/'fixtures/scenario.json').read_bytes()
    scenario=json.loads(script)
    stop=False
    def halt(*_):
        nonlocal stop
        stop=True
    for s in (signal.SIGINT,signal.SIGTERM):signal.signal(s,halt)
    with tempfile.TemporaryDirectory() as tmp:
        m,c=load_core(a.package,tmp)
        inst=c['instrument']
        with m.OwnerLock(out/'writer.lock'):
            store=m.Store(out/'detector.sqlite')
            streams=[inst+':'+k for k in ('TRADE','MARK')]
            d=m.Detector(store,streams,c['detector'],synthetic=True)
            fingerprint=sha(script)
            if store.get('fixture_sha',fingerprint)!=fingerprint:raise ValueError('RESTART_FIXTURE_MISMATCH')
            with store.db:store.put('fixture_sha',fingerprint)
            cursor=store.get('cursor',0)
            last_success=store.get('runtime_success')
            failure=None
            identity=boot_process(os.getpid())
            def publish(status,reports=None):
                last={k:store.get('last:'+k) for k in streams}
                events=[i for i in store.events() if i.get('kind') in ('ACTION_ALERT','ESCALATION')]
                q=store.db.execute("SELECT count(*) FROM outbox WHERE status='PENDING'").fetchone()[0]
                body=dict(schema='S1_RUNTIME_V1',mode='SYNTHETIC_REPLAY',status=status,pid=os.getpid(),process_identity=identity,
                    heartbeat_at=now(),heartbeat_max_age_seconds=5,cycle=cursor,
                    last_success_at=last_success,last_failure=failure,
                    instrument=inst,source_sha256=fingerprint,detector_sha256=DETECTOR,trade_mark=last,
                    threshold=c['detector']['action'],alert_count=len(events),
                    last_alert=({k:events[-1][k] for k in ('kind','side','stream','observed_at_ms')} if events else None),
                    notification=dict(queue_count=q,queue_state='QUEUED' if q else 'NONE',sent_count=0,delivery='DELIVERY_UNVERIFIED'),
                    get_count=0,post_count=0,cycle_receipts=reports or [])
                packet=dict(body=body,sha256=sha(encoded(body)))
                atomic(out/'state.json',packet)
                with (out/'cycles.jsonl').open('ab') as log:
                    log.write(encoded(packet)+b'\n');log.flush();os.fsync(log.fileno())
                print(encoded(packet).decode(),flush=True)
            publish('STARTING')
            try:
                for cycle in scenario['cycles'][cursor:cursor+a.cycles]:
                    if stop:break
                    t=scenario['base_ms']+cycle['offset']*1000
                    d.tick(t,cycle['offset'])
                    receipts=[]
                    progress=0
                    failure=None
                    for k in ('TRADE','MARK'):
                        stream=inst+':'+k
                        raw=None
                        try:
                            f=cycle.get('fault')
                            if f=='MISSING_PAGE':raw=b'{"code":"0","data":[]}'
                            elif f=='BAR_ORDER_GAP_DUPLICATE':
                                base=scenario['base_ms']
                                rows=[json.loads(page(k,base-i*120000,'98','1'))['data'][0] for i in (1,2)]
                                raw=encoded({'code':'0','data':rows})
                            elif f=='UNCONFIRMED_OLD_BAR':raw=page(k,scenario['base_ms'],'98','0')
                            else:raw=page(k,scenario['base_ms']+cycle['frame']*60000,cycle['price'],cycle['confirm'])
                            point=m.decode_latest(raw,k,t,c['detector']['stale_seconds'])
                            prior=store.get('last:'+stream)
                            if prior and prior['observed_at_ms']==t and prior['signature']==point['signature']:
                                outcome='RESTART_REPLAY_DUPLICATE_NO_FRESHNESS_REFRESH'
                            else:
                                outcome=d.observe(stream,point['price'],t,point['bar_open_ms'],point['confirm'],point['signature'])['status']
                            progress+=outcome=='OBSERVED'
                        except (ValueError,ArithmeticError) as e:
                            failure=str(e)
                            d.blind(failure,t,stream)
                            outcome='REJECTED'
                        receipts.append(dict(stream=stream,received_at_ms=t,body_sha256=sha(raw) if raw else None,
                                             raw_body=raw.decode() if raw else None,outcome=outcome))
                    cursor+=1
                    if progress==2:last_success=now()
                    with store.db:
                        store.put('cursor',cursor);store.put('runtime_success',last_success)
                    publish('BLIND' if d.status()['blind'] else 'RUNNING' if progress==2 else 'STALE',receipts)
                    time.sleep(a.interval)
            except Exception as exc:
                failure=type(exc).__name__
                publish('BLOCKED')
                raise
            else:publish('STOPPED')
            finally:store.db.close()
    return 0
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=['simulate','real'])
    p.add_argument('--package',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--cycles',type=int,default=9)
    p.add_argument('--interval',type=float,default=.5)
    a=p.parse_args()
    if not 1<=a.cycles<=9 or not .05<=a.interval<=2:p.error('运行预算不合法')
    try:return run(a)
    except (OSError,RuntimeError,ValueError) as e:print(str(e),file=sys.stderr);return 2
if __name__=='__main__':sys.exit(main())
