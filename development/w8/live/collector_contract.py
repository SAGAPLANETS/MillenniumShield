"""Offline executable contract around the frozen two-GET collector.

Plans and validates evidence. Does not authorize, dispatch, or attest its origin.
Actual capture remains with the separately approved execution service.
"""
import argparse,importlib.util,json,sys,time
from pathlib import Path
p=Path(__file__).with_name('run_candidate.py')
spec=importlib.util.spec_from_file_location('w8_entry',p)
entry=importlib.util.module_from_spec(spec);spec.loader.exec_module(entry)

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode',choices=['plan','verify-synthetic'])
    cli.add_argument('--archive',type=Path,required=True)
    cli.add_argument('--out',type=Path,required=True)
    args=cli.parse_args()
    out=args.out.absolute()
    entry.need(not any(p.is_symlink() for p in (out,*out.parents)),'OUTPUT_SYMLINK')
    out.mkdir(exist_ok=False)
    d,x,obs,roles,identity=entry.runtime(args.archive,out/'runtime')
    items=[p for p in obs.parent.plan() if p['type']=='TRADE']
    entry.need(len(items)==2 and {p['instrument'] for p in items}==set(roles.ASSETS),
               'FROZEN_TRADE_PLAN_CHANGED')
    result=dict(mode=args.mode, approved=False, actual_gets=0, actual_body_bytes=0,
         endpoint_access='NETWORK_ACCESS_UNVERIFIED', probe='NO_PROBE_PERFORMED',
         collector='UNVERIFIED_OR_NOT_AUTHORIZED', real_admission=entry.trust.REAL_ADMISSION,
         endpoints=items, max_gets=2, max_body_bytes=2*obs.parent.MAX_RESPONSE_BYTES,
         body_budget_basis='RESPONSE_BODY_ONLY_NOT_WIRE', redirects=False, retries=0, credentials=False,
         required_evidence=['authorized_scope','executor_identity','START','ATTEMPT','original_TLS_evidence',
             'HTTP_status_and_headers','response.bin','receipt.json','MANIFEST','independent_signed_review'],
         frozen_windows_reader_sha256=entry.sha(Path(roles.__file__).with_name('local.py')),identity=identity)
    if args.mode=='verify-synthetic':
        source=entry.HERE.parent/'evidence/work_20261114/synthetic/current_capture'
        tick=time.monotonic()
        pair,audit=entry.checked_input(source,out/'normalized',d,x,obs,ingested=entry.DRILL_RECEIPT,synthetic=True)
        entry.verify_current(pair,entry.DRILL_RECEIPT,x,roles)
        result.update(rows=[len(ds['records']) for ds in pair], test='SYNTHETIC_MAPPING_ONLY',
                      manifest_sha256=audit['manifest_sha256'], mapping_seconds=time.monotonic()-tick)
    entry.put(out/'CONTRACT.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='identity'}))

if __name__=='__main__':
    sys.exit(main())
