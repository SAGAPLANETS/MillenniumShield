"""Derive research grid bounds and stress paths from a routed forecast cohort."""
from ..forecast import step05_offline as v2


def plan(route, vintages, fee_rate, slippage_rate):
    if not vintages or 'cohort_sha256' not in route:
        return dict(status='ABSTAIN', reason=route['reason'], candidates=[], executable=False)
    v2.require(route['scope'] == 'SYNTHETIC' and route['cohort_sha256'] ==
               v2.digest([record['vintage_sha256'] for record in vintages]), 'GRID_ROUTE_COHORT_MISMATCH')
    forecast = next(record for record in vintages if record['horizon'] == '24H')
    short = next(record for record in vintages if record['horizon'] == '3H')
    d = forecast['distribution']
    reference = forecast['reference']['price']
    cost_floor = 2 * reference * (fee_rate + slippage_rate)
    downside = d['downside_quantiles']['0.9']
    upside = d['upside_quantiles']['0.9']
    scale = max(cost_floor * 4, reference * max(downside, upside, 0.004))
    offsets = {'LONG_GRID': (0.8, 1.2), 'SHORT_GRID': (1.2, 0.8), 'NEUTRAL_GRID': (1., 1.)}
    down, up = offsets.get(route['decision'], (1., 1.))
    lower, upper = reference - scale * down, reference + scale * up
    lower = max(reference * 0.1, lower)
    candidates = [dict(grid_count=count, spacing=(upper-lower)/count) for count in (4, 8, 12, 16)
                  if (upper - lower) / count > cost_floor]
    stress = {'DOWNSIDE': [reference, short['distribution']['price_quantiles']['0.1'],
                           reference*(1-downside), d['price_quantiles']['0.1']],
              'MEDIAN': [reference, short['distribution']['price_quantiles']['0.5'],
                         (reference+d['price_quantiles']['0.5'])/2, d['price_quantiles']['0.5']],
              'UPSIDE': [reference, short['distribution']['price_quantiles']['0.9'],
                         reference*(1+upside), d['price_quantiles']['0.9']]}
    if route['decision'] == 'WAIT':
        return dict(status='ABSTAIN', reason=route['reason'], candidates=[], stress_paths=stress,
                    reference=reference, route_sha256=v2.digest(route), executable=False)
    return dict(status='READY' if candidates else 'ABSTAIN', reason=None if candidates else 'ROUND_TRIP_COST_FLOOR',
                scope='SYNTHETIC', route_sha256=v2.digest(route), source_vintage=forecast['vintage_sha256'],
                reference=reference, lower=lower, upper=upper, candidates=candidates,
                stress_paths=stress, executable=False)
