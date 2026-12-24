"""Segmented W8 adapter. No model parameters or parent sources are modified."""
import copy
import types
from pathlib import Path
from datetime import timedelta

HIST = 'HISTORICAL_TRAINING_UNVERIFIED'
LIVE = 'LOCAL_FORWARD_OBSERVATION'
TRUTH = 'FUTURE_TRUTH'
HOUR = timedelta(hours=1)
ASSETS = ('ETH-USDT-SWAP', 'BTC-USDT-SWAP')


def admitted_pair(x, pair, cutoff, role):
    if len(pair) != 2:
        raise ValueError('DUAL_ASSET_REQUIRED')
    result = []
    for inst, ds in zip(ASSETS, pair):
        src = ds['source']
        if (src['instrument'], src['kind']) != (inst, 'TRADE_OHLCV'):
            raise ValueError('TRADE_ASSET_IDENTITY')
        rows = []
        for r in ds['records']:
            # Select by clocks first. Payload of excluded rows is never read.
            event, ingest = map(x.time, (r['event_time'], r['ingested_at']))
            claim = r.get('source_received_at_claim')
            receipt = x.time(claim) if claim is not None else None
            if max(event, ingest, receipt or ingest) > cutoff:
                continue
            if r.get('available_at') is not None:
                raise ValueError('EXTERNAL_PIT_NOT_ADMITTED')
            if receipt is not None and not event <= receipt <= ingest:
                raise ValueError('RECEIPT_ORDER')
            if r.get('record_sha256') != x.w2.digest({k:v for k,v in r.items() if k!='record_sha256'}):
                raise ValueError('RECORD_HASH')
            if role == LIVE and (receipt is None or r.get('availability_basis')!='OBSERVED_RECEIPT_CLAIM'
                or r.get('available_at_claim') is None
                or receipt != x.time(r['available_at_claim']) or not x.w2.hexsha(r.get('raw_response_sha256'))):
                raise ValueError('LIVE_RECEIPT_REQUIRED')
            rows.append(r)
        if not rows:
            raise ValueError('NO_KNOWN_' + role)
        selected = x.w2.finalize_dataset(src, rows)
        if x.w2.profile(selected)['status'] != 'PASS':
            raise ValueError('SEGMENT_GAP_OR_QUALITY')
        result.append(selected)
    # A single UTC instant has several valid ISO-8601 spellings. Keep strict
    # axis identity by parsed instants; do not silently intersect or trim rows.
    axes = [[x.time(r['event_time']) for r in ds['records']] for ds in result]
    if axes[0] != axes[1]:
        raise ValueError('CROSS_ASSET_AXIS_MISMATCH')
    return result


def feature(x, pair, index, at):
    # Isolated clock facade for the frozen algorithms. No mutation of globals or rows.
    w2 = types.SimpleNamespace(**vars(x.w2))
    def visible(ds, anchor, mode):
        if mode != 'RESEARCH_DECLARED_AVAILABILITY' or ds['records'][-1]['event_time'] != anchor:
            raise ValueError('FROZEN_FEATURE_CONTRACT_CHANGED')
        return x.w2.visible(ds, at, 'LOCAL_INGESTED')
    w2.visible = visible
    fa = types.FunctionType(x.a.feature_at.__code__, {**vars(x.a), 'w2':w2})
    def aligned_feature(ds, index):
        result = fa(ds, index)
        # W7 compares feature clocks textually. Normalize its result only,
        # leaving the frozen feature's evidence hashes and inputs intact.
        return dict(result, **{k:x.iso(x.time(result[k])) for k in ('issued_at','feature_cutoff')})
    aa = types.SimpleNamespace(feature_at=aligned_feature)
    fb = types.FunctionType(x.b.feature_at.__code__, {**vars(x.b), 'a':aa}, argdefs=x.b.feature_at.__defaults__)
    f = fb(*pair, index)
    return dict(f, anchor_bar_time=f['feature_cutoff'], issued_at=at,
        system_received_at=max((r['ingested_at'] for ds in pair for r in ds['records'][index-72:index+1]),key=x.time),
        clock_slot_basis='W8_BOUND_LOCAL_INGESTION_NOT_HISTORICAL_RECEIPT',
        visibility='KNOWN_AT_CURRENT_CUTOFF_NOT_HISTORICAL_PIT')


def fit_history(x,hist,freeze_at,cutoff_at,anchor):
    """Internal: train from pre-admitted contiguous archives only."""
    freeze,cutoff=map(x.time,(freeze_at,cutoff_at))
    begin=x.time(hist[0]['records'][0]['event_time'])
    i=(anchor-begin)//HOUR
    if not 0<=i<=50000:raise ValueError('SPARSE_AXIS_TOO_LONG')
    bars = x.a.label_bars(hist[0])
    eligible = min(freeze, cutoff-24*HOUR, anchor-24*HOUR)
    F = {}
    for h in x.HORIZONS:
        ys=[None]*(i+1)
        fh={}
        for j in range(72,len(bars)-h-1,h):
            if x.time(bars[j+1+h]['t'])>eligible:
                break
            if j not in F:
                F[j]=feature(x,hist,j,freeze_at)
            target=x.v.target_rolling(bars[j+1]['t'],h,x.c)
            q=x.wc.path_label(bars[j+1:j+h+2],target,ASSETS[0],freeze_at,
                x.wc.label_contract(.02,.02),x.c,x.w4)
            if q['status']!='HISTORICAL_REPLAY_UNVERIFIED':
                raise ValueError('MATURE_HISTORICAL_LABEL_REQUIRED')
            ys[j]=dict(i=j,h=h,start=target['start'],end=target['end'],first=q['first_touch_outcome'],
                endpoint_return=q['endpoint_return'], MFE_log=q['LONG']['MFE_log'],MAE_log=q['LONG']['MAE_log'],
                truth_available_at=q['label_available_at'],source_label_sha256=x.w2.digest(q),target_lead_hours=1)
            fh[j]=F[j]
        state=x.a.fit(fh,ys,i-1,h)
        ids=state['training_ids'] if state else []
        yield h,state,{str(j):fh[j] for j in ids},{str(j):ys[j] for j in ids}


def build(x, history, live, freeze_at, cutoff_at):
    freeze, cutoff = x.time(freeze_at), x.time(cutoff_at)
    if freeze > cutoff:
        raise ValueError('TRAINING_FREEZE_AFTER_CUTOFF')
    hist = admitted_pair(x, history, freeze, HIST)
    curr = admitted_pair(x, live, cutoff, LIVE)
    fixture = {ds['source']['data_class'] for ds in hist + curr}
    if len(fixture)!=1:
        raise ValueError('FIXTURE_REAL_MIX')
    begin, tail, head, anchor = [x.time(ds['records'][j]['event_time']) for ds,j in
        [(hist[0],0),(hist[0],-1),(curr[0],0),(curr[0],-1)]]
    if tail >= head:
        raise ValueError('SEGMENTS_OVERLAP')
    i = (anchor-begin)//HOUR
    if i > 50000:
        raise ValueError('SPARSE_AXIS_TOO_LONG')
    if len(curr[0]['records']) < 74:
        raise ValueError('CURRENT_WARMUP')
    clocks = {}
    for asset,ds in zip(('ETH','BTC'), curr):
        # admitted_pair has verified both original claims and the stored hash.
        # Give the frozen gate a one-row view with identical claim spelling;
        # the recorded dataset, original receipt and evidence remain untouched.
        row = ds['records'][-1]
        singleton = x.w2.finalize_dataset(ds['source'],[dict(row, available_at_claim=row['source_received_at_claim'])])
        _, c = x.visible_source(singleton,cutoff_at)  # unchanged strict live-anchor gate
        c.update(anchor_bar_time=x.iso(x.time(c['anchor_bar_time'])),
            visible_prefix_sha256=x.w2.digest(ds),dataset_id=ds['dataset_id'],
            gap_status='CONTIGUOUS_CURRENT_SEGMENT_ONLY',
            raw_response_evidence=[dict(raw_response_sha256=r['raw_response_sha256'],exchange_event_time=r['event_time'],
                system_received_at=r['source_received_at_claim'],ingested_at=r['ingested_at'],confirm=r['confirm'],
                usage='LOCAL_FORWARD_OBSERVATION' if r is ds['records'][-1] else 'CURRENT_FEATURE_CONTEXT_ONLY') for r in ds['records']])
        clocks[asset] = c
    # The observer emits UTC milliseconds (e.g. .123Z), whereas the frozen
    # W2 adapter canonicalizes the exact same instant as .123000Z.  The
    # frozen dual-clock assertion compares issued_at STRING identity, so
    # normalize before creating the feature clock.  Do not move the cutoff,
    # grant an extra freshness interval, or change any receipt/event clock.
    canonical_cutoff = x.iso(cutoff)
    f = feature(x,curr,len(curr[0]['records'])-1,canonical_cutoff)
    f.update(system_received_at=max((c['system_received_at'] for c in clocks.values()),key=x.time),
        clock_slot_basis='CURRENT_ANCHOR_RECEIPT')
    role_proof = dict(history=HIST, anchor=LIVE, score_only=TRUTH,
        history_ids=[ds['dataset_id'] for ds in hist], current_ids=[ds['dataset_id'] for ds in curr],
        freeze_at=freeze_at, history_end=x.iso(tail), current_start=x.iso(head),
        omitted_hours=(head-tail)//HOUR-1, current_context='PAST_BARS_KNOWN_BY_CUTOFF_NOT_TIMELY_LIVE',
        PIT_VALID=0)
    bundles=[]
    for h,state,training_features,training_labels in fit_history(x,hist,freeze_at,cutoff_at,anchor):
        bundle=dict(version=x.VERSION,h=h,anchor_i=i,dataset_start=x.iso(begin),barrier=.02,feature=f,
            training_features=training_features,training_labels=training_labels,
            state=state,clocks=clocks,source_class='SYNTHETIC_ONLY' if fixture=={'TEST_FIXTURE'} else 'RESEARCH_IMPORT_UNVERIFIED',
            parent_model_sha256=x.b.PINS['w7a/candidate/aegis_w7a.py'],model_b_sha256=x.sha(Path(x.b.__file__).read_bytes()),
            plan_sha256=x.sha(x.b.dump(x.b.PLAN)),role_contract=role_proof,
            training_target='FEATURE_J_TO_FUTURE_WINDOW_J_PLUS_1_THROUGH_J_PLUS_1_PLUS_H',**x.SAFETY)
        bundle=copy.deepcopy(bundle)
        bundle['bundle_sha256']=x.w2.digest(bundle)
        bundles.append(bundle)
    return bundles


def truth_score(x,d01,obs,forecast,ds,raw_dir,at):
    if forecast['mode']!='RESEARCH_FORWARD_UNVERIFIED' or forecast['bridge_bundle'].get('role_contract',{}).get('score_only')!=TRUTH:
        raise ValueError('DATA02_FORWARD_VINTAGE_REQUIRED')
    if x.time(at)<x.time(forecast['target']['end']):
        raise ValueError('TRUTH_NOT_NATURALLY_MATURE')
    start,end=map(x.time,(forecast['target']['start'],forecast['target']['end']))
    rows=[r for r in ds['records'] if start<=x.time(r['event_time'])<=end]
    if not rows or any(x.time(r['source_received_at_claim'])<=x.time(forecast['issued_at']) for r in rows):
        raise ValueError('TRUTH_RECEIPT_NOT_AFTER_ISSUE')
    score=d01.candidate_score(forecast,ds,at,x,raw_import_dir=raw_dir,observer=obs)
    score.pop('candidate_score_id')
    score['data_role']=TRUTH
    score['candidate_score_id']='CS_'+x.w2.digest(score)
    return score
