"""Targeted real HTTPResponse parser regressions; no market/network requests."""
import http.client
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from . import historical_regime as hist
from . import real_data_ignition as ign


class SocketBytes:
    def __init__(self,raw):self.raw=raw
    def makefile(self,*args):return io.BytesIO(self.raw)


def consume(body,header,*,cap=262144,total=0,budget=4194304):
    res=http.client.HTTPResponse(SocketBytes(b'HTTP/1.1 200 OK\r\n'+header+b'\r\n\r\n'+body))
    res.begin()
    return hist._read_bounded_stream_chunks(res.read,cumulative_bytes_read=total,
        max_cumulative_bytes=budget,per_response_cap=cap,content_length=res.length)


class ContentLengthAndSourceTests(unittest.TestCase):
    def test_normal_content_length_real_http_response(self):
        self.assertEqual(consume(b'1234567',b'Content-Length: 7'),(b'1234567',None,7,False))
    def test_complete_multiple_chunks_and_existing_budget(self):
        body=b'a'*50001
        self.assertEqual(consume(body,b'Content-Length: 50001',total=89),(body,None,50090,False))
    def test_truncated_declared_length_keeps_partial(self):
        self.assertEqual(consume(b'123',b'Content-Length: 7'),(b'123','INCOMPLETE_HTTP_BODY',3,False))
    def test_zero_and_unknown_and_chunked_lengths(self):
        self.assertEqual(consume(b'',b'Content-Length: 0'),(b'',None,0,False))
        self.assertEqual(consume(b'123',b'Connection: close'),(b'123',None,3,False))
        self.assertEqual(consume(b'3\r\n123\r\n0\r\n\r\n',b'Transfer-Encoding: chunked'),(b'123',None,3,False))
    def test_exact_response_limit_and_limit_plus_one(self):
        body=b'x'*262144
        self.assertEqual(consume(body,b'Content-Length: 262144'),(body,None,len(body),False))
        b,e,n,ex=consume(body+b'x',b'Content-Length: 262145')
        self.assertEqual((len(b),e,n,ex),(262145,'HISTORY_HTTP_OR_SIZE',262145,False))
    def test_global_budget_still_stops(self):
        body,error,total,exceeded=consume(b'abcdef',b'Content-Length: 6',total=4194301)
        self.assertEqual((body,error,total,exceeded),(b'abc','PLAN_B_4MIB_STREAM_BUDGET_EXCEEDED',4194304,True))
    def test_injected_success_cannot_emit_real_success_artifacts(self):
        from datetime import datetime,timezone
        from .test_real_data_ignition import _clean_git_fixture, _make_valid_okx_bars_transport
        with patch.object(ign.subprocess,'run',side_effect=FileNotFoundError('no git')):
            identity=ign.verify_git_baseline_lineage(require_git_repo=False)
            self.assertFalse(identity['git_metadata_present'])
            self.assertEqual(identity['lineage_relationship'],'MANIFEST_VERIFIED_WITHOUT_GIT_DIR')
            with self.assertRaises(ign.IgnitionFailure):
                ign.verify_git_baseline_lineage(require_git_repo=True)
        at=datetime(2026,11,24,2,tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/'injected'
            result=ign.run_ignition_workflow(authorize_6_gets=True,
                approval_record='SYNTHETIC_TEST_ONLY_NOT_A_GRANT',out_dir=out,
                probe_dns=False,transport_factory=_make_valid_okx_bars_transport(at),
                git_runner=_clean_git_fixture,
                clock=lambda:at,sleep=lambda _:None)
            self.assertEqual(result['status'],'SYNTHETIC_IGNITION_PIPELINE_TEST_ONLY')
            self.assertFalse(result['real_market_success'])
            self.assertEqual(result['market_http_get_requests_sent'],0)
            self.assertFalse((out/'IGNITION_SUCCESS_SUMMARY.json').exists())
            self.assertFalse((out/'WINDOWS_REAL_PLAN_B_STEP04_V1_EVIDENCE.zip').exists())
            self.assertEqual(result['v1_http_subprocess_verification']['api_status_http_code'],200)


if __name__=='__main__':unittest.main()
