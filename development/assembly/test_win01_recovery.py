"""Evidence-bound regressions; zero real provider requests."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from . import win01_recovery as recovery
from . import real_data_ignition as ign
from . import historical_regime as hist


class Win01Tests(unittest.TestCase):
    def test_original_four_tracks_and_six_receipts_preserved(self):
        before=recovery.sha(recovery.INPUT)
        r=recovery.audit()
        self.assertEqual(r['total_closed_bars'],1196)
        self.assertEqual([t['count'] for t in r['tracks']],[299]*4)
        self.assertEqual(len(r['raw_receipts']),6)
        self.assertEqual(r['missing_tracks'],[list(x) for x in recovery.MISSING])
        self.assertEqual(r['integrity'],'ok');self.assertEqual(r['foreign_keys'],[])
        self.assertEqual(recovery.sha(recovery.INPUT),before)
    def test_zero_get_trace_does_not_invent_original_windows_stack(self):
        r=recovery.audit()['step04_diagnostic']
        self.assertEqual(r['market_gets'],0)
        self.assertTrue(r['original_database_unchanged'])
        self.assertEqual(r['reported_reason'],'BLOCKED_READ_OR_EVIDENCE_ERROR')
        self.assertEqual(r['result']['gate_status'],'BLOCKED')
        self.assertTrue(r['exceptions'] or r['result'].get('traceback'))
        if r['result']['reason']!='BLOCKED_READ_OR_EVIDENCE_ERROR':self.assertFalse(r['reproduced_reported_reason'])
    def test_exhausted_approval_cannot_construct_any_transport(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(hist,'collect_plan_b_six_tracks_and_evaluate') as call:
            for approved,record in ((False,None),(True,recovery.EXHAUSTED)):
                with self.subTest(approved=approved),self.assertRaises((PermissionError,ign.IgnitionFailure)):
                    recovery.recover_missing(out=Path(tmp)/'new',path=recovery.INPUT,authorized=approved,approval_record=record)
            call.assert_not_called();self.assertFalse((Path(tmp)/'new').exists())
    def test_twenty_second_timeout_without_real_network(self):
        class Response:
            status=200;length=2
            def __init__(self):self.body=iter([b'{}',b''])
            def read(self,_):return next(self.body)
            def getheader(self,_):return 'Tue, 24 Nov 2026 12:35:00 GMT'
        with patch('http.client.HTTPSConnection') as conn:
            conn.return_value.getresponse.return_value=Response()
            # Test ONLY the get() timeout argument against a fully fake HTTP
            # object; never clear environment markers or relax the constructor.
            transport=object.__new__(hist.PlanBStreamingBudgetTransport)
            transport.cumulative_bytes_read=0;transport.max_cumulative_bytes=4194304
            transport.chunk_size=16384;transport.per_response_cap=262144
            transport.stream_budget_exceeded=False
            transport.get('BARS','ETH-USDT-SWAP','1H',None)
            self.assertEqual(conn.call_args.kwargs['timeout'],20)
    def test_real_evidence_clone_preserves_original_fields_and_times(self):
        with recovery.sealed_input() as (src,meta,_),tempfile.TemporaryDirectory() as tmp:
            db,pins=recovery.merge_databases([src],Path(tmp)/'copy.sqlite')
            with db.read() as rd:
                self.assertEqual(rd.execute('SELECT count(*) FROM market_bars')[0][0],1196)
                self.assertEqual(rd.execute('SELECT count(*) FROM raw_payloads')[0][0],6)
                self.assertEqual(dict((r[0],r[1]) for r in rd.execute('SELECT receipt_key,sha256 FROM raw_payloads WHERE http_status=200')),meta['approved_receipt_pins'])
            self.assertEqual(recovery.sha(src),recovery.DB_SHA)
    def test_directed_existing_engine_requests_only_two_missing_tracks(self):
        from .test_real_data_ignition import _make_valid_okx_bars_transport
        calls=[];at=datetime(2026,11,24,12,36,tzinfo=timezone.utc)
        Parent=_make_valid_okx_bars_transport(at)
        class Transport(Parent):
            def get(self,kind,inst,bar,cursor):calls.append((inst,bar));return super().get(kind,inst,bar,cursor)
        with tempfile.TemporaryDirectory() as tmp:
            r=recovery.recover_missing(recovery.INPUT,Path(tmp)/'repair',authorized=True,
                approval_record='SYNTHETIC_NEW_BATCH_TEST_NOT_AUTHORIZATION',transport_factory=Transport,clock=lambda:at,sleep=lambda _:None)
            self.assertEqual(calls,list(recovery.MISSING));self.assertEqual(r['new_requests'],2)
            self.assertEqual(r['new_request_limit'],2);self.assertEqual(r['preserved_existing_bars'],1196)
            self.assertEqual(r['status'],'SYNTHETIC_DIRECTED_RECOVERY_TEST_ONLY')
            self.assertEqual({(x['instrument'],x['interval']):x['count'] for x in r['counts'] if (x['instrument'],x['interval']) not in recovery.MISSING},{('BTC-USDT-SWAP','1H'):299,('BTC-USDT-SWAP','4H'):299,('BTC-USDT-SWAP','1D'):299,('ETH-USDT-SWAP','4H'):299})
            self.assertEqual(r['FORMAL_TRADE_PERMISSION'],'DENY')
    def test_untracked_evidence_is_not_source_clean_bypass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            def git(*args):return subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True,text=True).stdout.strip()
            git('init','-q');git('config','user.name','Offline Test');git('config','user.email','offline@example.invalid')
            (root/'source.py').write_text('x=1\n');git('add','source.py');git('commit','-qm','fixture')
            head=git('rev-parse','HEAD');ev=root/'Evidence';ev.mkdir();(ev/'核验 报告.json').write_text('{}')
            r=ign.verify_git_baseline_lineage(root,expected_parent_commit=head,require_git_repo=True)
            self.assertFalse(r['working_tree_clean']);self.assertTrue(r['source_working_tree_clean'])
            self.assertEqual(len(r['untracked_non_source_evidence']),1)
            (ev/'bad.sql').write_text('DROP TABLE market_bars;')
            with self.assertRaises(ign.IgnitionFailure):ign.verify_git_baseline_lineage(root,expected_parent_commit=head,require_git_repo=True)
            (ev/'bad.sql').unlink();(root/'source.py').write_text('x=2\n')
            with self.assertRaises(ign.IgnitionFailure):ign.verify_git_baseline_lineage(root,expected_parent_commit=head,require_git_repo=True)
    def test_bad_zip_hash_and_arbitrary_tracks_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'bad.zip';p.write_bytes(recovery.INPUT.read_bytes()+b'x')
            with self.assertRaisesRegex(ValueError,'SHA_MISMATCH'):recovery.audit(p)
            with self.assertRaisesRegex(ValueError,'INVALID_PLAN_B_REQUESTED_TRACK_SUBSET'):
                hist.collect_plan_b_six_tracks_and_evaluate(Path(tmp)/'new.sqlite',authorized=True,approval_record='UNIT_TEST',requested_tracks=[('FAKE','1H')])


if __name__=='__main__':unittest.main()
