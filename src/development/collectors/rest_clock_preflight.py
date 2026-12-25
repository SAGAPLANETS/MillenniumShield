"""Read-only Windows time qualification for a sustained public REST launch."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
from statistics import median
import subprocess
from uuid import uuid4


PEERS = ('time.cloudflare.com','time.nist.gov')
OFFSET = re.compile(r'([+-][0-9]+[.,][0-9]+)s\s*$', re.MULTILINE)
PLACEHOLDER = re.compile(r'\b198\.(?:18|19)\.')
DEFAULT_TTL_SECONDS = 1800
DEFAULT_RTT_ASYMMETRY_FLOOR_SECONDS = 0.010
DEFAULT_DRIFT_PPM_BUDGET = 50.0


def compute_uncertainty_budget(
    peers,
    *,
    elapsed_since_preflight_seconds=0.0,
    capture_bracket_seconds=0.0,
    rtt_asymmetry_floor_seconds=DEFAULT_RTT_ASYMMETRY_FLOOR_SECONDS,
    drift_ppm=DEFAULT_DRIFT_PPM_BUDGET,
):
    if len(peers) != 2:
        return None
    max_offset = max(abs(float(item['median_seconds'])) for item in peers.values())
    max_spread = max(float(item['spread_seconds']) for item in peers.values())
    drift = max(0.0, float(drift_ppm)) * 1e-6 * max(0.0, float(elapsed_since_preflight_seconds))
    return (
        max_offset
        + max_spread / 2.0
        + max(0.0, float(rtt_asymmetry_floor_seconds))
        + drift
        + max(0.0, float(capture_bracket_seconds)) / 2.0
    )


def assess(results):
    peers = {}
    for peer in PEERS:
        result = results[peer]
        values = [float(value.replace(',','.')) for value in OFFSET.findall(result['stdout'])]
        if result['exit_code']!=0 or not 3<=len(values)<=5 or PLACEHOLDER.search(result['stdout']):
            continue
        spread = max(values)-min(values)
        if spread<=.100:
            peers[peer] = dict(sample_count=len(values), median_seconds=median(values), spread_seconds=spread)
    if len(peers)!=2:
        status = 'CLOCK_REFERENCE_QUORUM_UNAVAILABLE_OR_UNQUALIFIED'
    elif abs(peers[PEERS[0]]['median_seconds']-peers[PEERS[1]]['median_seconds'])>.050:
        status = 'CLOCK_REFERENCES_DISAGREE'
    elif any(abs(item['median_seconds'])>.250 for item in peers.values()):
        status = 'CLOCK_OFFSET_EXCEEDS_250MS'
    else:
        status = 'CLOCK_REFERENCE_QUORUM_OK'
    return status, peers


def measure(root, grant_id, *, instance_id=None, clock_epoch=1, ttl_seconds=DEFAULT_TTL_SECONDS):
    """Measure with two approved time references, without invoking resync."""
    w32tm = Path(os.environ['SystemRoot'])/'System32'/'w32tm.exe'
    results = {}
    for peer in PEERS:
        at = datetime.now(timezone.utc).isoformat()
        try:
            result = subprocess.run(
                [str(w32tm),'/stripchart',f'/computer:{peer}','/dataonly','/samples:5','/period:1'],
                capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
            results[peer] = dict(at=at, exit_code=result.returncode,
                stdout=result.stdout.decode('utf-8','backslashreplace'), stderr=result.stderr.decode('utf-8','backslashreplace'))
        except (OSError, subprocess.TimeoutExpired) as exc:
            results[peer] = dict(at=at, exit_code=None, stdout='', stderr=str(exc))
    status, peers = assess(results)
    at_dt = datetime.now(timezone.utc)
    expires_dt = at_dt + timedelta(seconds=ttl_seconds)
    uncertainty = compute_uncertainty_budget(peers) if status == 'CLOCK_REFERENCE_QUORUM_OK' else None
    root.mkdir(parents=True,exist_ok=True)
    path = root/f'{grant_id}-{uuid4().hex}.json'
    with path.open('x',encoding='utf-8') as stream:
        json.dump(dict(grant_id=grant_id,instance_id=instance_id,clock_epoch=clock_epoch,
                       status=status,peers=peers,results=results,
                       at_utc=at_dt.isoformat(),expires_at_utc=expires_dt.isoformat(),
                       ttl_seconds=ttl_seconds,
                       rtt_asymmetry_floor_seconds=DEFAULT_RTT_ASYMMETRY_FLOOR_SECONDS,
                       drift_ppm_budget=DEFAULT_DRIFT_PPM_BUDGET,
                       uncertainty_seconds=uncertainty,
                       changed_system_clock=False,NEW_GETS=0),stream,indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    return status, path
