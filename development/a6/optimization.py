"""Offline research; compares completed pairs, never infers fills from candles."""
from datetime import date, timedelta
import grid
from decimal import Decimal as D, ROUND_FLOOR, localcontext

COUNTS=(25,27,28,30,33,35)
BLOCKED='BLOCKED_MISSING_MARKET_OR_FILL_DATA'

def verify_observations(old,new):
    for doc in (old,new):
        grid.require(doc['source']=='USER_REPORTED_UNVERIFIED' and doc['side']=='SHORT'
                     and doc['source_ref']=='USER_NARRATIVE','OBSERVATION_SOURCE')
    grid.require(old['schema']=='A6_USER_REPORTED_OBSERVATIONS_V1' and new['schema']=='A6_SHORT_OBSERVATION_V1'
                 and old['run_id']=='SHORT_PREVIOUS' and new['run_id']=='SHORT_NEW'
                 and old['currency']==new['currency']=='USDT','RUN_IDENTITY')
    steps=old['stages']
    grid.require(len(steps)==6 and [z['investment'] for z in steps]==['60','72','84','96','108','120']
                 and [z['increment'] for z in steps]==[None,'12','12','12','12','12'],'OBSERVATION_DUPLICATE_OR_SEQUENCE')
    grid.require(old['stop']['cause']=='UNVERIFIED' and old['stop']['final_pnl']=='UNKNOWN'
                 and old['stop']['closed_position']=='UNKNOWN','STOP_UNVERIFIED')
    grid.require((new['capital'],new['lower'],new['upper'],new['grids'],new['spacing_profile'])==
                 ('60','1800','2030',25,'ARITHMETIC_ASSUMPTION'),'OBSERVATION_SCOPE')
    grid.require(all(new[k]=='UNKNOWN' for k in ('order_qty','fees','leverage','fills','daily_pairs')),'OBSERVATION_NOT_LEDGER')
    return str((D(new['upper'])-D(new['lower']))/new['grids'])

def analyze(raw):
    with localcontext() as c:
        c.prec=44
        return _analyze(grid.parse(raw),grid.sha(raw))

def _analyze(d,digest):
    need=grid.require
    need(set(d)=={'schema','source','run_id','side','capital','range','daily_interval','market_evidence','candidates','constraints'}
         and d['schema']=='A6_GRID_DAILY_RESEARCH_V1','SCHEMA')
    source=d['source']
    need(source in ('NO_MARKET_DATA','SYNTHETIC_REPLAY'),'UNAUTHORIZED_MARKET_SOURCE')
    grid.token(d['run_id']);need(d['side']=='SHORT','DIRECTION_SCOPE')
    need(d['range']==['1800','2030'] and d['capital']=='60','RESEARCH_SCOPE')
    evidence=d['market_evidence']
    need(set(evidence)=={'order_history','order_book','trade_ticks','one_minute_ohlcv','fees','authority'}
         and all(x is None for x in evidence.values()),'EXTERNAL_SOURCE_NOT_ADMITTED')
    entries=d['candidates']
    need(tuple(x['grids'] for x in entries)==COUNTS,'CANDIDATE_SCOPE')
    first=date.fromisoformat(d['daily_interval']['start']);end=date.fromisoformat(d['daily_interval']['end_exclusive'])
    need(0<(end-first).days<=31,'UTC_REPLAY_WINDOW')
    days=[(first+timedelta(days=i)).isoformat() for i in range((end-first).days)]
    lim=d['constraints']; minimum=lim['minimum_daily_pairs']
    need(type(minimum) is int and minimum>=0,'MINIMUM_PAIRS')
    floor=grid.num(lim['minimum_net_per_pair'],True)
    risk=grid.num(lim['max_adverse_exposure'],True)
    # Explicit sensitivity hypothesis: identical base-asset quantity (normalized
    # away) and 0.02% each side, starting sell price 1915; not user observations.
    fee=D('0.0002'); sell=D('1915')
    def sensitivity(n):
        width=D(230)/n
        return width-fee*(2*sell-width)
    output=[]
    for n,entry in zip(COUNTS,entries):
        need(set(entry)=={'grids','order_qty','qty_step','order_value','fee_rates','daily'},'CANDIDATE_FIELDS')
        h=sensitivity(n)
        ratio=sensitivity(25)/h
        threshold=int((D(20)*ratio).to_integral_value(rounding=ROUND_FLOOR))+1
        item=dict(grids=n,spacing=D(230)/n,actual_daily_pairs=None,actual_daily_pnl=None,
                  actual_net_per_pair=None,daily=[],sensitivity=dict(label='HYPOTHETICAL_SENSITIVITY',
                    net_per_unit=h,strict_pair_multiplier=ratio,assumed_baseline_pairs=20,pairs_to_beat=threshold))
        if source=='NO_MARKET_DATA':
            need(all(entry[k] is None for k in ('order_qty','qty_step','order_value','fee_rates','daily')),'UNVERIFIED_ORDERS')
        else:
            qty=grid.num(entry['order_qty'],True);step=grid.num(entry['qty_step'],True)
            need(qty%step==0 and grid.num(entry['order_value'],True)==qty*sell,'ORDER_SIZE_OR_PRECISION')
            rates=[grid.num(x) for x in entry['fee_rates']]
            need(len(rates)==2 and all(0<=x<1 for x in rates),'FEE_RATE')
            need([x['date'] for x in entry['daily']]==days,'MISSING_OR_DUPLICATE_DAY')
            ids=set()
            for day in entry['daily']:
                gross=fees=D(0)
                for pair in day['completed_pairs']:
                    i=grid.token(pair['id']);need(i not in ids,'DUPLICATE_PAIR');ids.add(i)
                    size=grid.num(pair['filled_qty'],True)
                    need(size==qty and size%step==0,'UNVERIFIED_FILL_SIZE')
                    opened,closed=(grid.num(pair[k],True) for k in ('sell','buy'))
                    need(D(1800)<=closed<opened<=2030,'PAIR_DIRECTION_OR_RANGE')
                    need(pair.get('open_fee') is not None and pair.get('close_fee') is not None,'MISSING_FEE')
                    paid=[grid.num(pair['open_fee']),grid.num(pair['close_fee'])]
                    need(paid==[opened*size*rates[0],closed*size*rates[1]],'FEE_MISMATCH')
                    gross+=(opened-closed)*size;fees+=sum(paid)
                n_pairs=len(day['completed_pairs']);net=gross-fees
                funding,opening,closing,exposure,position=(grid.num(day[k]) for k in ('funding','opening_upl','closing_upl','max_adverse_exposure','open_position_qty'))
                need(exposure>=0 and position>=0,'POSITION_SCOPE')
                item['daily'].append(dict(date=day['date'],pairs=n_pairs,paired_gross=gross,fees=fees,
                    net_paired=net,funding=funding,open_position_qty=position,closing_upl=closing,
                    net_equity_change=net+funding+closing-opening,max_adverse_exposure=exposure,
                    eligible=n_pairs>=minimum and n_pairs>0 and net/n_pairs>=floor and exposure<=risk))
            item['order_qty']=qty;item['qty_step']=step;item['order_value']=qty*sell;item['fee_rates']=rates
        output.append(item)
    eligible=[x for x in output if x['daily'] and all(y['eligible'] for y in x['daily'])]
    winner=min(eligible,key=lambda x:(-sum(y['net_paired'] for y in x['daily']),x['grids'])) if eligible else None
    return dict(status=BLOCKED if source=='NO_MARKET_DATA' else 'SYNTHETIC_ONLY',
                true_optimum='NOT_IDENTIFIED',synthetic_winner=winner['grids'] if winner else None,
                source=source,run_id=d['run_id'],input_sha256=digest,candidates=output,**grid.SAFETY)
