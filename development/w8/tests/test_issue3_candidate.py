import argparse
import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

W8=Path(__file__).resolve().parents[1]
ENTRY=W8/'live/run_candidate.py'
FIXTURE=W8/'evidence/work_20261114/synthetic/current_capture'
spec=importlib.util.spec_from_file_location('candidate_entry',ENTRY)
run=importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
ARCHIVE=Path(os.environ['W8_ONECLICK_ZIP']).resolve()

class Candidate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root=Path(cls.temp.name)
        cls.d, cls.x, cls.obs, cls.roles, cls.pins=run.runtime(ARCHIVE,cls.root/'runtime')
        cls.pair,_=run.checked_input(FIXTURE,cls.root/'fixture_import',cls.d,cls.x,cls.obs,
                                    ingested=run.DRILL_RECEIPT,synthetic=True)

    def test_loaded_adapter_and_frozen_pins(self):
        self.assertEqual(self.pins['roles_sha256'],run.ROLES)
        self.assertEqual(self.pins['frozen_count'],31)
        self.assertEqual([len(d['records']) for d in self.pair],[99,99])

    def test_output_directory_never_reused(self):
        with self.assertRaises(FileExistsError):
            run.run(argparse.Namespace(out=self.root,mode='drill'))

    def test_unreviewed_capture_no_ledger(self):
        dest=self.root/'unreviewed'
        proc=subprocess.run([sys.executable,'-I','-B',str(ENTRY),'issue','--archive',str(ARCHIVE),
                            '--capture',str(FIXTURE),'--out',str(dest)],capture_output=True,text=True)
        self.assertEqual(proc.returncode,2,proc.stderr)
        self.assertFalse((dest/'vintages.sqlite').exists())
        self.assertIn('MISSING_EXPLICIT_PERMISSION', (dest/'REPORT.json').read_text())

    def test_raw_confirm_and_receipt_integrity(self):
        copied=self.root/'altered'
        shutil.copytree(FIXTURE,copied)
        p=copied/'1/response.bin'
        raw=p.read_bytes()
        page=json.loads(raw)
        page['data'][0][-1]='0'
        p.write_text(json.dumps(page))
        with self.assertRaisesRegex(ValueError,'UNCLOSED_RAW_INPUT'):
            run.checked_input(copied,self.root/'bad_confirm',self.d,self.x,self.obs,
                              ingested=run.DRILL_RECEIPT,synthetic=True)
        p.write_bytes(raw+b' ')
        with self.assertRaisesRegex(ValueError,'RAW_RESPONSE_SHA_OR_SIZE'):
            run.checked_input(copied,self.root/'bad_hash',self.d,self.x,self.obs,
                              ingested=run.DRILL_RECEIPT,synthetic=True)

    def test_axis_mismatch_and_short_context(self):
        def drop(ds):
            return self.x.w2.finalize_dataset(ds['source'],ds['records'][:-1])
        with self.assertRaisesRegex(ValueError,'CROSS_ASSET_AXIS_MISMATCH'):
            run.verify_current([self.pair[0],drop(self.pair[1])],run.DRILL_RECEIPT,self.x,self.roles)
        with self.assertRaisesRegex(ValueError,'CURRENT_99_KNOWN_CLOSED_HOURS_REQUIRED'):
            run.verify_current(list(map(drop,self.pair)),run.DRILL_RECEIPT,self.x,self.roles)

    def test_future_unseen_and_overdue_input(self):
        now=self.x.time(run.DRILL_RECEIPT)
        with self.assertRaisesRegex(ValueError,'NO_KNOWN_LOCAL_FORWARD_OBSERVATION'):
            run.verify_current(self.pair,self.x.iso(now-timedelta(minutes=1)),self.x,self.roles)
        with self.assertRaisesRegex(ValueError,'CURRENT_ANCHOR_STALE'):
            run.verify_current(self.pair,self.x.iso(now+timedelta(minutes=10)),self.x,self.roles)

    def test_nonpublication_on_partial_append(self):
        history=[]
        for ds in run.fixture_history(self.x):
            history.append(self.x.w2.finalize_dataset(ds['source'],ds['records'][-80:]))
        bundles=self.roles.build(self.x,history,self.pair,run.DRILL_RECEIPT,run.DRILL_RECEIPT)
        self.assertEqual(self.x.prediction(bundles[0],'B_ETH_BTC')['reason'],'INSUFFICIENT_MATURE_TRAINING')
        dest=self.root/'partial'
        dest.mkdir()
        append=self.x.W8VintageLedger.append_forecast
        def fail_second(book,payload):
            if payload['target']['duration_hours']==3:
                raise ValueError('INJECTED_SECOND_APPEND_FAILURE')
            return append(book,payload)
        from unittest.mock import patch
        with patch.object(self.x.W8VintageLedger,'append_forecast',fail_second):
            with self.assertRaisesRegex(ValueError,'INJECTED_SECOND_APPEND_FAILURE'):
                run.publish(dest,self.x,self.obs,bundles,True)
        self.assertFalse((dest/'vintages.sqlite').exists())
        self.assertTrue((dest/'ledger.pending.sqlite').exists())

    def test_pending_truth_returns_not_mature(self):
        # Use a transparent synthetic clock and minimal frozen forecast; no
        # receipt or scored outcome is accessible from this branch.
        class Stub:
            def __init__(self,*a): pass
            def forecasts(self):
                return [dict(vintage_id='fixture',mode='SYNTHETIC_REPLAY',
                             target=dict(end='2099-01-01T01:00:00Z'))]
            def close(self): pass
        from unittest.mock import patch
        dest=self.root/'score'
        with patch.object(run,'runtime',return_value=(self.d,self.x,self.obs,self.roles,self.pins)):
            with patch.object(self.x,'W8VintageLedger',Stub):
                code=run.run(argparse.Namespace(out=dest,archive=ARCHIVE,mode='score',
                          ledger=dest/'vintages.sqlite',vintage='fixture'))
        self.assertEqual(code,0)
        self.assertEqual(json.loads((dest/'REPORT.json').read_text())['status'],'NOT_MATURE')
        self.assertFalse((dest/'candidate_score.json').exists())

if __name__=='__main__':
    unittest.main(verbosity=2)
