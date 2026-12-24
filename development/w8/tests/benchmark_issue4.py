"""Full frozen archive scale with a synthetic current segment; never publishes."""
import argparse,cProfile,importlib.util,json,pstats,resource,time
from datetime import timedelta
from pathlib import Path
a=argparse.ArgumentParser()
for k in ('archive','out'):a.add_argument(k,type=Path)
args=a.parse_args()
entry=Path(__file__).resolve().parents[1]/'live/run_candidate.py'
spec=importlib.util.spec_from_file_location('entry',entry)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
args.out.mkdir()
d,x,obs,roles,pins=m.runtime(args.archive,args.out/'runtime')
archive=x.b.data()[:2]
assert [len(i['records']) for i in archive]==[4383,4383]
from run_w8_bridge import fixture
pair=[]
anchor=x.time('2026-11-14T00:00:00Z')
cut=x.iso(anchor+timedelta(seconds=20))
for ds in fixture(199)[:2]:
    rows=ds['records'][-99:]
    for idx,r in enumerate(rows):
        t=anchor-timedelta(hours=98-idx)
        received=x.iso(anchor+timedelta(seconds=5))
        r.update(event_time=x.iso(t),open_time=x.iso(t-timedelta(hours=1)),ingested_at=received,
                 source_received_at_claim=received,available_at_claim=received)
    pair.append(x.w2.finalize_dataset(ds['source']|{'data_class':'RESEARCH_IMPORT_UNVERIFIED',
                'source_ref':'SIMULATED_NEW_CLOCK_NOT_MARKET_DATA','version':'ISSUE4_SIMULATION_ONLY'},rows))
m.verify_current(pair,cut,x,roles)
print('SIMULATED_NEW_CLOCK_NOT_MARKET_DATA',[(ds['dataset_id'],len(ds['records'])) for ds in archive],flush=True)
start=time.monotonic()
prof=cProfile.Profile()
# Avoid profiler overhead in the primary SLA measurement; profile only when requested separately.
import os
if os.environ.get('W8_PROFILE'): prof.enable()
mark=time.monotonic()
bundles=roles.build(x,archive,pair,cut,cut)
fit=time.monotonic()-mark
print('BUILD_SECONDS',fit,flush=True)
rows=[]
for b in bundles:
    tick=time.monotonic()
    pred=x.prediction(b,'B_ETH_BTC')
    predict_seconds=time.monotonic()-tick
    simulated_elapsed=20+time.monotonic()-start
    issue=x.iso(anchor+timedelta(seconds=simulated_elapsed))
    tick=time.monotonic()
    f=x.finalize_issue_clock(b,issue)
    rows.append(dict(h=b['h'],predict_seconds=predict_seconds,finalize_seconds=time.monotonic()-tick,
             simulated_issue=issue,training_count=len(b['training_labels']),status=pred['status'],
             reason=pred.get('reason'),bundle_sha256=b['bundle_sha256'],prediction_sha256=x.w2.digest(pred),
             training_ids_sha256=x.w2.digest(sorted(map(int,b['training_labels']))),
             state_sha256=x.w2.digest(b['state']),evidence_sha256=x.w2.digest(b['clocks'])))
    print(rows[-1],flush=True)
prof.disable()
if os.environ.get('W8_PROFILE'):pstats.Stats(prof).sort_stats('cumulative').print_stats(30)
elapsed=time.monotonic()-start
ru=resource.getrusage(resource.RUSAGE_SELF)
m.put(args.out/'benchmark.json',dict(mode='SIMULATED_NEW_CLOCK_NOT_MARKET_DATA',wall=elapsed,build=fit,
      user_cpu=ru.ru_utime,system_cpu=ru.ru_stime,rss_kib=ru.ru_maxrss,remaining_anchor=580-elapsed,
      finalize_batch_wall=elapsed-fit,actual_vintage_count=0,identity=pins,horizons=rows))
