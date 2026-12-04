"""Crash-boundary and read-only protocol acceptance without real transport."""

from http.client import HTTPConnection
from http.server import HTTPServer
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from .engine import CycleEngine, dashboard
from .journal import Journal, PERIOD
from ..assembly import app
from ..forecast import step05_offline as v2


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.journal = Journal(Path(temp.name)/'state')
        self.journal.initialize()

    def test_checkpoint_conflict_is_atomic_and_ro_never_creates_state(self):
        slot = PERIOD
        contract = 'a'*64
        self.journal.request(slot,contract)
        self.journal.request(slot,contract)
        pin = self.journal.save(slot,4,{'status':'READY'},contract,contract)
        with self.assertRaisesRegex(ValueError,'STEP11_CHECKPOINT_CONFLICT'):
            self.journal.save(slot,6,{},pin,contract)
        self.assertEqual(self.journal.restore(slot),({4:{'status':'READY'}},pin,contract))
        state = self.journal.root/'missing'
        with self.assertRaises(sqlite3.OperationalError):
            Journal(state).dashboard_snapshot()
        self.assertFalse(state.exists())

    def test_real_chain_resumes_after_step05_and_serves_read_only_view(self):
        slot = PERIOD
        engine = CycleEngine(self.journal,'RANGE')
        self.journal.request(slot,engine.contract)
        def crash(step):
            if step==5:
                raise InterruptedError('simulated process loss after commit')
        denied = AssertionError('unexpected external network')
        with (patch('socket.getaddrinfo',side_effect=denied),patch('socket.socket.connect',side_effect=denied)):
            with self.assertRaises(InterruptedError):
                engine.run(slot,on_commit=crash)
            old, saved, _ = self.journal.restore(slot)
            self.assertEqual(set(old),{4,5})
            self.assertEqual(dashboard(self.journal)['audit']['active']['evidence_hash'],saved)
            resumed = CycleEngine(self.journal,'RANGE')
            new_steps = []
            receipt_hash = resumed.run(slot,on_commit=new_steps.append)
        self.assertEqual(new_steps,[6,7,8,9,10])
        records, digest, _ = self.journal.restore(slot)
        self.assertEqual({k:records[k] for k in (4,5)},old)
        self.assertEqual(receipt_hash,digest)
        self.assertEqual(records[6]['decision'],'NEUTRAL_GRID')
        self.assertEqual(records[10]['actions_sha256'],v2.digest(records[9]))
        self.assertIsNone(self.journal.next_slot())
        self.assertEqual(resumed.run(slot),receipt_hash)
        expected = dashboard(self.journal)
        self.assertEqual(expected['audit']['completed']['last_completed_step'],10)
        self.assertEqual(expected['FORMAL_TRADE_PERMISSION'],'DENY')
        with HTTPServer(('127.0.0.1',0),app.handler(self.journal.root,guardian_state=self.journal.root)) as server:
            thread = Thread(target=server.serve_forever,daemon=True)
            thread.start()
            conn = HTTPConnection('127.0.0.1',server.server_port,timeout=10)
            try:
                conn.request('GET','/api/step12')
                res = conn.getresponse()
                self.assertEqual(res.status,200)
                self.assertEqual(json.loads(res.read()),expected)
            finally:
                conn.close()
                server.shutdown()
                thread.join()

    def test_missing_source_stays_blocked_and_surfaces_alert(self):
        engine = CycleEngine(self.journal,'INVALID')
        self.journal.request(PERIOD,engine.contract)
        engine.run(PERIOD)
        records, _, _ = self.journal.restore(PERIOD)
        self.assertEqual((records[4]['status'],records[5]['status'],records[6]['decision']),
                         ('BLOCKED','ABSTAIN','WAIT'))
        self.assertEqual(records[9]['status'],'BLOCKED')
        self.assertEqual(dashboard(self.journal)['risk']['alert'],'DATA_FLOW_BLOCKED')

    def test_untrusted_payload_is_rejected_at_recovery(self):
        contract = 'a'*64
        self.journal.request(PERIOD,contract)
        self.journal.save(PERIOD,4,{'status':'READY'},contract,contract)
        with closing(sqlite3.connect(self.journal.path)) as connection, connection:
            connection.execute("UPDATE payloads SET payload='{}'")
        with self.assertRaisesRegex(ValueError,'STEP11_CHECKPOINT_PAYLOAD_INVALID'):
            self.journal.restore(PERIOD)
