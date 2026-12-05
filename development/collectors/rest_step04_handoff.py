"""Read the completed REST candle batch through the frozen Step04 gate."""
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
import zoneinfo


REPO = Path(__file__).resolve().parents[2]
ZONE_ROOT = Path(__file__).resolve().with_name('rest_timezone')
MARKET_ZONE = 'America/New_York'
MARKET_ZONE_SHA256 = 'd7f2206b3a45989fc9ad63d558922532fa7352280d5f87176bf1db79cb1d1fa9'
sys.path.insert(0, str(REPO))

from development.regime import step04_adapter as step04


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def ensure_market_timezone():
    """Use the installed IANA database or the pinned local Windows fallback."""
    try:
        zoneinfo.ZoneInfo(MARKET_ZONE)
    except zoneinfo.ZoneInfoNotFoundError:
        source = ZONE_ROOT/MARKET_ZONE
        require(sha256(source.read_bytes()).hexdigest()==MARKET_ZONE_SHA256,
                'STEP04_TIMEZONE_DATA_HASH_MISMATCH')
        zoneinfo.reset_tzpath((str(ZONE_ROOT), *zoneinfo.TZPATH))
        zoneinfo.ZoneInfo(MARKET_ZONE)


def approved_bar_receipts(db, cutoff, receipts, request_root):
    by_approval = {row['approval_record']:row for row in receipts
                   if row['kind']=='BARS' and 'raw_sha256' in row}
    pins = {}
    with db.read() as reader:
        raw_bars = reader.execute("""SELECT receipt_key, source_type, http_status, request_json,
                        system_received_at, sha256, body FROM raw_payloads
                        WHERE source='OKX' AND system_received_at<=?""", (cutoff,))
        for row in raw_bars:
            request = json.loads(row['request_json'])
            if request.get('kind')!='BARS' or request.get('error') is not None:
                continue
            receipt = by_approval.get(request.get('approval_record'))
            require(receipt is not None, 'STEP04_CAPTURE_RECEIPT_REQUIRED')
            require(row['source_type']==step04.crypto.REAL and row['http_status']==receipt['http_status']==200
                    and receipt['send_confirmed'] is True and receipt['okx_code']=='0'
                    and receipt['transport_error'] is None, 'STEP04_CAPTURE_SOURCE_MISMATCH')
            require(row['system_received_at']==receipt['received_at']
                    and request['host']==receipt['host']==step04.crypto.HOST
                    and request['path']==receipt['target']
                    and request.get('ingest_role','DIRECT')==receipt.get('ingest_role','DIRECT'),
                    'STEP04_CAPTURE_REQUEST_MISMATCH')
            raw = (request_root/f"{receipt['sequence']:03d}"/'response.bin').read_bytes()
            require(raw==row['body'] and sha256(raw).hexdigest()==row['sha256']==receipt['raw_sha256'],
                    'STEP04_CAPTURE_SHA256_MISMATCH')
            pins[row['receipt_key']]=row['sha256']
    return pins


def evaluate_rest_bars(db, sidecar, asof, receipts, request_root, *, require_macro=True):
    """Bind captured bytes, evaluate the candle batch, and append an analysis state."""
    at = step04.bus.stamp(asof)
    try:
        ensure_market_timezone()
        pins = approved_bar_receipts(db, at, receipts, request_root)
        result = step04.evaluate_and_store(db, sidecar, at, pins, require_macro=require_macro)
    except (KeyError, ValueError, TypeError, OSError, sqlite3.Error) as exc:
        return dict(gate_status='BLOCKED', reason=str(exc), blocked_track=None,
                    features=None, asof_time=at, state_id=None, **step04.SAFETY)
    return dict(result, capture_bar_receipts_verified=len(pins))


def replay_closed_trial(run, destination):
    """Apply the same handoff to a sealed trial in an independent output directory."""
    from shutil import copyfile

    if destination.exists() or destination.is_symlink() or destination.is_junction():
        raise ValueError('STEP04_OUTPUT_ALREADY_EXISTS')
    require(not destination.is_relative_to(run), 'STEP04_OUTPUT_INSIDE_SEALED_TRIAL')
    result = json.loads((run/'result.json').read_bytes())
    manifest = {}
    for line in (run/'SHA256SUMS.txt').read_text().splitlines():
        pin, name = line.split('  ', 1)
        manifest[name] = pin
    require(result['wal_checkpoint']==dict(busy=0,log_frames=0,checkpointed_frames=0),
            'COMPLETED_WAL_CHECKPOINT_REQUIRED')
    for name in ('result.json','step02.sqlite'):
        require(sha256((run/name).read_bytes()).hexdigest()==manifest[name], 'SEALED_TRIAL_HASH_MISMATCH:'+name)
    destination.mkdir()
    source = run/'step02.sqlite'
    copy = destination/'step02-copy.sqlite'
    copyfile(source,copy)
    analysis = evaluate_rest_bars(step04.bus.Bus(copy),destination/'step04-states.sqlite',
                                  result['captured_as_of'],result['request_receipts'],run/'requests')
    require(sha256(source.read_bytes()).hexdigest()==manifest['step02.sqlite'],'SEALED_TRIAL_CHANGED')
    report = dict(run_id=result['run_id'],source_db_sha256=manifest['step02.sqlite'],new_public_gets=0,
                  scope='SEALED_TRIAL_AS_OF',step04=analysis)
    with (destination/'step04-result.json').open('x',encoding='utf-8',newline='\n') as out:
        json.dump(report,out,ensure_ascii=False,indent=2,allow_nan=False)
        out.write('\n')
    print(analysis['gate_status'],analysis.get('reason'),destination/'step04-result.json')
    return 2 if analysis['gate_status']=='BLOCKED' else 0


if __name__=='__main__':
    def deny_network(event, _):
        if event in ('socket.connect', 'socket.sendto', 'socket.getaddrinfo', 'socket.gethostbyname',
                     'socket.gethostbyaddr', 'socket.getnameinfo'):
            raise PermissionError('SEALED_STEP04_REPLAY_OFFLINE_ONLY')

    sys.addaudithook(deny_network)
    if len(sys.argv)!=3:
        raise SystemExit('Usage: python -B -X utf8 rest_step04_handoff.py SEALED_TRIAL NEW_OUTPUT_DIR')
    raise SystemExit(replay_closed_trial(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve()))
