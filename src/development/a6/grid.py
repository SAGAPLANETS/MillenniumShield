"""Offline linear USDT grid attribution. No connection, execution or pricing engine."""
import argparse, hashlib, json, re
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from pathlib import Path

PROFILE='LINEAR_USDT_EXPLICIT_GRID_GROUP_V1'
SAFETY=dict(PIT_VALID=0,REAL_ACCOUNT_VALIDATED='NO',FORMAL_TRADE_PERMISSION='DENY',
            AUTO_TRADE='PROHIBITED',PREDICTIVE_EDGE='INSUFFICIENT_EVIDENCE')
ZERO=Decimal(0)
def require(ok,code):
    if not ok:raise ValueError(code)
def obj(items):
    d=dict(items);require(len(d)==len(items),'DUPLICATE_JSON_KEY');return d
def parse(raw):
    return json.loads(raw,object_pairs_hook=obj,parse_constant=lambda _:require(False,'NONFINITE'))
def encoded(d):
    return json.dumps(d,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False,
                      default=lambda n:format(n,'f') if isinstance(n,Decimal) else n).encode()
def sha(raw):return hashlib.sha256(raw).hexdigest()
def num(s,positive=False):
    require(isinstance(s,str) and re.fullmatch(r'-?[0-9]{1,12}(?:\.[0-9]{1,8})?',s),'DECIMAL_FORMAT_OR_SCALE')
    d=Decimal(s);require(not positive or d>0,'POSITIVE_REQUIRED');return d
def utc(s):
    require(isinstance(s,str) and re.fullmatch(r'20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z',s),'UTC_REQUIRED')
    return datetime.fromisoformat(s[:-1]+'+00:00')
def token(v):
    require(isinstance(v,str) and re.fullmatch('[A-Za-z0-9_-]{1,64}',v),'INVALID_ID')
    return v
FIELDS={
'BOT_START':{'initial','actual_margin','reserved_margin','multiplier','order_qty','price'},
'GRID_ORDER_FILLED':{'order','group','group_qty','leg','qty','price'},
'FEE':{'fill','amount'},'FUNDING':{'amount'},
'ADD_STRATEGY_INVESTMENT':{'amount','order_qty','actual_margin_delta','reserved_margin_delta','revision'},
'ADD_MARGIN_ONLY':{'amount'},'REDUCE_MARGIN':{'amount'},'WITHDRAW_GRID_PROFIT':{'amount'},
'PRICE_MARK':{'price'},}
COMMON={'id','type','at','instrument','side','currency'}
def calculate(raw,expected_sha):
    require(len(raw)<=1048576 and sha(raw)==expected_sha,'INPUT_SHA')
    with localcontext() as ctx:
        ctx.prec=88
        return _calculate(parse(raw),expected_sha)

def _calculate(d,digest):
    require(set(d)=={'schema','source','as_of','events'} and d['schema']=='A6_GRID_EVENTS_V1'
            and d['source'] in ('SYNTHETIC_REPLAY','RESEARCH_IMPORT_UNVERIFIED'),'SOURCE_NOT_ADMITTED')
    cutoff=utc(d['as_of']);require(cutoff<=datetime.now(timezone.utc),'FUTURE_AS_OF')
    events=d['events'];require(isinstance(events,list) and 0<len(events)<=1000,'EVENT_COUNT')
    first=events[0];symbol=first['instrument'];side=first['side']
    require(symbol in ('ETH-USDT-SWAP','BTC-USDT-SWAP') and side in ('LONG','SHORT'),'INSTRUMENT_OR_SIDE')
    cfg=1;sign=1 if side=='LONG' else -1
    groups={};fills={};orders={};order_cumulative={};fee_seen=set();seen=set();rows=[]
    fees=funding=invest=add=reduce=withdraw=ZERO
    late_fee_ids=[]
    last=None;revision='INITIAL';mark_at=None
    for i,e in enumerate(events):
        event=e['type'];extra=set(e)-COMMON
        require(event in FIELDS and (extra==FIELDS[event] or event=='GRID_ORDER_FILLED' and extra==FIELDS[event]|{'order_qty'} or event=='PRICE_MARK' and extra==FIELDS[event]|{'equity_snapshot'}),'EVENT_SCHEMA')
        eid=token(e['id']);t=utc(e['at'])
        require(eid not in seen,'DUPLICATE_EVENT_ID')
        require(last is None or t>=last,'TIME_ORDER')
        require(t<=cutoff,'FUTURE_EVENT')
        require((e['instrument'],e['side'],e['currency'])==(symbol,side,'USDT'),'CROSS_ACCOUNT_SCOPE')
        require((event=='BOT_START')==(i==0),'BOT_START_ORDER')
        seen.add(eid);last=t
        if event=='BOT_START':
            initial=num(e['initial'],True);actual=num(e['actual_margin']);reserve=num(e['reserved_margin'])
            require(actual>=0 and reserve>=0 and actual+reserve==initial,'MARGIN_ALLOCATION')
            mult=num(e['multiplier'],True);order_qty=num(e['order_qty'],True);mark=num(e['price'],True);anchor=mark;mark_at=e['at']
        elif event=='GRID_ORDER_FILLED':
            order=token(e['order']);group=token(e['group']);leg=e['leg']
            qty=num(e['qty'],True);price=num(e['price'],True);goal=num(e['group_qty'],True)
            g=groups.setdefault(group,dict(goal=goal,opened=ZERO,closed=ZERO,lots=[],gross=ZERO,fees=ZERO))
            require(g['goal']==goal and leg in ('OPEN','CLOSE'),'GROUP_CONFLICT')
            require(g['closed']<g['goal'],'COMPLETED_GROUP_IMMUTABLE')
            order_size=num(e['order_qty'],True) if 'order_qty' in e else None
            identity=(group,leg,order_size)
            require(orders.setdefault(order,identity)==identity,'ORDER_ID_CONFLICT')
            order_cumulative[order]=order_cumulative.get(order,ZERO)+qty
            require(order_size is None or order_cumulative[order]<=order_size,'ORDER_OVERFILL')
            fills[eid]=g
            if leg=='OPEN':
                require(g['opened']+qty<=goal,'GROUP_OVERFILL')
                g['opened']+=qty;g['lots'].append([qty,price])
            else:
                require(g['closed']+qty<=g['opened'],'CLOSE_WITHOUT_INVENTORY')
                g['closed']+=qty
                while qty:
                    lot=g['lots'][0];take=min(lot[0],qty)
                    g['gross']+=(price-lot[1])*take*mult*sign
                    lot[0]-=take;qty-=take
                    if not lot[0]:g['lots'].pop(0)
        elif event=='FEE':
            fill=e['fill'];require(fill in fills and fill not in fee_seen,'FEE_FILL_LINK')
            val=num(e['amount']);require(val<=0,'FEE_SIGN')
            fees+=val;fills[fill]['fees']+=val;fee_seen.add(fill)
            if fills[fill]['closed']==fills[fill]['goal']:late_fee_ids.append(eid)
        elif event=='FUNDING':funding+=num(e['amount'])
        elif event=='ADD_STRATEGY_INVESTMENT':
            val=num(e['amount'],True);a=num(e['actual_margin_delta']);r=num(e['reserved_margin_delta'])
            require(a>=0 and r>=0 and a+r==val,'MARGIN_ALLOCATION')
            invest+=val;actual+=a;reserve+=r;order_qty=num(e['order_qty'],True);revision=token(e['revision']);cfg+=1
        elif event=='ADD_MARGIN_ONLY':add+=num(e['amount'],True)
        elif event=='REDUCE_MARGIN':reduce+=num(e['amount'],True)
        elif event=='WITHDRAW_GRID_PROFIT':withdraw+=num(e['amount'],True)
        elif event=='PRICE_MARK':mark=num(e['price'],True);mark_at=e['at']
        require(reserve+add-reduce>=0,'MARGIN_REDUCTION_EXCEEDS_BUFFER')
        lots=[lot for g in groups.values() for lot in g['lots']]
        qty=sum((l[0] for l in lots),ZERO);cost=sum((l[0]*l[1] for l in lots),ZERO)
        realized=sum((g['gross'] for g in groups.values()),ZERO)
        complete=[g for g in groups.values() if g['closed']==g['goal']]
        grid=sum((g['gross']+g['fees'] for g in complete),ZERO)
        # Separate buckets; this is NOT an independent exchange-ledger reconciliation.
        withdrawal_excess=max(withdraw-max(grid,ZERO),ZERO)
        if event=='WITHDRAW_GRID_PROFIT':
            require(withdrawal_excess==ZERO,'WITHDRAW_EXCEEDS_GRID_PROFIT')
        unpaired_realized=sum((g['gross'] for g in groups.values() if g['closed']!=g['goal']),ZERO)
        unpaired_fees=sum((g['fees'] for g in groups.values() if g['closed']!=g['goal']),ZERO)
        completed_realized=sum((g['gross'] for g in complete),ZERO)
        completed_fees=sum((g['fees'] for g in complete),ZERO)
        require(completed_realized+unpaired_realized==realized,'REALIZED_BUCKET_MISMATCH')
        require(completed_fees+unpaired_fees==fees,'FEE_BUCKET_MISMATCH')
        upnl=(mark*qty-cost)*mult*sign
        total=realized+upnl+funding+fees
        unpaired=unpaired_realized+unpaired_fees+upnl+funding
        residual=total-(grid+unpaired)
        require(residual==ZERO,'UNATTRIBUTED_PNL_RESIDUAL_ERROR')
        flows=initial+invest+add-reduce-withdraw
        equity=flows+total
        if event in ('REDUCE_MARGIN','WITHDRAW_GRID_PROFIT'):
            require(equity>ZERO,'NEGATIVE_SCENARIO_EQUITY_OR_MARGIN_BREACH')
        if 'equity_snapshot' in e:
            require(num(e['equity_snapshot'])==equity,'EQUITY_SNAPSHOT_MISMATCH')
        exposure=qty*mark*mult
        rows.append(dict(event_id=eid,event=event,at=e['at'],mark_at=mark_at,mark=mark,returned_to_anchor=mark==anchor,
            total_pnl=total,completed_grid_profit=grid,unpaired_pnl=unpaired,open_position_unrealized_pnl=upnl,
            realized_gross=realized,funding=funding,fees=fees,unattributed_residual=residual,
            unpaired_realized_gross=unpaired_realized,unpaired_fees=unpaired_fees,
            completed_realized_gross=completed_realized,completed_fees=completed_fees,
            incomplete_fee_fills=len(set(fills)-fee_seen),late_fee_revisions=len(late_fee_ids),withdrawal_excess_after_revision=withdrawal_excess,
            solvency='UNVERIFIED_NO_MAINTENANCE_MARGIN',
            open_position_qty=qty,weighted_cost=round(cost/qty,8) if qty else None,
            completed_groups=len(complete),net_external_flows=flows,scenario_equity=equity,initial_investment=initial,
            strategy_additions=invest,margin_additions=add,margin_reductions=reduce,withdrawals=withdraw,
            actual_order_margin_allocation=actual,reserved_margin_allocation=reserve,
            allocated_extra_buffer=reserve+add-reduce,scenario_notional=exposure,
            scenario_notional_over_equity=round(exposure/equity,8) if equity>0 else None,
            configured_order_qty=order_qty,config_version=cfg,revision=revision,
            snapshot_match='FIXTURE_MATCH_ONLY' if 'equity_snapshot' in e else 'NOT_PROVIDED'))
    result=dict(schema='A6_GRID_RECONCILIATION_V1',FORMULA_PROFILE=PROFILE,status='SCENARIO_ONLY',
          internal_identity='APPROVED_INTERNAL_IDENTITY',exchange_reconciliation='EXCHANGE_RECONCILIATION_UNVERIFIED',
          reconciliation='INTERNAL_RECONSTRUCTION_ONLY',official_equivalence='MISMATCH_NOT_VERIFIED',
          residual_scope='INTERNAL_EVENT_LEDGER_ONLY_NOT_EXTERNAL_RECONCILIATION',
          market_path_assurance='SPARSE_MARK_SAMPLES_NOT_EXECUTION_PROOF',
          as_of=d['as_of'],source=d['source'],input_sha256=digest,instrument=symbol,side=side,
          account='ACCOUNT_NOT_VALIDATED',actual_liquidation_price='UNAVAILABLE',
          fills_without_explicit_fee=len(set(fills)-fee_seen),anchor=anchor,rows=rows,**SAFETY)
    result['output_sha256']=sha(encoded(result))
    return json.loads(encoded(result))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('input',type=Path);p.add_argument('--sha256',required=True);a=p.parse_args()
    print(encoded(calculate(a.input.read_bytes(),a.sha256)).decode())
if __name__=='__main__':main()
