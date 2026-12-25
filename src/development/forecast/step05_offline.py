"""Step05 isolated offline forecast vintage, truth and score ledger.

Research-only / retrospective. This module neither fetches market data nor
emits actionable trade signals. Ingested receipts are caller attestations,
not independently certified exchange provenance or historical PIT evidence.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

HORIZONS = {'1H': timedelta(hours=1), '3H': timedelta(hours=3),
            '6H': timedelta(hours=6), '12H': timedelta(hours=12),
            '24H': timedelta(hours=24), '3D': timedelta(days=3),
            '7D': timedelta(days=7), '10D': timedelta(days=10),
            '20D': timedelta(days=20)}
INSTRUMENTS = ('ETH-USDT-SWAP', 'BTC-USDT-SWAP')
HEX = re.compile(r'^[0-9a-f]{64}$')
APP_ID = 0x53303546  # S05F, never the frozen bus application id
SCHEMA_VERSION = 1
SAFETY = {'PIT_VALID': 0, 'REAL_ACCOUNT_VALIDATED': 'NO',
          'PREDICTIVE_EDGE': 'INSUFFICIENT_EVIDENCE',
          'FORMAL_TRADE_PERMISSION': 'DENY', 'AUTO_TRADE': 'PROHIBITED'}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def stamp(value):
    require(isinstance(value, str), 'TIME_STRING_REQUIRED')
    try:
        d = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as e:
        raise ValueError('INVALID_TIME') from e
    require(d.tzinfo is not None and d.utcoffset() is not None, 'NAIVE_TIME')
    return d.astimezone(timezone.utc)


def iso(d):
    return d.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def positive(x):
    require(type(x) in (int, float) and math.isfinite(x) and x > 0, 'INVALID_POSITIVE_NUMBER')
    return float(x)


def unit(x):
    require(type(x) in (int, float) and math.isfinite(x) and 0 <= x <= 1, 'INVALID_PROBABILITY')
    return float(x)


def digest(obj):
    return hashlib.sha256(encode(obj).encode('utf-8')).hexdigest()


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def sha(s):
    return isinstance(s, str) and HEX.fullmatch(s) is not None


def checked_quantiles(values, *, mae=False):
    require(isinstance(values, dict) and bool(values), 'QUANTILES_REQUIRED')
    result = {}
    for key, value in values.items():
        require(isinstance(key, str) and re.fullmatch(r'0(?:\.\d+)?|1(?:\.0+)?', key),
                'INVALID_QUANTILE_LEVEL')
        level = float(key)
        require(0 < level < 1 and type(value) in (float, int) and math.isfinite(value),
                'INVALID_QUANTILE_VALUE')
        if mae:
            require(value >= 0, 'NEGATIVE_MAE_QUANTILE')
        label = str(level)
        require(label not in result, 'DUPLICATE_QUANTILE_LEVEL')
        result[label] = float(value)
    ordered = sorted((float(k), v) for k, v in result.items())
    require(all(a[1] <= b[1] for a, b in zip(ordered, ordered[1:])),
            'QUANTILE_CROSSING')
    return result


def issue_payload(spec):
    """Fail closed on unverified real provenance; synthetic math remains testable.

    This is NOT a trust oracle: a hex digest and user-supplied READY flag are
    insufficient to certify an authentic receipt or calibration history.
    """
    require(isinstance(spec, dict), 'ISSUE_DICT_REQUIRED')
    horizon = spec.get('horizon')
    require(horizon in HORIZONS, 'UNKNOWN_HORIZON')
    require(spec.get('instrument') in INSTRUMENTS, 'INVALID_INSTRUMENT')
    issued, start, end = (stamp(spec[k]) for k in ('issued_at', 'target_start', 'target_end'))
    require(issued < start < end and end - start == HORIZONS[horizon],
            'TARGET_CLOCK_OR_DURATION')
    ref = positive(spec['reference_price'])
    basis = spec.get('reference_price_basis')
    require(basis in ('TRADE', 'MARK'), 'REFERENCE_PRICE_BASIS_REQUIRED')
    version = spec.get('model_version')
    require(isinstance(version, str) and bool(version.strip()) and len(version) <= 128,
            'MODEL_VERSION_REQUIRED')
    up, down = positive(spec['up_pct']), positive(spec['down_pct'])
    require(up < 1 and down < 1, 'INVALID_BARRIER')
    for k in ('feature_asof', 'source_received_at'):
        require(stamp(spec[k]) <= issued, 'FUTURE_SOURCE_VISIBLE_AT_ISSUE')
    gate = spec.get('upstream_gate')
    require(gate in ('READY', 'BLOCKED', 'BLIND'), 'INVALID_GATE')
    grade = spec.get('source_grade')
    calib = spec.get('calibration_status')
    mode = spec.get('mode', 'RESEARCH_ONLY_RETROACTIVE')
    require(mode in ('RESEARCH_ONLY_RETROACTIVE', 'SYNTHETIC_TEST_ONLY'),
            'INVALID_FORECAST_MODE')
    reasons = []
    if gate != 'READY':
        reasons.append('UPSTREAM_' + gate)
    required_sha = ('feature_sha256', 'model_sha256', 'config_sha256',
                    'source_receipt_sha256', 'calibration_receipt_sha256')
    for key in required_sha:
        if not sha(spec.get(key)):
            reasons.append('INVALID_OR_MISSING_' + key.upper())
    if mode == 'SYNTHETIC_TEST_ONLY':
        if grade != 'SYNTHETIC_TEST_ONLY' or calib != 'SYNTHETIC_TEST_ONLY':
            reasons.append('SYNTHETIC_SCOPE_MISMATCH')
    else:
        if grade != 'DIRECT_REAL_UNVERIFIED':
            reasons.append('SOURCE_GRADE_UNQUALIFIED')
        if calib != 'CALIBRATED_EVIDENCE_PRESENT':
            reasons.append('CALIBRATION_EVIDENCE_MISSING')
        # No independently authenticated Step04/Step05 receipt verifier has
        # been integrated yet. Even plausible SHA and READY claims fail closed.
        reasons.append('PROVENANCE_AND_CALIBRATION_NOT_INDEPENDENTLY_VERIFIED')
    probabilities = None
    return_quantiles = None
    mae_quantiles = None
    if not reasons:
        raw_p = spec.get('probabilities')
        require(isinstance(raw_p, dict) and 'up_first' in raw_p,
                'PROBABILITY_REQUIRED')
        probabilities = {'up_first': unit(raw_p['up_first'])}
        return_quantiles = checked_quantiles(spec.get('return_quantiles'))
        mae_quantiles = checked_quantiles(spec.get('mae_quantiles'), mae=True)
    return {'version': 'STEP05_OFFLINE_V2', 'mode': mode,
            'instrument': spec['instrument'], 'horizon': horizon,
            'issued_at': iso(issued), 'target_start': iso(start), 'target_end': iso(end),
            'reference_price': ref, 'reference_price_basis': basis,
            'up_pct': up, 'down_pct': down, 'model_version': version.strip(),
            'feature_asof': iso(stamp(spec['feature_asof'])),
            'source_received_at': iso(stamp(spec['source_received_at'])),
            'source_grade': grade, 'calibration_status': calib, 'upstream_gate': gate,
            'feature_sha256': spec.get('feature_sha256'),
            'source_receipt_sha256': spec.get('source_receipt_sha256'),
            'calibration_receipt_sha256': spec.get('calibration_receipt_sha256'),
            'model_sha256': spec.get('model_sha256'),
            'config_sha256': spec.get('config_sha256'),
            'status': 'ABSTAIN' if reasons else 'SYNTHETIC_ESTIMATE_TEST_ONLY',
            'abstain_reasons': reasons, 'probabilities': probabilities,
            'return_quantiles': return_quantiles, 'mae_quantiles': mae_quantiles,
            'evaluation_scope': 'SYNTHETIC_TEST_ONLY' if mode == 'SYNTHETIC_TEST_ONLY'
                                else 'UNVERIFIED_RESEARCH_NO_NUMERIC_FORECAST',
            **SAFETY}


def truth_payload(forecast, bars, matured_at, source_grade):
    mature = stamp(matured_at)
    issued, start, end = [stamp(forecast[k]) for k in ('issued_at', 'target_start', 'target_end')]
    require(mature >= end, 'NOT_NATURALLY_MATURE')
    require(source_grade in ('OBSERVED_RECEIPT_UNVERIFIED', 'SYNTHETIC_TEST_ONLY'),
            'INVALID_TRUTH_SOURCE_GRADE')
    if forecast['mode'] == 'SYNTHETIC_TEST_ONLY':
        require(source_grade == 'SYNTHETIC_TEST_ONLY', 'SYNTHETIC_TRUTH_REQUIRED')
    else:
        require(source_grade != 'SYNTHETIC_TEST_ONLY', 'REAL_SYNTHETIC_ROLE_MIX')
    require(isinstance(bars, list) and len(bars) > 0 and len(bars) <= 5000,
            'TRUTH_BARS_REQUIRED')
    parsed = []
    prev = start
    for bar in bars:
        require(isinstance(bar, dict) and bar.get('instrument') == forecast['instrument'],
                'TRUTH_INSTRUMENT_MISMATCH')
        opening, closing, received = [stamp(bar[k]) for k in ('open_at', 'close_at', 'received_at')]
        require(opening == prev and closing > opening and closing <= end, 'TRUTH_GAP_OR_OVERRUN')
        require(issued < closing <= received <= mature, 'TRUTH_FUTURE_OR_EARLY_RECEIPT')
        require(sha(bar.get('receipt_sha256')), 'TRUTH_RECEIPT_MISSING')
        o,h,l,c = [positive(bar[k]) for k in ('open', 'high', 'low', 'close')]
        require(l <= min(o,c) <= max(o,c) <= h, 'INVALID_OHLC')
        parsed.append({'instrument': forecast['instrument'], 'open_at': iso(opening),
                       'close_at': iso(closing), 'received_at': iso(received),
                       'receipt_sha256': bar['receipt_sha256'],
                       'open': o, 'high': h, 'low': l, 'close': c})
        prev = closing
    require(prev == end, 'TRUTH_INCOMPLETE_WINDOW')
    ref = forecast['reference_price']
    up = ref * (1 + forecast['up_pct'])
    down = ref * (1 - forecast['down_pct'])
    first = 'NONE'
    for bar in parsed:
        hit_up, hit_down = bar['high'] >= up, bar['low'] <= down
        if hit_up and hit_down:
            first = 'ORDER_UNRESOLVED'
            break
        if hit_up:
            first = 'UP'
            break
        if hit_down:
            first = 'DOWN'
            break
    # Excursions describe a hypothetical long from the issuance reference.
    # These are extrema, not an executable PnL/backtest.
    mfe = max(b['high'] for b in parsed) / ref - 1
    mae = min(b['low'] for b in parsed) / ref - 1
    endpoint_return = parsed[-1]['close'] / ref - 1
    return {'vintage_id': forecast['vintage_id'], 'matured_at': iso(mature),
            'source_grade': source_grade, 'bar_count': len(parsed),
            'truth_bars_sha256': digest(parsed), 'first_touch': first,
            'MFE_long_return': mfe, 'MAE_long_return': mae,
            'endpoint_return': endpoint_return,
            'truth_receipt_status': 'UNVERIFIED_CALLER_ATTESTATION', 'PIT_VALID': 0,
            'truth_role': 'POST_ISSUE_TRUTH_ONLY'}


def pinball_score(values, observed):
    losses = []
    for key, predicted in values.items():
        q = float(key)
        residual = observed - predicted
        losses.append(max(q * residual, (q - 1) * residual))
    return math.fsum(losses) / len(losses)


def score_payload(forecast, truth):
    require(forecast['vintage_id'] == truth['vintage_id'], 'SCORE_VINTAGE_MISMATCH')
    allow_synthetic = (forecast['mode'] == 'SYNTHETIC_TEST_ONLY'
                       and forecast['status'] == 'SYNTHETIC_ESTIMATE_TEST_ONLY'
                       and truth['source_grade'] == 'SYNTHETIC_TEST_ONLY')
    brier = pinball = mae_pinball = None
    if allow_synthetic:
        if truth['first_touch'] != 'ORDER_UNRESOLVED':
            # Target event is upper barrier touched BEFORE lower within horizon;
            # NONE is correctly a 0 under this definition.
            y = 1.0 if truth['first_touch'] == 'UP' else 0.0
            brier = (forecast['probabilities']['up_first'] - y) ** 2
        pinball = pinball_score(forecast['return_quantiles'], truth['endpoint_return'])
        mae_pinball = pinball_score(forecast['mae_quantiles'],
                                    max(0.0, -truth['MAE_long_return']))
    status = ('ABSTAIN_UNSCORED' if not allow_synthetic else
              'SYNTHETIC_PARTIAL_ORDER_UNRESOLVED' if brier is None else
              'SYNTHETIC_SCORED_TEST_ONLY')
    return {'vintage_id': forecast['vintage_id'], 'truth_sha256': digest(truth),
            'status': status, 'brier_up_first': brier,
            'mean_pinball_return': pinball, 'mean_pinball_mae': mae_pinball,
            'evaluation_scope': 'SYNTHETIC_TEST_ONLY' if allow_synthetic
                                else 'UNSCORED_UNVERIFIED_PROVENANCE',
            'PREDICTIVE_EDGE': 'INSUFFICIENT_EVIDENCE', 'PIT_VALID': 0}


_DDL = {
    'forecasts': ('CREATE TABLE forecasts ('
                  'id TEXT PRIMARY KEY NOT NULL, payload TEXT NOT NULL) STRICT'),
    'truths': ('CREATE TABLE truths ('
               'id TEXT PRIMARY KEY NOT NULL REFERENCES forecasts(id), '
               'payload TEXT NOT NULL) STRICT'),
    'scores': ('CREATE TABLE scores ('
               'id TEXT PRIMARY KEY NOT NULL REFERENCES truths(id), '
               'payload TEXT NOT NULL) STRICT'),
}
for _table in ('forecasts', 'truths', 'scores'):
    for _operation in ('update', 'delete'):
        _DDL[f'{_table}_no_{_operation}'] = (
            f'CREATE TRIGGER {_table}_no_{_operation} BEFORE {_operation.upper()} '
            f"ON {_table} BEGIN SELECT RAISE(ABORT,'IMMUTABLE'); END"
        )


class ForecastLedger:
    """An isolated, immutable *research-only* sidecar, never the frozen bus.

    create=True exclusively creates a NEW database; existing sidecars must be
    opened with create=False and a fully matching schema/application ID.
    The local filesystem owner remains trusted; this is not tamper-proof storage.
    """
    def __init__(self, path, create=False):
        p = Path(os.path.abspath(os.fspath(path)))
        require(p.parent.is_dir(), 'LEDGER_PARENT_MISSING')
        require(not any(q.is_symlink() for q in (p, *p.parents)),
                'LEDGER_SYMLINK_FORBIDDEN')
        if create:
            try:
                fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY |
                             getattr(os, 'O_NOFOLLOW', 0), 0o600)
            except FileExistsError as err:
                raise ValueError('LEDGER_ALREADY_EXISTS') from err
            os.close(fd)
        else:
            require(p.is_file(), 'LEDGER_MISSING')
        self.db = None
        try:
            # mode=rw never silently creates a new DB; the exclusive O_EXCL
            # creation above is the only permitted creation path.
            self.db = sqlite3.connect(p.as_uri() + '?mode=rw', uri=True, timeout=3)
            self.db.execute('PRAGMA foreign_keys=ON')
            self.db.execute('PRAGMA trusted_schema=OFF')
            if create:
                with self.db:
                    for ddl in _DDL.values():
                        self.db.execute(ddl)
                    self.db.execute(f'PRAGMA application_id={APP_ID}')
                    self.db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
            self._verify_schema()
        except Exception:
            if self.db is not None:
                self.db.close()
            if create:
                # No pre-existing file can be removed here, because O_EXCL
                # succeeded before the connection attempt.
                p.unlink(missing_ok=True)
            raise

    def _verify_schema(self):
        require(self.db.execute('PRAGMA application_id').fetchone()[0] == APP_ID,
                'LEDGER_APPLICATION_ID_MISMATCH')
        require(self.db.execute('PRAGMA user_version').fetchone()[0] == SCHEMA_VERSION,
                'LEDGER_SCHEMA_VERSION_MISMATCH')
        objects = dict(self.db.execute('SELECT name, sql FROM sqlite_master '
                                       'WHERE sql IS NOT NULL'))
        require(objects == _DDL, 'LEDGER_SCHEMA_DRIFT')
        require(self.db.execute('PRAGMA foreign_keys').fetchone()[0] == 1,
                'LEDGER_FOREIGN_KEYS_DISABLED')

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _read(self, table, ident):
        row = self.db.execute(f'SELECT payload FROM {table} WHERE id=?',(ident,)).fetchone()
        return json.loads(row[0]) if row else None

    def _append(self, table, ident, payload):
        serialized = encode(payload)
        old = self.db.execute(f'SELECT payload FROM {table} WHERE id=?',(ident,)).fetchone()
        if old is not None:
            require(old[0] == serialized, 'APPEND_CONFLICT')
            return ident
        with self.db:
            self.db.execute(f'INSERT INTO {table}(id,payload) VALUES(?,?)',(ident,serialized))
        return ident

    def issue(self, spec):
        return self._seal(issue_payload(spec))

    def issue_with_evidence(self, spec, source_db, *, review_bytes,
                            trusted_review_sha256, calibration_bytes):
        """Seal verification alongside a real research abstention; never lift PIT."""
        from .step05_evidence import verify

        p = issue_payload(spec)
        require(p['mode'] == 'RESEARCH_ONLY_RETROACTIVE' and p['status'] == 'ABSTAIN',
                'RESEARCH_EVIDENCE_SCOPE_REQUIRED')
        p['evidence'] = verify(source_db, p, review_bytes=review_bytes,
                               trusted_review_sha256=trusted_review_sha256,
                               calibration_bytes=calibration_bytes)
        p['abstain_reasons'].append('PIT_NOT_PROVEN' if p['evidence']['status'] != 'ABSTAIN'
                                    else 'EVIDENCE_' + p['evidence']['reason'])
        return self._seal(p)

    def _seal(self, p):
        p['vintage_id'] = 'S05_' + digest(p)
        self._append('forecasts', p['vintage_id'], p)
        return p['vintage_id']

    def forecast(self, ident):
        return self._read('forecasts', ident)

    def mature(self, ident, bars, matured_at, source_grade):
        f = self.forecast(ident)
        require(f is not None, 'UNKNOWN_VINTAGE')
        truth = truth_payload(f, bars, matured_at, source_grade)
        self._append('truths', ident, truth)
        return truth

    def truth(self, ident):
        return self._read('truths', ident)

    def score(self, ident):
        f,t = self.forecast(ident), self.truth(ident)
        require(f is not None and t is not None, 'UNMATURED_OR_UNKNOWN_VINTAGE')
        score = score_payload(f,t)
        self._append('scores', ident, score)
        return score
