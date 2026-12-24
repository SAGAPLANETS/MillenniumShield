"""Actual localhost run and unabridged HTTP response evidence."""
import http.client,json,os,re,signal,subprocess,sys,time
from pathlib import Path
root=Path(__file__).resolve().parents[2]
out=Path(sys.argv[1]).resolve();demo=Path(sys.argv[2]).resolve()
def start(name,path,*args):
    files=[(out/(name+'.'+k)).open('w') for k in ('stdout','stderr')]
    p=subprocess.Popen([sys.executable,'-I','-B',str(root/path),*map(str,args)],stdout=files[0],stderr=files[1])
    procs.append((name,p,files));return p
def wait(f):
    until=time.monotonic()+6
    while time.monotonic()<until:
        if v:=f():return v
        time.sleep(.02)
    raise RuntimeError('timeout')
def get(path,label):
    c=http.client.HTTPConnection('127.0.0.1',port,timeout=5)
    host=f'127.0.0.1:{port}'
    c.request('GET',path,headers={'Host':host,'Accept-Encoding':'identity'})
    r=c.getresponse();raw=r.read();c.close()
    head=f'GET {path} HTTP/1.1\nHost: {host}\nAccept-Encoding: identity\n\nHTTP/1.0 {r.status} {r.reason}\n'
    head+=''.join(f'{k}: {v}\n' for k,v in r.getheaders())+'\n'
    (out/(label+'.http')).write_bytes(head.encode()+raw)
    assert r.status==200
    return raw
procs=[]
try:
    run=out/'s1'
    start('runner','s1/runtime.py','simulate','--package',root/'s1/fixtures/AEGIS_S1_LOCAL_ONECLICK_20261113.zip','--out',run,'--cycles',9,'--interval',.6)
    def cycle():
        p=run/'state.json'
        return p.exists() and json.loads(p.read_bytes())['body']['cycle']==2
    wait(cycle)
    start('server','w6/workbench.py','--input',demo,'--port',0,'--s1-runtime',run,'--grid-demo')
    port=int(re.search(r'127\.0\.0\.1:(\d+)',wait(lambda:(out/'server.stdout').read_text())).group(1))
    d=json.loads(get('/api/status','coexist'))
    assert d['s1']['status']=='SYNTHETIC_REPLAY' and d['s1']['process_observed']
    assert d['s1']['delivery']=='DELIVERY_UNVERIFIED'
    assert d['w8']['admission']=='DENY_NO_PROVISIONED_EXTERNAL_TRUST_ROOT'
    assert len(d['w8']['horizons'])==5 and all(x['direction']=='ABSTAIN' for x in d['w8']['horizons'])
    assert len(d['a6']['rows'])==10 and d['a6']['account']=='ACCOUNT_NOT_VALIDATED'
    assert len(d['a6_grid']['cases'])==18 and d['a6_grid']['account']=='ACCOUNT_NOT_VALIDATED'
    if 'observations' in d['a6_grid']:
        o=d['a6_grid']['observations']
        assert o['source']=='USER_REPORTED_UNVERIFIED' and not o['identifiable_contract_quantity']
        assert [x['investment'] for x in o['stages']]==['60','72','84','96','108','120']
    assert d['a6_grid']['new_observation']['run_id']=='SHORT_NEW'
    assert d['a6_grid']['optimization']['status']=='BLOCKED_MISSING_MARKET_OR_FILL_DATA'
    assert d['a6_grid']['optimization']['true_optimum']=='NOT_IDENTIFIED'
    assert d['FORMAL_TRADE_PERMISSION']=='DENY'
    page=get('/','homepage')
    assert '网格收益归因'.encode() in page and b'<script' not in page
    get('/style.css','style')
    print('PASS live localhost S1 heartbeat / W8 five abstentions / A6 frozen actions and attribution')
finally:
    for name,p,fs in reversed(procs):
        if name=='server' and p.poll() is None:p.send_signal(signal.SIGINT)
        code=p.wait(timeout=10)
        for f in fs:f.close()
        (out/(name+'.exit')).write_text(str(code)+'\n')
