"""Step05 isolated offline forecast vintage, truth and score ledger.

Research-only / retrospective. This module neither fetches market data nor
emits actionable trade signals. Ingested receipts are caller attestations,
not independently certified exchange provenance or historical PIT evidence.
"""
from __future__ import annotations

import hashlib
import json
import math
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


def issue_payload(spec):
    """Normalize a candidate. No assumed historical availability or probability."""
    require(isinstance(spec, dict), 'ISSUE_DICT_REQUIRED')
    horizon = spec.get('horizon')
    require(horizon in HORIZONS, 'UNKNOWN_HORIZON')
    require(spec.get('instrument') in INSTRUMENTS, 'INVALID_INSTRUMENT')
    issued, start, end = (stamp(spec[k]) for k in ('issued_at', 'target_start', 'target_end'))
    require(issued < start < end and end - start == HORIZONS[horizon], 'TARGET_CLOCK_OR_DURATION')
    ref = positive(spec['reference_price'])
    up, down = positive(spec['up_pct']), positive(spec['down_pct'])
    require(up < 1 and down < 1, 'INVALID_BARRIER')
    for k in ('feature_asof', 'source_received_at'):
        require(stamp(spec[k]) <= issued, 'FUTURE_SOURCE_VISIBLE_AT_ISSUE')
    gate = spec.get('upstream_gate')
    require(gate in ('READY', 'BLOCKED', 'BLIND'), 'INVALID_GATE')
    grade = spec.get('source_grade')
    calib = spec.get('calibration_status')
    reasons = []
    if gate != 'READY':
        reasons.append('UPSTREAM_' + gate)
    if grade != 'DIRECT_REAL_UNVERIFIED':
        reasons.append('SOURCE_GRADE_UNQUALIFIED')
    if calib != 'CALIBRATED_EVIDENCE_PRESENT':
        reasons.append('CALIBRATION_EVIDENCE_MISSING')
    for k in ('feature_sha256', 'model_sha256', 'config_sha256',
              'source_receipt_sha256', 'calibration_receipt_sha256'):
        if not sha(spec.get(k)):
            reasons.append('INVALID_OR_MISSING_' + k.upper())
    probabilities = spec.get('probabilities')
    quantiles = spec.get('return_quantiles')
    if not reasons:
        require(isinstance(probabilities, dict) and 'up_first' in probabilities,
                'PROBABILITY_REQUIRED')
        probabilities = {'up_first': unit(probabilities['up_first'])}
        require(isinstance(quantiles, dict) and quantiles, 'QUANTILES_REQUIRED')
        q = {}
        for k, v in quantiles.items():
            require(isinstance(k, str) and re.fullmatch(r'0(?:\.\d+)?|1(?:\.0+)?', k),
                    'INVALID_QUANTILE_LEVEL')
            level = float(k)
            require(0 < level < 1 and type(v) in (float, int) and math.isfinite(v),
                    'INVALID_RETURN_QUANTILE')
            require(str(level) not in q, 'DUPLICATE_QUANTILE_LEVEL')
            q[str(level)] = float(v)
        sorted_q = sorted((float(k), v) for k,v in q.items())
        require(all(a[1] <= b[1] for a,b in zip(sorted_q, sorted_q[1:])),
                'QUANTILE_CROSSING')
        quantiles = q
    else:
        probabilities = None
        quantiles = None
    return {'version': 'STEP05_OFFLINE_V1', 'mode': 'RESEARCH_ONLY_RETROACTIVE',
            'instrument': spec['instrument'], 'horizon': horizon,
            'issued_at': iso(issued), 'target_start': iso(start), 'target_end': iso(end),
            'reference_price': ref, 'up_pct': up, 'down_pct': down,
            'feature_asof': iso(stamp(spec['feature_asof'])),
            'source_received_at': iso(stamp(spec['source_received_at'])),
            'source_grade': grade, 'calibration_status': calib, 'upstream_gate': gate,
            'feature_sha256': spec.get('feature_sha256'),
            'source_receipt_sha256': spec.get('source_receipt_sha256'),
            'calibration_receipt_sha256': spec.get('calibration_receipt_sha256'),
            'model_sha256': spec.get('model_sha256'), 'config_sha256': spec.get('config_sha256'),
            'status': 'ABSTAIN' if reasons else 'RESEARCH_ESTIMATE_UNVERIFIED',
            'abstain_reasons': reasons, 'probabilities': probabilities,
            'return_quantiles': quantiles, **SAFETY}


def truth_payload(forecast, bars, matured_at, source_grade):
    mature = stamp(matured_at)
    issued, start, end = [stamp(forecast[k]) for k in ('issued_at', 'target_start', 'target_end')]
    require(mature >= end, 'NOT_NATURALLY_MATURE')
    require(source_grade in ('OBSERVED_RECEIPT_UNVERIFIED', 'SYNTHETIC_TEST_ONLY'),
            'INVALID_TRUTH_SOURCE_GRADE')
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
            'endpoint_return': endpoint_return, 'PIT_VALID': 0,
            'truth_role': 'POST_ISSUE_TRUTH_ONLY'}


def score_payload(forecast, truth):
    require(forecast['vintage_id'] == truth['vintage_id'], 'SCORE_VINTAGE_MISMATCH')
    brier = pinball = None
    if forecast['status'] != 'ABSTAIN':
        p = forecast['probabilities']['up_first']
        if truth['first_touch'] != 'ORDER_UNRESOLVED':
            y = 1.0 if truth['first_touch'] == 'UP' else 0.0
            brier = (p-y)**2
        values = []
        y = truth['endpoint_return']
        for q,pred in forecast['return_quantiles'].items():
            level = float(q)
            error = y - pred
            values.append(max(level * error, (level-1) * error))
        pinball = math.fsum(values)/len(values)
    return {'vintage_id': forecast['vintage_id'], 'truth_sha256': digest(truth),
            'status': 'ABSTAIN_UNSCORED' if forecast['status'] == 'ABSTAIN'
                      else 'PARTIAL_ORDER_UNRESOLVED' if brier is None else 'SCORED',
            'brier_up_first': brier, 'mean_pinball_return': pinball,
            'PREDICTIVE_EDGE': 'INSUFFICIENT_EVIDENCE', 'PIT_VALID': 0}


class ForecastLedger:
    """Append-only research sidecar; trusted local filesystem owner is assumed."""
    def __init__(self, path, create=False):
        p = Path(path)
        require(create or p.is_file(), 'LEDGER_MISSING')
        self.db = sqlite3.connect(str(p), timeout=3)
        self.db.execute('PRAGMA foreign_keys=ON')
        if create:
            self.db.executescript('''
                CREATE TABLE IF NOT EXISTS forecasts (
                  id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS truths (
                  id TEXT PRIMARY KEY REFERENCES forecasts(id), payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS scores (
                  id TEXT PRIMARY KEY REFERENCES truths(id), payload TEXT NOT NULL);
                CREATE TRIGGER IF NOT EXISTS forecasts_no_update BEFORE UPDATE ON forecasts BEGIN SELECT RAISE(ABORT,'IMMUTABLE'); END;
                CREATE TRIGGER IF NOT EXISTS forecasts_no_delete BEFORE DELETE ON forecasts BEGIN SELECT RAISE(ABORT,'IMMUTABLE'); END;
                CREATE TRIGGER IF NOT EXISTS truths_no_update BEFORE UPDATE ON truths BEGIN SELECT RAISE(ABORT,'IMMUTABLE'); END;
                CREATE TRIGGER IF NOT EXISTS truths_no_delete BEFORE DELETE ON truths BEGIN SELECT RAISE(ABORT,'IMMUTABLE'); END;
                CREATE TRIGGER IF NOT EXISTS scores_no_update BEFORE UPDATE ON scores BEGIN SELECT RAISE(ABORT,'IMMUTABLE'); END;
                CREATE TRIGGER IF NOT EXISTS scores_no_delete BEFORE DELETE ON scores BEGIN SELECT RAISE(ABORT,'IMMUTABLE'); END;
            ''')
        require(all(self.db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?",(t,)).fetchone()
                    for t in ('forecasts', 'truths', 'scores')), 'LEDGER_SCHEMA_MISSING')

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
        p = issue_payload(spec)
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