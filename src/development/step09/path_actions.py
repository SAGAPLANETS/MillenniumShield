"""Compare five existing-grid scenarios on the Step08 price paths."""
from . import sandbox
from ..forecast import step05_offline as v2
from ..step08.path_equity import POLICY, _risk


def compare(scenario, grid, equity, route):
    v2.require(equity['grid_sha256'] == v2.digest(grid)
               and grid['route_sha256'] == v2.digest(route)
               and equity['inventory_sha256'] == scenario.ledger_sha256, 'ACTION_CHAIN_MISMATCH')
    paths = {}
    for label, path in equity['existing_paths'].items():
        results = {action: [] for action in sandbox.ACTIONS}
        funding = dict.fromkeys(sandbox.ACTIONS, 0.0)
        for point in path['points']:
            price = point['price']
            comparison = sandbox.simulate_five_actions(
                ledger_raw=scenario.ledger_raw, ledger_sha256=scenario.ledger_sha256,
                contract_spec=scenario.item['contract_spec'], target_mark=str(price),
                exit_fee_rate=str(POLICY['fee']), exit_slippage_rate=str(POLICY['slippage']))
            for action, item in comparison['actions'].items():
                amount = item.get('exit_adjusted_equity')
                quantity = item.get('open_contracts')
                notional = (float(quantity)*float(scenario.item['contract_spec']['ct_val'])*price
                            if quantity is not None else None)
                if point['funding_tick'] and notional is not None:
                    funding[action] += notional * POLICY['funding_per_8h']
                net = None if amount is None else float(amount) - funding[action]
                if action == 'CONTINUE':
                    expected = point['net_equity']
                    v2.require(abs(expected-net)<1e-7, 'ACTION_EQUITY_CONTINUITY')
                risk = _risk(net, notional) if net is not None and notional is not None else {}
                results[action].append(dict(at=point['at'], price=price, net_equity=net, status=item['status'],
                                            open_contracts=str(quantity) if quantity is not None else None,
                                            funding_reserve=funding[action], reason=item.get('reason'),
                                            stop_adds=item.get('stop_adds', False), executable=False, **risk))
        paths[label] = results
    floors = {}
    for action in sandbox.ACTIONS:
        values = [item['net_equity'] for result in paths.values() for item in result[action]]
        floors[action] = min(values) if all(value is not None for value in values) else None
    opposing = ((equity['inventory_side'], route['decision']) in
                {('SHORT', 'LONG_GRID'), ('LONG', 'SHORT_GRID')})
    risk = any(row['maintenance_crossed'] for row in equity['existing_paths'].values())
    if risk:
        reduce_safe = floors['REDUCE'] is not None and all(
            not point['maintenance_crossed'] for path in paths.values() for point in path['REDUCE'])
        action = 'REDUCE' if reduce_safe and floors['REDUCE'] > floors['EXIT_NOW'] else 'EXIT_NOW'
        reason = 'STRESS_MAINTENANCE_BREACH'
    elif opposing:
        action = 'REDUCE' if floors['REDUCE'] is not None and floors['REDUCE'] > floors['CONTINUE'] else 'STOP_ADD'
        reason = 'FORECAST_OPPOSES_EXISTING_INVENTORY'
    elif route['decision'] == 'WAIT' or not equity['positive_increment']:
        action, reason = 'STOP_ADD', 'NO_ADMITTED_POSITIVE_INCREMENT_OR_ROUTE'
    else:
        action, reason = 'CONTINUE', 'OFFLINE_ROUTE_AND_COSTS_ALIGN'
    return dict(status='READY', scope='SYNTHETIC', paths=paths, worst_net_equity=floors,
                research_action=action, reason=reason, executable=False,
                exit_rearm='BLOCKED_UNVERIFIED_REARM', equity_sha256=v2.digest(equity))
