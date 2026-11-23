"""Real loopback HTTP integration; archived evidence and explicit toy inputs."""
import copy
import hashlib
import http.client
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import HTTPServer
from unittest.mock import patch

from . import adapter,app


class AssemblyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.state=adapter.prepare(Path(cls.tmp.name)/'research')
        cls.server=HTTPServer(('127.0.0.1',0),app.handler(cls.state))
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True)
        cls.thread.start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.thread.join();cls.server.server_close();cls.tmp.cleanup()
    def request(self,path='/',method='GET',host=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=15)
        conn.request(method,path,headers={} if host is None else {'Host':host})
        response=conn.getresponse();status=response.status;body=response.read();conn.close()
        return status,body
    def data(self,path='/api/status'):
        status,body=self.request(path);self.assertEqual(status,200);return json.loads(body)
    def test_01_original_w6_render_is_called(self):
        with patch.object(app.w6,'render',wraps=app.w6.render) as called:
            status,body=self.request();self.assertEqual(status,200);called.assert_called_once()
            self.assertIn('SYNTHETIC_TEST_ONLY'.encode(),body)
            self.assertIn('千禧年之盾'.encode(),body)
    def test_02_six_real_archive_tracks(self):
        m=self.data()['modules']['market']
        self.assertEqual(m['total_bars'],594);self.assertEqual(len(m['tracks']),6)
        self.assertTrue(all(t['count']==99 for t in m['tracks']))
        self.assertTrue(all(t['price_basis']=='TRADE' for t in m['tracks']))
        self.assertTrue(all(t['first_published_at'] is None for t in m['tracks']))
    def test_03_regime_not_bypassed(self):
        m=self.data()['modules']['market']
        self.assertEqual(m['archive_regime']['reason'],'BLOCKED_BAR_GAP_DETECTED')
        self.assertIsNone(m['archive_regime']['features'])
        self.assertNotEqual(m['current_regime']['gate_status'],'READY')
    def test_04_nine_horizons_and_no_real_issue(self):
        d=self.data();f=d['modules']['forecast']
        self.assertEqual(len(f['rows']),18);self.assertEqual(f['real_vintage_count'],0)
        self.assertTrue(all(r['status']=='ABSTAIN' and r['probabilities'] is None for r in f['rows']))
        self.assertEqual(d['modules']['real_direction']['decision'],'WAIT')
    def test_05_full_existing_five_actions(self):
        d=self.data()['modules']['scenario']
        self.assertEqual(d['status'],'SYNTHETIC_TEST_ONLY')
        self.assertEqual(set(d['five_actions']['actions']),{'CONTINUE','STOP_ADD','REDUCE','EXIT_NOW','EXIT_REARM'})
        self.assertEqual(d['five_actions']['actions']['EXIT_REARM']['status'],'BLOCKED_UNVERIFIED_REARM')
        self.assertFalse(d['five_actions']['executable'])
    def test_06_long_short_interaction_and_independent_queries(self):
        a=self.data('/api/status?case=LONG&target=1880')['modules']['scenario']
        b=self.data('/api/status?case=SHORT&target=1880')['modules']['scenario']
        c=self.data('/api/status?case=LONG&target=1880')['modules']['scenario']
        self.assertEqual(a,c);self.assertNotEqual(a['input_sha256'],b['input_sha256'])
        self.assertEqual(a['direction']['decision'],'LONG_GRID')
        self.assertEqual(b['direction']['decision'],'SHORT_GRID')
        self.assertEqual(a['equity']['marked_equity'],a['five_actions']['actions']['CONTINUE']['marked_equity'])
    def test_07_neutral_and_range_candidate(self):
        d=self.data('/api/status?case=NEUTRAL&target=1750')['modules']['scenario']
        self.assertEqual(d['direction']['decision'],'NEUTRAL_GRID')
        self.assertFalse(d['range']['executable'])
    def test_08_bad_input(self):
        for query in ('case=REAL','target=nan','target=-2','target=100001','case=LONG&case=SHORT','source=LIVE'):
            with self.subTest(query=query):self.assertEqual(self.request('/api/status?'+query)[0],400)
    def test_09_host_and_methods(self):
        self.assertEqual(self.request(host='evil.example')[0],403)
        for method in ('POST','PUT','DELETE','PATCH'):
            with self.subTest(method=method):self.assertEqual(self.request('/api/status',method)[0],405)
        self.assertEqual(self.request('/../inputs/step02-original.zip')[0],404)
    def test_10_safety_and_no_notifications(self):
        d=self.data()
        self.assertEqual(d['PIT_VALID'],0);self.assertEqual(d['FORMAL_TRADE_PERMISSION'],'DENY')
        self.assertEqual(d['AUTO_TRADE'],'PROHIBITED');self.assertEqual(d['real_account'],'NONE')
        s=d['modules']['sentinel'];self.assertEqual(s['delivery'],'NOT_SENT')
        self.assertEqual(s['real_health'],'BLIND_NO_LIVE_INPUT');self.assertTrue(s['alerts'])
    def test_11_body_sha_and_original_immutable(self):
        path=adapter.HERE/'inputs/step02-original.zip'
        before=adapter.sha(path);self.data();self.assertEqual(adapter.sha(path),before)
        self.assertEqual(before,'c8b3f604876f7b8aab6f66ff8ff1ea31e6d5707b22fc424dd2f111dae9cb81fa')
    def test_12_integrity_and_foreign_keys(self):
        m=self.data()['modules']['market'];self.assertEqual(m['integrity'],'ok');self.assertEqual(m['foreign_keys'],[])
    def test_13_source_failure_blocks_outputs(self):
        with patch.object(adapter,'verify_sources',side_effect=ValueError('SOURCE_SHA_MISMATCH')):
            d=self.data();self.assertEqual(d['modules']['integrity']['status'],'BLOCKED')
            self.assertNotIn('scenario',d['modules'])
            self.assertEqual(self.request()[0],200)
    def test_14_missing_market_does_not_kill_scenario(self):
        with patch.object(adapter,'market',side_effect=FileNotFoundError('missing')):
            d=self.data();self.assertEqual(d['modules']['market']['status'],'UNAVAILABLE')
            self.assertEqual(d['modules']['scenario']['status'],'SYNTHETIC_TEST_ONLY')
    def test_15_no_overwrite_or_symlink(self):
        with self.assertRaisesRegex(ValueError,'STATE_ALREADY_EXISTS'):adapter.prepare(self.state)
        link=Path(self.tmp.name)/'link';link.symlink_to(self.state,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'SYMLINK'):adapter.prepare(link/'child')
    def test_16_network_guard(self):
        with self.assertRaises(PermissionError):app.offline_guard('socket.connect',(None,('www.okx.com',443)))
        with self.assertRaises(PermissionError):app.offline_guard('socket.getaddrinfo',('www.okx.com',443))
        app.offline_guard('socket.connect',(None,('127.0.0.1',8766)))
    def test_17_existing_engines_really_called(self):
        with patch.object(adapter.sandbox,'simulate_five_actions',wraps=adapter.sandbox.simulate_five_actions) as actions, patch.object(adapter.optimizer,'evaluate_net_equity',wraps=adapter.optimizer.evaluate_net_equity) as equity, patch.object(adapter.router,'route',wraps=adapter.router.route) as route:
            self.data();actions.assert_called_once();equity.assert_called_once();self.assertGreaterEqual(route.call_count,1)
    def test_18_research_db_tampering_rejected(self):
        target=Path(self.tmp.name)/'tampered';shutil.copytree(self.state,target)
        p=target/'research.sqlite';p.write_bytes(p.read_bytes()+b'changed')
        d=adapter.snapshot(target)
        self.assertEqual(d['modules']['market']['status'],'UNAVAILABLE')
        self.assertEqual(d['modules']['forecast']['status'],'ABSTAIN')


if __name__=='__main__':unittest.main()
