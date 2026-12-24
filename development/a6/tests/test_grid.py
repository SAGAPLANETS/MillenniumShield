import copy,json,sys,unittest
from decimal import Decimal as D
from pathlib import Path
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
import grid
cases=json.loads((root/'fixtures/return.json').read_bytes())
def run(d):
    raw=grid.encoded(d);return grid.calculate(raw,grid.sha(raw))
class Grid(unittest.TestCase):
    def test_direction_and_capital(self):
        for side in ('LONG','SHORT'):
            r={m:run(cases[f'{side}_{m}_1'])['rows'][-1] for m in ('NONE','MARGIN','STRATEGY')}
            self.assertEqual(r['NONE']['total_pnl'],r['MARGIN']['total_pnl'])
            self.assertEqual(r['NONE']['open_position_qty'],r['MARGIN']['open_position_qty'])
            self.assertEqual(D(r['STRATEGY']['open_position_qty']),3)
            self.assertEqual(D(r['STRATEGY']['completed_grid_profit']),75)
            self.assertEqual(D(r['STRATEGY']['unpaired_pnl']),-44)
            self.assertEqual(D(r['STRATEGY']['total_pnl']),31)
    def test_every_step_independent_equity(self):
        for name,d in cases.items():
            with self.subTest(name=name):
                r=run(d)
                for row in r['rows']:
                    q={k:D(row[k]) for k in ('total_pnl','completed_grid_profit','unpaired_pnl','scenario_equity','net_external_flows','realized_gross','funding','fees','open_position_unrealized_pnl')}
                    self.assertEqual(q['total_pnl'],q['completed_grid_profit']+q['unpaired_pnl'])
                    self.assertEqual(q['total_pnl'],q['realized_gross']+q['funding']+q['fees']+q['open_position_unrealized_pnl'])
                    self.assertEqual(q['scenario_equity']-q['net_external_flows'],q['total_pnl'])
                self.assertEqual(r['rows'][-1]['returned_to_anchor'],True)
    def test_partial_and_resize_without_fill(self):
        r=run(cases['LONG_STRATEGY_1'])['rows']
        i=next(i for i,x in enumerate(r) if x['event']=='ADD_STRATEGY_INVESTMENT')
        self.assertEqual(r[i]['open_position_qty'],r[i-1]['open_position_qty'])
        self.assertEqual(r[i]['total_pnl'],r[i-1]['total_pnl'])
        self.assertEqual(r[i]['configured_order_qty'],'2')
        self.assertTrue(any(D(x['realized_gross'])>0 and x['completed_groups']==0 for x in r))
        self.assertLess(D(run(cases['LONG_STRATEGY_0'])['rows'][-1]['total_pnl']),0)
    def test_negative_inputs(self):
        for tag,mutate in [
            ('DUPLICATE_EVENT_ID',lambda d:d['events'][1].update(id='E0')),
            ('TIME_ORDER',lambda d:d['events'][1].update(at='2026-08-31T23:59:59Z')),
            ('FUTURE_EVENT',lambda d:d['events'][1].update(at='2099-01-01T00:00:00Z')),
            ('CROSS_ACCOUNT_SCOPE',lambda d:d['events'][1].update(instrument='BTC-USDT-SWAP')),
            ('SOURCE_NOT_ADMITTED',lambda d:d.update(source='REAL_OBSERVED')),
            ('DECIMAL_FORMAT_OR_SCALE',lambda d:d['events'][1].update(qty='0.123456789')),
            ('EQUITY_SNAPSHOT_MISMATCH',lambda d:d['events'][-1].update(equity_snapshot='999'))]:
            d=copy.deepcopy(cases['LONG_NONE_1']);mutate(d)
            with self.subTest(tag=tag),self.assertRaisesRegex(ValueError,tag):run(d)
    def test_snapshot_and_sha(self):
        d=copy.deepcopy(cases['LONG_NONE_0']);d['events'][-1]['equity_snapshot']='97'
        self.assertEqual(run(d)['rows'][-1]['snapshot_match'],'FIXTURE_MATCH_ONLY')
        with self.assertRaisesRegex(ValueError,'INPUT_SHA'):grid.calculate(grid.encoded(d),'0'*64)
    def test_reduction_and_withdrawal_not_profit(self):
        d=copy.deepcopy(cases['SHORT_MARGIN_1'])
        for kind in ('REDUCE_MARGIN','WITHDRAW_GRID_PROFIT'):
            last=d['events'][-1]
            e={k:last[k] for k in grid.COMMON}
            e.update(id=kind,type=kind,amount='5');d['events'].append(e)
        r=run(d)['rows']
        self.assertEqual(r[-3]['total_pnl'],r[-1]['total_pnl'])
        self.assertEqual(D(r[-3]['scenario_equity'])-D(r[-1]['scenario_equity']),10)
    def test_component_buckets_and_assurance(self):
        for name,d in cases.items():
            r=run(d)
            self.assertEqual(r['residual_scope'],'INTERNAL_EVENT_LEDGER_ONLY_NOT_EXTERNAL_RECONCILIATION')
            self.assertEqual(r['market_path_assurance'],'SPARSE_MARK_SAMPLES_NOT_EXECUTION_PROOF')
            for row in r['rows']:
                self.assertEqual(D(row['unpaired_pnl']),
                    D(row['unpaired_realized_gross'])+D(row['unpaired_fees'])+
                    D(row['open_position_unrealized_pnl'])+D(row['funding']))
                self.assertEqual(D(row['completed_grid_profit']),
                    D(row['completed_realized_gross'])+D(row['completed_fees']))
                self.assertEqual(D(row['unattributed_residual']),0)
                self.assertEqual(row['solvency'],'UNVERIFIED_NO_MAINTENANCE_MARGIN')

    def test_cumulative_profit_withdrawal_cannot_be_replayed(self):
        d=copy.deepcopy(cases['LONG_NONE_1'])
        last=d['events'][-1]
        for i in (1,2):
            d['events'].append(dict(id='WITHDRAW'+str(i),type='WITHDRAW_GRID_PROFIT',
                at=last['at'],instrument=last['instrument'],side=last['side'],
                currency=last['currency'],amount='20'))
        with self.assertRaisesRegex(ValueError,'WITHDRAW_EXCEEDS_GRID_PROFIT'):
            run(d)

    def test_margin_reduction_negative_equity_is_blocked(self):
        d=copy.deepcopy(cases['LONG_NONE_0'])
        d['events'][-1]['price']='900'
        last=d['events'][-1]
        d['events'].append(dict(id='RISK1',type='REDUCE_MARGIN',
            at=last['at'],instrument=last['instrument'],side=last['side'],
            currency=last['currency'],amount='1'))
        with self.assertRaisesRegex(ValueError,'NEGATIVE_SCENARIO_EQUITY_OR_MARGIN_BREACH'):
            run(d)

    def test_completed_group_cannot_be_reopened(self):
        d=copy.deepcopy(cases['LONG_NONE_1'])
        last=d['events'][-1]
        d['events'].append(dict(id='REOPEN1',type='GRID_ORDER_FILLED',
            at=last['at'],instrument=last['instrument'],side=last['side'],
            currency=last['currency'],order='REOPEN1',group='PAIR0',
            group_qty='1',leg='OPEN',qty='1',price='1000'))
        with self.assertRaisesRegex(ValueError,'COMPLETED_GROUP_IMMUTABLE'):
            run(d)

if __name__=='__main__':unittest.main(verbosity=2)
