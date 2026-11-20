"""Step09 V3 frozen-inventory five-action synthetic stress comparison.

No implicit fills, no historical size repricing, no real liquidation claims.
All actions evaluate the SAME A6 ledger inventory snapshot. In particular,
EXIT_REARM is never executable and cannot erase negative equity.
"""
from decimal import Decimal, ROUND_FLOOR
from ..step08 import optimizer as o

SAFETY=dict(o.SAFETY,STEP09='V3_SYNTHETIC_ACTION_COMPARISON')
ACTIONS=('CONTINUE','STOP_ADD','REDUCE','EXIT_NOW','EXIT_REARM')


def _summary(snap,lots,realized_net,target,*,fee_rate,slippage_rate,
             is_open=True):
    price=o.dec(target,'target',positive=True)
    qty=sum((q for q,p in lots),Decimal(0))
    sign=Decimal(1) if snap['side']=='LONG' else Decimal(-1)
    floating=sum(((price-entry)*q*snap['ct_val']*sign
                   for q,entry in lots),Decimal(0))
    equity=snap['external_flows']+realized_net+floating
    notional=qty*snap['ct_val']*price
    estimated_future_exit=(notional*(fee_rate+slippage_rate)
                           if is_open and qty>0 else Decimal(0))
    return dict(status='SYNTHETIC_SCENARIO',
                external_flows=snap['external_flows'],
                realized_including_fees_funding=realized_net,
                unrealized_pnl=floating,open_contracts=qty,
                marked_equity=equity,
                estimated_future_exit_cost=estimated_future_exit,
                exit_adjusted_equity=equity-estimated_future_exit,
                liquidation_status='UNVERIFIED',
                executable=False,trading_action=None)


def simulate_five_actions(*, ledger_raw, ledger_sha256, contract_spec,
                          target_mark, exit_fee_rate, exit_slippage_rate,
                          reduce_fraction='0.5'):
    snap=o.frozen_snapshot(ledger_raw=ledger_raw,ledger_sha256=ledger_sha256,
                           contract_spec=contract_spec)
    target=o.dec(target_mark,'target_mark',positive=True)
    fee=o.dec(exit_fee_rate,'exit_fee_rate',nonnegative=True)
    slip=o.dec(exit_slippage_rate,'exit_slippage_rate',nonnegative=True)
    frac=o.dec(reduce_fraction,'reduce_fraction',positive=True)
    o._require(fee<1 and slip<1 and fee+slip>0 and frac<=1,'SCENARIO_RATE_RANGE')
    current=snap['current_mark']
    lots=snap['lots']
    real=snap['realized_gross']+snap['fees']+snap['funding']
    # Unobserved future pending orders cannot be presumed to fill.
    continue_res=_summary(snap,lots,real,target,fee_rate=fee,
                          slippage_rate=slip)
    continue_res['status']='UNOBSERVED_NEW_FILLS_NOT_ASSUMED'
    continue_res['new_fill_assumption']='ZERO_NO_ORDER_EVIDENCE'
    stop_res=_summary(snap,lots,real,target,fee_rate=fee,
                      slippage_rate=slip)
    stop_res['stop_adds']=True
    # Reduce only inventory that the frozen A6 fill record actually shows.
    new_lots=[]
    closed_lots=[]
    blocked_reduce=None
    for q,entry in lots:
        close_qty=(q*frac/snap['lot_sz']).to_integral_value(rounding=ROUND_FLOOR)*snap['lot_sz']
        remaining=q-close_qty
        if close_qty==0 or close_qty<snap['min_sz'] or (remaining>0 and remaining<snap['min_sz']):
            blocked_reduce='MIN_SIZE_OR_REDUCE_STEP'
            break
        o._require(close_qty<=q and o._multiple(close_qty,snap['lot_sz']),
                   'INVALID_REDUCE_QUANTITY')
        closed_lots.append((close_qty,entry))
        if remaining:new_lots.append((remaining,entry))
    if blocked_reduce:
        reduce_res=dict(status='BLOCKED_MIN_SIZE',reason=blocked_reduce,
                        executable=False,trading_action=None,
                        liquidation_status='UNVERIFIED',
                        marked_equity=None,open_contracts=None)
    else:
        sign=Decimal(1) if snap['side']=='LONG' else Decimal(-1)
        close_gross=sum(((current-p)*q*snap['ct_val']*sign
                         for q,p in closed_lots),Decimal(0))
        close_cost=sum((q*current*snap['ct_val']*(fee+slip)
                        for q,p in closed_lots),Decimal(0))
        reduce_res=_summary(snap,new_lots,real+close_gross-close_cost,
                            target,fee_rate=fee,slippage_rate=slip)
        reduce_res.update(closed_contracts=sum((q for q,p in closed_lots),Decimal(0)),
                          incurred_close_cost=close_cost,
                          execution_price_assumption='CURRENT_MARK_TOY_NO_LIQUIDITY')
    # Exit all original A6 inventory, not hypothetical inferred position sizes.
    sign=Decimal(1) if snap['side']=='LONG' else Decimal(-1)
    close_gross=sum(((current-p)*q*snap['ct_val']*sign
                     for q,p in lots),Decimal(0))
    close_cost=snap['qty']*snap['ct_val']*current*(fee+slip)
    exit_res=_summary(snap,(),real+close_gross-close_cost,target,
                      fee_rate=fee,slippage_rate=slip,is_open=False)
    exit_res.update(incurred_close_cost=close_cost,
                    execution_price_assumption='CURRENT_MARK_TOY_NO_LIQUIDITY',
                    closed_contracts=snap['qty'])
    rearm=dict(exit_res)
    rearm.update(status='BLOCKED_UNVERIFIED_REARM',
                 rearm_budget=exit_res['marked_equity'],
                 rearm_eligible=False,
                 reason=('NEGATIVE_OR_ZERO_EQUITY' if exit_res['marked_equity']<=0
                         else 'REAL_ACCOUNT_AND_REOPEN_COST_UNVERIFIED'),
                 hypothetical_reopen_cost='UNKNOWN_NOT_ZERO',
                 hypothetical_reopen_qty='UNKNOWN_NOT_ZERO')
    return dict(**SAFETY,status='SYNTHETIC_TEST_ONLY',
                evidence_sha256=snap['evidence_sha256'],
                contract_spec_version=snap['contract_spec_version'],
                source_current_mark=current,target_mark=target,
                existing_open_contracts=snap['qty'],
                existing_lots=snap['lots'],
                hypothetical_path='ONLY_SHOCK_AT_TARGET_NO_INTRABAR_EXECUTION',
                future_funding='UNKNOWN_NOT_ZERO',
                future_fill_fees='UNKNOWN_NO_FILL_EVIDENCE',
                liquidation_status='UNVERIFIED',executable=False,
                actions=dict(zip(ACTIONS,[continue_res,stop_res,reduce_res,
                                          exit_res,rearm])))
