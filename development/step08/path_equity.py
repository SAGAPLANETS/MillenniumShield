"""Cost and margin stress for observed synthetic inventory and proposed grid sizes."""
from decimal import Decimal, ROUND_FLOOR
from statistics import fmean

from . import optimizer
from ..forecast import step05_offline as v2


POLICY = dict(fee=0.0005, slippage=0.001, funding_per_8h=0.0001,
              leverage=3, maintenance=0.0075, capital_fraction=0.35)


def costs(notional, funding_periods):
    p = POLICY
    return dict(fees=notional*p['fee'], slippage=notional*p['slippage'],
                funding_reserve=notional*p['funding_per_8h']*funding_periods)


def _risk(equity, notional):
    initial = notional/POLICY['leverage']
    maintenance = notional*POLICY['maintenance']
    return dict(initial_margin=initial, maintenance_margin=maintenance,
                margin_available=equity-initial, maintenance_buffer=equity-maintenance,
                maintenance_crossed=equity<=maintenance and notional>0)


def _existing_path(snapshot, marks):
    points = []
    for index, price in enumerate(marks):
        equity = optimizer.mark_to_market(snapshot, str(price))
        notional = float(equity['open_contracts']*snapshot['ct_val'])*price
        friction = costs(notional, index)
        net = float(equity['marked_equity']) - sum(friction.values())
        points.append(dict(price=price, marked_equity=float(equity['marked_equity']), net_equity=net,
                           **friction, **_risk(net, notional)))
    return dict(points=points, minimum_net_equity=min(p['net_equity'] for p in points),
                maintenance_crossed=any(p['maintenance_crossed'] for p in points))


def _candidate(snapshot, grid, route, candidate, existing):
    ref = grid['reference']
    capital = float(snapshot['external_flows'])
    multiplier = snapshot['ct_val']
    lot = snapshot['lot_sz']
    max_margin = max(0.0, capital*POLICY['capital_fraction'])
    fraction = candidate['grid_count']/16
    unrounded = Decimal(str(max_margin*POLICY['leverage']*fraction/ref))/multiplier
    qty = (unrounded/lot).to_integral_value(rounding=ROUND_FLOOR)*lot
    exposure = float(qty*multiplier)
    sign = {'LONG_GRID': 1, 'SHORT_GRID': -1, 'NEUTRAL_GRID': 0}[route['decision']]
    increment = {}
    for label, marks in grid['stress_paths'].items():
        opening_cost = sum(costs(exposure*ref, 0).values())
        # A neutral grid stress has no directional benefit from unobserved fills.
        increment[label] = [sign*exposure*(price-ref) - opening_cost
                            - sum(costs(exposure*price, i).values())
                            for i, price in enumerate(marks)]
    worst = min(value + at['margin_available'] - exposure*at['price']/POLICY['leverage']
                for label, values in increment.items()
                for value, at in zip(values, existing[label]['points']))
    objective = fmean(values[-1] for values in increment.values())
    edge_per_grid = candidate['spacing'] - 2*ref*(POLICY['fee']+POLICY['slippage'])
    return dict(candidate, proposed_contracts=str(qty), proposed_notional=exposure*ref,
                initial_margin=exposure*ref/POLICY['leverage'], minimum_combined_margin=worst,
                per_unit_round_trip_edge=edge_per_grid, mean_endpoint_increment=objective,
                admissible=qty>=snapshot['min_sz'] and worst>0 and edge_per_grid>0,
                path_increment=increment)


def evaluate(scenario, grid, route):
    v2.require(grid['route_sha256'] == v2.digest(route), 'EQUITY_ROUTE_MISMATCH')
    snapshot = optimizer.frozen_snapshot(
        ledger_raw=scenario.ledger_raw, ledger_sha256=scenario.ledger_sha256,
        contract_spec=scenario.item['contract_spec'])
    v2.require(v2.stamp(snapshot['asof']) <= v2.stamp(route['as_of']), 'ACCOUNT_AFTER_DECISION')
    existing = {k:_existing_path(snapshot, path) for k,path in grid['stress_paths'].items()}
    candidates = [_candidate(snapshot, grid, route, choice, existing) for choice in grid['candidates']]
    admitted = [c for c in candidates if c['admissible']]
    optimum = max(admitted, key=lambda c: (c['mean_endpoint_increment'], c['minimum_combined_margin']), default=None)
    return dict(status='READY', scope='SYNTHETIC', policy=POLICY, inventory_sha256=snapshot['evidence_sha256'],
                inventory_side=snapshot['side'], grid_sha256=v2.digest(grid), existing_paths=existing,
                grid_candidates=candidates, optimal_grid=optimum,
                positive_increment=bool(optimum and optimum['mean_endpoint_increment']>0),
                funding_assumption='CONSERVATIVE_GROSS_COST_RESERVE_PER_8H',
                liquidation='MAINTENANCE_PROXY_ONLY', executable=False)
