"""W8 adapter: observer millisecond timestamps are not dual-clock conflicts.
Offline negative control only. No market calls and no model refit needed.
"""
import copy
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / 'W8_DATA_02'))
sys.path.insert(0, str(BASE / 'W8_BRIDGE_01_RELEASE' / 'candidate'))
import local
import roles
from run_w8_bridge import fixture

D01, X, OBS = local.dependencies(BASE / 'W8_DATA_01', BASE / 'W8_BRIDGE_01_RELEASE' / 'candidate')


def segment(source, start, stop, at, historical):
    results = []
    for ds in source:
        records = copy.deepcopy(ds['records'][start:stop])
        for r in records:
            r.update(ingested_at=at, source_received_at_claim=at, available_at_claim=at)
            if historical:
                r.update(source_received_at_claim=None, available_at_claim=r['event_time'],
                         availability_basis='ASSUMED_AT_CLOSE')
        results.append(X.w2.finalize_dataset(ds['source'], records))
    return results


class DualClockMilliseconds(unittest.TestCase):
    def test_old_string_comparison_fails_same_instant_new_adapter_passes(self):
        source = fixture(1850)[:2]
        anchor = X.time(source[0]['records'][-1]['event_time'])
        cutoff_canonical = X.iso(anchor + timedelta(seconds=20, milliseconds=123))
        self.assertTrue(cutoff_canonical.endswith('.123000Z'))
        cutoff_windows = cutoff_canonical.replace('.123000Z', '.123Z')
        freeze = X.iso(X.time(cutoff_windows) - timedelta(seconds=1))
        historical = segment(source, 0, 1728, freeze, True)
        current = segment(source, 1776, None, freeze, False)
        fit = lambda *args: iter([(1, None, {}, {})])
        original_feature = roles.feature

        def old_feature(x, pair, index, normalized_cutoff):
            # Exactly what the installed old roles.build did: used the incoming
            # observer string verbatim, unlike visible_source's UTC normalization.
            return original_feature(x, pair, index, cutoff_windows)

        with patch.object(roles, 'fit_history', side_effect=fit), patch.object(roles, 'feature', side_effect=old_feature):
            old = roles.build(X, historical, current, freeze, cutoff_windows)[0]
        self.assertNotEqual(old['feature']['issued_at'], old['clocks']['ETH']['issued_at'])
        with self.assertRaisesRegex(ValueError, 'DUAL_CLOCK_CONTRACT'):
            X.prediction(old, 'B_ETH_BTC')

        with patch.object(roles, 'fit_history', side_effect=fit):
            new = roles.build(X, historical, current, freeze, cutoff_windows)[0]
        self.assertEqual(new['feature']['issued_at'], new['clocks']['ETH']['issued_at'])
        self.assertEqual(X.time(new['feature']['issued_at']), X.time(cutoff_windows))
        self.assertLessEqual(X.time(new['feature']['system_received_at']), X.time(cutoff_windows))
        self.assertEqual(X.prediction(new, 'B_ETH_BTC')['status'], 'INSUFFICIENT_EVIDENCE')
        self.assertEqual(new['role_contract']['PIT_VALID'], 0)
        self.assertEqual(X.verify_frozen(), 31)


if __name__ == '__main__':
    unittest.main()
