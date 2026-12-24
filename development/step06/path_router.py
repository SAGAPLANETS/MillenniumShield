"""Route the nine persisted synthetic path vintages and the same Step04 state."""
import hashlib
import json
import sqlite3
from statistics import fmean

from . import router
from ..forecast import feature_study, path_research, step05_offline as v2
from ..regime import research_inputs


class _FieldMismatch(ValueError):
    def __init__(self, reason, field):
        super().__init__(reason)
        self.field = field


def _match(actual, expected, reason, field):
    if actual != expected:
        raise _FieldMismatch(reason, field)


def _verify(ledger, branches, regime, decision, source_raw, trusted_source_sha256, source_gate,
            include_feature_candidate, study_sha256):
    required = {'A', 'B', 'C'} if include_feature_candidate else {'A', 'B'}
    v2.require(type(branches) is dict and set(branches) == required, 'PAIRING_MISMATCH')
    for branch, vintages in branches.items():
        v2.require(len(vintages) == len(v2.HORIZONS)
                   and {item['horizon'] for item in vintages} == set(v2.HORIZONS),
                   'NINE_HORIZON_COHORT_REQUIRED')
        for item in vintages:
            pin = item['vintage_sha256']
            v2.require(pin == v2.digest({k: v for k, v in item.items() if k != 'vintage_sha256'}),
                       'VINTAGE_HASH_MISMATCH')
            v2.require(item['branch'] == branch, 'PAIRING_MISMATCH')
    v2.require(type(source_raw) is bytes and v2.sha(trusted_source_sha256), 'SOURCE_ANCHOR_REQUIRED')
    _match(hashlib.sha256(source_raw).hexdigest(), trusted_source_sha256, 'INPUT_HASH_MISMATCH', 'source_raw')
    v2.require(type(ledger) is v2.ForecastLedger, 'FROZEN_LEDGER_REQUIRED')
    issued = v2.stamp(regime['as_of'])
    v2.require(issued <= decision, 'INVALID_TIMESTAMP')
    bars = [path_research.Bar(**json.loads(line)) for line in source_raw.splitlines()]
    for bar in bars:
        _, closed, received = bar.clocks()
        _match(closed <= issued, True, 'FUTURE_OBSERVATION', 'close_at')
        _match(received <= issued, True, 'RECEIPT_LATE', 'received_at')
    actual_regime, visible = research_inputs.synthetic_regime(bars, issued, source_gate=source_gate)
    v2.require(actual_regime == regime, 'STEP04_VINTAGE_MISMATCH')
    expected, cohorts = path_research.issue(None, visible, issued, actual_regime, actual_regime['input_sha256'])
    if include_feature_candidate:
        expected['C'], audit = feature_study.run(None, visible, issued, actual_regime, expected, cohorts)
        _match(study_sha256, v2.digest(audit), 'FEATURE_STUDY_MISMATCH', 'feature-study.json')
    for branch, vintages in branches.items():
        by_horizon = {item['horizon']: item for item in expected[branch]}
        for item in vintages:
            model = by_horizon[item['horizon']]
            fields = (('input_sha256', 'INPUT_HASH_MISMATCH'), ('model_sha256', 'MODEL_VERSION_MISMATCH'),
                      ('cohort_sha256', 'PAIRING_MISMATCH'))
            for field, reason in fields:
                _match(item[field], model[field], reason, field)
            _match(item['v2']['issued_at'], model['v2']['issued_at'], 'INVALID_TIMESTAMP', 'v2.issued_at')
            _match(item['as_of'], model['as_of'], 'INVALID_TIMESTAMP', 'as_of')
            for field, reason in (('direction', 'PROBABILITY_MISMATCH'), ('upside_quantiles', 'TAIL_RISK_MISMATCH'),
                                  ('return_quantiles', 'QUANTILE_MISMATCH')):
                _match(item['distribution'][field], model['distribution'][field], reason, 'distribution.'+field)
            _match(item['distribution']['price_distribution'], model['distribution']['price_distribution'],
                   'PATH_DISTRIBUTION_MISMATCH', 'distribution.price_distribution')
            v2.require(v2.encode(item) == v2.encode(model), 'PATH_DISTRIBUTION_MISMATCH')
            projection = model['v2']
            actual = router._envelope(ledger.forecast(projection['vintage_id']), projection['vintage_id'], decision)
            v2.require(actual == projection, 'STEP04_VINTAGE_MISMATCH')
    return expected


def route(ledger, branches, regime, decision, *, source_raw=None, trusted_source_sha256=None,
          source_gate=None, input_run_id=None, include_feature_candidate=False, study_sha256=None):
    result = dict(scope='SYNTHETIC', as_of=v2.iso(decision), decision='WAIT',
                  reason='STEP04_BLOCKED_OR_MISMATCH', executable=False,
                  input_run_id=input_run_id, trusted_source_sha256=trusted_source_sha256, **router.SAFETY)
    try:
        if regime['status'] != 'READY' or regime['scope'] != 'SYNTHETIC':
            return result
        expected = _verify(ledger, branches, regime, decision, source_raw, trusted_source_sha256, source_gate,
                           include_feature_candidate, study_sha256)
    except KeyError as exc:
        return dict(result, reason='MISSING_REQUIRED_FIELD', rejected_field=str(exc.args[0]))
    except _FieldMismatch as exc:
        return dict(result, reason=str(exc), rejected_field=exc.field)
    except (TypeError, ValueError, ArithmeticError, sqlite3.Error) as exc:
        return dict(result, reason=str(exc))
    primary = _decision(result, expected['B'], branches['B'], regime)
    if include_feature_candidate:
        primary['feature_candidate'] = _decision(result, expected['C'], branches['C'], regime)
    return primary


def _decision(result, expected, vintages, regime):
    by_horizon = {item['horizon']: item['distribution'] for item in expected}
    edges = {h: row['direction']['UP']-row['direction']['DOWN'] for h,row in by_horizon.items()}
    edge = fmean(edges[h] for h in router.SHORT_HORIZONS)
    confirmation = fmean(edges[h] for h in router.CONFIRM_HORIZONS)
    tail = max(max(by_horizon[h]['downside_quantiles']['0.9'], by_horizon[h]['upside_quantiles']['0.9'])
               for h in ('6H', '12H', '24H'))
    drift, flow = regime['drift'], regime['flow_imbalance']
    regime_code = regime['math']['classification'].get('code')
    volatility_limit = 0.0075 if regime_code == 'R3' else 0.012
    daily = by_horizon['24H']['return_quantiles']
    narrow_two_sided = daily['0.1'] < 0 < daily['0.9'] and abs(daily['0.5']) < 0.0075
    if regime['volatility'] > volatility_limit or tail > 0.16:
        direction, reason = 'WAIT', 'MARKET_OR_PATH_RISK_LIMIT'
    elif edge > 0.45 and confirmation > 0.35 and drift > 0 and flow > 0:
        direction, reason = 'LONG_GRID', 'ENDPOINT_AND_MARKET_STATE_ALIGN_UP'
    elif edge < -0.45 and confirmation < -0.35 and drift < 0 and flow < 0:
        direction, reason = 'SHORT_GRID', 'ENDPOINT_AND_MARKET_STATE_ALIGN_DOWN'
    elif narrow_two_sided and tail < 0.025 and abs(drift) < 0.0005 and regime['volatility'] < 0.003:
        direction, reason = 'NEUTRAL_GRID', 'LOW_DRIFT_AND_BOUNDED_TWO_SIDED_INTERVAL'
    else:
        direction, reason = 'WAIT', 'FORECAST_AND_MARKET_STATE_CONFLICT'
    return dict(result, decision=direction, reason=reason, short_edge=edge,
                confirmation_edge=confirmation, tails24h=tail, regime_code=regime_code,
                cohort_sha256=v2.digest([v['vintage_sha256'] for v in vintages]),
                regime_sha256=v2.digest(regime))
