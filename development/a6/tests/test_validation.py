import copy,json,sys,unittest
from pathlib import Path
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
import grid,validation as v
cases=json.loads((root/'fixtures/execution.json').read_bytes())
ref=(root/'fixtures/reference_equity.json').read_bytes()
def ledger(doc):
    raw=grid.encoded(doc);return grid.calculate(raw,grid.sha(raw))
class Validation(unittest.TestCase):
    def test_both_directions_pass_with_partial_fills(self):
        for side in cases:
            r=v.verify_execution(**rename(cases[side]))
            self.assertEqual(r['fill_count'],3)
            self.assertEqual(float(r['result']['rows'][-1]['total_pnl']),47)
    def test_execution_negatives(self):
        for reason,change in [
            ('QUOTE_SEQUENCE',lambda d,t:t['frames'].pop(1)),
            ('TAKER_NOT_EXECUTABLE',lambda d,t:d['events'][1].update(price='1020')),
            ('ORDER_OVERFILL',lambda d,t:t['orders'][0].update(qty='0.8')),
            ('ORDER_SCOPE_OR_TIME',lambda d,t:t['orders'][0].update(at=t['frames'][4]['at'])),
            ('MAKER_NOT_EXECUTABLE',lambda d,t:t['orders'][1].update(limit='1002')),
            ('DISPLAYED_DEPTH_EXHAUSTED',lambda d,t:t['frames'][3].update(ask_qty='0.8')),
            ('NET_FIFO_INVENTORY_NEGATIVE',reverse_inventory),
        ]:
            d,t=copy.deepcopy(list(cases['LONG'].values()));change(d,t)
            with self.subTest(reason=reason),self.assertRaisesRegex(ValueError,reason):v.verify_execution(d,t)
    def test_independent_snapshot_fee_omission(self):
        d=copy.deepcopy(cases['LONG']['ledger'])
        self.assertEqual(v.reconcile(ledger(d),ref)['independent_status'],'SYNTHETIC_REFERENCE_MATCH')
        d['events']=[e for e in d['events'] if e['id']!='FC']
        result=v.reconcile(ledger(d),ref)
        self.assertEqual(result['external_minus_internal'],'-1.0')
        self.assertEqual(float(result['internal_residual']),0)
        with self.assertRaisesRegex(ValueError,'UNTRUSTED_EQUITY_REFERENCE'):
            v.reconcile(ledger(d),ref.replace(b'147',b'148'))
    def test_order_fee_conflicts_and_inventory(self):
        for code,mod in [
            ('ORDER_OVERFILL',lambda e:[x.update(order_qty='0.8') for x in e[1:3]]),
            ('FEE_FILL_LINK',lambda e:e[-2].update(fill='O1')),
            ('CLOSE_WITHOUT_INVENTORY',lambda e:e[1].update(leg='CLOSE')),
            ('COMPLETED_GROUP_IMMUTABLE',lambda e:e.insert(-1,e[1]|dict(id='NEW',at=e[-2]['at']))),
        ]:
            d=copy.deepcopy(cases['LONG']['ledger']);mod(d['events'])
            with self.subTest(code=code),self.assertRaisesRegex(ValueError,code):ledger(d)
    def test_fifo_basis_and_late_fee(self):
        d=copy.deepcopy(cases['LONG']['ledger'])
        d['events'][2].update(price='955')
        close=d['events'][3];close.update(qty='0.75')
        partial=ledger(d)['rows'][-1]
        self.assertEqual(float(partial['weighted_cost']),955)
        self.assertEqual(float(partial['realized_gross']),36.5)
        self.assertEqual(ledger(cases['LONG']['ledger'])['rows'][-1]['late_fee_revisions'],3)

    def test_late_fee_after_valid_withdrawal(self):
        d=copy.deepcopy(cases['LONG']['ledger'])
        last=d['events'][3]
        e={k:last[k] for k in grid.COMMON}
        e.update(id='W',type='WITHDRAW_GRID_PROFIT',amount='50')
        d['events'].insert(4,e)
        row=ledger(d)['rows'][-1]
        self.assertEqual(float(row['withdrawals']),50)
        self.assertEqual(float(row['withdrawal_excess_after_revision']),3)
        self.assertEqual(float(row['total_pnl']),47)


def reverse_inventory(d,t):
    d['events'][1]['leg']='CLOSE';t['orders'][0]['leg']='CLOSE'
    d['events'][1]['price']=t['frames'][3]['bid']

def rename(d):return dict(doc=d['ledger'],tape=d['tape'])
if __name__=='__main__':unittest.main(verbosity=2)
