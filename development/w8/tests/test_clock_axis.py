"""W8 dev-only UTC axis negative controls. Synthetic fixture; no GET, no PIT proof.

Run:
  AEGIS_W8_ROOT=/absolute/path/to/W8_ONECLICK python -B development/w8/tests/test_clock_axis.py
Original frozen W8 dependencies must be supplied via AEGIS_W8_ROOT.
"""
import copy
import hashlib
import importlib.util
import os
import sys
import unittest
from datetime import timedelta
from pathlib import Path

ROOT = Path(os.environ["AEGIS_W8_ROOT"]).resolve()
CANDIDATE = Path(__file__).resolve().parents[1] / "candidate" / "roles.py"
sys.path[:0] = [
    str(ROOT / "W8_DATA_02"),
    str(ROOT / "W8_BRIDGE_01_RELEASE" / "candidate"),
]
import roles as official_roles
import local
from run_w8_bridge import fixture

# The BEFORE image must be the unmodified official 20261113.3 patch,
# not an accidentally overlaid dev copy (the former caused false passes).
PARENT_SHA = "9dfa4b1d53eced63dbef9b2118f4af980179d313492717942a1b0babfe17474b"
CANDIDATE_SHA = "35f841bf64942974a4af8bbca21d0018b308619e7b12b63254bc33ec9fa531e1"
if hashlib.sha256(Path(official_roles.__file__).read_bytes()).hexdigest() != PARENT_SHA:
    raise RuntimeError("BEFORE_SOURCE_IDENTITY_MISMATCH")
if hashlib.sha256(CANDIDATE.read_bytes()).hexdigest() != CANDIDATE_SHA:
    raise RuntimeError("AFTER_SOURCE_IDENTITY_MISMATCH")
spec = importlib.util.spec_from_file_location("w8_dev_roles_candidate", CANDIDATE)
dev_roles = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dev_roles)
d01, x, observer = local.dependencies(
    ROOT / "W8_DATA_01", ROOT / "W8_BRIDGE_01_RELEASE" / "candidate"
)


class ClockAxisIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = fixture(1850)[:2]  # synthetic source; deliberately no real market bodies
        cls.cut = x.iso(x.time(raw[0]["records"][-1]["event_time"]) + timedelta(seconds=20))
        received = x.iso(x.time(cls.cut) - timedelta(seconds=1))
        cls.pair = []
        for ds in raw:
            records = copy.deepcopy(ds["records"][-99:])
            for row in records:
                row.update(ingested_at=received,
                           source_received_at_claim=received,
                           available_at_claim=received)
            cls.pair.append(x.w2.finalize_dataset(ds["source"], records))

    def test_current_canonical_pair_admitted(self):
        self.assertEqual(len(dev_roles.admitted_pair(x, self.pair, x.time(self.cut), dev_roles.LIVE)), 2)

    def test_same_utc_in_different_iso_spellings(self):
        spell = copy.deepcopy(self.pair)
        row = spell[1]["records"][33]
        self.assertTrue(row["event_time"].endswith("Z"))
        row["event_time"] = row["event_time"][:-1] + "+00:00"
        row["record_sha256"] = x.w2.digest({k: v for k, v in row.items() if k != "record_sha256"})
        spell[1] = x.w2.finalize_dataset(spell[1]["source"], spell[1]["records"])
        # Negative control must fail against original 20261113.3 source.
        with self.assertRaisesRegex(ValueError, "CROSS_ASSET_AXIS_MISMATCH"):
            official_roles.admitted_pair(x, spell, x.time(self.cut), official_roles.LIVE)
        # Corrected candidate compares identical UTC instants; no data trimmed.
        result = dev_roles.admitted_pair(x, spell, x.time(self.cut), dev_roles.LIVE)
        self.assertEqual([len(ds["records"]) for ds in result], [99, 99])

    def test_genuinely_misaligned_closed_hour_fails_closed(self):
        skew = copy.deepcopy(self.pair)
        row = skew[1]["records"][-1]
        for key in ("event_time", "open_time"):
            row[key] = x.iso(x.time(row[key]) + timedelta(hours=1))
        row["record_sha256"] = x.w2.digest({k: v for k, v in row.items() if k != "record_sha256"})
        skew[1] = x.w2.finalize_dataset(skew[1]["source"], skew[1]["records"])
        with self.assertRaises(ValueError):
            dev_roles.admitted_pair(x, skew, x.time(self.cut), dev_roles.LIVE)

    def test_same_instant_but_different_receipt_strings_remains_fail_closed(self):
        # This is NOT fixed by an axis-only patch: frozen visible_source checks
        # receipt text too; changing it must be a separate cross-module review.
        spell = copy.deepcopy(self.pair)
        row = spell[0]["records"][-1]
        self.assertTrue(row["source_received_at_claim"].endswith("Z"))
        row["available_at_claim"] = row["source_received_at_claim"][:-1] + "+00:00"
        row["record_sha256"] = x.w2.digest({k: v for k, v in row.items() if k != "record_sha256"})
        spell[0] = x.w2.finalize_dataset(spell[0]["source"], spell[0]["records"])
        with self.assertRaisesRegex(ValueError, "LIVE_RECEIPT_REQUIRED"):
            dev_roles.admitted_pair(x, spell, x.time(self.cut), dev_roles.LIVE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
