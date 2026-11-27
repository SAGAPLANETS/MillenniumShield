"""Compare five existing-grid scenarios on the Step08 price paths."""
from . import sandbox
from ..forecast import step05_offline as v2
from ..step08.path_equity import POLICY, costs


def compare(scenario, grid, equity, route):
    v2.require(equity['grid_sha256'] == v2.digest(grid)
               and grid['route_sha256'] == v2.digest(route)
               and equity['inventory_sha256'] == scenario.ledger_sha256, 'ACTION_CHAIN_MISMATCH')
    paths = {}
    for label, marks in grid['stress_paths'].items():
        results = {action: [] for action in sandbox.ACTIONS}
        for i, price in enumerate(marks):
            comparison = sandbox.simulate_five_actions(
                ledger_raw=scenario.ledger_raw, ledger_sha256=scenario.ledger_sha256,
                contract_spec=scenario.item['contract_spec'], target_mark=str(price),
                exit_fee_rate=str(POLICY['fee']), exit_slippage_rate=str(POLICY['slippage']))
            for action, item in comparison['actions'].items():
                amount = item.get('exit_adjusted_equity')
                quantity = item.get('open_contracts')
                notional = (float(quantity)*float(scenario.item['contract_spec']['ct_val'])*price
                            if quantity is not None else None)
                net = None if amount is None else float(amount) - costs(notional, i)['funding_reserve']
                if action == 'CONTINUE':
                    expected = equity['existing_paths'][label]['points'][i]['net_equity']
                    v2.require(abs(expected-net)<1e-7, 'ACTION_EQUITY_CONTINUITY')
                results[action].append(dict(price=price, net_equity=net, status=item['status'],
                                            executable=False))
        paths[label] = results
    floors = {}
    for action in sandbox.ACTIONS:
        values = [item['net_equity'] for result in paths.values() for item in result[action]]
        floors[action] = min(values) if all(value is not None for value in values) else None
    opposing = ((equity['inventory_side'], route['decision']) in
                {('SHORT', 'LONG_GRID'), ('LONG', 'SHORT_GRID')})
    risk = any(row['maintenance_crossed'] for row in equity['existing_paths'].values())
    if risk:
        action = max((a for a in ('REDUCE', 'EXIT_NOW') if floors[a] is not None), key=floors.get)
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
