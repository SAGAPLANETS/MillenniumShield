"""Cost and margin stress for observed synthetic inventory and proposed grid sizes."""
from datetime import timedelta
from decimal import Decimal, ROUND_FLOOR
from statistics import fmean

from . import optimizer
from ..forecast import step05_offline as v2


POLICY = dict(fee=0.0005, slippage=0.001, funding_per_8h=0.0001,
              leverage=3, maintenance=0.0075, capital_fraction=0.35)
FUNDING_INTERVAL = timedelta(hours=8)


def costs(notional):
    p = POLICY
    return dict(fees=notional*p['fee'], slippage=notional*p['slippage'])


def timed_path(nodes, decision_at):
    """Insert UTC funding settlements on a piecewise-linear synthetic path."""
    decision = v2.stamp(decision_at)
    v2.require(len(nodes) >= 2 and nodes[0]['role'] == 'ISSUANCE_REFERENCE'
               and v2.stamp(nodes[0]['at']) == decision, 'PATH_REFERENCE_TIME')
    settlement = decision.replace(hour=decision.hour // 8 * 8, minute=0, second=0, microsecond=0)
    settlement += FUNDING_INTERVAL
    previous_at, previous_price = decision, v2.positive(nodes[0]['price'])
    v2.require(v2.sha(nodes[0]['evidence_sha256']), 'PATH_REFERENCE_IDENTITY')
    points = [dict(nodes[0], funding_tick=False)]
    for node in nodes[1:]:
        v2.require(node['role'] == 'SYNTHETIC_FORECAST', 'FUTURE_OBSERVATION')
        v2.require(v2.stamp(node['issued_at']) <= decision and v2.sha(node['evidence_sha256']),
                   'INVALID_TIMESTAMP')
        at, price = v2.stamp(node['at']), v2.positive(node['price'])
        v2.require(previous_at < at, 'PATH_TIME_NOT_INCREASING')
        while settlement < at:
            weight = (settlement - previous_at) / (at - previous_at)
            points.append(dict(at=v2.iso(settlement), price=previous_price+(price-previous_price)*weight,
                               role='SYNTHETIC_INTERPOLATION', funding_tick=True))
            settlement += FUNDING_INTERVAL
        points.append(dict(node, funding_tick=settlement == at))
        if settlement == at:
            settlement += FUNDING_INTERVAL
        previous_at, previous_price = at, price
    return points


def _risk(equity, notional):
    initial = notional/POLICY['leverage']
    maintenance = notional*POLICY['maintenance']
    return dict(initial_margin=initial, maintenance_margin=maintenance,
                margin_available=equity-initial, maintenance_buffer=equity-maintenance,
                maintenance_crossed=equity<=maintenance and notional>0)


def _existing_path(snapshot, marks):
    points = []
    funding = 0.0
    for node in marks:
        price = node['price']
        equity = optimizer.mark_to_market(snapshot, str(price))
        notional = float(equity['open_contracts']*snapshot['ct_val'])*price
        if node['funding_tick']:
            funding += notional * POLICY['funding_per_8h']
        friction = costs(notional)
        net = float(equity['marked_equity']) - sum(friction.values()) - funding
        points.append(dict(node, marked_equity=float(equity['marked_equity']), net_equity=net,
                           funding_reserve=funding, **friction, **_risk(net, notional)))
    return dict(points=points, minimum_net_equity=min(p['net_equity'] for p in points),
                maintenance_crossed=any(p['maintenance_crossed'] for p in points))


def _grid_path(levels, marks, tranche, multiplier, lot):
    """Fill crossed synthetic limits in price order; track cash, inventory, and costs."""
    positions = [Decimal(0) for _ in levels]
    fees = slippage = funding = cash = 0.0
    events, points = [], []
    previous = marks[0]['price']
    for node in marks:
        price, at = node['price'], node['at']
        rising = price > previous
        active = []
        for index, (side, entry, exit_price) in enumerate(levels):
            closing = (side == 1 and rising) or (side == -1 and price < previous)
            limit = exit_price if closing else entry
            crossed = previous < limit <= price if rising else price <= limit < previous
            available = positions[index] if closing else tranche - positions[index]
            if crossed and available > 0:
                active.append((limit, index, closing, available))
        capacity = Decimal(str(node.get('fill_limit_contracts', tranche * len(levels))))
        capacity = (capacity / lot).to_integral_value(rounding=ROUND_FLOOR) * lot
        for limit, index, closing, available in sorted(active, reverse=not rising):
            filled = min(available, capacity)
            if filled <= 0:
                break
            side, entry, _ = levels[index]
            amount = float(filled * multiplier)
            friction = costs(amount * limit)
            cash -= sum(friction.values())
            fees += friction['fees']
            slippage += friction['slippage']
            if closing:
                cash += side * amount * (limit - entry)
            positions[index] += -filled if closing else filled
            capacity -= filled
            events.append(dict(at=at, action='CLOSE' if closing else 'OPEN', level=index,
                               price=limit, contracts=str(filled), partial=filled < available, **friction))
        gross_contracts = sum(positions)
        notional = float(gross_contracts * multiplier) * price
        if node['funding_tick']:
            debit = notional * POLICY['funding_per_8h']
            cash -= debit
            funding += debit
        floating = sum(side * float(qty * multiplier) * (price - entry)
                       for qty, (side, entry, _) in zip(positions, levels))
        net = cash + floating - sum(costs(notional).values())
        points.append(dict(at=at, price=price, net_equity=net, cash_delta=cash,
                           open_contracts=str(gross_contracts), fees=fees, slippage=slippage,
                           funding_reserve=funding, **_risk(net, notional)))
        previous = price
    for index, qty in enumerate(positions):
        for action, remaining in (('CANCEL_OPEN', tranche - qty), ('CANCEL_CLOSE', qty)):
            if remaining > 0:
                events.append(dict(at=marks[-1]['at'], action=action, level=index, contracts=str(remaining)))
    return dict(points=points, events=events)


def _candidate(snapshot, grid, route, candidate, existing, paths):
    ref = grid['reference']
    capital = float(snapshot['external_flows'])
    multiplier = snapshot['ct_val']
    lot = snapshot['lot_sz']
    max_margin = max(0.0, capital*POLICY['capital_fraction'])
    fraction = candidate['grid_count']/16
    unrounded = Decimal(str(max_margin*POLICY['leverage']*fraction/ref))/multiplier
    qty = (unrounded/lot).to_integral_value(rounding=ROUND_FLOOR)*lot
    levels = []
    for index in range(candidate['grid_count']):
        lower = grid['lower'] + index * candidate['spacing']
        upper = lower + candidate['spacing']
        if lower < ref and route['decision'] != 'SHORT_GRID':
            levels.append((1, lower, upper))
        elif upper > ref and route['decision'] != 'LONG_GRID':
            levels.append((-1, upper, lower))
    tranche = ((qty / max(1, len(levels))) / lot).to_integral_value(rounding=ROUND_FLOOR) * lot
    if tranche < snapshot['min_sz']:
        tranche = Decimal(0)
    simulation = {label: _grid_path(levels, marks, tranche, multiplier, lot) for label, marks in paths.items()}
    increment = {label: [at['net_equity'] for at in path['points']] for label, path in simulation.items()}
    worst = min(at['margin_available'] + current['margin_available']
                for label, path in simulation.items()
                for at, current in zip(path['points'], existing[label]['points']))
    qty = tranche * len(levels)
    exposure = float(qty*multiplier)
    objective = fmean(values[-1] for values in increment.values())
    edge_per_grid = candidate['spacing'] - 2*ref*(POLICY['fee']+POLICY['slippage'])
    return dict(candidate, proposed_contracts=str(qty), proposed_notional=exposure*ref,
                initial_margin=exposure*ref/POLICY['leverage'], minimum_combined_margin=worst,
                per_unit_round_trip_edge=edge_per_grid, mean_endpoint_increment=objective,
                admissible=tranche>=snapshot['min_sz'] and worst>0 and edge_per_grid>0,
                path_increment=increment, simulation=simulation)


def evaluate(scenario, grid, route):
    v2.require(grid['route_sha256'] == v2.digest(route), 'EQUITY_ROUTE_MISMATCH')
    snapshot = optimizer.frozen_snapshot(
        ledger_raw=scenario.ledger_raw, ledger_sha256=scenario.ledger_sha256,
        contract_spec=scenario.item['contract_spec'])
    v2.require(v2.stamp(snapshot['asof']) <= v2.stamp(route['as_of']), 'ACCOUNT_AFTER_DECISION')
    paths = {k:timed_path(path, route['as_of']) for k,path in grid['stress_paths'].items()}
    existing = {k:_existing_path(snapshot, path) for k,path in paths.items()}
    candidates = [_candidate(snapshot, grid, route, choice, existing, paths) for choice in grid['candidates']]
    admitted = [c for c in candidates if c['admissible']]
    optimum = max(admitted, key=lambda c: (c['mean_endpoint_increment'], c['minimum_combined_margin']), default=None)
    return dict(status='READY', scope='SYNTHETIC', policy=POLICY, inventory_sha256=snapshot['evidence_sha256'],
                inventory_side=snapshot['side'], grid_sha256=v2.digest(grid), existing_paths=existing,
                grid_candidates=candidates, optimal_grid=optimum,
                positive_increment=bool(optimum and optimum['mean_endpoint_increment']>0),
                funding_assumption='CONSERVATIVE_GROSS_COST_RESERVE_AT_UTC_00_08_16',
                execution_assumption='SYNTHETIC_CROSSED_LIMITS_WITHOUT_QUEUE_OR_REAL_LIQUIDITY',
                liquidation='MAINTENANCE_PROXY_ONLY', executable=False)
