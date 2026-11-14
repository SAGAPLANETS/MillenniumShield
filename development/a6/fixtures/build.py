"""Deterministic fictional examples; fills are inputs, never inferred from marks."""
import json
from datetime import datetime,timedelta,timezone
from pathlib import Path
P=Path(__file__).with_name('return.json')
def case(side,mode,loops):
    t=datetime(2026,9,1,tzinfo=timezone.utc)
    es=[]
    def event(kind,**fields):
        i=len(es);es.append(dict(id='E'+str(i),type=kind,at=(t+timedelta(seconds=i)).isoformat().replace('+00:00','Z'),
                       instrument='ETH-USDT-SWAP',side=side,currency='USDT',**fields))
        return es[-1]['id']
    def fill(g,leg,q,p,goal='1'):
        # Each synthetic fill has a corresponding sampled mark. This does NOT
        # constitute proof of a continuous executable market path.
        event('PRICE_MARK',price=p)
        f=event('GRID_ORDER_FILLED',order=g+leg,group=g,group_qty=goal,leg=leg,qty=q,price=p)
        event('FEE',fill=f,amount='-1')
    event('BOT_START',initial='100',actual_margin='70',reserved_margin='30',multiplier='1',order_qty='1',price='1000')
    fill('BASE','OPEN','1','1000')
    event('PRICE_MARK',price='950')
    if mode=='MARGIN':event('ADD_MARGIN_ONLY',amount='40')
    if mode=='STRATEGY':
        event('ADD_STRATEGY_INVESTMENT',amount='40',actual_margin_delta='30',reserved_margin_delta='10',order_qty='2',revision='RESIZE')
    for i in range(loops):
        g='PAIR'+str(i);q='2' if mode=='STRATEGY' else '1'
        op,cl=('951','990') if side=='LONG' else ('990','951')
        fill(g,'OPEN',q,op,q)
        fill(g,'CLOSE','0.5',cl,q)
        fill(g,'CLOSE','1.5' if q=='2' else '0.5',cl,q)
    if mode=='STRATEGY':
        # Adverse unmatched basis, independent of mark: explicit fill scenario.
        fill('EXTRA','OPEN','2','1020' if side=='LONG' else '980','2')
    event('FUNDING',amount='-2')
    event('PRICE_MARK',price='1000')
    return dict(schema='A6_GRID_EVENTS_V1',source='SYNTHETIC_REPLAY',as_of=es[-1]['at'],events=es)
if __name__=='__main__':
    P.write_text(json.dumps({f'{s}_{m}_{n}':case(s,m,n) for s in ('LONG','SHORT') for m in ('NONE','MARGIN','STRATEGY') for n in (0,1,3)},sort_keys=True,separators=(',',':'))+'\n')
