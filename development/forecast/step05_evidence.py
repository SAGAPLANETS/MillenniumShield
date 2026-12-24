"""Step05 phase 2 read-only evidence verification (no PIT certification).

The review root digest is an operator-provisioned trust anchor, never taken
from a forecast request. Pin distribution and reviewer identity are external
to this module. A verified retrospective record is not historical PIT.
"""
import hashlib
import json
import sqlite3
from datetime import timedelta

from . import step05_offline as offline
from ..regime import step04_adapter as regime

VERSION = 'STEP05_REVIEW_V1'
HOUR = timedelta(hours=1)


def _require(ok, reason):
    offline.require(ok, reason)


def _read_pinned(blob, expected):
    _require(type(blob) is bytes and offline.sha(expected) and
             hashlib.sha256(blob).hexdigest() == expected, 'REVIEW_BYTES_NOT_PINNED')
    _require(len(blob) <= 8 * 1024 * 1024, 'EVIDENCE_TOO_LARGE')

    def unique(pairs):
        obj = dict(pairs)
        _require(len(obj) == len(pairs), 'DUPLICATE_EVIDENCE_KEY')
        return obj
    obj = json.loads(blob, object_pairs_hook=unique)
    _require(isinstance(obj, dict), 'EVIDENCE_OBJECT_REQUIRED')
    return obj


def _truth_page(reader, pins, key, inst, available, cache):
    hits = reader.execute("""SELECT id AS raw_id, receipt_key, sha256, body, source,
               source_type AS raw_type, source_type, http_status, request_json,
               system_received_at, system_received_at AS receipt_time,
               system_received_at AS event_time, NULL AS first_published_at
           FROM raw_payloads WHERE receipt_key=? AND system_received_at<=?""",
                          (key, regime.bus.stamp(offline.iso(available))))
    _require(len(hits) == 1 and hits[0]['raw_type'] == regime.crypto.REAL,
             'CALIBRATION_REAL_RECEIPT_NOT_VISIBLE')
    row = hits[0]
    _require(json.loads(row['request_json']).get('ingest_role', 'DIRECT') == 'DIRECT',
             'CALIBRATION_HISTORICAL_IMPORT')
    return regime._approved_bars_page(row, pins, inst, '1H', cache)


def _sample(reader, pins, spec, sample, cutoff, cache):
    issued, start, end, mature = (offline.stamp(sample[k]) for k in
                                   ('issued_at', 'start', 'end', 'matured_at'))
    _require(issued < start < end <= mature <= cutoff and
             end - start == offline.HORIZONS[spec['horizon']] and
             not (start.minute or start.second or start.microsecond),
             'CALIBRATION_SAMPLE_CLOCK')
    feature_key, truth_keys = sample['feature_receipt'], sample['truth_receipts']
    _require(isinstance(truth_keys, list) and truth_keys and
             all(isinstance(k, str) for k in truth_keys) and
             len(set(truth_keys)) == len(truth_keys) and feature_key not in truth_keys,
             'CALIBRATION_RECEIPT_ROLES')
    feature = _truth_page(reader, pins, feature_key, spec['instrument'], issued, cache)
    _require(any(offline.stamp(event) <= issued for event, _ in feature.values()),
             'CALIBRATION_FEATURE_NOT_VISIBLE')
    points = {}
    for key in truth_keys:
        page = _truth_page(reader, pins, key, spec['instrument'], mature, cache)
        for at, (event, fields) in page.items():
            instant = offline.stamp(at)
            if start <= instant < end:
                _require(instant not in points and offline.stamp(event) == instant + HOUR,
                         'CALIBRATION_TRUTH_OVERLAP_OR_CLOCK')
                points[instant] = (fields['open'], fields['high'], fields['low'], fields['close'])
    span = (end-start)//HOUR
    _require(set(points) == {start + i*HOUR for i in range(span)},
             'CALIBRATION_TRUTH_WINDOW_INCOMPLETE')
    _require(offline.digest([[offline.iso(t), *points[t]] for t in sorted(points)]) ==
             sample['truth_sha256'], 'CALIBRATION_TRUTH_DIGEST')
    return issued, start, end, mature, {feature_key, *truth_keys}


def _cohorts(db, pins, spec, calibration, reviewed):
    issued = offline.stamp(spec['issued_at'])
    scope = {k: spec[k] for k in ('instrument','horizon','model_version','model_sha256',
                                'config_sha256','reference_price_basis','up_pct','down_pct')}
    _require(calibration['scope'] == scope, 'CALIBRATION_SCOPE_MISMATCH')
    fit = offline.stamp(calibration['fit_at'])
    _require(fit < reviewed <= issued, 'CALIBRATION_REVIEW_CLOCK')
    groups = [calibration[k] for k in ('training', 'calibration')]
    _require(all(isinstance(g,list) and 0 < len(g) <= 2048 for g in groups),
             'CALIBRATION_COHORTS_EMPTY_OR_OVERSIZED')
    with db.read() as reader:
        cache = {}
        training, calibration_set = [
            [_sample(reader,pins,spec,s,cut,cache) for s in group]
            for group,cut in zip(groups,(fit,reviewed))]
    intervals = sorted((start,end) for _,start,end,_,_ in training + calibration_set)
    _require(all(a[1] <= b[0] for a,b in zip(intervals,intervals[1:])),
             'CALIBRATION_TARGET_WINDOW_OVERLAP')
    _require(all(fit < at for at,_,_,_,_ in calibration_set),
             'CALIBRATION_IN_SAMPLE')
    training_keys = set().union(*(row[4] for row in training))
    calibration_keys = set().union(*(row[4] for row in calibration_set))
    _require(training_keys.isdisjoint(calibration_keys), 'CALIBRATION_COHORT_RECEIPT_REUSE')
    return {'training_count':len(training), 'calibration_count':len(calibration_set),
            'fit_at':offline.iso(fit), 'attestation':'COHORT_DATA_VERIFIED_NO_STATISTICAL_ADMISSION'}


def verify(db, spec, *, review_bytes, trusted_review_sha256, calibration_bytes):
    """Cross-check approved raw receipts and freeze a bounded audit summary.

    This never certifies a model fit, independent calibration performance or
    acquisition-time historical PIT. The caller must provision the review
    hash from an independent approval channel, not hash an unreviewed upload.
    """
    try:
        _require(type(db) is regime.bus.Bus, 'READ_ONLY_BUS_REQUIRED')
        review = _read_pinned(review_bytes, trusted_review_sha256)
        _require(review['version'] == VERSION, 'UNKNOWN_REVIEW_CONTRACT')
        reviewed = offline.stamp(review['reviewed_at'])
        issued = offline.stamp(spec['issued_at'])
        asof = offline.stamp(spec['feature_asof'])
        _require(reviewed <= issued and asof <= issued, 'REVIEW_OR_FEATURE_AFTER_ISSUE')
        pins = review['approved_receipts']
        _require(isinstance(pins,dict) and pins and all(k and offline.sha(v) for k,v in pins.items()),
                 'INVALID_REVIEW_RECEIPTS')
        actual = regime.evaluate(db, offline.iso(asof), pins)
        _require(actual['gate_status'] in ('READY','DEGRADED') and actual['features'],
                 'STEP04_BLOCKED_OR_BLIND')
        fields = ('feature_sha256','input_bars_sha256','source_sha256','adapter_sha256',
                  'model_sha256','config_sha256')
        refs = {k:actual[k] for k in fields}
        _require(review['step04'] == dict(refs,asof=offline.iso(asof)) and
                 spec['feature_sha256'] == refs['feature_sha256'] and
                 spec['source_receipt_sha256'] == refs['source_sha256'],
                 'STEP04_EVIDENCE_BINDING_MISMATCH')
        with db.read() as reader:
            at = regime.bus.stamp(offline.iso(asof))
            rows = {inst+'|'+period:regime._series(reader,inst,period,at,asof,pins)
                    for inst in regime.crypto.ASSETS for period in regime.PERIODS}
            flat = [bar for bars in rows.values() for bar in bars]
            _require(all(bar['source_type'] == regime.crypto.REAL for bar in flat),
                     'STEP04_RESEARCH_IMPORT_NOT_REAL_SOURCE')
            for key in {bar['receipt_key'] for bar in flat}:
                receipts = reader.execute('SELECT request_json FROM raw_payloads WHERE receipt_key=?',(key,))
                _require(len(receipts) == 1 and
                         json.loads(receipts[0][0]).get('ingest_role','DIRECT') == 'DIRECT',
                         'STEP04_HISTORY_NOT_DIRECT_SOURCE')
        _require(regime._sha(rows) == refs['input_bars_sha256'], 'STEP04_INPUT_SNAPSHOT_CHANGED')
        _require(max(offline.stamp(bar['system_received_at']) for bar in flat) ==
                 offline.stamp(spec['source_received_at']), 'SOURCE_RECEIPT_CLOCK_MISMATCH')
        anchor = rows[spec['instrument']+'|1H'][-1]
        _require(spec['reference_price_basis']=='TRADE' and
                 float(anchor['close']) == offline.positive(spec['reference_price']),
                 'PRICE_BASIS_NOT_BOUND_TO_APPROVED_TRADE_BAR')
        cal_sha = review['calibration_sha256']
        _require(cal_sha == spec['calibration_receipt_sha256'], 'CALIBRATION_REVIEW_BINDING')
        cal = _read_pinned(calibration_bytes,cal_sha)
        _require(cal.get('version') == VERSION, 'UNKNOWN_CALIBRATION_CONTRACT')
        cohorts = _cohorts(db,pins,spec,cal,reviewed)
        return {'status':'VERIFIED_RESEARCH_INPUTS_ONLY', 'review_sha256':trusted_review_sha256,
                'calibration_sha256':cal_sha, 'step04':refs, 'cohorts':cohorts,
                'PIT_VALID':0, 'numeric_admitted':False}
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError,
            ArithmeticError, RecursionError, sqlite3.Error) as exc:
        reason = str(exc)
        if not reason or not all(c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789' for c in reason):
            reason = 'MALFORMED_OR_UNAVAILABLE_EVIDENCE'
        return {'status':'ABSTAIN', 'reason':reason, 'PIT_VALID':0, 'numeric_admitted':False}
