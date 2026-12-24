"""Derive research grid bounds and stress paths from a routed forecast cohort."""
from ..forecast import step05_offline as v2


def plan(route, vintages, fee_rate, slippage_rate):
    if not vintages or 'cohort_sha256' not in route:
        return dict(status='ABSTAIN', reason=route['reason'], candidates=[], executable=False)
    v2.require(route['scope'] == 'SYNTHETIC' and route['cohort_sha256'] ==
               v2.digest([record['vintage_sha256'] for record in vintages]), 'GRID_ROUTE_COHORT_MISMATCH')
    by_horizon = {record['horizon']: record for record in vintages}
    forecast = by_horizon['24H']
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
    stress = {}
    for label, level in (('DOWNSIDE', '0.1'), ('MEDIAN', '0.5'), ('UPSIDE', '0.9')):
        nodes = [dict(at=route['as_of'], price=reference, role='ISSUANCE_REFERENCE',
                      evidence_sha256=forecast['reference']['receipt_sha256'])]
        for horizon in ('3H', '12H', '24H'):
            record = by_horizon[horizon]
            nodes.append(dict(at=record['v2']['target_end'], role='SYNTHETIC_FORECAST',
                              issued_at=record['v2']['issued_at'], evidence_sha256=record['vintage_sha256'],
                              price=record['distribution']['price_quantiles'][level]))
        stress[label] = nodes
    if route['decision'] == 'WAIT':
        return dict(status='ABSTAIN', reason=route['reason'], candidates=[], stress_paths=stress,
                    reference=reference, route_sha256=v2.digest(route), executable=False)
    return dict(status='READY' if candidates else 'ABSTAIN', reason=None if candidates else 'ROUND_TRIP_COST_FLOOR',
                scope='SYNTHETIC', route_sha256=v2.digest(route), source_vintage=forecast['vintage_sha256'],
                reference=reference, lower=lower, upper=upper, candidates=candidates,
                stress_paths=stress, executable=False)
