"""Read-only audit preparation for independently pinned real REST evidence."""
from base64 import b64decode, b64encode
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

from .countertrend_inputs import QUARTER
from ..forecast import step05_offline as v2


SCHEMA = 'COUNTERTREND_REAL_OFFLINE_V1'
SOURCE = 'OKX_PUBLIC_REST_OBSERVED'
TRUTH = 'OBSERVED_RECEIPT_UNVERIFIED'
MAX_BYTES = 32*1024*1024
CADENCES = {'15m': QUARTER, '1m': timedelta(minutes=1)}
GATES = dict(v2.SAFETY, AUTH_STATE='AUTH_EXHAUSTED', NEW_GETS=0,
             STEP05_REAL_FORECAST='ABSTAIN', STEP06_REAL_ROUTE='WAIT')


def _read_bytes(path, expected_sha256):
    v2.require(v2.sha(expected_sha256), 'INDEPENDENT_PROVENANCE_PIN_REQUIRED')
    path = Path(path).absolute()
    v2.require(not str(path).startswith(('\\\\', '//')) and
               not any(p.is_symlink() or getattr(p, 'is_junction', lambda: False)() for p in (path, *path.parents)),
               'REAL_EVIDENCE_LOCAL_REGULAR_PATH_REQUIRED')
    v2.require(path.is_file(), 'REAL_EVIDENCE_FILE_MISSING')
    with path.open('rb') as stream:
        raw = stream.read(MAX_BYTES+1)
    v2.require(len(raw) <= MAX_BYTES and sha256(raw).hexdigest() == expected_sha256, 'REAL_EVIDENCE_HASH_MISMATCH')
    return raw


def _read(path, expected_sha256):
    return json.loads(_read_bytes(path, expected_sha256))


def step02_capture(descriptor):
    """Read an independently pinned native Step02 receipt and its original response bytes."""
    path = Path(descriptor['step02_receipt'])
    v2.require(path.is_absolute() and path.name == 'receipt.json', 'STEP02_RECEIPT_ABSOLUTE_PATH_REQUIRED')
    receipt_pin = descriptor['receipt_sha256']
    receipt = _read(path, receipt_pin)
    v2.require(receipt['method'] == 'GET' and receipt['kind'] == 'BARS' and receipt['send_confirmed'] is True
               and receipt['http_status'] == 200 and receipt['okx_code'] == '0',
               'STEP02_CAPTURE_NOT_CONFIRMED')
    query = {}
    for key, values in receipt['query'].items():
        v2.require(isinstance(values, list) and len(values) == 1, 'STEP02_CAPTURE_QUERY_AMBIGUOUS')
        query[key] = values[0]
    raw = _read_bytes(path.with_name('response.bin'), receipt['raw_sha256'])
    v2.require(len(raw) == receipt['bytes_received'] and receipt['period'] == query.get('bar'),
               'STEP02_CAPTURE_BODY_OR_PERIOD_MISMATCH')
    return dict(source=SOURCE, native_receipt_sha256=receipt_pin, query=query,
                instrument=receipt['instrument'], host=receipt['host'], path=receipt['path'],
                request_id=receipt['request_id'], sent_at=receipt['started_at'], received_at=receipt['received_at'],
                ingest_role=receipt['ingest_role'], http_status=receipt['http_status'],
                raw_body_b64=b64encode(raw).decode(), raw_body_sha256=receipt['raw_sha256'])


def _read_capture(receipt, instrument, available, bar='15m'):
    v2.require(bar in CADENCES, 'REAL_CADENCE_UNSUPPORTED')
    width = CADENCES[bar]
    v2.require(receipt['source'] == SOURCE and receipt['instrument'] == instrument
               and receipt['host'] == 'www.okx.com'
               and receipt['path'] in ('/api/v5/market/candles', '/api/v5/market/history-candles')
               and receipt['query'].get('instId') == instrument and receipt['query'].get('bar') == bar
               and receipt['http_status'] == 200 and bool(receipt['request_id']), 'REAL_CAPTURE_IDENTITY')
    sent, received = v2.stamp(receipt['sent_at']), v2.stamp(receipt['received_at'])
    v2.require(sent <= received <= available, 'REAL_CAPTURE_NOT_AVAILABLE_AT_CUTOFF')
    raw = b64decode(receipt['raw_body_b64'], validate=True)
    v2.require(sha256(raw).hexdigest() == receipt['raw_body_sha256'], 'REAL_CAPTURE_BODY_HASH_MISMATCH')
    payload = json.loads(raw)
    v2.require(payload.get('code') == '0' and isinstance(payload.get('data'), list), 'REAL_CAPTURE_NOT_OK')
    pin = v2.digest(receipt)
    for data in payload['data']:
        if data[8] != '1':
            continue
        opening = datetime.fromtimestamp(int(data[0])/1000, timezone.utc)
        closing = opening+width
        v2.require((opening.minute % (width//timedelta(minutes=1)), opening.second, opening.microsecond) == (0, 0, 0)
                   and closing <= received, 'REAL_CANDLE_CLOCK')
        o, h, lo, c = (v2.positive(float(value)) for value in data[1:5])
        volume = float(data[5])
        v2.require(lo <= min(o, c) <= max(o, c) <= h and isfinite(volume) and volume >= 0, 'REAL_CANDLE_OHLCV')
        yield dict(instrument=instrument, open_at=v2.iso(opening), close_at=v2.iso(closing),
                   received_at=v2.iso(received), open=o, high=h, low=lo, close=c, volume=volume,
                   receipt_sha256=pin, source_grade=SOURCE, capture_path=receipt['path'],
                   ingest_role=receipt.get('ingest_role'))


def _series(captures, instrument, available, bar='15m'):
    by_time = {}
    ids = set()
    for capture in captures:
        if 'step02_receipt' in capture:
            capture = step02_capture(capture)
        ident = capture['request_id']
        v2.require(ident not in ids, 'REAL_DUPLICATE_REQUEST_ID')
        ids.add(ident)
        for row in _read_capture(capture, instrument, available, bar):
            at = row['open_at']
            existing = by_time.get(at)
            identity = ('open', 'high', 'low', 'close', 'volume')
            v2.require(existing is None or all(existing[key] == row[key] for key in identity),
                       'REAL_CONFLICTING_CANDLE')
            if existing is None or row['received_at'] < existing['received_at']:
                by_time[at] = row
    return [by_time[at] for at in sorted(by_time)]


def _settlements(records, instrument, audited_at, origin_bars):
    completed, seen = set(), set()
    for row in records:
        vintage = dict(row['vintage'])
        pin = vintage.pop('vintage_sha256')
        horizon = vintage['horizon']
        v2.require(v2.digest(vintage) == pin and pin not in seen and horizon in v2.HORIZONS
                   and vintage['instrument'] == instrument and vintage['source_grade'] == SOURCE,
                   'REAL_VINTAGE_IDENTITY')
        issued, start, end, mature = map(v2.stamp, (vintage['issued_at'], vintage['target_start'],
                                                    vintage['target_end'], row['matured_at']))
        v2.require(issued <= start < end <= mature <= audited_at and end-start == v2.HORIZONS[horizon],
                   'REAL_NATURAL_MATURITY_UNPROVEN')
        reference = next((b for b in reversed(origin_bars) if b['close_at'] == vintage['reference_close_at']), None)
        v2.require(reference is not None and v2.stamp(reference['received_at']) <= issued
                   and issued-v2.stamp(reference['close_at']) < QUARTER
                   and reference['receipt_sha256'] == vintage['reference_receipt_sha256']
                   and reference['close'] == vintage['reference_price'], 'REAL_VINTAGE_REFERENCE_UNPROVEN')
        bars = _series(row['captures'], instrument, mature)
        window = [b for b in bars if start <= v2.stamp(b['open_at']) < end]
        contract = dict(vintage, vintage_id=pin, mode='RESEARCH_ONLY_RETROACTIVE', up_pct=.005, down_pct=.005)
        truth = v2.truth_payload(contract, window, v2.iso(mature), TRUTH)
        v2.require(truth['truth_bars_sha256'] == row['truth_bars_sha256'], 'REAL_NATURAL_TRUTH_HASH_MISMATCH')
        seen.add(pin)
        completed.add(horizon)
    return completed, len(seen)


def qualify(manifest_path, *, authority_sha256=None):
    """The expected pin must originate from an independent audit channel.

    This standalone adapter can verify a sealed local export for offline review.
    It never grants production PIT, issues a prediction, or rewrites evidence.
    """
    if authority_sha256 is None:
        return dict(status='BLOCKED', source_grade='REAL_UNQUALIFIED',
                    reasons=['INDEPENDENT_PROVENANCE_PIN_REQUIRED'], **GATES)
    try:
        manifest = _read(manifest_path, authority_sha256)
        instrument = manifest['instrument']
        v2.require(manifest['schema'] == SCHEMA and manifest['source'] == SOURCE
                   and instrument in v2.INSTRUMENTS, 'REAL_MANIFEST_IDENTITY')
        decision, audited = map(v2.stamp, [manifest['decision_as_of'], manifest['audited_at']])
        v2.require(decision <= audited, 'REAL_AUDIT_BEFORE_DECISION')
        prefix = _series(manifest['decision_captures'], instrument, decision)
        v2.require(len(prefix) >= 24*96, 'REAL_PIT_HISTORY_INSUFFICIENT')
        v2.require(all(a['close_at'] == b['open_at'] for a, b in zip(prefix, prefix[1:]))
                   and decision-v2.stamp(prefix[-1]['close_at']) < QUARTER, 'REAL_PIT_GAP_OR_STALE')
        horizons, count = _settlements(manifest['settlements'], instrument, audited, prefix)
        missing = sorted(set(v2.HORIZONS)-horizons)
        return dict(status='BLOCKED' if missing else 'OFFLINE_EVIDENCE_READY_FOR_AUDIT',
                    source_grade=SOURCE, instrument=instrument, prefix_bars=len(prefix),
                    natural_maturity_records=count, missing_horizons=missing,
                    reasons=['REAL_NATURAL_MATURITY_INCOMPLETE'] if missing else ['PRODUCTION_PIT_NOT_GRANTED'],
                    authority_sha256=authority_sha256, **GATES)
    except (KeyError, ValueError, TypeError, IndexError, OverflowError, OSError, AttributeError) as error:
        return dict(status='BLOCKED', source_grade='REAL_UNQUALIFIED',
                    reasons=[str(error) if type(error) is ValueError else 'MALFORMED_OR_UNREADABLE_REAL_EVIDENCE'],
                    **GATES)
