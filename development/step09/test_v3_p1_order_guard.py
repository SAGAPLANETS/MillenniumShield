"""Four P1 adversarial regressions added without rewriting the original 26 V3 tests."""
from decimal import Decimal
from dataclasses import FrozenInstanceError
import unittest
from ..step08.order_guard import (
    OrderGatewaySandbox, InvalidLotSizeError, OversizedOrderError,
    ConfigVersionError, audit_a6_order_events,
)


def doc(*events):
    return {'events':[
        {'type':'BOT_START','order_qty':'3.77'},
        *events,
    ]}


def fill(*, oid='O1', gid='G1', qty='1.50', order_qty='3.77', group_qty='3.77', leg='OPEN'):
    return dict(type='GRID_ORDER_FILLED', order=oid,group=gid,qty=qty,price='1780',
                order_qty=order_qty,group_qty=group_qty,leg=leg)


class V3P1OrderGuardTests(unittest.TestCase):
    def test_reject_invalid_order_qty_step(self):
        with self.assertRaises(InvalidLotSizeError):
            audit_a6_order_events(doc(fill(order_qty='3.775')),Decimal('0.01'))
        gate=OrderGatewaySandbox(max_order_qty='3.77',lot_sz='0.01')
        with self.assertRaises(InvalidLotSizeError):
            gate.receive_order(order_id='O2',group_id='G2',order_qty='3.775',group_qty='3.77')

    def test_reject_invalid_group_qty_step(self):
        with self.assertRaises(InvalidLotSizeError):
            audit_a6_order_events(doc(fill(group_qty='3.775')),Decimal('0.01'))
        gate=OrderGatewaySandbox(max_order_qty='3.77',lot_sz='0.01')
        with self.assertRaises(InvalidLotSizeError):
            gate.receive_order(order_id='O2',group_id='G2',order_qty='3.77',group_qty='3.775')

    def test_historical_order_preservation_after_investment(self):
        gate=OrderGatewaySandbox(max_order_qty='3.77',lot_sz='0.01')
        order=gate.receive_order(order_id='O1',group_id='G1',order_qty='3.77',group_qty='3.77')
        gate.record_fill(order_id='O1',qty='1.50')
        old_snapshot=gate.active_config('V1')
        v2=gate.add_strategy_investment(max_order_qty='4.50')
        self.assertEqual(v2.version,'V2')
        self.assertEqual(old_snapshot.max_order_qty,Decimal('3.77'))
        updated=gate.record_fill(order_id='O1',qty='2.27',order_qty='3.77',group_qty='3.77')
        self.assertEqual(updated.config_version,'V1')
        self.assertEqual(updated.filled_qty,Decimal('3.77'))
        self.assertEqual(updated.status,'FILLED')
        with self.assertRaises(FrozenInstanceError):
            updated.config_version='V2'
        with self.assertRaises(FrozenInstanceError):
            updated.order_qty=Decimal('4.50')
        with self.assertRaises(ConfigVersionError):
            gate.receive_order(order_id='O2',group_id='G2',order_qty='3.77',group_qty='3.77',config_version='V1')
        with self.assertRaises(ConfigVersionError):
            gate.record_fill(order_id='O1',qty='0.01',order_qty='4.50')
        replay=audit_a6_order_events(doc(
            fill(qty='1.50'),
            {'type':'ADD_STRATEGY_INVESTMENT','order_qty':'4.50'},
            fill(qty='2.27'),
            fill(oid='O2',gid='G2',qty='4.50',order_qty='4.50',group_qty='4.50'),
        ), Decimal('0.01'))
        self.assertEqual(replay._orders['O1'].config_version,'V1')
        self.assertEqual(replay._orders['O2'].config_version,'V2')
        self.assertEqual(tuple(x[3] for x in replay.versioned_fifo_lots),('V1','V1','V2'))
        self.assertEqual(tuple(x[0] for x in replay.versioned_fifo_lots),(Decimal('1.50'),Decimal('2.27'),Decimal('4.50')))

    def test_reject_oversized_order_against_config(self):
        with self.assertRaises(OversizedOrderError):
            audit_a6_order_events(doc(fill(order_qty='4.00',group_qty='3.77')),Decimal('0.01'))
        with self.assertRaises(OversizedOrderError):
            audit_a6_order_events(doc(fill(order_qty='3.77',group_qty='4.00')),Decimal('0.01'))
        gate=OrderGatewaySandbox(max_order_qty='3.77',lot_sz='0.01')
        with self.assertRaises(OversizedOrderError):
            gate.receive_order(order_id='O2',group_id='G2',order_qty='4.00',group_qty='3.77')

if __name__ == '__main__':
    unittest.main()
