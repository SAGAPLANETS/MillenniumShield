"""Offline tests for Q-06 Shadow Forward Ledger (naive baselines, anti-lookahead, append-only settlement, leaderboard)."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from development.bus import schema as bus
from development.forecast import shadow_forward_ledger as sfl


BTC = 'BTC-USDT-SWAP'
START = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)


def _seed_hourly_bus(db: bus.Bus, n_hours: int = 80, *, start_dt: datetime = START):
    """Seed deterministic closed 1H OKX bars with causal_time_records into a Bus V5 DB."""
    body = json.dumps({'code': '0', 'data': []}).encode('utf-8')
    body_sha = bus.digest(body)
    with db.submit() as w:
        for i in range(n_hours):
            open_dt = start_dt + timedelta(hours=i)
            close_dt = open_dt + timedelta(hours=1)
            rx_dt = close_dt + timedelta(seconds=2)
            eff_dt = rx_dt + timedelta(milliseconds=50)
            px = 95000.0 + 400.0 * math.sin(i / 5.0) + 12.0 * i
            rec_key = f'OKX|{BTC}|BARS|1H|{bus.stamp(close_dt.isoformat())}'
            rid = w.raw(
                receipt_key=f'seed-{i}',
                source_type='REAL_OBSERVED_UNVERIFIED',
                source='OKX',
                request={'kind': 'BARS', 'instrument': BTC, 'bar': '1H'},
                http_status=200,
                system_received_at=rx_dt.isoformat(),
                sha256=body_sha,
                body=body,
            )
            w.append(
                'market_bars',
                record_key=rec_key,
                revision=1,
                raw_id=rid,
                event_time=close_dt.isoformat(),
                first_published_at=None,
                system_received_at=rx_dt.isoformat(),
                exchange='OKX',
                instrument=BTC,
                interval='1H',
                price_basis='TRADE',
                open_at=open_dt.isoformat(),
                close_at=close_dt.isoformat(),
                open=f'{px - 20:.2f}',
                high=f'{px + 80:.2f}',
                low=f'{px - 80:.2f}',
                close=f'{px:.2f}',
                volume='100',
                closed=1,
            )
            w.causal_time(
                raw_id=rid,
                record_key=rec_key,
                track=f'{BTC}|BARS|1H',
                exchange_event_at=close_dt.isoformat(),
                local_received_at=rx_dt.isoformat(),
                persisted_at=rx_dt.isoformat(),
                clock_epoch=1,
                uncertainty_seconds='0.050000',
                effective_available_at=eff_dt.isoformat(),
                qualification_status='QUALIFIED',
                boot_session_id='boot-test',
            )


class ShadowForwardLedgerTests(unittest.TestCase):
    def test_01_issue_baselines_forbids_premature_or_pre_issuance_settlement_and_scores_cleanly(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = bus.Bus(root / 'bus.sqlite')
            db.initialize()
            _seed_hourly_bus(db, n_hours=80)

            ledger = sfl.ShadowForwardLedger(root / 'shadow-ledger.sqlite')
            ledger.initialize()

            # Issue 4H baselines at hour 50 (close_at = START + 50h, received at +2s, eff at +2.05s)
            issue_dt = START + timedelta(hours=50, seconds=5)
            # Align issued_at to exact 1H close boundary for clean target_end matching
            issued_exact = START + timedelta(hours=50)
            # Note: bar 49 closes at START+50h with rx = START+50h+2s; so at START+50h bar 48 (close=49h) is visible,
            # while at START+50h+5s bar 49 (close=50h) is visible. Let's issue at START+50h (target = START+54h).
            issued = sfl.issue_baselines_from_bus(
                ledger, db, BTC, issued_exact.isoformat(), horizon_seconds=14400, bar_interval='1H', require_causal=True
            )
            self.assertEqual(len(issued), 3)
            self.assertEqual({v['model_id'] for v in issued}, {
                'BASELINE_RANDOM_WALK_V1', 'BASELINE_HISTORICAL_QUANTILE_V1', 'BASELINE_EWMA_VOL_V1',
            })
            self.assertTrue(all(v['AUTO_TRADE'] == 'PROHIBITED' and v['PIT_VALID'] == 0 for v in issued))

            # Re-issuing identical vintage is idempotent (no duplicate row)
            issued_again = sfl.issue_baselines_from_bus(
                ledger, db, BTC, issued_exact.isoformat(), horizon_seconds=14400, bar_interval='1H', require_causal=True
            )
            self.assertTrue(all(v['inserted'] is False for v in issued_again))

            # Premature settlement (3h59m after issuance) MUST settle 0 vintages!
            early_settled = sfl.settle_mature_from_bus(
                ledger, db, (issued_exact + timedelta(hours=3, minutes=59)).isoformat(), bar_interval='1H', require_causal=True
            )
            self.assertEqual(early_settled, [])
            self.assertEqual(len(ledger.pending_vintages()), 3)

            # Direct premature settle_vintage call MUST raise VINTAGE_NOT_MATURE
            v0 = issued[0]
            with self.assertRaisesRegex(ValueError, 'VINTAGE_NOT_MATURE'):
                ledger.settle_vintage(
                    vintage_id=v0['vintage_id'],
                    settled_at=(issued_exact + timedelta(hours=2)).isoformat(),
                    truth_close_at=v0['target_end_at'],
                    truth_received_at=(issued_exact + timedelta(hours=2)).isoformat(),
                    realized_price=96000.0,
                    truth_bar_sha256='a' * 64,
                )

            # Pre-issuance truth receipt MUST raise PRE_ISSUANCE_TRUTH_FORBIDDEN
            with self.assertRaisesRegex(ValueError, 'PRE_ISSUANCE_TRUTH_FORBIDDEN'):
                ledger.settle_vintage(
                    vintage_id=v0['vintage_id'],
                    settled_at=(issued_exact + timedelta(hours=4, seconds=10)).isoformat(),
                    truth_close_at=v0['target_end_at'],
                    truth_received_at=(issued_exact - timedelta(seconds=1)).isoformat(),
                    realized_price=96000.0,
                    truth_bar_sha256='a' * 64,
                )

            # After natural maturity (START + 54h + 10s, past truth bar rx + 50ms uncertainty) -> settles all 3!
            mature_dt = issued_exact + timedelta(hours=4, seconds=10)
            settled = sfl.settle_mature_from_bus(ledger, db, mature_dt.isoformat(), bar_interval='1H', require_causal=True)
            self.assertEqual(len(settled), 3)
            self.assertEqual(ledger.pending_vintages(), [])
            for s in settled:
                self.assertGreaterEqual(s['brier_score'], 0.0)
                self.assertLessEqual(s['brier_score'], 1.0)
                self.assertGreaterEqual(s['pinball_mean'], 0.0)
                self.assertIn(s['interval_80_covered'], (0, 1))

            # Append-only triggers MUST forbid UPDATE / DELETE
            with closing(sqlite3.connect(ledger.path)) as con:
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'APPEND_ONLY'):
                    con.execute('DELETE FROM shadow_vintages')
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'APPEND_ONLY'):
                    con.execute('UPDATE shadow_settlements SET brier_score=0.0')

            # Leaderboard must report all 3 models with delta vs Random Walk
            board = ledger.leaderboard(instrument=BTC, horizon_seconds=14400)
            self.assertEqual(board['AUTO_TRADE'], 'PROHIBITED')
            self.assertEqual(len(board['models']), 3)
            self.assertEqual(board['models']['BASELINE_RANDOM_WALK_V1']['brier_delta_vs_rw'], 0.0)
            self.assertEqual(board['models']['BASELINE_RANDOM_WALK_V1']['settled_count'], 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
