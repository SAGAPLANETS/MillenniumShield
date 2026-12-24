"""Stage local Step02 packets for independent review by countertrend_shadow."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from ..collectors import rest_candidate_tracks as tracks, rest_live_permit as permits
from ..collectors import crypto_collector as crypto


PACKET = 'COUNTERTREND_SHADOW_EVIDENCE_V1'
FORWARD = 'REAL_PROSPECTIVE_SHADOW'
HISTORICAL = 'HISTORICAL_RESEARCH_ONLY'
HORIZONS = ('1H','3H','6H','12H','24H','3D','7D','10D','20D')
PROFILES = ('ALIGNED_15M_V2','IMMEDIATE_EXACT')


def _json(path):
    with path.open('rb') as stream:
        raw = stream.read(32*1024*1024+1)
    permits.need(len(raw)<=32*1024*1024, 'SHADOW_INPUT_TOO_LARGE')
    return json.loads(raw), sha256(raw).hexdigest()


def _read_ref(path):
    path = Path(path).absolute()
    permits.need(not str(path).startswith(('\\\\','//')) and
                 not any(p.is_symlink() or p.is_junction() for p in (path,*path.parents)),
                 'SHADOW_EXPORT_LOCAL_PATH_REQUIRED')
    return path


def _stamp(text):
    return permits.utc(text.replace('Z','+00:00'))


def _captures(runs, cutoff):
    for run in runs:
        permits.identity(run)
        directory = _read_ref(permits.RUNS/run/'requests')
        permits.need(directory.is_dir(), 'SEALED_RUN_REQUESTS_NOT_FOUND')
        for entry in sorted(directory.glob('*/receipt.json')):
            source = _read_ref(entry)
            receipt, pin = _json(source)
            if (receipt.get('run_id')!=run or receipt.get('method')!='GET'
                    or receipt.get('host')!=permits.HOST or receipt.get('send_confirmed') is not True
                    or receipt.get('http_status')!=200 or receipt.get('transport_error') is not None
                    or receipt.get('okx_code')!='0' or not receipt.get('received_at')):
                continue
            observed = _stamp(receipt['received_at'])
            if observed>cutoff:
                continue
            target = urlsplit(receipt['target'])
            if target.scheme or target.netloc or target.fragment:
                continue
            if target.path!=receipt['path'] or parse_qs(target.query)!=receipt['query']:
                continue
            body_path = _read_ref(source.with_name('response.bin'))
            permits.need(body_path.stat().st_size==receipt['bytes_received']<=crypto.CAP,
                         'SHADOW_EXPORT_ORIGINAL_BODY_SIZE')
            body = body_path.read_bytes()
            permits.need(len(body)==receipt['bytes_received'] and sha256(body).hexdigest()==receipt['raw_sha256'],
                         'SHADOW_EXPORT_ORIGINAL_BODY_MISMATCH')
            yield receipt, body, dict(step02_receipt=str(source), receipt_sha256=pin)


def _derivative(receipt, raw):
    try:
        rows,_ = crypto.decode(raw,receipt['kind'],receipt['instrument'],None,_stamp(receipt['received_at']))
        (_,observed,item), = rows
    except (ValueError, KeyError, TypeError, OverflowError):
        return None
    return dict(kind='OI' if receipt['kind']=='OI' else 'FUNDING', instrument=receipt['instrument'],
                observed_at=observed, received_at=receipt['received_at'], provider='OKX',
                acquisition=FORWARD, source_receipt_sha256=receipt['raw_sha256'], value=float(item['value']))


def export(runs, instrument, role, as_of, *, bar='15m', vintage=None, historical=False, issued_after=None):
    cutoff = _stamp(as_of)
    permits.need(cutoff<=datetime.now(timezone.utc) and instrument in permits.ASSETS, 'SHADOW_EXPORT_CLOCK_OR_INSTRUMENT')
    permits.need(role in ('DECISION','TRUTH') and bar in ('1m','15m') and (not historical or role=='DECISION'),
                 'SHADOW_EXPORT_CONTRACT')
    acquisition = HISTORICAL if historical else FORWARD
    own, minute, peer, aux = [],[],[],[]
    for receipt, raw, descriptor in _captures(runs,cutoff):
        assigned = receipt['instrument']
        kind = receipt['kind']
        if assigned not in permits.ASSETS:
            continue
        if role=='DECISION' and not historical and assigned==instrument and kind in ('OI','PREDICTED_FUNDING') and receipt['ingest_role']=='DIRECT':
            item = _derivative(receipt,raw)
            if item:
                aux.append(item)
        if kind!='BARS' or receipt['period'] not in ('1m','15m'):
            continue
        if not historical and receipt['ingest_role']==tracks.MINUTE_HISTORY_ROLE:
            continue
        if role=='TRUTH':
            if (assigned==instrument and receipt['period']==bar and receipt['ingest_role']=='DIRECT'
                    and (issued_after is None or _stamp(receipt['received_at'])>issued_after)):
                own.append(descriptor)
        elif assigned==instrument:
            (minute if receipt['period']=='1m' else own).append(descriptor)
        elif receipt['period']=='15m':
            peer.append(descriptor)
    permits.need(bool(own), 'SHADOW_EXPORT_REQUIRED_RAIL_NOT_CAPTURED')
    packet = dict(schema=PACKET, role=role, instrument=instrument, acquisition=acquisition,
                  as_of=cutoff.isoformat(), captures=own)
    if role=='TRUTH':
        permits.need(isinstance(vintage,str) and len(vintage)==64 and all(ch in '0123456789abcdef' for ch in vintage),
                     'SHADOW_EXPORT_VINTAGE_SHA_REQUIRED')
        packet['vintage_sha256'] = vintage
    else:
        packet.update(one_minute_captures=minute,peer_15m_captures=peer,auxiliary=aux)
    return packet


def vintage_scope(path, independent_sha, cutoff, instrument, bar):
    """Stage proposed truth only after this independently pinned horizon ends."""
    vintage, observed = _json(_read_ref(path))
    permits.need(independent_sha is not None and observed==independent_sha,'INDEPENDENT_VINTAGE_PIN_MISMATCH')
    window = vintage['window']
    permits.need(vintage['schema']=='COUNTERTREND_SHADOW_VINTAGE_V1' and vintage['mode']==FORWARD
                 and vintage['status']=='SHADOW_ISSUED' and vintage['decision']['instrument']==instrument
                 and window['horizon'] in HORIZONS and window['truth_bar']==bar,'SHADOW_VINTAGE_SCOPE')
    issued, start, end = (_stamp(window[key]) for key in ('issued_at','target_start','target_end'))
    permits.need(issued<=start<end<=cutoff,'SHADOW_HORIZON_NOT_NATURALLY_MATURE')
    return vintage['vintage_sha256'], issued


def training(instrument, horizon, profile, bar, pairs):
    permits.need(instrument in permits.ASSETS and horizon in HORIZONS and profile in PROFILES
                 and bar in ('1m','15m') and (profile!='ALIGNED_15M_V2' or bar=='15m') and pairs,
                 'SHADOW_TRAINING_EXPORT_CONTRACT')
    examples = []
    for decision_path, decision_pin, truth_path, truth_pin in pairs:
        decision, truth = _json(_read_ref(decision_path)), _json(_read_ref(truth_path))
        permits.need(decision[1]==decision_pin and truth[1]==truth_pin, 'INDEPENDENT_PAIR_PIN_MISMATCH')
        for expected, (data, _) in zip(('DECISION','TRUTH'),(decision,truth),strict=True):
            permits.need(data['schema']==PACKET and data['role']==expected
                         and data['instrument']==instrument and data['acquisition']==FORWARD,
                         'SHADOW_TRAINING_EXPORT_ACQUISITION')
        permits.need(_stamp(truth[0]['as_of'])>_stamp(decision[0]['as_of']), 'SHADOW_PAIR_TIME_ORDER')
        examples.append(dict(decision=decision[0],truth=truth[0], source_pins=[decision_pin,truth_pin]))
    return dict(schema=PACKET,role='TRAINING',instrument=instrument,acquisition=FORWARD,
                horizon=horizon,profile=profile,truth_bar=bar,examples=examples)


def publish(path, packet):
    path = _read_ref(path)
    raw = (json.dumps(packet,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(',',':'))+'\n').encode()
    with TemporaryDirectory(dir=path.parent) as folder:
        stage = Path(folder)/'sealed-packet'
        stage.write_bytes(raw)
        stage.rename(path)  # Windows requires an unused destination.
    return dict(status='PROPOSED_FOR_INDEPENDENT_REVIEW', role=packet['role'], path=str(path),
                proposed_sha256=sha256(raw).hexdigest(), authority_sha256=None, PIT_VALID=0, NEW_GETS=0)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('role',choices=('DECISION','TRUTH','TRAINING'))
    cli.add_argument('--instrument',choices=permits.ASSETS,required=True)
    cli.add_argument('--run',action='append',default=[])
    cli.add_argument('--as-of')
    cli.add_argument('--bar',choices=('1m','15m'),default='15m')
    cli.add_argument('--vintage')
    cli.add_argument('--vintage-file',type=Path)
    cli.add_argument('--vintage-file-pin')
    cli.add_argument('--historical',action='store_true')
    cli.add_argument('--pair',nargs=4,action='append',default=[])
    cli.add_argument('--horizon',choices=HORIZONS,default='1H')
    cli.add_argument('--profile',choices=PROFILES,default=PROFILES[0])
    cli.add_argument('--output',type=Path,required=True)
    args = cli.parse_args()
    try:
        if args.role=='TRAINING':
            result = training(args.instrument,args.horizon,args.profile,args.bar,args.pair)
        else:
            permits.need(args.run and (args.as_of or not args.historical), 'SHADOW_EXPORT_RUN_AND_CUTOFF_REQUIRED')
            cutoff = _stamp(args.as_of) if args.as_of else datetime.now(timezone.utc)
            vintage, issued_after = args.vintage, None
            if args.vintage_file or args.vintage_file_pin:
                permits.need(args.role=='TRUTH' and args.vintage_file and args.vintage_file_pin and not args.vintage,
                             'SHADOW_REQUIRES_ONE_VINTAGE_REFERENCE')
                vintage, issued_after = vintage_scope(args.vintage_file,args.vintage_file_pin,cutoff,args.instrument,args.bar)
            result = export(args.run,args.instrument,args.role,cutoff.isoformat(),bar=args.bar,
                            vintage=vintage,historical=args.historical,issued_after=issued_after)
        print(json.dumps(publish(args.output,result),ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        print(json.dumps(dict(status='BLOCKED',reason=str(exc),PIT_VALID=0,NEW_GETS=0),ensure_ascii=False))
        return 2
    return 0


if __name__=='__main__':
    raise SystemExit(main())
