"""Route the nine persisted synthetic path vintages and the same Step04 state."""
from statistics import fmean

from . import router
from ..forecast import step05_offline as v2


def route(ledger, vintages, regime, decision):
    result = dict(scope='SYNTHETIC', as_of=v2.iso(decision), decision='WAIT',
                  reason='STEP04_BLOCKED_OR_MISMATCH', executable=False, **router.SAFETY)
    if regime['status'] != 'READY' or regime['scope'] != 'SYNTHETIC':
        return result
    if len(vintages) != len(v2.HORIZONS) or {item['horizon'] for item in vintages} != set(v2.HORIZONS):
        return dict(result, reason='NINE_HORIZON_COHORT_REQUIRED')
    references = {item['reference']['receipt_sha256'] for item in vintages}
    if len(references) != 1:
        return dict(result, reason='MIXED_REFERENCE_RECEIPTS')
    by_horizon = {}
    try:
        for vintage in vintages:
            pin = vintage['vintage_sha256']
            v2.require(pin == v2.digest({k: v for k, v in vintage.items() if k != 'vintage_sha256'}),
                       'VINTAGE_HASH_MISMATCH')
            projection = vintage['v2']
            actual = router._envelope(ledger.forecast(projection['vintage_id']), projection['vintage_id'], decision)
            v2.require(actual == projection and projection['feature_sha256'] == regime['feature_sha256']
                       and projection['mode'] == 'SYNTHETIC_TEST_ONLY'
                       and projection['horizon'] == vintage['horizon']
                       and vintage['scope'] == 'SYNTHETIC' and vintage['branch'] == 'B'
                       and vintage['as_of'] == result['as_of']
                       and vintage['regime_sha256'] == v2.digest(regime)
                       and vintage['input_sha256'] == regime['input_sha256'], 'STEP04_VINTAGE_MISMATCH')
            dist = vintage['distribution']
            v2.require(abs(sum(v2.unit(dist['direction'][name]) for name in ('UP', 'DOWN', 'RANGE'))-1)<1e-9
                       and dist['first_touch']['UP'] == projection['probabilities']['up_first']
                       and dist['downside_quantiles'] == projection['mae_quantiles'],
                       'PATH_DISTRIBUTION_MISMATCH')
            by_horizon[vintage['horizon']] = dist
    except (KeyError, TypeError, ValueError) as exc:
        return dict(result, reason=str(exc))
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
