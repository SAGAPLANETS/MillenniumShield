"""V3 P1 order-spec gate, independent of frozen A6 and real exchange APIs.

Only validates a synthetic order event stream. No order execution or inferred fills.
An order's first acceptance binds it to an immutable configuration snapshot;
subsequent fills cannot silently change quantity, group, or version.
"""
from dataclasses import dataclass, replace
from decimal import Decimal


class OrderSpecComplianceError(ValueError):
    pass


class InvalidLotSizeError(OrderSpecComplianceError):
    pass


class OversizedOrderError(OrderSpecComplianceError):
    pass


class ConfigVersionError(OrderSpecComplianceError):
    pass


def lot_step(qty, lot_sz, label='qty'):
    """Reject booleans, non-finite, non-positive and non-integral lot multiples."""
    try:
        if isinstance(qty, (bool, float)) or isinstance(lot_sz, (bool, float)):
            raise ValueError('UNSAFE_DECIMAL_TYPE')
        value, step = Decimal(str(qty)), Decimal(str(lot_sz))
        if not value.is_finite() or not step.is_finite() or value <= 0 or step <= 0:
            raise ValueError('NON_POSITIVE_OR_NONFINITE')
        if value % step:
            raise ValueError('NOT_MULTIPLE')
    except (ValueError, ArithmeticError) as exc:
        raise InvalidLotSizeError(f'INVALID_LOT_STEP:{label}') from exc
    return value


@dataclass(frozen=True)
class ConfigSnapshot:
    version: str
    lot_sz: Decimal
    max_order_qty: Decimal


@dataclass(frozen=True)
class VersionedOrder:
    order_id: str
    group_id: str
    config_version: str
    order_qty: Decimal
    group_qty: Decimal
    filled_qty: Decimal = Decimal('0')
    status: str = 'ACCEPTED'


class OrderGatewaySandbox:
    """Offline P1 gate. Immutable V1/V2 snapshots; no real orders or balances."""

    def __init__(self, *, max_order_qty, lot_sz):
        self._snapshots = {}
        self._orders = {}
        self._latest = None
        self._add_snapshot(max_order_qty=max_order_qty, lot_sz=lot_sz)

    def _add_snapshot(self, *, max_order_qty, lot_sz):
        maximum = lot_step(max_order_qty, lot_sz, 'max_order_qty')
        version = f'V{len(self._snapshots)+1}'
        snapshot = ConfigSnapshot(version=version, lot_sz=Decimal(str(lot_sz)), max_order_qty=maximum)
        self._snapshots[version] = snapshot
        self._latest = version
        return snapshot

    @property
    def latest_version(self):
        return self._latest

    def active_config(self, version=None):
        key = self._latest if version is None else version
        if key not in self._snapshots:
            raise ConfigVersionError(f'UNKNOWN_CONFIG_VERSION:{key}')
        return self._snapshots[key]

    def add_strategy_investment(self, *, max_order_qty, lot_sz=None):
        prev = self.active_config()
        return self._add_snapshot(max_order_qty=max_order_qty,
                                  lot_sz=prev.lot_sz if lot_sz is None else lot_sz)

    def receive_order(self, *, order_id, group_id, order_qty, group_qty,
                      config_version=None):
        """New order must be on the current version; stale-version ordering fails closed."""
        if order_id in self._orders:
            raise ConfigVersionError(f'DUPLICATE_ORDER_ID:{order_id}')
        version = self._latest if config_version is None else config_version
        if version != self._latest:
            raise ConfigVersionError(f'STALE_NEW_ORDER_VERSION:{version}')
        cfg = self.active_config(version)
        oq = lot_step(order_qty, cfg.lot_sz, 'order_qty')
        gq = lot_step(group_qty, cfg.lot_sz, 'group_qty')
        if oq > cfg.max_order_qty or gq > cfg.max_order_qty:
            raise OversizedOrderError(f'EXCEEDS_FROZEN_MAX_ORDER_QTY:{version}')
        new = VersionedOrder(order_id=str(order_id),group_id=str(group_id),
                             config_version=version,order_qty=oq,group_qty=gq)
        self._orders[order_id] = new
        return new

    def record_fill(self, *, order_id, qty, order_qty=None, group_qty=None,
                    group_id=None, config_version=None):
        """Historical partial fills recheck V1, not latest V2. Never infer missing orders."""
        if order_id not in self._orders:
            raise ConfigVersionError(f'UNKNOWN_ORDER_ID:{order_id}')
        order = self._orders[order_id]
        cfg = self.active_config(order.config_version)
        if config_version is not None and config_version != order.config_version:
            raise ConfigVersionError('BOUND_CONFIG_VERSION_MISMATCH')
        if group_id is not None and str(group_id) != order.group_id:
            raise ConfigVersionError('BOUND_GROUP_MISMATCH')
        if order_qty is not None and lot_step(order_qty,cfg.lot_sz,'order_qty') != order.order_qty:
            raise ConfigVersionError('BOUND_ORDER_QTY_MISMATCH')
        if group_qty is not None and lot_step(group_qty,cfg.lot_sz,'group_qty') != order.group_qty:
            raise ConfigVersionError('BOUND_GROUP_QTY_MISMATCH')
        fill = lot_step(qty,cfg.lot_sz,'fill_qty')
        if order.filled_qty + fill > order.order_qty:
            raise OversizedOrderError('ORDER_CUMULATIVE_OVERFILL')
        new_filled = order.filled_qty + fill
        updated = replace(order, filled_qty=new_filled,
                          status='FILLED' if new_filled == order.order_qty else 'PARTIALLY_FILLED')
        self._orders[order_id] = updated
        return updated


def audit_a6_order_events(doc, lot_sz):
    """Fail-closed order specification check before delegating PnL to frozen A6.

    For old order IDs, a fill stays bound to the first observed config version.
    New order IDs are tested against the latest BOT_START/ADD snapshot, except
    CLOSE orders for an existing historical group, which are version-bound to
    that group's original order. This never manufactures an executed order.
    """
    events = doc['events']
    initial = events[0]
    if initial['type'] != 'BOT_START':
        raise ConfigVersionError('NO_BOT_START')
    gateway = OrderGatewaySandbox(max_order_qty=initial['order_qty'],lot_sz=lot_sz)
    groups = {}  # group_id -> (version, group_qty)
    position_groups = {}  # group_id -> FIFO [qty, entry price, order id, version]
    for event in events[1:]:
        kind = event['type']
        if kind == 'ADD_STRATEGY_INVESTMENT':
            gateway.add_strategy_investment(max_order_qty=event['order_qty'])
        elif kind == 'GRID_ORDER_FILLED':
            oid, gid = str(event['order']), str(event['group'])
            grp_q = event['group_qty']
            ord_q = event.get('order_qty',grp_q)
            fill_q = event['qty']
            leg = event['leg']
            if oid in gateway._orders:
                gateway.record_fill(order_id=oid,qty=fill_q,
                                    order_qty=ord_q,group_qty=grp_q,group_id=gid)
            elif leg == 'CLOSE' and gid in groups:
                # A CLOSE placed after resize is new but its group and
                # historical order specification remain tied to V1.
                bound_version, bound_group_qty = groups[gid]
                cfg = gateway.active_config(bound_version)
                oq = lot_step(ord_q,cfg.lot_sz,'order_qty')
                gq = lot_step(grp_q,cfg.lot_sz,'group_qty')
                if oq > cfg.max_order_qty or gq > cfg.max_order_qty:
                    raise OversizedOrderError('CLOSE_EXCEEDS_HISTORICAL_CONFIG')
                if gq != bound_group_qty:
                    raise ConfigVersionError('HISTORICAL_GROUP_QTY_MISMATCH')
                gateway._orders[oid] = VersionedOrder(oid,gid,bound_version,oq,gq)
                gateway.record_fill(order_id=oid,qty=fill_q)
            else:
                # A new OPEN after ADD can never claim an older V1 snapshot.
                if leg == 'OPEN' and gid in groups:
                    bound_version,bound_group_qty = groups[gid]
                    if bound_version != gateway.latest_version or lot_step(grp_q,lot_sz,'group_qty') != bound_group_qty:
                        raise ConfigVersionError('HISTORICAL_GROUP_REOPEN_OR_MISMATCH')
                new = gateway.receive_order(order_id=oid,group_id=gid,
                                            order_qty=ord_q,group_qty=grp_q)
                gateway.record_fill(order_id=oid,qty=fill_q)
                if leg == 'OPEN':
                    groups.setdefault(gid,(new.config_version,new.group_qty))
            # Derive immutable provenance for each FIFO lot without altering
            # the original frozen V3 monetary/FIFO path.
            bound = gateway._orders[oid]
            amount = lot_step(fill_q,gateway.active_config(bound.config_version).lot_sz,'fill_qty')
            if leg == 'OPEN':
                price = Decimal(str(event['price']))
                if not price.is_finite() or price <= 0:
                    raise ValueError('INVALID_ENTRY_PRICE')
                position_groups.setdefault(gid,[]).append([amount,price,oid,bound.config_version])
            elif leg == 'CLOSE':
                remain = amount
                fifo = position_groups.setdefault(gid,[])
                while remain > 0:
                    if not fifo:
                        raise ConfigVersionError('CLOSE_WITHOUT_HISTORICAL_OPEN')
                    head = fifo[0]
                    closed = min(remain,head[0])
                    head[0] -= closed
                    remain -= closed
                    if head[0] == 0:
                        fifo.pop(0)
            else:
                raise ConfigVersionError('UNKNOWN_FILL_LEG')
    gateway.versioned_fifo_lots = tuple(
        (q,price,order_id,version) for lots in position_groups.values()
        for q,price,order_id,version in lots
    )
    return gateway
