"""Isolated clock tests. Run with AEGIS_W8_ROOT set to one exact runtime."""
import copy
import os
import sys
import unittest
from datetime import timedelta
from pathlib import Path

root = Path(os.environ['AEGIS_W8_ROOT']).resolve()
sys.path[:0] = [str(root/'W8_DATA_02'), str(root/'W8_BRIDGE_01_RELEASE/candidate')]
import roles
import local
from run_w8_bridge import fixture

assert Path(roles.__file__).resolve() == root/'W8_DATA_02/roles.py'
d01, x, observer = local.dependencies(root/'W8_DATA_01', root/'W8_BRIDGE_01_RELEASE/candidate')

def rebuild(ds, rows):
    return x.w2.finalize_dataset(ds['source'], rows)

class Boundaries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = fixture(200)[:2]
        cls.h = [rebuild(d, d['records'][:80]) for d in source]
        cls.live = [rebuild(d, d['records'][-99:]) for d in source]
        cls.end = x.time(cls.live[0]['records'][-1]['event_time'])
        cls.cut = (cls.end+timedelta(seconds=20,milliseconds=123)).isoformat(timespec='milliseconds').replace('+00:00','Z')
        cls.freeze = x.iso(cls.end)
        print('SOURCE', x.sha(Path(roles.__file__).read_bytes()), flush=True)

    def pair(self, **changes):
        ds = copy.deepcopy(self.live[1])
        ds['records'][-1].update(changes)
        return [self.live[0], rebuild(ds, ds['records'])]

    def build(self, pair=None, cut=None):
        bundles = roles.build(x,self.h,pair or self.live,self.freeze,cut or self.cut)
        self.assertEqual([b['h'] for b in bundles],list(x.HORIZONS))
        for b in bundles:
            self.assertEqual(x.prediction(b,'B_ETH_BTC')['reason'],'INSUFFICIENT_MATURE_TRAINING')
        return bundles

    def test_millisecond_cutoff(self):
        self.assertEqual(self.build(),self.build(cut=x.iso(x.time(self.cut))))

    def test_same_instant_receipt_spelling_with_distinct_asset_receipts(self):
        r = (self.end+timedelta(seconds=7,milliseconds=123)).isoformat(timespec='milliseconds').replace('+00:00','Z')
        pair = self.pair(source_received_at_claim=r,available_at_claim=x.iso(x.time(r)),ingested_at=x.iso(self.end+timedelta(seconds=8)))
        b = self.build(pair)[0]
        self.assertEqual(b['clocks']['BTC']['raw_response_evidence'][-1]['system_received_at'],r)
        self.assertEqual(b['clocks']['BTC']['dataset_id'],pair[1]['dataset_id'])

    def test_spelled_anchor_matches_full_frozen_pipeline(self):
        self.build(self.pair(event_time=self.end.isoformat()))

    def test_different_receipt_instant(self):
        r = self.end+timedelta(seconds=5,milliseconds=123)
        with self.assertRaisesRegex(ValueError,'LIVE_RECEIPT_REQUIRED'):
            self.build(self.pair(source_received_at_claim=x.iso(r),available_at_claim=x.iso(r+timedelta(milliseconds=1)),ingested_at=x.iso(r+timedelta(seconds=1))))

    def test_extra_known_hour_is_not_trimmed(self):
        with self.assertRaisesRegex(ValueError,'CROSS_ASSET_AXIS_MISMATCH'):
            self.build([self.live[0],rebuild(self.live[1],self.live[1]['records'][:-1])])

    def test_late_and_stale_still_rejected(self):
        late=x.iso(self.end+timedelta(seconds=301))
        with self.assertRaisesRegex(ValueError,'ABNORMAL_RECEIPT_DELAY'):
            self.build(self.pair(source_received_at_claim=late,available_at_claim=late,ingested_at=late),late)
        with self.assertRaisesRegex(ValueError,'ANCHOR_STALE_OR_FUTURE'):
            self.build(cut=x.iso(self.end+timedelta(seconds=601)))

if __name__=='__main__':
    unittest.main(verbosity=2)
