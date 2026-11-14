"""Bounded offline execution witness and synthetic reference-equity comparison."""
from collections import defaultdict
from decimal import Decimal,localcontext
import grid

def verify_execution(doc, tape):
    with localcontext() as c:
        c.prec=88
        return _verify(doc,tape)

def _verify(doc,tape):
    need=grid.require
    need(tape['schema']=='A6_SYNTHETIC_EXECUTION_V1' and doc['source']==tape['source']=='SYNTHETIC_REPLAY','PATH_SOURCE')
    events=doc['events']; start=events[0]; end=grid.utc(doc['as_of'])
    scope=(start['instrument'],start['side'],start['currency'])
    need(tuple(tape[k] for k in ('instrument','side','currency'))==scope,'PATH_SCOPE')
    frames={};previous=None
    for f in tape['frames']:
        t=grid.utc(f['at']);bid,ask=(grid.num(f[k],True) for k in ('bid','ask'))
        need(bid<ask and (previous is None or (t-previous).total_seconds()==1),'QUOTE_SEQUENCE')
        previous=t
        frames[t]=(bid,ask,grid.num(f['bid_qty'],True),grid.num(f['ask_qty'],True))
    need(bool(frames) and min(frames)==grid.utc(start['at']) and max(frames)==end,'PATH_COVERAGE')
    orders={}
    for o in tape['orders']:
        oid=grid.token(o['id']);at=grid.utc(o['at'])
        need(oid not in orders and at in frames and o['leg'] in ('OPEN','CLOSE'),'ORDER_IDENTITY')
        need(o['kind'] in ('MARKET','POST_ONLY_LIMIT'),'ORDER_KIND')
        buy=(scope[1]=='LONG')==(o['leg']=='OPEN')
        limit=grid.num(o['limit'],True) if o['kind']=='POST_ONLY_LIMIT' else None
        bid,ask,*_=frames[at]
        if limit is not None:need(limit<ask if buy else limit>bid,'POST_ONLY_WOULD_TAKE')
        orders[oid]=(o,buy,at,limit,grid.num(o['qty'],True))
    prints={}
    for p in tape['prints']:
        pid=grid.token(p['id']);at=grid.utc(p['at']);px=grid.num(p['price'],True)
        need(pid not in prints and at in frames and p['aggressor'] in ('BUY','SELL'),'TRADE_PRINT')
        need(px==frames[at][0 if p['aggressor']=='SELL' else 1],'TRADE_PRINT_OUTSIDE_BOOK')
        prints[pid]=(at,px,p['aggressor'],grid.num(p['qty'],True))
    bindings=tape['fill_bindings']
    fills=[e for e in events if e['type']=='GRID_ORDER_FILLED']
    need(set(bindings)=={e['id'] for e in fills},'FILL_BINDING')
    order_used=defaultdict(Decimal);liquidity=defaultdict(Decimal);print_used=defaultdict(Decimal)
    inventory=Decimal(0)
    for e in events:
        t=grid.utc(e['at'])
        need(t in frames,'EVENT_WITHOUT_QUOTE')
        if e['type'] in ('BOT_START','PRICE_MARK'):
            bid,ask,*_=frames[t];need(grid.num(e['price'])==(bid+ask)/2,'MARK_MID_MISMATCH')
        if e['type']!='GRID_ORDER_FILLED':continue
        need(e['order'] in orders,'ORDER_NOT_DECLARED')
        o,buy,submitted,limit,size=orders[e['order']]
        need((o['group'],o['leg'])==(e['group'],e['leg']) and submitted<=t,'ORDER_SCOPE_OR_TIME')
        q=grid.num(e['qty'],True);price=grid.num(e['price'],True)
        order_used[e['order']]+=q
        need(order_used[e['order']]<=size,'ORDER_OVERFILL')
        binding=bindings[e['id']]
        if limit is None:
            bid,ask,bq,aq=frames[t]
            need(binding=='TAKER' and submitted==t and price==(ask if buy else bid),'TAKER_NOT_EXECUTABLE')
            key=(t,buy);cap=aq if buy else bq
        else:
            need(binding in prints,'MAKER_PRINT_REQUIRED')
            pt,px,aggressor,cap=prints[binding]
            need(submitted<t==pt and price==limit==px and aggressor==('SELL' if buy else 'BUY'),'MAKER_NOT_EXECUTABLE')
            print_used[binding]+=q
            need(print_used[binding]<=cap,'MAKER_PRINT_VOLUME_EXHAUSTED')
            for cursor,(bid,ask,*_) in frames.items():
                if submitted<cursor<t:
                    need((ask>limit if buy else bid<limit),'RESTING_ORDER_CROSSED_BEFORE_FILL')
            key=(t,buy);cap=frames[t][3 if buy else 2]
        # All fills on the same side/frame share the displayed-depth budget.
        cap=min(cap,frames[t][3 if buy else 2])
        liquidity[key]+=q;need(liquidity[key]<=cap,'DISPLAYED_DEPTH_EXHAUSTED')
        inventory+=q if e['leg']=='OPEN' else -q
        need(inventory>=0,'NET_FIFO_INVENTORY_NEGATIVE')
    r=grid.calculate(grid.encoded(doc),grid.sha(grid.encoded(doc)))
    return dict(status='EXECUTABLE_UNDER_DETERMINISTIC_SYNTHETIC_BOOK',fill_count=len(fills),
                frame_count=len(frames),side=scope[1],result=r,tape_sha256=grid.sha(grid.encoded(tape)),assumption='TOP_OF_BOOK_ONLY_ZERO_QUEUE_AHEAD_NO_REAL_EXECUTION')

# Provenance restriction: only the independently authored, fixed synthetic reference
# may be admitted. Caller-provided matching SHA is deliberately insufficient.
REFERENCE_SHA='d4afcff8015529ccec6209c6b6bd7bb79b573dab9ec25258370b0cc0519192f2'
def reconcile(result,raw):
    with localcontext() as c:
        c.prec=88
        grid.require(grid.sha(raw)==REFERENCE_SHA,'UNTRUSTED_EQUITY_REFERENCE')
        d=grid.parse(raw)
        grid.require(d['source']=='SEPARATE_SYNTHETIC_CASH_CONTROL_V1' and d['schema']=='A6_REFERENCE_EQUITY_V1','EQUITY_REFERENCE_SOURCE')
        grid.require((d['instrument'],d['side'],d['currency'],d['as_of'])==(result['instrument'],result['side'],'USDT',result['as_of']),'EQUITY_REFERENCE_SCOPE')
        grid.require(result['source']=='SYNTHETIC_REPLAY','EQUITY_REFERENCE_NOT_REAL')
        r=result['rows'][-1]
        grid.require(r['at']==r['mark_at']==d['as_of'] and Decimal(r['mark'])==grid.num(d['mark'],True)
           and Decimal(r['open_position_qty'])==grid.num(d['position_qty'])
           and Decimal(r['net_external_flows'])==grid.num(d['net_external_flows']),'EQUITY_REFERENCE_BASIS')
        diff=grid.num(d['equity'])-Decimal(r['scenario_equity'])
        return dict(internal_identity='APPROVED_INTERNAL_IDENTITY',
           internal_residual=r['unattributed_residual'],internal_residual_scope=result['residual_scope'],
           exchange_reconciliation='EXCHANGE_RECONCILIATION_UNVERIFIED',
           independent_status='SYNTHETIC_REFERENCE_MATCH' if not diff else 'SYNTHETIC_REFERENCE_MISMATCH',
           external_minus_internal=format(diff,'f'),reference_sha256=REFERENCE_SHA)
