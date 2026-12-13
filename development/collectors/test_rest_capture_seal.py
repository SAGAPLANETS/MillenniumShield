"""Local regression tests for capture finalization and authorization boundaries."""
import asyncio
from contextlib import closing
from pathlib import Path
import json
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from development.assembly import market_observation
from development.collectors import p3_slo_aggregator as slo
from development.collectors import rest_capture_seal as seal


def init_market(cap):
    con = sqlite3.connect(cap / seal.MAIN_DB)
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('PRAGMA wal_autocheckpoint=0')
    con.execute('CREATE TABLE bars(close INTEGER NOT NULL)')
    con.execute('INSERT INTO bars VALUES(1)')
    con.commit()
    return con


class RestCaptureSealTests(unittest.TestCase):
    def test_main_market_wal_is_checkpointed_before_marker_and_hash(self):
        with TemporaryDirectory() as tmp:
            cap = Path(tmp)
            with closing(init_market(cap)):
                self.assertGreater((cap / 'step02.sqlite-wal').stat().st_size, 0)
                result = dict(run_id=cap.name, stop_reason='DURATION_LIMIT')
                seal.seal_capture(cap, result)
                self.assertEqual(result['wal_checkpoint'], seal.COMPLETE_CHECKPOINT)
                self.assertEqual((cap / 'step02.sqlite-wal').stat().st_size, 0)
                self.assertTrue(seal.verify_capture_checksums(cap, require_seal_marker=True)[1])
                with closing(sqlite3.connect((cap / seal.MAIN_DB).as_uri() + '?immutable=1', uri=True)) as copy:
                    self.assertEqual(copy.execute('SELECT close FROM bars').fetchall(), [(1,)])
                with self.assertRaisesRegex(ValueError, 'CAPTURE_SEAL_ALREADY_PRESENT'):
                    seal.seal_capture(cap, result)

    def test_reader_lock_prevents_truncation_and_publication(self):
        with TemporaryDirectory() as tmp:
            cap = Path(tmp)
            with closing(init_market(cap)) as writer, closing(sqlite3.connect(cap / seal.MAIN_DB)) as reader:
                reader.execute('BEGIN')
                self.assertEqual(reader.execute('SELECT close FROM bars').fetchall(), [(1,)])
                writer.execute('INSERT INTO bars VALUES(2)')
                writer.commit()
                with self.assertRaisesRegex(ValueError, 'LEDGER_WAL_CHECKPOINT_INCOMPLETE:step02.sqlite'):
                    seal.seal_capture(cap, dict(run_id=cap.name))
                self.assertFalse((cap / 'SEALED.json').exists())
                self.assertFalse((cap / 'result.json').exists())
                self.assertGreater((cap / 'step02.sqlite-wal').stat().st_size, 0)

    def test_unlisted_main_wal_stops_readers_before_output_is_created(self):
        from development.assembly import paper_closed_loop_v2

        with TemporaryDirectory() as tmp:
            cap = Path(tmp)
            with closing(init_market(cap)) as writer:
                seal.seal_capture(cap, dict(run_id=cap.name))
                writer.execute('INSERT INTO bars VALUES(2)')
                writer.commit()
                result = slo.inspect_sealed_capture(cap, require_checksums=True, require_seal_marker=True)
                self.assertFalse(result['sealed'])
                self.assertEqual(result['checksum_error'], 'NONEMPTY_WAL_FORBIDDEN:step02.sqlite-wal')
                out = cap / 'paper-output'
                with self.assertRaisesRegex(ValueError, 'NONEMPTY_WAL_FORBIDDEN'):
                    paper_closed_loop_v2.run_12step_paper_closed_loop(cap, out)
                self.assertFalse(out.exists())

    def test_altered_marker_run_id_and_missing_marker_fail_closed(self):
        with TemporaryDirectory() as tmp:
            cap = Path(tmp)
            with closing(init_market(cap)):
                seal.seal_capture(cap, dict(run_id=cap.name))
            marker_path = cap / 'SEALED.json'
            marker = json.loads(marker_path.read_bytes())
            marker['run_id'] = 'another-run'
            marker_path.write_text(json.dumps(marker), encoding='utf-8')
            self.assertEqual(seal.verify_capture_checksums(cap, require_seal_marker=True)[2],
                             'SEALED_MARKER_RUN_ID_MISMATCH')
            marker_path.unlink()
            self.assertEqual(seal.verify_capture_checksums(cap, require_seal_marker=True)[2], 'SEALED_MARKER_MISSING')

    def test_replay_mode_does_not_open_public_wss(self):
        market_observation._ensure_offline_websockets_shim()
        from development.step10 import ws_connector

        with patch.object(ws_connector, 'Sink') as sink:
            for mode in (ws_connector.REAL, 'SYNTHETIC_REPLAY', 'unknown'):
                with self.subTest(mode=mode), self.assertRaisesRegex(PermissionError, 'DIRECT_WSS_DISABLED'):
                    asyncio.run(ws_connector.run(None, seconds=1, mode=mode))
            sink.assert_not_called()
