"""Additive Step06–10/12 projections. No import by the official RUN or router."""
from datetime import timedelta
from decimal import Decimal

from ..forecast import countertrend as ct
from ..forecast import step05_offline as v2
from ..regime.countertrend_inputs import QUARTER
from ..step08 import optimizer, path_equity
from ..step09 import sandbox


def _marks(reference, offsets, low_first):
    marks = [(None, reference)]
    for index, (opening, high, low, close) in enumerate(offsets):
        clock = QUARTER*index
        first, second = (low, high) if low_first else (high, low)
        for offset, move in zip((0, 5, 10, 15), (opening, first, second, close), strict=True):
            marks.append((clock+timedelta(minutes=offset), v2.positive(reference*(1+move))))
    return marks


def _one_action_path(path, plan, context):
    issued_at, target_start, reference, current, multiplier, sign, cash_before = context
    policy = path_equity.POLICY
    fee, slip, funding_rate = (Decimal(str(policy[k])) for k in ('fee', 'slippage', 'funding_per_8h'))
    qty = plan['open_contracts']
    closed = plan.get('closed_contracts', Decimal(0))
    execution_notional = closed*multiplier*current
    fee_paid, slip_paid = execution_notional*fee, execution_notional*slip
    v2.require(fee_paid+slip_paid == plan.get('incurred_close_cost', Decimal(0)), 'EXECUTION_COST_RECONCILIATION')
    cash_after = plan['external_flows']+plan['realized_including_fees_funding']
    opening_pnl = plan['unrealized_pnl']
    funding_paid = Decimal(0)
    previous_at, previous_price = issued_at, current
    funding_at = issued_at.replace(hour=issued_at.hour//8*8, minute=0, second=0, microsecond=0)+timedelta(hours=8)
    points = []
    for index, (elapsed, price) in enumerate(path):
        at = issued_at if elapsed is None else target_start+elapsed
        mark = Decimal(str(price))/reference*current
        v2.require(previous_at <= at, 'NON_MONOTONIC_STRESS_PATH')
        settlements = []
        while funding_at <= at:
            portion = Decimal(str((funding_at-previous_at).total_seconds()))/Decimal(str((at-previous_at).total_seconds()))
            funding_mark = previous_price+(mark-previous_price)*portion
            amount = qty*multiplier*funding_mark*funding_rate
            funding_paid += amount
            if qty:
                settlements.append(dict(at=v2.iso(funding_at), mark=float(funding_mark), cost=float(amount)))
            funding_at += timedelta(hours=8)
        cash = cash_after-funding_paid
        notional = qty*multiplier*mark
        pnl = opening_pnl+sign*qty*multiplier*(mark-current)
        fee_reserve, slip_reserve = notional*fee, notional*slip
        equity = cash+pnl-fee_reserve-slip_reserve
        points.append(dict(at=v2.iso(at), mark=float(mark), open_contracts=str(qty),
                           closed_contracts_this_node=str(closed if index == 0 else Decimal(0)),
                           execution_at=v2.iso(issued_at) if index == 0 and closed else None,
                           execution_mark=float(current) if index == 0 and closed else None,
                           realized_close_pnl_this_node=float(cash_after-cash_before+fee_paid+slip_paid) if index == 0 else 0.,
                           execution_fee_this_node=float(fee_paid) if index == 0 else 0.,
                           execution_slippage_this_node=float(slip_paid) if index == 0 else 0.,
                           cash=float(cash), cash_after_initial_action=float(cash_after),
                           unrealized_pnl=float(pnl), net_equity=float(equity), notional=float(notional),
                           funding_events=settlements, funding_cost_reserve=float(funding_paid),
                           fee_exit_reserve=float(fee_reserve), slippage_exit_reserve=float(slip_reserve),
                           **path_equity._risk(float(equity), float(notional))))
        previous_at, previous_price = at, mark
    return points


def _inventory_result(scenario, reference, issued_at, target_start, trajectories):
    params = dict(ledger_raw=scenario.ledger_raw, ledger_sha256=scenario.ledger_sha256,
                  contract_spec=scenario.item['contract_spec'])
    snapshot = optimizer.frozen_snapshot(**params)
    v2.require(v2.stamp(snapshot['asof']) <= issued_at, 'INVENTORY_AFTER_ISSUE')
    current = snapshot['current_mark']
    policy = path_equity.POLICY
    # The frozen sandbox validates quantities and allocates the one initial
    # execution. The future price nodes only revalue that resulting inventory.
    initial = sandbox.simulate_five_actions(**params, target_mark=str(current),
                                            exit_fee_rate=str(policy['fee']), exit_slippage_rate=str(policy['slippage']))
    sign = Decimal(1 if snapshot['side'] == 'LONG' else -1)
    cash_before = snapshot['external_flows']+snapshot['realized_gross']+snapshot['fees']+snapshot['funding']
    context = (issued_at, target_start, Decimal(str(reference)), current, snapshot['ct_val'], sign, cash_before)
    actions = {}
    for action, plan in initial['actions'].items():
        rearm = action == 'EXIT_REARM'
        paths = []
        for name, marks in trajectories.items():
            points = _one_action_path(marks, plan, context) if plan.get('open_contracts') is not None else []
            first_cross = next((p['at'] for p in points if p['maintenance_crossed']), None)
            paths.append(dict(path=name, observations=len(points), points=points,
                              survival_proxy=not first_cross if points and not rearm else None,
                              first_maintenance_cross=first_cross,
                              minimum_net_equity=min((p['net_equity'] for p in points), default=None),
                              max_floating_loss=max((max(0., -p['unrealized_pnl']) for p in points), default=None),
                              maximum_initial_margin=max((p['initial_margin'] for p in points), default=None),
                              endpoint=points[-1] if points else None))
        observed = [row['survival_proxy'] for row in paths if row['survival_proxy'] is not None]
        status = 'BLOCKED_UNVERIFIED_REARM' if rearm else 'RESEARCH_READY' if observed else 'BLOCKED_MIN_SIZE'
        actions[action] = dict(status=status, evaluated_paths=len(observed), surviving_paths=sum(observed),
                               survival_ratio=sum(observed)/len(observed) if observed else None, paths=paths,
                               action_scope='EXIT_LEG_ONLY_NO_REARM' if rearm else 'INITIAL_ACTION_THEN_MARKS',
                               action_at=v2.iso(issued_at), cash_before_action=float(cash_before),
                               contracts_before_action=str(snapshot['qty']),
                               stop_add_flag=(action == 'STOP_ADD'))
    return dict(evidence_sha256=snapshot['evidence_sha256'], inventory_reference=float(current), actions=actions,
                final_action=None, executable=False,
                risk_basis='PRESSURE_TEST_NO_MODELED_NEW_FILLS_ORDER_BOOK_OR_LIQUIDATION_EXECUTION',
                weighting='UNWEIGHTED_STRESS_PATH_COUNTS_NOT_FORECAST_PROBABILITIES',
                cost_basis='ONE_INITIAL_EXECUTION_AND_GROSS_FUNDING_AT_UTC_BOUNDARIES_EXIT_RESERVE_SEPARATE')


def projection(vintage, *, lower_offset, upper_offset, inventory=None, prior=None):
    pin = ct.verify(vintage)
    snapshot = vintage['snapshot']
    prediction = vintage['prediction']
    issued = v2.stamp(snapshot['issued_at'])
    event = prediction.get('trend_event', {})
    reference = snapshot['reference']['price']
    v2.require(0 < lower_offset < 1 and upper_offset > 0, 'INVALID_GRID_RESEARCH_BOUNDS')
    lower, upper = reference*(1-lower_offset), reference*(1+upper_offset)
    support = prediction.get('stress_support') or {}
    trajectories = {f'{name}:{order}': _marks(reference, payload['relative_ohlc'], order == 'LOW_FIRST')
                    for name, payload in support.items() for order in ('LOW_FIRST', 'HIGH_FIRST')}
    crossings = {name: dict(lower=min(mark for _, mark in marks)<=lower,
                            upper=max(mark for _, mark in marks)>=upper)
                 for name, marks in trajectories.items()}
    stressed = None
    if inventory is not None and trajectories:
        v2.require(inventory.item['contract_spec']['instrument'] == snapshot['instrument'],
                   'RESEARCH_INVENTORY_INSTRUMENT_MISMATCH')
        stressed = _inventory_result(inventory, reference, issued, v2.stamp(vintage['target_start']), trajectories)
    rise = None
    probability = event.get('probability')
    if prior is not None:
        ct.verify(prior)
        v2.require((prior['snapshot']['instrument'], prior['model'], prior['horizon'], prior['threshold_policy'],
                    prior['snapshot']['anchor']) == (snapshot['instrument'], vintage['model'], vintage['horizon'],
                                                     vintage['threshold_policy'], snapshot['anchor'])
                   and v2.stamp(prior['snapshot']['issued_at']) < issued, 'PRIOR_VINTAGE_NOT_COMPARABLE')
        previous = prior['prediction'].get('trend_event', {}).get('probability')
        if previous is not None and probability is not None:
            rise = probability-previous
    directions = {track: payload.get('direction') for track, payload in snapshot['tracks'].items()}
    route = dict(official_route='WAIT', route_override=None, short_term={k: directions.get(k) for k in ('15m', '1H', '4H')},
                 longer_term={k: directions.get(k) for k in ('1D', '7D', '20D')}, conflict=snapshot['conflict'],
                 countertrend_probability=probability,
                 reason=event.get('reason') or prediction.get('reason') or 'RESEARCH_ONLY')
    incursions = [p for p in crossings.values() if p['lower'] or p['upper']]
    return dict(vintage_sha256=pin, source_grade=vintage['source_grade'], **ct.SAFETY,
                step06=route, step07=dict(lower=lower, upper=upper, crossings=crossings,
                                        reason=None if trajectories else 'REQUIRES_24H_PATH_SUPPORT'),
                step08=dict(status='RESEARCH_READY' if stressed else 'NOT_EVALUATED',
                            inventory_evidence_sha256=stressed['evidence_sha256'] if stressed else None,
                            risk_basis=stressed['risk_basis'] if stressed else None,
                            cost_basis=stressed['cost_basis'] if stressed else None,
                            existing_inventory_stress=stressed['actions']['CONTINUE']['paths'] if stressed else None),
                step09=stressed or dict(status='NOT_EVALUATED', reason='MATCHED_INVENTORY_AND_PATH_REQUIRED',
                                        final_action=None, executable=False),
                step10=dict(dispatch=False, trend_conflict=snapshot['conflict'], stress_boundary_touched=bool(incursions),
                            countertrend_probability_delta=rise, elevated=rise >= .2 if rise is not None else None),
                step12=dict(issued_at=snapshot['issued_at'], instrument=snapshot['instrument'],
                            evidence_state=prediction['status'], vintage_sha256=pin, source_grade=vintage['source_grade'],
                            long_direction=route['longer_term'], short_direction=route['short_term'],
                            probability=probability, magnitude=event.get('magnitude_quantiles'),
                            duration=event.get('duration'), resumption_and_reversal=event.get('resolution_conditional'),
                            reversal_confirmation=event.get('reversal'), lifecycle=prediction.get('tasks'),
                            resolution_within_window=event.get('resolution_within_window'),
                            adverse_path_risk={key: value for key, value in prediction.get('mae_mfe', {}).items()
                                               if key.endswith('MAE')}, abstention_reason=event.get('reason')))
