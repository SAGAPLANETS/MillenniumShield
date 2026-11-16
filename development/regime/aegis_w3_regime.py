"""W3-A deterministic offline reference; no trading, downloads or profit model.
All price-derived states are uncalibrated candidates, not full system regimes.
"""
from __future__ import annotations
import argparse,hashlib,importlib.util,json,math,pathlib,statistics,sys,tempfile,zipfile
from dataclasses import dataclass,asdict
from datetime import datetime,timedelta,timezone

VERSION='W3A_REFERENCE_V1'
W2_ZIP_SHA='1552551062a4e06cdfbb60f15de8d3322bdee5be5f4de45e15f30622ea7ca45d'
W2_PIPELINE_SHA='162048e9fa79dceff0ad1ed15e312cdfa1852530e547b5f021a4cf2f1a67bd07'
W2_MANIFEST_SHA='91f5415070a00e1958c18e22f3b31237dbb1f151b0c1a734f94fea1ce2d5ce2b'
FORMAL=dict(FORMAL_TRADE_PERMISSION='DENY',AUTO_TRADE='PROHIBITED',P1='OPEN',M6_M7='NOT_ACTIVE',Pilot='BLOCKED',W2_DATA_RECOVERY='BLOCKED')
LABELS=dict(R1='EQUILIBRIUM_RANGE',R2='DIRECTIONAL_DRIFT',R3='STRUCTURAL_BREAK_SHOCK',R4='TRANSITION_UNSTABLE')

def sha(b):return hashlib.sha256(b).hexdigest()
def digest(o):return sha(json.dumps(o,sort_keys=True,separators=(',',':'),allow_nan=False).encode())
def finite(x,positive=False,nonnegative=False):
    if isinstance(x,bool):raise ValueError('BOOLEAN_NOT_NUMBER')
    v=float(x)
    if not math.isfinite(v) or positive and v<=0 or nonnegative and v<0:raise ValueError('NUMERIC_DOMAIN')
    return v
def utc(x):
    if not isinstance(x,str):raise ValueError('UTC_STRING_REQUIRED')
    d=datetime.fromisoformat(x.replace('Z','+00:00'))
    if d.tzinfo is None or d.utcoffset()!=timedelta(0):raise ValueError('UTC_REQUIRED')
    return d.astimezone(timezone.utc)
def iso(d):return d.astimezone(timezone.utc).isoformat().replace('+00:00','Z')
def unavailable(reason,**facts):return dict(status='UNAVAILABLE',reason=reason,**facts)

@dataclass(frozen=True)
class Config:
    vwma_window:int
    kalman_q:float
    kalman_r:float
    kalman_initial_p:float
    kalman_warmup:int
    analysis_window:int
    ou_min_pairs:int
    vr_q:int
    drift_lag:int
    residual_center:str
    variance_floor:float
    phi_margin:float
    cusum_k:float
    cusum_h:float
    shock_z:float
    transition_bars:int
    half_life_min_hours:float
    half_life_max_hours:float
    range_vr_max:float
    trend_vr_min:float
    flat_drift_max:float
    trend_drift_min:float

    def __post_init__(self):
        for k in ('vwma_window','kalman_warmup','analysis_window','ou_min_pairs','vr_q','drift_lag','transition_bars'):
            if type(getattr(self,k)) is not int or getattr(self,k)<1:raise ValueError('POSITIVE_INTEGER_CONFIG:'+k)
        if self.vwma_window<2 or self.analysis_window<self.ou_min_pairs+1 or self.ou_min_pairs<3 or not 2<=self.vr_q<self.analysis_window or self.drift_lag>=self.analysis_window:
            raise ValueError('WINDOW_CONSTRAINTS')
        for k in ('kalman_q','kalman_r','kalman_initial_p','variance_floor','phi_margin','cusum_h','shock_z','half_life_min_hours','half_life_max_hours','range_vr_max','trend_vr_min','flat_drift_max','trend_drift_min'):
            object.__setattr__(self,k,finite(getattr(self,k),positive=True))
        object.__setattr__(self,'cusum_k',finite(self.cusum_k,nonnegative=True))
        if not self.phi_margin<.5 or self.half_life_max_hours<self.half_life_min_hours or self.range_vr_max>=self.trend_vr_min or self.flat_drift_max>=self.trend_drift_min:
            raise ValueError('THRESHOLD_CONSTRAINTS')
        if self.residual_center not in ('VWMA','KALMAN'):raise ValueError('RESIDUAL_CENTER')

def research_config():
    """Explicit named preset; no fitting or market calibration is claimed."""
    return Config(vwma_window=24,kalman_q=1e-6,kalman_r=1e-4,kalman_initial_p=1e-4,kalman_warmup=24,
        analysis_window=128,ou_min_pairs=32,vr_q=4,drift_lag=12,residual_center='VWMA',variance_floor=1e-18,
        phi_margin=1e-6,cusum_k=.5,cusum_h=5.,shock_z=3.,transition_bars=48,
        half_life_min_hours=4.,half_life_max_hours=36.,range_vr_max=.95,trend_vr_min=1.05,
        flat_drift_max=.5,trend_drift_min=1.)

def vwma(prices,volumes,window):
    if type(window) is not int or window<1 or len(prices)!=len(volumes):raise ValueError('VWMA_SHAPE')
    if len(prices)<window:return unavailable('WARMUP',required=window,observed=len(prices))
    p=[finite(x,positive=True) for x in prices[-window:]];v=[finite(x,nonnegative=True) for x in volumes[-window:]]
    scale=max(v)
    if scale==0:return unavailable('ZERO_TOTAL_VOLUME')
    # Scaling both weights and prices avoids overflow in the raw p*v products.
    ps=max(p);weights=[x/scale for x in v]
    center=ps*(math.fsum((x/ps)*y for x,y in zip(p,weights))/math.fsum(weights))
    return dict(status='AVAILABLE',price=finite(center,positive=True),observations=window,weight='REPORTED_CONTRACT_VOLUME_NOT_VWAP')

def kalman_step(y,mean,p,q,r):
    y=finite(y);mean=finite(mean);p=finite(p,nonnegative=True);q=finite(q,positive=True);r=finite(r,positive=True)
    predicted_p=finite(p+q,positive=True);innovation=y-mean;s=finite(predicted_p+r,positive=True);k=predicted_p/s
    updated_mean=finite(mean+k*innovation)
    updated_p=finite((1-k)**2*predicted_p+k*k*r,nonnegative=True)
    return dict(mean_log=updated_mean,p=updated_p,predicted_mean_log=mean,predicted_p=predicted_p,
        innovation_log=innovation,innovation_variance=s,innovation_z=finite(innovation/math.sqrt(s)),gain=k)

def ou_fit(levels,*,min_pairs,variance_floor,phi_margin,dt_hours=1.):
    if type(min_pairs) is not int or min_pairs<3:raise ValueError('OU_MIN_PAIRS')
    dt=finite(dt_hours,positive=True);floor=finite(variance_floor,positive=True);margin=finite(phi_margin,positive=True)
    if margin>=.5:raise ValueError('PHI_MARGIN')
    x=[finite(z) for z in levels];n=len(x)-1
    if n<min_pairs:return unavailable('INSUFFICIENT_PAIRS',pairs=max(n,0),required=min_pairs)
    u=x[:-1];v=x[1:];um=statistics.fmean(u);vm=statistics.fmean(v)
    xx=math.fsum((z-um)**2 for z in u)
    if xx/n<=floor:return unavailable('DEGENERATE_REGRESSOR',pairs=n)
    phi=finite(math.fsum((a-um)*(b-vm) for a,b in zip(u,v))/xx);a=finite(vm-phi*um)
    raw=dict(phi=phi,alpha=a,beta=phi-1,pairs=n,confidence_interval=None,stationarity_pvalue=None)
    if phi<=0:return unavailable('NON_OU_AR1_NONPOSITIVE_PHI',**raw)
    if phi>=1:return unavailable('NON_MEAN_REVERTING_AR1',**raw)
    if phi<=margin or 1-phi<=margin:return unavailable('BOUNDARY_IDENTIFICATION_UNSTABLE',**raw)
    theta=-math.log(phi)/dt;mu=a/(1-phi)
    eps=[b-a-phi*c for c,b in zip(u,v)];epsilon_variance=math.fsum(z*z for z in eps)/(n-2)
    if epsilon_variance<=floor:return unavailable('DEGENERATE_INNOVATIONS',**raw)
    sigma=math.sqrt(epsilon_variance*2*theta/(1-phi*phi))
    return dict(status='ESTIMATE_ONLY',reason='STATIONARITY_NOT_STATISTICALLY_ESTABLISHED',**raw,
        kappa_per_hour=finite(theta,positive=True),equilibrium_level=finite(mu),
        half_life_hours=finite(math.log(2)/theta,positive=True),epsilon_variance=epsilon_variance,
        diffusion_sigma_per_sqrt_hour=finite(sigma,positive=True),input_basis='CAUSAL_DYNAMIC_CENTER_LOG_RESIDUAL')

def variance_ratio(log_levels,q,variance_floor):
    if type(q) is not int or q<2:raise ValueError('VR_Q')
    floor=finite(variance_floor,positive=True);x=[finite(z) for z in log_levels]
    if len(x)<q+2:return unavailable('INSUFFICIENT_RETURNS',q=q)
    one=[b-a for a,b in zip(x,x[1:])];multi=[x[i]-x[i-q] for i in range(q,len(x))]
    v1=statistics.variance(one);vq=statistics.variance(multi)
    if v1<=floor:return unavailable('ZERO_ONE_STEP_VARIANCE',q=q,one_step_returns=len(one),overlapping_q_returns=len(multi))
    return dict(status='DESCRIPTIVE_ONLY',q=q,vr=finite(vq/(q*v1),nonnegative=True),var_one=v1,var_q=vq,
        one_step_returns=len(one),overlapping_q_returns=len(multi),pvalue=None,finite_sample_bias_correction=False,
        input_basis='LOG_TRADE_CLOSE_NOT_CENTER_RESIDUAL')

def cusum_step(z,upper,lower,k,h):
    z=finite(z);up=finite(upper,nonnegative=True);lo=finite(lower,nonnegative=True)
    k=finite(k,nonnegative=True);h=finite(h,positive=True)
    up=max(0.,up+z-k);lo=max(0.,lo-z-k)
    alarm=('BOTH' if up>=h and lo>=h else 'UP' if up>=h else 'DOWN' if lo>=h else None)
    return dict(upper=up,lower=lo,alarm=alarm,next_upper=0. if alarm else up,next_lower=0. if alarm else lo,
                threshold_rule='GREATER_THAN_OR_EQUAL_RESET_BOTH_AFTER_EVENT')

def classify(features,cfg,bars_since_shock=None):
    """Price-layer proxy only; full weather/economic gates remain unavailable."""
    c=features['cusum'];k=features['kalman'];o=features['ou'];v=features['vr'];d=features['drift_noise']
    code=None;reason='INSUFFICIENT_OR_AMBIGUOUS_PRICE_EVIDENCE'
    if k.get('status')=='AVAILABLE' and (c.get('alarm') or abs(k.get('innovation_z') or 0)>=cfg.shock_z):
        code='R3';reason='CUSUM_OR_MODEL_INNOVATION_THRESHOLD'
    elif bars_since_shock is not None and 1<=bars_since_shock<=cfg.transition_bars:
        code='R4';reason='FINITE_COOLDOWN_PROXY_NOT_EQUILIBRIUM_REBUILD_CONFIRMATION'
    elif v.get('status')=='DESCRIPTIVE_ONLY' and d.get('status')=='AVAILABLE':
        if v['vr']>=cfg.trend_vr_min and d['ratio']>=cfg.trend_drift_min:
            code='R2';reason='PRICE_VR_AND_CENTER_DRIFT_THRESHOLDS'
        elif o.get('status')=='ESTIMATE_ONLY' and cfg.half_life_min_hours<=o['half_life_hours']<=cfg.half_life_max_hours and v['vr']<=cfg.range_vr_max and d['ratio']<=cfg.flat_drift_max:
            code='R1';reason='UNVALIDATED_RESIDUAL_OU_PRICE_VR_FLAT_CENTER_CANDIDATE'
    return dict(status='CANDIDATE_ONLY' if code else 'UNAVAILABLE',code=code,label=LABELS.get(code),reason=reason,
        full_system_regime='UNAVAILABLE',missing_full_system_inputs=['VALIDATED_WEATHER_GATE','MULTISCALE_CONFIRMATION'],
        calibrated=False,trade_permission='DENY')

def analyze(rows,asof,cfg,*,mode,source_grade):
    """Causal selection wrapper on already-normalized W2/synthetic rows.
    STRICT_PIT abstains; declared-availability research never promotes trust.
    """
    t=utc(asof)
    if source_grade not in ('RESEARCH_IMPORT_UNVERIFIED','SYNTHETIC_TEST_ONLY'):raise ValueError('SOURCE_GRADE_PROMOTION_DENIED')
    if mode=='STRICT_PIT':return unavailable('PIT_EVIDENCE_NOT_ADMITTED',formal=FORMAL,source_grade=source_grade,
        model_version=VERSION,decision_at=iso(t),config=asdict(cfg),config_sha256=digest(asdict(cfg)),
        pit_status='UNVERIFIED',replay_grade='HISTORICAL_CONDITIONAL',features_cutoff=None)
    if mode!='RESEARCH_DECLARED_AVAILABILITY':raise ValueError('EXPLICIT_RESEARCH_MODE_REQUIRED')
    selected=[]
    for r in rows:
        if not r.get('event_time'):raise ValueError('EVENT_TIME_REQUIRED')
        event=utc(r['event_time'])
        if event>t:continue  # Never inspect future prices/volumes.
        available=r.get('available_at') or r.get('available_at_claim')
        if available is None:continue
        available=utc(available)
        if available<event:raise ValueError('AVAILABLE_BEFORE_EVENT')
        if available<=t:selected.append(r)
    meta=dict(model_version=VERSION,config=asdict(cfg),config_sha256=digest(asdict(cfg)),decision_at=iso(t),
        source_grade=source_grade,pit_status='UNVERIFIED',replay_grade='HISTORICAL_CONDITIONAL',formal=FORMAL,
        available_records=len(selected),features_cutoff=selected[-1]['event_time'] if selected else None)
    if not selected:return dict(**meta,status='UNAVAILABLE',reason='NO_VISIBLE_DATA',features=None,classification=None)
    times=[utc(r['event_time']) for r in selected]
    if any(b<=a for a,b in zip(times,times[1:])):raise ValueError('DUPLICATE_OR_REVERSED_VISIBLE_TIME')
    if any(b-a!=timedelta(hours=1) for a,b in zip(times,times[1:])):
        return dict(**meta,status='UNAVAILABLE',reason='VISIBLE_DATA_GAP_NO_IMPUTATION',features=None,classification=None)
    if any(x.microsecond or int(x.timestamp())%3600 for x in times):raise ValueError('HOUR_ALIGNMENT')
    if any(r.get('close') is None or r.get('volume') is None for r in selected):
        return dict(**meta,status='UNAVAILABLE',reason='MISSING_PRICE_OR_VOLUME_NO_IMPUTATION',features=None,classification=None)
    prices=[];volumes=[];logs=[];centers=[];residuals=[];up=lo=0.;last_shock=None;trace=[];m=p=None
    for i,r in enumerate(selected):
        price=finite(r['close'],positive=True);volume=finite(r['volume'],nonnegative=True);y=math.log(price)
        prices.append(price);volumes.append(volume);logs.append(y)
        vm=vwma(prices,volumes,cfg.vwma_window)
        if i==0:
            m=y;p=cfg.kalman_initial_p
            k=dict(mean_log=m,p=p,innovation_z=None,gain=None,initialization='FIRST_LOG_CLOSE_NO_DOUBLE_UPDATE')
        else:k=kalman_step(y,m,p,cfg.kalman_q,cfg.kalman_r);m=k['mean_log'];p=k['p']
        ready=i+1>=cfg.kalman_warmup
        k.update(status='AVAILABLE' if ready else 'WARMUP',price=finite(math.exp(m),positive=True),observations=i+1)
        center=math.log(vm['price']) if cfg.residual_center=='VWMA' and vm['status']=='AVAILABLE' else m if cfg.residual_center=='KALMAN' and ready else None
        centers.append(center)
        residuals.append(y-center if center is not None and ready else None)
        cu=cusum_step(k['innovation_z'],up,lo,cfg.cusum_k,cfg.cusum_h) if ready and k['innovation_z'] is not None else dict(upper=0.,lower=0.,alarm=None,next_upper=0.,next_lower=0.)
        up=cu['next_upper'];lo=cu['next_lower']
        shock=ready and (cu['alarm'] is not None or abs(k['innovation_z'] or 0)>=cfg.shock_z)
        if shock:last_shock=i
        tail=residuals[-cfg.analysis_window:]
        ou=ou_fit(tail,min_pairs=cfg.ou_min_pairs,variance_floor=cfg.variance_floor,phi_margin=cfg.phi_margin) if len(tail)==cfg.analysis_window and all(x is not None for x in tail) else unavailable('RESIDUAL_WINDOW_WARMUP',required=cfg.analysis_window)
        vr=variance_ratio(logs[-cfg.analysis_window:],cfg.vr_q,cfg.variance_floor) if len(logs)>=cfg.analysis_window else unavailable('PRICE_WINDOW_WARMUP',required=cfg.analysis_window)
        drift=unavailable('DRIFT_WARMUP_OR_ZERO_NOISE')
        if len(logs)>=cfg.analysis_window and i>=cfg.drift_lag and centers[i] is not None and centers[i-cfg.drift_lag] is not None:
            sample=logs[-cfg.analysis_window:];ret=[b-a for a,b in zip(sample,sample[1:])];variance=statistics.variance(ret)
            if variance>cfg.variance_floor:
                signed=centers[i]-centers[i-cfg.drift_lag]
                drift=dict(status='AVAILABLE',ratio=finite(abs(signed)/(math.sqrt(variance)*math.sqrt(cfg.drift_lag))),signed_log_change=signed,lag=cfg.drift_lag)
        f=dict(vwma=vm,kalman=k,ou=ou,vr=vr,cusum=cu,drift_noise=drift,residual_center=cfg.residual_center)
        state=classify(f,cfg,None if last_shock is None else i-last_shock)
        trace.append(dict(event_time=r['event_time'],features=f,classification=state))
    semantic=[dict(event_time=r['event_time'],close=str(r['close']),volume=str(r['volume']),
                   available=r.get('available_at') or r.get('available_at_claim')) for r in selected]
    return dict(**meta,status='RESEARCH_ONLY',reason='UNVALIDATED_PRICE_COMPONENTS',visible_prefix_sha256=digest(semantic),
        features=trace[-1]['features'],classification=trace[-1]['classification'],trace=trace)

def load_w2(parent,asset,variant):
    raw=pathlib.Path(parent).read_bytes()
    if sha(raw)!=W2_ZIP_SHA:raise ValueError('STOP_W2_PARENT_SHA')
    with zipfile.ZipFile(pathlib.Path(parent)) as z:
        if z.testzip() is not None:raise ValueError('STOP_W2_CRC')
        if sha(z.read('W2_DATA_MANIFEST.json'))!=W2_MANIFEST_SHA:raise ValueError('STOP_W2_MANIFEST_SHA')
        if sha(z.read('aegis_w2_data_pipeline.py'))!=W2_PIPELINE_SHA:raise ValueError('STOP_W2_CODE_SHA')
        manifest=json.loads(z.read('W2_DATA_MANIFEST.json'))
        matches=[d for d in manifest['datasets'] if d['source']['instrument']==asset+'-USDT-SWAP' and d['variant']==variant]
        if len(matches)!=1:raise ValueError('DATASET_SELECTION')
        d=matches[0];body=z.read(d['path'])
        if sha(body)!=d['file_sha256']:raise ValueError('STOP_W2_DATASET_SHA')
        with tempfile.TemporaryDirectory(prefix='w3_frozen_w2_') as tmp:
            p=pathlib.Path(tmp)/'w2_frozen.py';p.write_bytes(z.read('aegis_w2_data_pipeline.py'))
            spec=importlib.util.spec_from_file_location('w3_frozen_w2',p);w=importlib.util.module_from_spec(spec);spec.loader.exec_module(w)
            dataset=json.loads(body)
            if w.profile(dataset)['status']!='PASS':raise ValueError('STOP_W2_PROFILE')
        return dataset,dict(parent_sha256=W2_ZIP_SHA,dataset_sha256=sha(body),dataset_id=dataset['dataset_id'],
            source=dataset['source'],variant=variant)

def deny_network(event,args):
    if event in ('socket.connect','socket.getaddrinfo','socket.sendto'):raise RuntimeError('W3_NETWORK_DISABLED')

def main():
    sys.addaudithook(deny_network)
    ap=argparse.ArgumentParser();ap.add_argument('--parent',required=True);ap.add_argument('--asset',choices=['BTC','ETH'],required=True)
    ap.add_argument('--variant',choices=['FULL_SAVED_RAW_4400','FROZEN_CORE03_4383'],required=True)
    ap.add_argument('--asof',required=True);ap.add_argument('--mode',choices=['STRICT_PIT','RESEARCH_DECLARED_AVAILABILITY'],default='STRICT_PIT')
    g=ap.add_mutually_exclusive_group(required=True);g.add_argument('--research-preset',choices=['W3A_FIXED_V1']);g.add_argument('--config-json')
    ap.add_argument('--out',required=True);a=ap.parse_args()
    cfg=research_config() if a.research_preset else Config(**json.loads(a.config_json))
    ds,identity=load_w2(a.parent,a.asset,a.variant)
    result=analyze(ds['records'],a.asof,cfg,mode=a.mode,source_grade=ds['source']['data_class'])
    result['deterministic_result_sha256']=digest(result)
    result['input_identity']=identity;result['module_sha256']=sha(pathlib.Path(__file__).read_bytes())
    now=datetime.now(timezone.utc);result['computed_at_utc']=iso(now)
    result['realtime_status']='UNAVAILABLE_W2_DATA_RECOVERY_BLOCKED'
    result['data_age_hours_at_execution']=(now-utc(result['features_cutoff'])).total_seconds()/3600 if result.get('features_cutoff') else None
    # Exclusive create: never silently replace a prior research output.
    with pathlib.Path(a.out).open('x',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False);f.write('\n')
    print(json.dumps(dict(status=result['status'],classification=result.get('classification'),features_cutoff=result.get('features_cutoff'),formal=FORMAL),ensure_ascii=False))
    return 0
if __name__=='__main__':raise SystemExit(main())
