"""Step06 offline four-way router over frozen Step05 vintage envelopes.

Never upgrades unverified research to a real trade signal. Any synthetic
LONG/SHORT/NEUTRAL result is an algorithm regression result, not a recommendation.
The November retrospective replay never treats hindsight as PIT issuance.
"""
from datetime import datetime, timedelta, timezone
from math import isfinite
import sqlite3
from ..forecast import step05_offline as s05

VERSION = 'STEP06_OFFLINE_ROUTER_V1'
DIRECTIONS = ('SHORT_GRID', 'LONG_GRID', 'NEUTRAL_GRID', 'WAIT')
SHORT_HORIZONS = ('1H', '3H', '6H')
CONFIRM_HORIZONS = ('12H', '24H')
# Conservative offline input-age policy, not a market-validated forecast rule.
MAX_INPUT_AGE = timedelta(hours=1)
SAFETY = dict(s05.SAFETY, STEP05_REAL_FORECAST='ABSTAIN',
              STEP06='OFFLINE_CANDIDATE', STEP06_REAL_ROUTE='WAIT',
              STEP07='NOT_AUTHORIZED', STEP09='NOT_AUTHORIZED')


def require(ok, code):
    if not ok:
        raise ValueError(code)


def _wait(asof, reason, instrument=None, ids=None):
    item = dict(schema=VERSION, decision='WAIT', status='ABSTAIN',
                asof=asof, instrument=instrument, reasons=[reason],
                forecast_ids_sha256=s05.digest(ids or []),
                direction_source='NO_ADMITTED_REAL_DIRECTION',
                numeric_direction_admitted=False, **SAFETY)
    item['output_sha256'] = s05.digest(item)
    return item


def _envelope(vintage, requested_id, at):
    require(isinstance(vintage, dict) and vintage.get('version') == 'STEP05_OFFLINE_V2',
            'NOT_STEP05_FORECAST')
    require(vintage.get('vintage_id') == requested_id and
            requested_id == 'S05_' + s05.digest({k: v for k, v in vintage.items()
                                                if k != 'vintage_id'}),
            'VINTAGE_CONTENT_DIGEST')
    require(vintage.get('instrument') in s05.INSTRUMENTS and
            vintage.get('horizon') in s05.HORIZONS, 'FORECAST_SCOPE')
    h = vintage['horizon']
    issued = s05.stamp(vintage['issued_at'])
    start = s05.stamp(vintage['target_start'])
    end = s05.stamp(vintage['target_end'])
    feature_at = s05.stamp(vintage['feature_asof'])
    received = s05.stamp(vintage['source_received_at'])
    require(issued <= at and at - issued <= timedelta(hours=1) and
            feature_at <= issued and received <= issued and
            feature_at <= received and
            at - feature_at <= MAX_INPUT_AGE and at - received <= MAX_INPUT_AGE and
            issued < start and start >= at and
            end - start == s05.HORIZONS[h], 'PIT_TIME_OR_HORIZON_VIOLATION')
    require(vintage.get('reference_price_basis') == 'TRADE' and
            type(vintage.get('reference_price')) in (float, int) and
            isfinite(vintage['reference_price']) and vintage['reference_price'] > 0,
            'TRADE_REFERENCE_REQUIRED')
    require(all(type(vintage.get(k)) is type(value) and vintage.get(k) == value
                for k, value in s05.SAFETY.items()), 'SAFETY_FLAG_ESCALATION')
    require(vintage.get('mode') in ('SYNTHETIC_TEST_ONLY', 'RESEARCH_ONLY_RETROACTIVE'),
            'FORECAST_MODE_REQUIRED')
    if vintage['mode'] == 'SYNTHETIC_TEST_ONLY':
        # A self-consistent hash is not a signature. Recheck the frozen producer
        # contract, including gate, all SHA fields, quantiles and abstentions.
        expected = s05.issue_payload(vintage)
        require(vintage == dict(expected, vintage_id=requested_id),
                'NONCANONICAL_SYNTHETIC_ENVELOPE')
    return vintage


def route(ledger, vintage_ids, decision_at, *, allow_synthetic=False, max_mae_p90=0.10):
    """One decision from nine immutable Step05 vintages.

    allow_synthetic is explicit opt-in for *test-only* routing. It never sets
    PIT_VALID or formal permission. Real/unverified Step05 results always WAIT.
    """
    at = s05.stamp(decision_at)
    at_iso = s05.iso(at)
    require(type(ledger) is s05.ForecastLedger, 'FROZEN_LEDGER_REQUIRED')
    require(type(allow_synthetic) is bool, 'SYNTHETIC_OPT_IN_BOOLEAN_REQUIRED')
    require(type(max_mae_p90) in (float, int) and
            isfinite(max_mae_p90) and 0 < max_mae_p90 < 1, 'MAE_LIMIT_REQUIRED')
    if not isinstance(vintage_ids, list) or len(vintage_ids) != len(s05.HORIZONS) or (
        len(set(str(v) for v in vintage_ids)) != len(vintage_ids)
    ):
        return _wait(at_iso, 'REQUIRES_NINE_DISTINCT_VINTAGES')
    if any(not isinstance(x, str) or not s05.HEX.fullmatch(x.removeprefix('S05_'))
           or not x.startswith('S05_') for x in vintage_ids):
        return _wait(at_iso, 'INVALID_VINTAGE_ID')
    try:
        forecasts = [_envelope(ledger.forecast(ident), ident, at) for ident in vintage_ids]
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, sqlite3.Error):
        return _wait(at_iso, 'MISSING_TAMPERED_OR_FUTURE_VINTAGE', ids=vintage_ids)
    by_h = {f['horizon']: f for f in forecasts}
    if len(by_h) != len(s05.HORIZONS) or set(by_h) != set(s05.HORIZONS):
        return _wait(at_iso, 'MISSING_OR_DUPLICATE_HORIZON', ids=vintage_ids)
    first = forecasts[0]
    identity_fields = ('instrument', 'issued_at', 'target_start', 'reference_price',
                       'reference_price_basis', 'up_pct', 'down_pct', 'model_version',
                       'feature_asof', 'source_received_at', 'source_grade',
                       'calibration_status', 'feature_sha256', 'model_sha256',
                       'config_sha256', 'source_receipt_sha256',
                       'calibration_receipt_sha256', 'mode')
    if any(any(f.get(k) != first.get(k) for k in identity_fields) for f in forecasts):
        return _wait(at_iso, 'MIXED_COHORT_OR_SOURCE', ids=vintage_ids)
    inst = first['instrument']
    if not allow_synthetic or first['mode'] != 'SYNTHETIC_TEST_ONLY':
        return _wait(at_iso, 'NO_INDEPENDENT_PIT_AND_CALIBRATION',inst,vintage_ids)
    if any(f.get('mode') != 'SYNTHETIC_TEST_ONLY' or
           f.get('status') != 'SYNTHETIC_ESTIMATE_TEST_ONLY' or
           f.get('source_grade') != 'SYNTHETIC_TEST_ONLY' or
           f.get('calibration_status') != 'SYNTHETIC_TEST_ONLY'
           for f in forecasts):
        return _wait(at_iso, 'UNQUALIFIED_SYNTHETIC_VINTAGE',inst,vintage_ids)
    # up_first describes first touch of symmetric price barriers, NOT a
    # calibrated probability of positive endpoint return. Asymmetric touch
    # barriers invalidate even this toy directional heuristic.
    if first['up_pct'] != first['down_pct']:
        return _wait(at_iso, 'ASYMMETRIC_TOUCH_BARRIERS',inst,vintage_ids)
    try:
        probs = {}
        adverse = {}
        for h,f in by_h.items():
            probs[h] = s05.unit(f['probabilities']['up_first'])
            tail = f['mae_quantiles']['0.9']
            require(type(tail) in (int,float) and isfinite(tail) and tail >= 0,
                    'UNAVAILABLE_MAE_P90')
            adverse[h] = float(tail)
    except (KeyError,TypeError,ValueError):
        return _wait(at_iso, 'MISSING_SYNTHETIC_PROBABILITY_OR_TAIL',inst,vintage_ids)
    if any(x > max_mae_p90 for x in adverse.values()):
        direction,reason = 'WAIT','SYNTHETIC_TAIL_LIMIT_EXCEEDED'
    elif all(probs[h] >= 0.65 for h in SHORT_HORIZONS) and all(
        probs[h] >= 0.45 for h in CONFIRM_HORIZONS
    ):
        direction,reason = 'LONG_GRID','SYNTHETIC_UP_FIRST_CONSENSUS'
    elif all(probs[h] <= 0.35 for h in SHORT_HORIZONS) and all(
        probs[h] <= 0.55 for h in CONFIRM_HORIZONS
    ):
        direction,reason = 'SHORT_GRID','SYNTHETIC_DOWN_FIRST_CONSENSUS'
    elif all(0.45 <= probs[h] <= 0.55 for h in SHORT_HORIZONS + CONFIRM_HORIZONS):
        direction,reason = 'NEUTRAL_GRID','SYNTHETIC_AMBIGUOUS_TOUCH_CONSENSUS'
    else:
        direction,reason = 'WAIT','SYNTHETIC_CONFLICT_OR_UNCERTAINTY'
    result = dict(schema=VERSION,decision=direction,status='SYNTHETIC_TEST_ONLY',
                  asof=at_iso,instrument=inst,reasons=[reason],
                  forecast_ids_sha256=s05.digest(sorted(vintage_ids)),
                  direction_source='UNVERIFIED_SYMMETRIC_FIRST_TOUCH_HEURISTIC',
                  numeric_direction_admitted=False,
                  heuristic_up_first={h:probs[h] for h in s05.HORIZONS},
                  heuristic_mae_p90={h:adverse[h] for h in s05.HORIZONS},
                  **SAFETY)
    result['output_sha256']=s05.digest(result)
    return result


def retrospective_no_pit_replay(ledger, timeline):
    """Chronological Nov 1–15, 2026 research replay; never certify hindsight.

    timeline items: {"decision_at": UTC timestamp, "vintage_ids": [...]}
    No fabricated decisions are inserted; missing vintages return WAIT.
    """
    require(type(ledger) is s05.ForecastLedger, 'FROZEN_LEDGER_REQUIRED')
    require(isinstance(timeline,list) and 0 < len(timeline) <= 360,
            'REPLAY_TIMELINE_REQUIRED')
    low=s05.stamp('2026-11-01T00:00:00Z')
    high=s05.stamp('2026-11-16T00:00:00Z')
    previous=None
    out=[]
    for item in timeline:
        require(isinstance(item,dict) and set(item)=={'decision_at','vintage_ids'},
                'REPLAY_ROW_SCHEMA')
        at=s05.stamp(item['decision_at'])
        require(low<=at<high and (previous is None or at>previous),
                'REPLAY_ORDER_OR_RANGE')
        previous=at
        # Even a synthetic numeric vintage cannot upgrade historical routing.
        out.append(route(ledger,item['vintage_ids'],s05.iso(at),allow_synthetic=False))
    return dict(schema='STEP06_RETROSPECTIVE_REPLAY_V1',
                status='NO_PIT_ADMISSION',decisions=out,
                observed=len(out),real_admitted=0,**SAFETY)
