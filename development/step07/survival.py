"""Step07: deterministic offline grid-survival rules; never an executable strategy.

Only a freshly revalidated, synthetic Step06 route can produce synthetic
range experiments. Real/unverified/retroactive research is WAIT/ABSTAIN.
TICK replay uses received timestamps, not retrospective future prices.
OHLC ambiguity is explicitly terminal; no fabricated fills or stop orders.
"""
from datetime import timedelta
from math import isfinite
import sqlite3

from ..forecast import step05_offline as s05
from ..step06 import router as s06

VERSION = 'STEP07_OFFLINE_SURVIVAL_V1'
SAFETY = dict(s05.SAFETY, STEP05_REAL_FORECAST='ABSTAIN',
              STEP06_REAL_ROUTE='WAIT', STEP07_REAL_PLAN='ABSTAIN',
              STEP09='NOT_AUTHORIZED')
FIELDS = frozenset((
    'instrument', 'reference_price', 'lower', 'upper', 'grid_spacing',
    'buffer_pct', 'move_trigger_pct', 'move_distance', 'cooldown_seconds',
    'confirm_ticks', 'max_moves', 'cancel_cost', 'rebuild_cost',
    'slippage_cost', 'rebuild_budget', 'risk_budget', 'lot_size',
    'min_qty', 'contract_multiplier', 'contract_spec_grade'))
MAX_EVENTS = 256


def _seal(payload):
    result = dict(payload, **SAFETY)
    result['output_sha256'] = s05.digest(result)
    return result


def _abstain(at, reason):
    return _seal(dict(schema=VERSION, status='ABSTAIN', phase='WAIT',
                      decision_at=at, reason=reason,
                      candidate=None, journal=[],
                      trade_action='NO_TRADE', executable=False))


def _need(ok, reason):
    if not ok:
        raise ValueError(reason)


def _positive(x):
    _need(type(x) in (int, float) and isfinite(x) and x > 0,
          'INVALID_POSITIVE_NUMBER')
    return float(x)


def _fraction(x):
    v = _positive(x)
    _need(v < 1, 'FRACTION_OUT_OF_RANGE')
    return v


def _policy(config, route, reference):
    _need(type(config) is dict and set(config) == FIELDS, 'POLICY_SCHEMA')
    _need(config['instrument'] == route['instrument'], 'POLICY_INSTRUMENT')
    _need(config['contract_spec_grade'] == 'SYNTHETIC_TEST_ONLY',
          'UNVERIFIED_CONTRACT_SPEC')
    _need(config['reference_price'] == reference, 'UNBOUND_REFERENCE_PRICE')
    numerical = ('reference_price', 'lower', 'upper', 'grid_spacing',
                 'move_distance', 'cancel_cost', 'rebuild_cost',
                 'slippage_cost', 'rebuild_budget', 'risk_budget',
                 'lot_size', 'min_qty', 'contract_multiplier')
    vals = {k: _positive(config[k]) for k in numerical}
    vals['buffer_pct'] = _fraction(config['buffer_pct'])
    vals['move_trigger_pct'] = _fraction(config['move_trigger_pct'])
    for key, limit in (('cooldown_seconds', 86400), ('confirm_ticks', 8),
                       ('max_moves', 20)):
        _need(type(config[key]) is int and 1 <= config[key] <= limit,
              'INVALID_INTEGER_POLICY')
    _need(config['confirm_ticks'] >= 2 and config['cooldown_seconds'] >= 30,
          'MISSING_CONFIRMATION_OR_COOLDOWN')
    vals.update({k: config[k] for k in ('cooldown_seconds', 'confirm_ticks', 'max_moves')})
    lo, hi, ref = (vals[k] for k in ('lower', 'upper', 'reference_price'))
    buffer = ref * vals['buffer_pct']
    _need(lo < ref < hi and lo + buffer < ref < hi - buffer,
          'RANGE_OR_BUFFER_INVALID')
    _need(vals['grid_spacing'] < hi - lo and vals['move_distance'] < hi - lo,
          'GRID_OR_SHIFT_OUTSIDE_RANGE')
    # The Step06 MAE unit is a *toy fractional* assumption, not a calibrated
    # capital limit. Constrain test buffer but never claim liquidation safety.
    tail = max(route['heuristic_mae_p90'].values())
    _need(type(tail) in (float, int) and isfinite(tail) and
          vals['buffer_pct'] >= tail, 'BUFFER_BELOW_SYNTHETIC_TAIL')
    _need(vals['min_qty'] >= vals['lot_size'] and
          vals['rebuild_budget'] <= vals['risk_budget'],
          'CONTRACT_OR_BUDGET_INVALID')
    vals['move_cost'] = (vals['cancel_cost'] +
                         vals['rebuild_cost'] + vals['slippage_cost'])
    return vals


def _record(event):
    _need(type(event) is dict, 'EVENT_SCHEMA')
    kind = event.get('kind')
    common = {'event_id', 'kind', 'at', 'received_at', 'source_grade'}
    extra = ({'trade_price', 'mark_price'} if kind == 'TICK' else
             {'open', 'high', 'low', 'close', 'mark_close'} if kind == 'OHLC'
             else set())
    _need(kind in ('TICK', 'OHLC') and set(event) == common | extra,
          'EVENT_SCHEMA')
    _need(type(event['event_id']) is str and
          0 < len(event['event_id']) <= 128 and
          event['source_grade'] == 'SYNTHETIC_TEST_ONLY',
          'EVENT_SOURCE_OR_ID')
    at, received = s05.stamp(event['at']), s05.stamp(event['received_at'])
    _need(at <= received, 'EVENT_RECEIVED_BEFORE_OCCURRENCE')
    if kind == 'TICK':
        _positive(event['trade_price'])
        _positive(event['mark_price'])
    else:
        o, h, l, c, m = [_positive(event[k]) for k in
                          ('open', 'high', 'low', 'close', 'mark_close')]
        _need(l <= min(o, c, h) and h >= max(o, c, l),
              'INCONSISTENT_OHLC')
    return at, received


def research(ledger, vintage_ids, decision_at, config, events, *,
             allow_synthetic=False):
    """Return synthetic analysis only. Never grants funds, orders or real stops."""
    at = s05.stamp(decision_at)
    t = s05.iso(at)
    _need(type(allow_synthetic) is bool, 'SYNTHETIC_FLAG_TYPE')
    _need(type(ledger) is s05.ForecastLedger, 'FROZEN_LEDGER_REQUIRED')
    try:
        direction = s06.route(ledger, vintage_ids, t,
                              allow_synthetic=allow_synthetic)
    except (ValueError, TypeError, KeyError, OverflowError, sqlite3.Error):
        return _abstain(t, 'UPSTREAM_UNVERIFIED')
    if (not allow_synthetic or direction['status'] != 'SYNTHETIC_TEST_ONLY'
            or direction['decision'] == 'WAIT'
            or direction.get('numeric_direction_admitted') is not False
            or any(direction.get(k) != v for k, v in s06.SAFETY.items())):
        return _abstain(t, 'STEP06_NO_ADMITTED_SYNTHETIC_DIRECTION')
    if not isinstance(events, list) or len(events) > MAX_EVENTS:
        return _abstain(t, 'EVENT_LIMIT_OR_SCHEMA')
    try:
        source = ledger.forecast(vintage_ids[0])
        ref = _positive(source['reference_price'])
        p = _policy(config, direction, ref)
        lo, hi = p['lower'], p['upper']
        buffer = ref * p['buffer_pct']
        trigger = ref * p['move_trigger_pct']
        direction_name = direction['decision']
        _need(direction_name in ('LONG_GRID', 'SHORT_GRID', 'NEUTRAL_GRID'),
              'DIRECTION_NOT_ELIGIBLE')
        first_at = at
        last_event_at, last_received = at, at
        seen = {}
        journal = []
        unique = []
        phase = 'ACTIVE'
        frozen = False
        spent = 0.
        moves = 0
        streak = 0
        # State machine ingests events in supplied receipt order and refuses
        # hindsight sorting. Duplicates are ignored, conflicts fail closed.
        for event in events:
            event_at, received = _record(event)
            ident = event['event_id']
            if ident in seen:
                _need(seen[ident] == s05.digest(event),
                      'CONFLICTING_DUPLICATE_EVENT')
                continue
            _need(event_at > at and event_at >= last_event_at and
                  received >= last_received, 'EVENT_OUT_OF_ORDER_OR_PRE_DECISION')
            last_event_at, last_received = event_at, received
            seen[ident] = s05.digest(event)
            unique.append(seen[ident])
            if phase in ('BREACHED', 'AMBIGUOUS_ORDER', 'FROZEN_ADD'):
                # Persistent safety state cannot be reset by later prices.
                continue
            if event['kind'] == 'OHLC':
                high, low = event['high'], event['low']
                # No ordering is implied by same-bar high/low; bars are NEVER
                # treated as fills, migrations, or precise stop executions.
                touches_adverse = (
                    low <= lo + buffer if direction_name == 'LONG_GRID' else
                    high >= hi - buffer if direction_name == 'SHORT_GRID' else
                    low <= lo + buffer or high >= hi - buffer)
                touches_move = (
                    high >= hi + trigger if direction_name == 'LONG_GRID' else
                    low <= lo - trigger if direction_name == 'SHORT_GRID' else False)
                if touches_adverse or touches_move:
                    phase = 'AMBIGUOUS_ORDER'
                    frozen = True
                    journal.append(dict(event_id=ident, kind='AMBIGUOUS_ORDER',
                                        at=s05.iso(received),
                                        reason='INTRABAR_EVENT_ORDER_UNKNOWN'))
                continue
            trade, mark = event['trade_price'], event['mark_price']
            breach = (
                mark <= lo if direction_name == 'LONG_GRID' else
                mark >= hi if direction_name == 'SHORT_GRID' else
                mark <= lo or mark >= hi)
            adverse = (
                mark <= lo + buffer if direction_name == 'LONG_GRID' else
                mark >= hi - buffer if direction_name == 'SHORT_GRID' else
                mark <= lo + buffer or mark >= hi - buffer)
            if breach or adverse:
                phase = 'BREACHED' if breach else 'FROZEN_ADD'
                frozen = True
                journal.append(dict(event_id=ident, kind=phase,
                                    at=s05.iso(received),
                                    reason='MARK_ADVERSE_BOUNDARY'))
                continue
            favorable = (
                trade >= hi + trigger if direction_name == 'LONG_GRID' else
                trade <= lo - trigger if direction_name == 'SHORT_GRID' else False)
            streak = streak + 1 if favorable else 0
            if streak < p['confirm_ticks']:
                continue
            if moves >= p['max_moves']:
                phase = 'FROZEN_ADD'
                frozen = True
                journal.append(dict(event_id=ident, kind=phase,
                                    at=s05.iso(received),
                                    reason='MIGRATION_COUNT_LIMIT'))
                continue
            if received - first_at < timedelta(seconds=p['cooldown_seconds']):
                journal.append(dict(event_id=ident, kind='COOLDOWN',
                                    at=s05.iso(received)))
                continue
            if p['rebuild_budget'] - spent < p['move_cost']:
                phase = 'FROZEN_ADD'
                frozen = True
                journal.append(dict(event_id=ident, kind=phase,
                                    at=s05.iso(received),
                                    reason='CANCEL_REBUILD_SLIPPAGE_UNFUNDED'))
                continue
            shift = (p['move_distance'] if direction_name == 'LONG_GRID'
                     else -p['move_distance'])
            new_lo, new_hi = lo + shift, hi + shift
            if not (0 < new_lo < trade < new_hi and
                    new_lo + buffer < trade < new_hi - buffer):
                phase = 'FROZEN_ADD'
                frozen = True
                journal.append(dict(event_id=ident, kind=phase,
                                    at=s05.iso(received),
                                    reason='GAP_OR_UNSAFE_RECENTER'))
                continue
            lo, hi = new_lo, new_hi
            moves += 1
            spent += p['move_cost']
            streak = 0
            first_at = received
            journal.append(dict(event_id=ident, kind='MOVE_CANDIDATE',
                                at=s05.iso(received),
                                lower=lo, upper=hi,
                                cumulative_cost=spent))
        result = dict(schema=VERSION, status='SYNTHETIC_TEST_ONLY',
                      phase=phase, decision_at=t, instrument=direction['instrument'],
                      direction=direction_name, source_sha256=direction['output_sha256'],
                      policy_sha256=s05.digest(config),
                      observed_unique=len(unique), events_sha256=s05.digest(unique),
                      candidate=dict(lower=lo,upper=hi,
                                     reference_price=ref,
                                     spacing=p['grid_spacing'],
                                     move_count=moves, spent_synthetic=spent,
                                     synthetic_rebuild_budget=p['rebuild_budget'],
                                     add_frozen=frozen,
                                     executability='UNVERIFIED',
                                     mark_orderbook_margin='UNVERIFIED'),
                      journal=journal, trade_action='NO_TRADE',executable=False)
        return _seal(result)
    except (ValueError, TypeError, KeyError, OverflowError, sqlite3.Error):
        return _abstain(t, 'INVALID_UNTRUSTED_POLICY_OR_EVENTS')
