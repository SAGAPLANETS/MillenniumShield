import copy,json,sys,unittest
from pathlib import Path
base=Path(__file__).resolve().parents[1];sys.path.insert(0,str(base))
import grid,optimization as o
def fixture(name):return json.loads((base/'fixtures'/name).read_bytes())
def run(d):return o.analyze(grid.encoded(d))
class Tests(unittest.TestCase):
    def test_blocked(self):
        r=run(fixture('optimization_blocked.json'))
        self.assertEqual(r['status'],o.BLOCKED)
        self.assertEqual(r['true_optimum'],'NOT_IDENTIFIED')
        self.assertIsNone(r['synthetic_winner'])
        self.assertTrue(all(c['actual_daily_pairs'] is None for c in r['candidates']))
        self.assertEqual([c['sensitivity']['pairs_to_beat'] for c in r['candidates']],[21,22,23,25,28,30])
    def test_synthetic_objective(self):
        r=run(fixture('optimization_synthetic.json'))
        self.assertEqual(r['status'],'SYNTHETIC_ONLY')
        self.assertEqual(r['synthetic_winner'],27)
        self.assertEqual(r['true_optimum'],'NOT_IDENTIFIED')
        self.assertLess(r['candidates'][0]['daily'][0]['net_equity_change'],0)
        self.assertFalse(r['candidates'][2]['daily'][0]['eligible'])
    def test_observations(self):
        a,b=fixture('contributions.json'),fixture('new_short.json')
        self.assertEqual(o.verify_observations(a,b),'9.2')
        b['run_id']=a['run_id']
        with self.assertRaisesRegex(ValueError,'RUN_IDENTITY'):o.verify_observations(a,b)
        b=fixture('new_short.json');a['stages'][1]=a['stages'][0]
        with self.assertRaisesRegex(ValueError,'OBSERVATION_DUPLICATE'):o.verify_observations(a,b)
    def test_bad_source_and_order(self):
        for reason,mutate in [('UNAUTHORIZED_MARKET_SOURCE',lambda d:d.update(source='EXCHANGE')),
                              ('UNVERIFIED_ORDERS',lambda d:d['candidates'][0].update(order_qty='1'))]:
            d=fixture('optimization_blocked.json');mutate(d)
            with self.assertRaisesRegex(ValueError,reason):run(d)
    def test_bad_fills(self):
        for reason,mutate in [
            ('DIRECTION_SCOPE',lambda d,c,p:d.update(side='LONG')),
            ('PAIR_DIRECTION_OR_RANGE',lambda d,c,p:p.update(buy='1916')),
            ('ORDER_SIZE_OR_PRECISION',lambda d,c,p:c.update(qty_step='0.03')),
            ('FEE_MISMATCH',lambda d,c,p:c.update(fee_rates=['0.002','0.001'])),
            ('MISSING_FEE',lambda d,c,p:p.pop('open_fee')),
            ('UNVERIFIED_FILL_SIZE',lambda d,c,p:p.update(filled_qty='2')),
            ('DUPLICATE_PAIR',lambda d,c,p:c['daily'][0]['completed_pairs'].append(copy.deepcopy(p))),
        ]:
            d=fixture('optimization_synthetic.json');c=d['candidates'][0];p=c['daily'][0]['completed_pairs'][0]
            mutate(d,c,p)
            with self.subTest(reason=reason),self.assertRaisesRegex(ValueError,reason):run(d)
if __name__=='__main__':unittest.main(verbosity=2)
