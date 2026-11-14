"""本机证据投影；仅输出允许字段，不授予真实来源资格。"""
import hashlib,json,os,re,sqlite3,stat
from datetime import datetime,timezone,timedelta
from decimal import Decimal,InvalidOperation
from pathlib import Path

SCHEMA='W6_UNIFIED_READONLY_V1'
SAFETY=dict(PIT_VALID=0,REAL_ACCOUNT_VALIDATED='NO',PREDICTIVE_EDGE='INSUFFICIENT_EVIDENCE',
            FORMAL_TRADE_PERMISSION='DENY',AUTO_TRADE='PROHIBITED')
ACTIONS=('CONTINUE','STOP_ADD','REDUCE','EXIT_NOW','EXIT_REARM')
HOURS=(1,3,6,12,24)
ASSETS=('BTC-USDT-SWAP','ETH-USDT-SWAP')
FILES={'w8.sqlite':16*1024*1024,'s1.json':1024*1024,'s1-config.json':65536,'a6.json':1024*1024}
def sha(b):return hashlib.sha256(b).hexdigest()
def dump(d):return json.dumps(d,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
def w8hash(d):
    return sha((json.dumps(d,sort_keys=True,indent=2,ensure_ascii=False,allow_nan=False)+"\n").encode())
def parse(b):
    def unique(rows):
        d=dict(rows)
        if len(d)!=len(rows):raise ValueError('DUPLICATE_JSON')
        return d
    return json.loads(b,object_pairs_hook=unique,parse_constant=lambda _:fail('NONFINITE_JSON'))
def fail(code):raise ValueError(code)
def require(t,code):
    if not t:fail(code)
def hexid(s):return isinstance(s,str) and re.fullmatch(r'[0-9a-f]{64}',s) is not None
def clock(s):
    require(isinstance(s,str) and len(s)<=40,'INVALID_TIME')
    d=datetime.fromisoformat(s.replace('Z','+00:00'))
    require(d.tzinfo is not None,'INVALID_TIME')
    return d.astimezone(timezone.utc)
def iso(d):return d.isoformat().replace('+00:00','Z')
def scalar(v):
    try:
        require(type(v) in (str,int,float) and len(str(v))<=52 and Decimal(str(v)).is_finite(),'INVALID_NUMBER')
    except InvalidOperation:fail('INVALID_NUMBER')
    return str(v)
def age(stamp,now,limit):
    elapsed=(now-stamp).total_seconds()
    require(elapsed>=0,'FUTURE_TIME')
    return 'STALE' if elapsed>limit else 'RECENT_EVIDENCE'
def root_check(p):
    require(not any(x.is_symlink() for x in (p,*p.parents)) and p.is_dir(),'INPUT_PATH_INVALID')
def read(root,name,cap):
    root_check(root)
    p=root/name
    st=p.lstat()
    require(stat.S_ISREG(st.st_mode),'INPUT_PATH_INVALID')
    # Read only the opened regular file, never let SQLite reopen an unverified path.
    with os.fdopen(os.open(p,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_NONBLOCK',0)),'rb') as f:
        fs=os.fstat(f.fileno())
        require(stat.S_ISREG(fs.st_mode) and (st.st_dev,st.st_ino)==(fs.st_dev,fs.st_ino) and fs.st_size<=cap,'INPUT_PATH_INVALID')
        b=f.read(cap+1)
    require(len(b)<=cap,'INPUT_TOO_LARGE')
    return b
def load(root,name,pins):
    b=read(root,name,FILES[name])
    require(hexid(pins.get(name)) and sha(b)==pins[name],'SHA256_MISMATCH')
    return b
def deny_forward(mode):
    if mode in ('REAL_FORWARD','RESEARCH_FORWARD_UNVERIFIED'):
        fail('DENY_NO_PROVISIONED_EXTERNAL_TRUST_ROOT')
    fail('FORECAST_MODE_UNKNOWN')
def w8(raw,now):
    db=sqlite3.connect(':memory:')
    try:
        db.deserialize(raw)
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        require(db.execute('PRAGMA quick_check').fetchone()==('ok',),'LEDGER_INTEGRITY')
        schema=dict(db.execute("SELECT name,type FROM sqlite_master WHERE name IN ('entries','immutable_update','immutable_delete')"))
        require(schema=={'entries':'table','immutable_update':'trigger','immutable_delete':'trigger'},'LEDGER_SCHEMA')
        rows=db.execute('SELECT seq,id,kind,logical_key,payload,payload_hash,previous_hash,committed_at,row_hash FROM entries ORDER BY seq LIMIT 6').fetchall()
        require(len(rows)==5,'LEDGER_HORIZONS')
        prior='0'*64
        forecast=[]
        issue=None
        for i,(seq,ident,kind,key,body,ph,prev,committed,rh) in enumerate(rows,1):
            require(seq==i and prev==prior and kind=='FORECAST' and sha(body.encode())==ph,'LEDGER_CHAIN')
            row=dict(seq=seq,id=ident,kind=kind,logical_key=key,payload_hash=ph,previous_hash=prev,committed_at=committed)
            require(w8hash(row)==rh,'LEDGER_CHAIN')
            p=parse(body); prior=rh
            require(w8hash(p)==ph,'LEDGER_PAYLOAD_ENCODING')
            if p['mode']!='SYNTHETIC_REPLAY':deny_forward(p['mode'])
            require(p['schema']=='W8_FIXED_FUTURE_HOUR_BRIDGE_V1' and p['instrument']=='ETH-USDT-SWAP'
              and p['model']['family']=='W8_B_ETH_BTC' and p['bridge_bundle']['source_class']=='SYNTHETIC_ONLY'
              and p['vintage_id']==ident=='FC_'+w8hash({k:v for k,v in p.items() if k!='vintage_id'}),
              'FORECAST_IDENTITY')
            h=p['target']['duration_hours']; issued=clock(p['issued_at'])
            start=clock(p['target']['start']); end=clock(p['target']['end'])
            require(issued<=clock(committed)<=now and issued<start and start==clock(p['anchor_bar_time'])+timedelta(hours=1)
                       and type(h) is int and h in HOURS and end-start==timedelta(hours=h),'FORECAST_CLOCK')
            require(issue is None or issue==issued,'FORECAST_CLOCK')
            issue=issued
            state=p['bridge_bundle']['state']
            status=p['report']['prediction']['status']
            require(status in ('INSUFFICIENT_EVIDENCE','UNCALIBRATED_FORWARD_RESEARCH_ESTIMATE'),'FORECAST_STATUS')
            forecast.append(dict(hours=h,vintage_id=ident,issued_at=iso(issued),start=iso(start),end=iso(end),
                version=p['schema'],direction='ABSTAIN',qualification=status,training_count=len(state['training_ids']) if state else 0,
                calibration='UNCALIBRATED'))
        require(sorted(f['hours'] for f in forecast)==list(HOURS),'LEDGER_HORIZONS')
        return dict(status='SYNTHETIC_REPLAY',freshness=age(issue,now,600),as_of=iso(issue),checkpoint=dict(seq=5,head=prior),
                    real_vintage_count=0,horizons=sorted(forecast,key=lambda f:f['hours']))
    finally:db.close()
def s1(raw,cfg,now):
    d=parse(raw); config=parse(cfg)
    require(d['acceptance_class']=='SYNTHETIC_TEST_DRILL' and d['synthetic'] is True,'S1_UNVERIFIED_FORMAT')
    require(config['instrument'] in ASSETS,'S1_ASSET')
    require(1<=len(d['actions'])<=16,'S1_ACTIONS')
    actions=[]
    for row in d['actions']:
        require(row['synthetic'] is True and row['acceptance_class']=='SYNTHETIC_TEST_DRILL'
                and row['kind']=='ACTION_ALERT' and row['side'] in ('LONG','SHORT')
                and row['confirmation']['state'] in ('SINGLE_STREAM_PROVISIONAL','TRADE_MARK_CONFIRMED'),'S1_ACTION')
        ms=row['observed_at_ms']
        require(type(ms) is int,'INVALID_TIME')
        t=datetime.fromtimestamp(ms/1000,timezone.utc)
        age(t,now,90)
        stream=row['stream'].rsplit(':',1)[-1]
        require(stream in ('TRADE','MARK'),'S1_STREAM')
        actions.append(dict(at=iso(t),stream=stream,side=row['side'],price=scalar(row['current_price']),
           confirmation=row['confirmation']['state']))
    stamp=max(clock(r['at']) for r in actions)
    return dict(status='SYNTHETIC_REPLAY',running='NOT_VERIFIED',delivery='DELIVERY_UNVERIFIED',
                blind_state='NOT_VERIFIED',freshness=age(stamp,now,90),as_of=iso(stamp),alerts=actions,
                configured_instrument=config['instrument'],action_threshold=scalar(config['detector']['action']))
def a6(raw,now):
    d=parse(raw)
    require(d['schema']=='A6_READONLY_ACCOUNT_RISK_V1' and d['REAL_ACCOUNT_VALIDATED']=='NO'
      and d['trade_advice'] is None and d['ACTUAL_LIQUIDATION_PRICE']=='UNAVAILABLE','A6_STATUS')
    require(sha(dump({k:v for k,v in d.items() if k!='result_sha256'}))==d['result_sha256'],'A6_RESULT_HASH')
    kind=d['evidence_class']
    if kind=='HISTORICAL_IMPORT_UNVERIFIED':
        # The frozen generic result has no valuation_at. Use only the stage clock.
        require(d['state']=='GENERIC_READONLY_NO_JOINT_STRESS','A6_HISTORICAL_STATE')
        stamp=max(clock(s['at']) for s in d['stages'])
        return dict(status='RESEARCH_IMPORT_UNVERIFIED',as_of=iso(stamp),freshness=age(stamp,now,600),account='ACCOUNT_NOT_VALIDATED',rows=[])
    stamp=clock(d['valuation_at']); fresh=age(stamp,now,600)
    require(kind=='SYNTHETIC' and d['state']=='SCENARIO_READY_NOT_TRADE_READY','A6_SCENARIO_REQUIRED')
    require(clock(d['pressure_end'])<=now and 1<=len(d['rows'])<=40,'A6_WINDOW')
    report=[]
    for r in d['rows']:
        v=r['valuation']; n=r['window']; action=r['action']
        require(action in ACTIONS and type(n) is int and 1<=n<=len(d['raw_financial_outputs'])
                and type(r['risk_locked']) is bool,'A6_ROW')
        source=d['raw_financial_outputs'][n-1]
        direction=source['managed_direction']
        require(direction in ('LONG','SHORT') and len(v['positions'])<=12,'A6_DIRECTION')
        report.append(dict(window=n,action=action,direction=direction,equity=scalar(v['equity']),
           margin_buffer=scalar(v['risk_buffer']),available_margin=scalar(v['available_margin']),
           risk_locked=r['risk_locked'],positions=[dict(instrument=p['instrument'],contracts=scalar(p['contracts']))
                        for p in v['positions'] if p['instrument'] in ASSETS]))
    require(all({r['action'] for r in report if r['window']==n}==set(ACTIONS) for n in {r['window'] for r in report}),'A6_ACTION_SET')
    return dict(status='SYNTHETIC_REPLAY',account='ACCOUNT_NOT_VALIDATED',as_of=iso(stamp),freshness=fresh,
          liquidation='UNAVAILABLE',risk_note='SCENARIO_ONLY',rows=report)

def snapshot(root,now=None):
    now=now or datetime.now(timezone.utc)
    result=dict(schema=SCHEMA,as_of=iso(now),**SAFETY,
       w8=dict(status='NO_DATA',real_vintage_count=0,horizons=[],admission='DENY_NO_PROVISIONED_EXTERNAL_TRUST_ROOT'),
       s1=dict(status='NO_DATA',running='NOT_VERIFIED',delivery='DELIVERY_UNVERIFIED',blind_state='NOT_VERIFIED',
               streams={a:{'TRADE':None,'MARK':None} for a in ASSETS},alerts=[]),
       a6=dict(status='NO_DATA',account='ACCOUNT_NOT_VALIDATED',liquidation='UNAVAILABLE',rows=[]))
    if root is None:return result
    root=Path(root).absolute()
    errors={'FUTURE_TIME','SHA256_MISMATCH','INPUT_PATH_INVALID','INPUT_TOO_LARGE','LEDGER_CHAIN','LEDGER_INTEGRITY',
            'DENY_NO_PROVISIONED_EXTERNAL_TRUST_ROOT'}
    def err(e):
        if isinstance(e,FileNotFoundError):return 'INPUT_FILE_MISSING'
        return str(e) if str(e) in errors else 'INVALID_SCHEMA_OR_CONTENT'
    try:
        pins=parse(read(root,'pins.json',4096))
        require(isinstance(pins,dict) and set(pins)<=set(FILES),'INPUT_PATH_INVALID')
    except (OSError,ValueError,TypeError,RecursionError) as e:
        for part in ('w8','s1','a6'):result[part].update(status='BLOCKED',reason=err(e))
        return result
    readers={'w8':('w8.sqlite',lambda b:w8(b,now)),
             's1':('s1.json',lambda b:s1(b,load(root,'s1-config.json',pins),now)),
             'a6':('a6.json',lambda b:a6(b,now))}
    for part,(name,reader) in readers.items():
        try:
            if name not in pins:
                require(not os.path.lexists(root/name),'SHA256_MISMATCH')
                continue
            raw=load(root,name,pins)
            result[part].update(reader(raw),file_sha256=sha(raw),
                 assurance='LOCAL_INTEGRITY_ONLY_NOT_INDEPENDENT_AUTHENTICATION')
        except (OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError,IndexError,RecursionError,sqlite3.Error) as e:
            result[part].update(status='BLOCKED',reason=err(e))
    return result
