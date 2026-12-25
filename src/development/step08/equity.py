"""Step08: flow-neutral, full-cost *scenario* comparison over frozen A6 ledgers.

No market fetching, no implicit fills, no account reads, no liquidation estimates.
Existing A6 grid.py and optimization.py remain unmodified.
"""
from decimal import Decimal, ROUND_DOWN, localcontext
from ..a6 import grid

PROFILE = 'STEP08_EXIT_ADJUSTED_EQUITY_V1'
BLOCKED = 'BLOCKED_MISSING_VALIDATED_LEDGER'
SAFETY = dict(grid.SAFETY, STEP05_REAL_FORECAST='ABSTAIN',
              STEP06='NOT_AUTHORIZED', STEP08_EXECUTION='OFFLINE_RESEARCH_ONLY')


def quantity_floor(requested, lot_size):
    """Decimal floor, never nearest rounding; reject orders smaller than lotSz."""
    qty, step = grid.num(requested, True), grid.num(lot_size, True)
    value = (qty / step).to_integral_value(rounding=ROUND_DOWN) * step
    grid.require(value > 0 and value <= qty and value % step == 0,
                 'LOT_SIZE_ROUNDED_TO_ZERO')
    return value


def _amount(value, *, nonnegative=False, positive=False):
    result = grid.num(value, positive)
    grid.require(not nonnegative or result >= 0, 'NEGATIVE_AMOUNT')
    return result


def _ledger(candidate, rounded, step, cutoff):
    ledger = candidate['ledger']
    grid.require(isinstance(ledger, dict) and
                 ledger.get('schema') == 'A6_GRID_EVENTS_V1' and
                 ledger.get('source') == 'SYNTHETIC_REPLAY' and
                 ledger.get('as_of') == cutoff, 'UNADMITTED_LEDGER_SOURCE_OR_TIME')
    events = ledger['events']
    grid.require(events and events[-1]['type'] == 'PRICE_MARK' and
                 events[-1]['at'] == cutoff, 'FINAL_MARK_REQUIRED')
    current_order = None
    for e in events:
        if e['type'] in ('BOT_START', 'ADD_STRATEGY_INVESTMENT'):
            current_order = _amount(e['order_qty'], positive=True)
            grid.require(current_order == rounded, 'CONFIGURED_ORDER_QTY_NOT_FLOORED')
        if e['type'] == 'GRID_ORDER_FILLED':
            size = _amount(e['qty'], positive=True)
            group = _amount(e['group_qty'], positive=True)
            grid.require(size % step == 0 and group % step == 0,
                         'FILL_QTY_NOT_LOT_MULTIPLE')
            grid.require('order_qty' in e and
                         _amount(e['order_qty'], positive=True) == current_order,
                         'EXPLICIT_FROZEN_ORDER_QTY_REQUIRED')
    raw = grid.encoded(ledger)
    report = grid.calculate(raw, grid.sha(raw))
    grid.require(report['fills_without_explicit_fee'] == 0, 'MISSING_EXECUTED_FEES')
    grid.require(report['rows'][-1]['mark_at'] == cutoff, 'STALE_MARK')
    grid.require(report['status'] == 'SCENARIO_ONLY' and
                 report['exchange_reconciliation'] == 'EXCHANGE_RECONCILIATION_UNVERIFIED',
                 'UNVERIFIED_EXCHANGE_SCOPE')
    return report


def compare(raw, expected_sha256):
    """Compare same-mark synthetic candidates, never claim a real-world optimum.

    Input: UTF-8 strict JSON bytes, SHA pinned; all money/quantities as decimal strings.
    Per-candidate prior executed fees and funding come from frozen A6 ledger.
    Hypothetical future exit fees and slippage are separate cost assumptions.
    Objective is TOTAL marked PnL less future exit cost, *not* completed grid profit.
    """
    grid.require(isinstance(raw, bytes) and len(raw) <= 2_000_000 and
                 grid.sha(raw) == expected_sha256, 'INPUT_SHA')
    with localcontext() as ctx:
        ctx.prec = 88
        doc = grid.parse(raw)
        grid.require(isinstance(doc, dict) and set(doc) ==
                     {'schema', 'source', 'as_of', 'constraints', 'candidates'} and
                     doc['schema'] == 'STEP08_GRID_EQUITY_COMPARE_V1',
                     'STEP08_SCHEMA')
        grid.utc(doc['as_of'])
        grid.require(doc['source'] in ('SYNTHETIC_REPLAY', 'NO_MARKET_DATA'),
                     'SOURCE_NOT_ADMITTED')
        if doc['source'] == 'NO_MARKET_DATA':
            grid.require(doc['candidates'] == [], 'NO_DATA_HAS_CANDIDATES')
            return dict(status=BLOCKED, true_optimum='NOT_IDENTIFIED',
                        synthetic_winner=None, candidates=[], **SAFETY)
        policy = doc['constraints']
        grid.require(isinstance(policy, dict) and set(policy) ==
                     {'minimum_completed_groups', 'minimum_final_equity',
                      'max_sampled_notional_over_equity'}, 'CONSTRAINT_SCHEMA')
        minimum = policy['minimum_completed_groups']
        grid.require(type(minimum) is int and 0 <= minimum <= 1000,
                     'MIN_GROUPS')
        min_equity = _amount(policy['minimum_final_equity'], nonnegative=True)
        max_ratio = _amount(policy['max_sampled_notional_over_equity'], positive=True)
        entries = doc['candidates']
        grid.require(isinstance(entries, list) and 1 <= len(entries) <= 50,
                     'CANDIDATE_COUNT')
        results, seen, reference = [], set(), None
        for candidate in entries:
            grid.require(isinstance(candidate, dict) and set(candidate) ==
                         {'id', 'grids', 'requested_order_qty', 'lot_size',
                          'exit_fee_rate', 'exit_slippage_rate', 'ledger'},
                         'CANDIDATE_SCHEMA')
            name = grid.token(candidate['id'])
            grids = candidate['grids']
            grid.require(name not in seen and type(grids) is int and 2 <= grids <= 1000,
                         'DUPLICATE_OR_INVALID_CANDIDATE')
            seen.add(name)
            step = _amount(candidate['lot_size'], positive=True)
            rounded = quantity_floor(candidate['requested_order_qty'], candidate['lot_size'])
            fee = _amount(candidate['exit_fee_rate'], nonnegative=True)
            slip = _amount(candidate['exit_slippage_rate'], nonnegative=True)
            grid.require(fee < 1 and slip < 1, 'EXIT_COST_RATE_RANGE')
            model = _ledger(candidate, rounded, step, doc['as_of'])
            end = model['rows'][-1]
            beginning = model['rows'][0]
            # Same contract units and observed mark path, not just final price.
            # A common sparse path still cannot certify unobserved intrabar risk.
            first_event = candidate['ledger']['events'][0]
            multiplier = _amount(first_event['multiplier'], positive=True)
            mark_path = tuple((e['at'], _amount(e['price'], positive=True))
                              for e in candidate['ledger']['events']
                              if e['type'] in ('BOT_START', 'PRICE_MARK'))
            identity = (model['instrument'], model['side'], model['as_of'],
                        beginning['initial_investment'], end['mark'], end['mark_at'],
                        multiplier, first_event['at'], mark_path)
            grid.require(reference is None or identity == reference,
                         'NONCOMPARABLE_MARK_OR_CAPITAL')
            reference = identity
            total = _amount(end['total_pnl'])
            paired = _amount(end['completed_grid_profit'])
            unpaired = _amount(end['unpaired_pnl'])
            grid.require(paired + unpaired == total, 'BUCKET_IDENTITY')
            flows = _amount(end['net_external_flows'])
            equity = _amount(end['scenario_equity'])
            grid.require(equity - flows == total, 'FLOW_NEUTRAL_IDENTITY')
            quantity = _amount(end['open_position_qty'], nonnegative=True)
            mark = _amount(end['mark'], positive=True)
            notional = quantity * mark * multiplier
            fee_est = notional * fee
            slip_est = notional * slip
            unwind_est = fee_est + slip_est
            exit_adjusted = total - unwind_est
            # Sparse marks only. Do not infer intrabar MAE, maintenance margin,
            # exchange liquidation, executable order book depth or final safety.
            sampled_ratios = []
            for row in model['rows']:
                e = _amount(row['scenario_equity'])
                n = _amount(row['scenario_notional'], nonnegative=True)
                sampled_ratios.append(n/e if e > 0 else None)
            worst = None if None in sampled_ratios else max(sampled_ratios)
            gates = []
            if end['completed_groups'] < minimum:
                gates.append('MIN_COMPLETED_GROUPS')
            if equity < min_equity or equity <= 0:
                gates.append('MIN_FINAL_EQUITY')
            if equity - unwind_est < min_equity or equity - unwind_est <= 0:
                gates.append('MIN_EXIT_ADJUSTED_EQUITY')
            if worst is None or worst > max_ratio:
                gates.append('SAMPLED_EXPOSURE_TO_EQUITY_LIMIT')
            results.append(dict(
                id=name, grids=grids, requested_order_qty=candidate['requested_order_qty'],
                order_qty_floored=str(rounded), lot_size=str(step), initial_equity=str(beginning['initial_investment']),
                external_flows=str(flows), marked_equity=str(equity),
                completed_groups=end['completed_groups'], completed_grid_net=str(paired),
                unpaired_net_including_funding=str(unpaired), realized_gross=str(end['realized_gross']),
                executed_fees=str(end['fees']), funding=str(end['funding']),
                open_unrealized=str(end['open_position_unrealized_pnl']),
                total_marked_pnl=str(total), open_notional_at_mark=str(notional),
                estimated_exit_fee=str(fee_est), estimated_exit_slippage=str(slip_est),
                estimated_unwind_cost=str(unwind_est), exit_adjusted_pnl=str(exit_adjusted),
                exit_adjusted_equity=str(equity-unwind_est),
                max_sampled_notional_over_equity=None if worst is None else str(worst),
                eligible=not gates, rejection_reasons=gates,
                accounting='A6_INTERNAL_RECONSTRUCTION_NOT_EXCHANGE_RECONCILIATION',
                liquidation='UNVERIFIED_NO_MAINTENANCE_MARGIN',
                exit_costs='ASSUMED_FUTURE_COSTS_NOT_EXECUTION_PROOF',
                input_sha256=model['input_sha256']))
        eligible = [r for r in results if r['eligible']]
        # Lower notional-equity ratio breaks equal-performance ties, then fewer grids.
        best = min(eligible, key=lambda r: (
            -Decimal(r['exit_adjusted_pnl']),
            Decimal(r['max_sampled_notional_over_equity']),
            r['grids'], r['id'])) if eligible else None
        report = dict(schema='STEP08_COMPARISON_REPORT_V1', profile=PROFILE,
                      status='SYNTHETIC_ONLY' if best else 'NO_ELIGIBLE_SYNTHETIC_CANDIDATE',
                      true_optimum='NOT_IDENTIFIED',
                      synthetic_winner=best['id'] if best else None,
                      objective='MAX_FLOW_NEUTRAL_EXIT_ADJUSTED_PNL',
                      market_path='SPARSE_MARK_ONLY_NO_INTRABAR_ASSURANCE',
                      as_of=doc['as_of'], source=doc['source'],
                      input_sha256=expected_sha256, candidates=results, **SAFETY)
        report['output_sha256'] = grid.sha(grid.encoded(report))
        return report
