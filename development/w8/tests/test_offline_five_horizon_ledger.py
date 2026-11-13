"""W8 independent integration: five synthetic horizons, immutable ledger, no live claims.

AEGIS_W8_ROOT points to the genuine W8_ONECLICK root, with 20261113.3
roles.py applied and original pinned dependencies. No market requests, no keys.
"""
import copy
import hashlib
import importlib.util
import os
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

ROOT=Path(os.environ["AEGIS_W8_ROOT"]).resolve()
CANDIDATE=Path(__file__).resolve().parents[1]/"candidate"/"roles.py"
PARENT_SHA="9dfa4b1d53eced63dbef9b2118f4af980179d313492717942a1b0babfe17474b"
CANDIDATE_SHA="35f841bf64942974a4af8bbca21d0018b308619e7b12b63254bc33ec9fa531e1"
assert hashlib.sha256((ROOT/"W8_DATA_02"/"roles.py").read_bytes()).hexdigest()==PARENT_SHA, "BAD_PARENT"
assert hashlib.sha256(CANDIDATE.read_bytes()).hexdigest()==CANDIDATE_SHA, "BAD_CANDIDATE"
sys.path[:0]=[str(ROOT/"W8_DATA_02"),str(ROOT/"W8_BRIDGE_01_RELEASE"/"candidate")]
import local
from run_w8_bridge import fixture

d01,x,observer=local.dependencies(ROOT/"W8_DATA_01",ROOT/"W8_BRIDGE_01_RELEASE"/"candidate")
spec=importlib.util.spec_from_file_location("w8_dev_test_candidate",CANDIDATE)
roles=importlib.util.module_from_spec(spec)
spec.loader.exec_module(roles)
assert x.verify_frozen()==31

source=fixture(1850)[:2]
anchor=x.time(source[0]["records"][-1]["event_time"])
cut=x.iso(anchor+timedelta(seconds=20))
freeze=x.iso(x.time(cut)-timedelta(seconds=1))
def segregate(lo,hi,historical):
    result=[]
    for ds in source:
        records=copy.deepcopy(ds["records"][lo:hi])
        for row in records:
            row.update(ingested_at=freeze,source_received_at_claim=freeze,available_at_claim=freeze)
            if historical:
                row.update(source_received_at_claim=None,available_at_claim=row["event_time"],
                           availability_basis="ASSUMED_AT_CLOSE")
        result.append(x.w2.finalize_dataset(ds["source"],records))
    return result

hist=segregate(0,1728,True)
live=segregate(1776,None,False)
start=time.monotonic()
bundles=roles.build(x,hist,live,freeze,cut)
elapsed=round(time.monotonic()-start,3)
assert sorted(b["h"] for b in bundles)==sorted(x.HORIZONS)
print("ALL_FIVE_BUNDLES",sorted(x.HORIZONS),"BUILD_SECONDS",elapsed,flush=True)

with tempfile.TemporaryDirectory() as temp:
    ledger=x.W8VintageLedger(Path(temp)/"synthetic_only.sqlite",x.c,create=True)
    ids=[]
    try:
        for bundle in bundles:
            p=x.make_forecast(bundle,"B_ETH_BTC",mode="SYNTHETIC_REPLAY")
            assert p["mode"]=="SYNTHETIC_REPLAY"
            assert p["report"]["prediction"]["status"] in (
                "UNCALIBRATED_FORWARD_RESEARCH_ESTIMATE","INSUFFICIENT_EVIDENCE")
            assert x.time(p["issued_at"])<x.time(p["target"]["start"])<x.time(p["target"]["end"])
            assert x.time(p["target"]["end"])-x.time(p["target"]["start"])==timedelta(hours=bundle["h"])
            ident=ledger.append_forecast(p)
            ids.append(ident)
            print("SYNTHETIC_HORIZON",bundle["h"],p["report"]["prediction"]["status"],flush=True)
        records=ledger.forecasts()
        assert len(records)==len(set(ids))==5
        assert {p["vintage_id"] for p in records}==set(ids)
        for p in records:
            rebuilt=x.make_forecast(p["bridge_bundle"],"B_ETH_BTC",mode="SYNTHETIC_REPLAY")
            assert rebuilt==p
        try:
            x.make_forecast(bundles[0],"B_ETH_BTC",mode="RESEARCH_FORWARD_UNVERIFIED")
            raise AssertionError("SYNTHETIC_FORWARD_PROMOTION_ACCEPTED")
        except ValueError as exc:
            assert "NO_SYNTHETIC_FORWARD_PROMOTION" in str(exc)
    finally:
        ledger.close()
print("PASS: FIVE_SYNTHETIC_VINTAGES_LEDGER_AND_READBACK; REAL_VINTAGE=0; REAL_SCORE=0",flush=True)
