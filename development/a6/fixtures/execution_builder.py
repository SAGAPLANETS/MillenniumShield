"""Deterministic one-second book frames for the LONG/SHORT test cases."""
import json
from pathlib import Path

def build(side):
    def stamp(i):return f'2026-09-02T00:00:0{i}Z'
    mids=[1000,1000,1000,950,950,1000,1000]
    frames=[dict(at=stamp(i),bid=str(m-1),ask=str(m+1),bid_qty='2',ask_qty='2') for i,m in enumerate(mids)]
    common=dict(instrument='ETH-USDT-SWAP',side=side,currency='USDT')
    events=[]
    def put(i,key,kind,**kwargs):events.append(dict(at=stamp(i),id=key,type=kind,**common,**kwargs))
    long=side=='LONG'
    put(0,'START','BOT_START',initial='100',actual_margin='70',reserved_margin='30',multiplier='1',order_qty='1',price='1000')
    def fill(i,key,order,leg,qty,px):
        put(i,key,'GRID_ORDER_FILLED',order=order,group='PAIR',group_qty='1',leg=leg,qty=qty,price=str(px),order_qty='1')
    if long:
        fill(3,'O1','O','OPEN','0.5',951);fill(3,'O2','O','OPEN','0.5',951)
        # Maker sell at ask=1001; 50 gross less 3 fees = 47.
        fill(5,'C','C','CLOSE','1',1001)
    else:
        fill(1,'O1','O','OPEN','0.5',999);fill(1,'O2','O','OPEN','0.5',999)
        fill(3,'C','C','CLOSE','1',949)
    for n in ('O1','O2','C'):put(5,'F'+n,'FEE',fill=n,amount='-1')
    put(6,'END','PRICE_MARK',price='1000')
    tape=dict(schema='A6_SYNTHETIC_EXECUTION_V1',source='SYNTHETIC_REPLAY',**common,
        frames=frames,orders=[
          dict(id='O',group='PAIR',leg='OPEN',kind='MARKET',at=stamp(3 if long else 1),qty='1'),
          dict(id='C',group='PAIR',leg='CLOSE',kind='POST_ONLY_LIMIT',at=stamp(4 if long else 2),qty='1',limit='1001' if long else '949')],
        prints=[dict(id='P',at=stamp(5 if long else 3),price='1001' if long else '949',qty='1',aggressor='BUY' if long else 'SELL')],
        fill_bindings={'O1':'TAKER','O2':'TAKER','C':'P'})
    doc=dict(schema='A6_GRID_EVENTS_V1',source='SYNTHETIC_REPLAY',as_of=stamp(6),events=events)
    return dict(ledger=doc,tape=tape)

if __name__=='__main__':
    Path(__file__).with_name('execution.json').write_text(json.dumps({s:build(s) for s in ('LONG','SHORT')},indent=2)+'\n')
