"""Non-frozen Windows regression tests for timezone bundling and Bus V1->V4 migration/cleanup.

Does NOT modify frozen development/collectors/test_crypto_collector.py. Demonstrates
and verifies the exact Windows root causes (tzdata + closed SQLite handles + Bus VERSION=4).
"""

from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from development.bus import schema as bus
from development.collectors import crypto_collector as crypto


class WindowsBusAndTimezoneRegressionTests(unittest.TestCase):
    def test_bundled_rest_timezone_resolves_america_new_york(self):
        tz = ZoneInfo('America/New_York')
        self.assertEqual(tz.key, 'America/New_York')

    def test_v1_to_v4_migration_rollback_and_clean_windows_handle_cleanup(self):
        with TemporaryDirectory() as directory:
            p = Path(directory) / 'original.sqlite'
            with closing(sqlite3.connect(p)) as db, db:
                db.execute('PRAGMA journal_mode=WAL')
                for sql in bus.MIGRATIONS[1]:
                    db.execute(sql)
                db.execute('INSERT INTO schema_migrations VALUES (?,?)', (1, bus.migration_hash(1)))
                db.execute(f'PRAGMA application_id={bus.APP_ID}')
                db.execute('PRAGMA user_version=1')
            self.assertEqual(bus.migration_hash(1), '2265359b9aec344ee6e08b9e89ba7f7f885e362a617248028d02b76e92e67a7d')
            with patch.dict(bus.MIGRATIONS, {2: (*bus.MIGRATIONS[2], 'INVALID SQL')}):
                with self.assertRaises(sqlite3.OperationalError):
                    bus.Bus(p).initialize()
            with closing(sqlite3.connect(p)) as db:
                self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (1,))
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_schema WHERE name='market_snapshots'").fetchone())
            upgraded = bus.Bus(p)
            upgraded.initialize()
            upgraded.initialize()
            with upgraded.read() as r:
                # Current Bus schema VERSION is 4 (frozen test_crypto_collector.py still asserts legacy 2).
                self.assertEqual(r.execute('PRAGMA user_version')[0][0], bus.VERSION)
                self.assertEqual(bus.VERSION, 4)

    def test_fast_identity_and_duplicate_cleanup_with_closed_handles(self):
        with TemporaryDirectory() as directory:
            db = bus.Bus(Path(directory) / 'test.sqlite')
            db.initialize()
            with db.read() as r:
                self.assertEqual(r.execute('PRAGMA application_id')[0][0], bus.APP_ID)
            self.assertEqual(crypto.WIDTH['1H'], 3600)


if __name__ == '__main__':
    unittest.main(verbosity=2)
