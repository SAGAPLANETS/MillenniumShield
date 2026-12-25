"""Step08 V3: frozen A6-bound, synthetic-only equity evidence adapter.

Not a replacement for audited Step08/equity.py. The only monetary source is
an A6 event ledger independently checked by A6's unchanged calculator. A hash
binds bytes, NOT an exchange witness. No live equity/liquidation inference.
"""
from decimal import Decimal, ROUND_FLOOR
from ..a6 import grid as a6
from .order_guard import audit_a6_order_events, InvalidLotSizeError, OversizedOrderError, ConfigVersionError

SAFETY = dict(a6.SAFETY, STEP08='V3_SYNTHETIC_A6_BRIDGE',
              STEP09='NOT_AUTHORIZED', REAL_LIQUIDATION='UNVERIFIED',
              REAL_GRID_OPTIMUM='NOT_IDENTIFIED')
REQUIRED_SPEC = frozenset({'instrument','ct_val','lot_sz','min_sz',
                            'source_grade','version','issued_at',
                            'received_at','as_of'})


def dec(x, name='value', *, positive=False, nonnegative=False):
    if isinstance(x, bool) or not isinstance(x, (str,Decimal,int)):
        raise ValueError('INVALID_DECIMAL_TYPE:'+name)
    try:
        y = Decimal(str(x))
    except Exception as exc:
        raise ValueError('INVALID_DECIMAL:'+name) from exc
    if not y.is_finite() or (positive and y <= 0) or (nonnegative and y < 0):
        raise ValueError('INVALID_DECIMAL_RANGE:'+name)
    return y


def _require(cond, code):
    if not cond: raise ValueError(code)


def _multiple(qty, step):
    return qty > 0 and (qty / step) == (qty / step).to_integral_value()


def _freeze_lots(events, step, minimum):
    """Independently reconcile FIFO open/close quantities to frozen A6 rows."""
    groups = {}
    for e in events:
        if e['type']!='GRID_ORDER_FILLED':continue
        qty=dec(e['qty'],'fill_qty',positive=True)
        _require(_multiple(qty,step),'INVALID_FILL_LOT')
        if e['leg']=='OPEN':
            _require(qty >= minimum,'OPEN_BELOW_MIN_SIZE')
            groups.setdefault(e['group'],[]).append([qty,dec(e['price'],'entry',positive=True)])
        else:
            left=qty
            lots=groups.setdefault(e['group'],[])
            while left>0:
                _require(bool(lots),'CLOSE_WITHOUT_OPEN')
                existing,entry=lots[0]
                take=min(left,existing)
                existing-=take
                left-=take
                if existing:lots[0][0]=existing
                else:lots.pop(0)
    return tuple((q,p) for arr in groups.values() for q,p in arr)


def frozen_snapshot(*, ledger_raw, ledger_sha256, contract_spec):
    """Re-read and recalculate A6 ledger each call; never accept bare PnL/positions."""
    _require(type(ledger_raw) is bytes and len(ledger_raw)<=1_048_576,
             'A6_RAW_REQUIRED')
    _require(type(ledger_sha256) is str and
             a6.sha(ledger_raw)==ledger_sha256,'A6_SHA_MISMATCH')
    doc=a6.parse(ledger_raw)
    _require(type(doc) is dict and doc.get('source')=='SYNTHETIC_REPLAY',
             'NO_REAL_LEDGER_ADMISSION')
    _require(type(contract_spec) is dict and set(contract_spec)==REQUIRED_SPEC,
             'CONTRACT_SPEC_SCHEMA')
    spec=contract_spec
    _require(spec['source_grade']=='SYNTHETIC_TEST_ONLY' and
             type(spec['version']) is str and bool(spec['version']),
             'UNVERIFIED_CONTRACT_SPEC')
    _require(spec['as_of']==doc['as_of'] and
             spec['instrument']==doc['events'][0]['instrument'],
             'SPEC_LEDGER_IDENTITY')
    issued=a6.utc(spec['issued_at']); received=a6.utc(spec['received_at']);
    asof=a6.utc(spec['as_of'])
    _require(issued<=received<=asof,'SPEC_TIME_ORDER')
    ct=dec(spec['ct_val'],'ct_val',positive=True)
    lot=dec(spec['lot_sz'],'lot_sz',positive=True)
    minimum=dec(spec['min_sz'],'min_sz',positive=True)
    _require(_multiple(minimum,lot),'MIN_SIZE_LOT_MISMATCH')
    start=doc['events'][0]
    _require(ct==dec(start['multiplier'],'frozen_multiplier',positive=True),
             'MULTIPLIER_MISMATCH')
    _require(_multiple(dec(start['order_qty'],'order_qty',positive=True),lot),
             'ORDER_LOT_MISMATCH')
    _require(doc['events'][-1]['type']=='PRICE_MARK' and
             doc['events'][-1]['at']==doc['as_of'], 'CURRENT_MARK_MISSING')
    # P1 fail-closed reception: check declared order/group quantity against
    # immutable per-investment snapshots before A6 monetary reconciliation.
    registry = audit_a6_order_events(doc, lot)
    report=a6.calculate(ledger_raw,ledger_sha256)
    _require(report['status']=='SCENARIO_ONLY' and
             report['source']=='SYNTHETIC_REPLAY' and
             report['exchange_reconciliation']=='EXCHANGE_RECONCILIATION_UNVERIFIED' and
             report['fills_without_explicit_fee']==0 and
             report['input_sha256']==ledger_sha256,
             'A6_RECONCILIATION_NOT_ADMITTED')
    final=report['rows'][-1]
    _require(final['mark_at']==doc['as_of'] and
             final['event']=='PRICE_MARK','FINAL_SNAPSHOT_NOT_MARKED')
    lots=_freeze_lots(doc['events'],lot,minimum)
    _require(tuple((q,p) for q,p,oid,version in registry.versioned_fifo_lots)==lots,
             'A6_VERSIONED_FIFO_MISMATCH')
    qty=sum((q for q,p in lots),Decimal(0))
    mark=dec(final['mark'],'mark',positive=True)
    gross=dec(final['realized_gross'],'realized')
    fees=dec(final['fees'],'fees')
    funding=dec(final['funding'],'funding')
    flows=dec(final['net_external_flows'],'flows')
    sign=Decimal(1) if report['side']=='LONG' else Decimal(-1)
    floating=sum(((mark-p)*q*ct*sign for q,p in lots),Decimal(0))
    _require(qty==dec(final['open_position_qty'],'a6_open_position_qty') and
             floating==dec(final['open_position_unrealized_pnl'],'a6_floating') and
             flows+gross+fees+funding+floating==dec(final['scenario_equity'],'a6_equity'),
             'A6_INVENTORY_OR_EQUITY_MISMATCH')
    return dict(lots=lots, qty=qty, ct_val=ct, lot_sz=lot,min_sz=minimum,
                instrument=report['instrument'], side=report['side'],
                current_mark=mark,realized_gross=gross,fees=fees,funding=funding,
                external_flows=flows, asof=doc['as_of'],
                evidence_sha256=ledger_sha256, contract_spec_version=spec['version'],
                versioned_fifo_lots=registry.versioned_fifo_lots,
                order_config_versions=tuple(registry._snapshots),
                order_bindings=tuple((oid, order.config_version) for oid, order in registry._orders.items()))


def mark_to_market(snapshot, mark):
    price=dec(mark,'target_mark',positive=True)
    sign=Decimal(1) if snapshot['side']=='LONG' else Decimal(-1)
    floating=sum(((price-entry)*qty*snapshot['ct_val']*sign
                  for qty,entry in snapshot['lots']),Decimal(0))
    cash_pnl=snapshot['realized_gross']+snapshot['fees']+snapshot['funding']
    equity=snapshot['external_flows']+cash_pnl+floating
    return dict(external_flows=snapshot['external_flows'],
                realized_including_fees_funding=cash_pnl,
                unrealized_pnl=floating,marked_equity=equity,
                open_contracts=snapshot['qty'])


def evaluate_net_equity(*, ledger_raw, ledger_sha256, contract_spec,
                        stress_mark=None, exit_fee_rate=None,
                        exit_slippage_rate=None):
    """Real path is blocked; any supplied future mark is an explicitly toy shock."""
    snap=frozen_snapshot(ledger_raw=ledger_raw,ledger_sha256=ledger_sha256,
                         contract_spec=contract_spec)
    target=(snap['current_mark'] if stress_mark is None else
            dec(stress_mark,'stress_mark',positive=True))
    account=mark_to_market(snap,target)
    estimated_exit=None
    adjusted=None
    if exit_fee_rate is not None and exit_slippage_rate is not None:
        fee=dec(exit_fee_rate,'exit_fee_rate',nonnegative=True)
        slip=dec(exit_slippage_rate,'exit_slippage_rate',nonnegative=True)
        _require(fee<1 and slip<1,'EXIT_RATE_RANGE')
        estimated_exit=account['open_contracts']*snap['ct_val']*target*(fee+slip)
        adjusted=account['marked_equity']-estimated_exit
    return dict(**SAFETY, status='SYNTHETIC_TEST_ONLY',
                external_source_authentication='NOT_VERIFIED',
                future_funding='UNKNOWN_NOT_ZERO',
                liquidation_status='UNVERIFIED', executable=False,
                evidence_sha256=ledger_sha256,as_of=snap['asof'],
                source_current_mark=snap['current_mark'],
                stress_mark=target if stress_mark is not None else None,
                **account,estimated_exit_cost=estimated_exit,
                exit_adjusted_equity=adjusted)
