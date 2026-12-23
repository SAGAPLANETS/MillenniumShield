"""Offline Step10 contract checks. All generated market inputs are test fixtures."""

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from . import rest_alert_monitor as alerts


ASSET = 'BTC-USDT-SWAP'
RUN_ID = 'a' * 32
END = datetime(2026, 12, 2, 4, 35, tzinfo=timezone.utc)


def evaluate(close='99', high='100', low='99', *, end=END, delay=10, gap=False,
             bar_errors=(), ticker=True):
    bars = [dict(event_time=alerts.crypto.iso(end - n * alerts.MINUTE), close=close if n == 0 else '100',
                 high=high, low=low) for n in range(6) if not (gap and n == 2)]
    ticker_rows = [dict(price=close)] if ticker else []
    return alerts.observation(bars, list(bar_errors), ticker_rows, [],
                              end + alerts.timedelta(seconds=delay))


class RuleTests(unittest.TestCase):
    def test_two_exact_thresholds(self):
        result = evaluate('99', '102', '100')
        self.assertEqual(result['signals'], dict(SHORT_DROP=True, HIGH_VOLATILITY=True))
        self.assertEqual(result['change_percent'], '-1.00')
        self.assertEqual(result['range_percent'], '2.00')

    def test_intrawindow_volatility_with_flat_close(self):
        result = evaluate('100', '102', '100')
        self.assertEqual(result['signals'], dict(SHORT_DROP=False, HIGH_VOLATILITY=True))

    def test_subthreshold(self):
        self.assertEqual(evaluate('99.01', '100.97', '99.01')['signals'],
                         dict(SHORT_DROP=False, HIGH_VOLATILITY=False))

    def test_stale_gap_and_unqualified_revisions_never_issue(self):
        for key, options in [('stale', dict(delay=121)), ('gap', dict(gap=True)),
                             ('bad receipt', dict(bar_errors=('RESPONSE_HASH_MISMATCH',)))]:
            with self.subTest(key):
                result = evaluate(**options)
                self.assertIsNone(result['signals'])
                self.assertEqual(result['window'], 'UNAVAILABLE')
        self.assertEqual(evaluate(delay=121)['candles'], 'BLIND')

    def test_ticker_missing_does_not_block_qualified_candles(self):
        result = evaluate(ticker=False)
        self.assertEqual((result['ticker'], result['candles']), ('BLIND', 'FRESH'))
        self.assertTrue(result['signals']['SHORT_DROP'])


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.received = END + alerts.timedelta(seconds=5)
        self.started = alerts.crypto.iso(END + alerts.timedelta(seconds=1))
        self.attempt = self.root / 'requests' / '001'
        self.attempt.mkdir(parents=True)
        self.approval = f'LIVE:{RUN_ID}:001'
        self.target = alerts.tracks.minute_target(ASSET)
        self.meta = dict(ingest_role='DIRECT', approval_record=self.approval, kind='BARS',
                         path=self.target, host=alerts.live.HOST,
                         method='GET', bounded_body_complete=True, error=None, http_date='test date',
                         started_at=self.started)
        self.capture = object.__new__(alerts.Capture)
        self.capture.path = self.root
        self.capture.run_id = RUN_ID
        self.capture.start, self.capture.end = END - alerts.MINUTE, END + alerts.MINUTE
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE raw_payloads (id INTEGER, source, http_status, source_type, system_received_at,
                                       request_json, sha256, body);
            CREATE TABLE market_bars (id INTEGER, raw_id INTEGER, source_type, event_time, system_received_at,
                first_published_at, exchange, instrument, interval, price_basis, open_at, close_at,
                open, high, low, close, volume, closed, revision, record_key);
        """)
        self.body = alerts.encoded(dict(code='0', data=[
            [str(alerts.crypto.millis(END - alerts.MINUTE)), '100', '101', '99', '99', '3', '4', '5', '1']
        ])).encode()
        self.digest = alerts.sha256(self.body).hexdigest()
        self.proof = dict(run_id=RUN_ID, approval_record=self.approval, request_id=f'{RUN_ID}/001',
                          sequence=1, target=self.target, host=alerts.live.HOST, method='GET', kind='BARS',
                          instrument=ASSET, http_status=200, send_confirmed=True, okx_code='0',
                          transport_error=None, wire_transport_error=None, ingest_role='DIRECT',
                          http_date=self.meta['http_date'], started_at=self.started, received_at=self.received.isoformat(),
                          request_clock=dict(utc=self.started), observed_clock=dict(utc=self.received.isoformat()),
                          clock_evidence=dict(error=None, errors=[], utc_offset_correction_applied=False),
                          bytes_received=len(self.body), raw_sha256=self.digest)
        self.save_proof()
        (self.attempt / 'response.bin').write_bytes(self.body)
        self.db.execute('INSERT INTO raw_payloads VALUES(?,?,?,?,?,?,?,?)',
                        (1, 'OKX', 200, alerts.crypto.REAL, alerts.crypto.iso(self.received),
                         alerts.encoded(self.meta), self.digest, self.body))
        _, event, fields = alerts.tracks.decode_minute(alerts.crypto, self.body, self.received, ASSET)[0]
        row = dict(id=1, raw_id=1, source_type=alerts.crypto.REAL, event_time=event,
                   system_received_at=alerts.crypto.iso(self.received), first_published_at=None,
                   revision=1, record_key=f'OKX|{ASSET}|BARS|1m|{event}', **fields)
        self.db.execute(f'INSERT INTO market_bars ({",".join(row)}) VALUES ({",".join("?" for _ in row)})',
                        tuple(row.values()))

    def save_proof(self):
        (self.attempt / 'receipt.json').write_text(alerts.encoded(self.proof), encoding='utf-8')

    def verify(self):
        row = self.db.execute('SELECT * FROM market_bars').fetchone()
        return self.capture.verify(self.db, 'market_bars', row, ASSET, 'BARS', self.received)

    def test_verified_bytes_bind_normalized_fields(self):
        self.assertEqual(self.verify()['raw_sha256'], self.digest)
        self.db.execute("UPDATE market_bars SET close='98'")
        with self.assertRaisesRegex(ValueError, 'NORMALIZED_FIELDS_MISMATCH'):
            self.verify()

    def test_tampered_raw_artifact_rejected(self):
        (self.attempt / 'response.bin').write_bytes(self.body + b' ')
        with self.assertRaisesRegex(ValueError, 'RESPONSE_HASH_MISMATCH'):
            self.verify()

    def test_clock_failure_or_future_observation_rejected(self):
        self.proof['clock_evidence']['error'] = 'WALL_MONOTONIC_DIVERGENCE'
        self.save_proof()
        with self.assertRaisesRegex(ValueError, 'REQUEST_PROOF_UNQUALIFIED'):
            self.verify()
        self.db.execute('UPDATE market_bars SET event_time=?',
                        (alerts.crypto.iso(self.received + alerts.MINUTE),))
        with self.assertRaisesRegex(ValueError, 'EVENT_RECEIPT_TIME_UNQUALIFIED'):
            self.verify()

    def test_wrong_run_and_backfill_rejected(self):
        self.proof['run_id'] = 'b' * 32
        self.save_proof()
        with self.assertRaisesRegex(ValueError, 'REQUEST_PROOF_UNQUALIFIED'):
            self.verify()
        self.meta['ingest_role'] = alerts.tracks.MINUTE_HISTORY_ROLE
        self.db.execute('UPDATE raw_payloads SET request_json=?', (alerts.encoded(self.meta),))
        with self.assertRaisesRegex(ValueError, 'NOT_DIRECT_MINUTE'):
            self.verify()


class JournalTests(unittest.TestCase):
    def record(self, journal, offset=0, **options):
        instant = END + offset * alerts.MINUTE
        journal.record(RUN_ID, ASSET, evaluate(end=instant, **options), instant)

    def events(self, journal):
        return [json.loads(row['payload']) for row in journal.db.execute('SELECT payload FROM alerts ORDER BY rowid')]

    def test_dedup_across_restart_and_rearm_on_qualified_new_close(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'alerts.sqlite'
            journal = alerts.Journal(path)
            with closing(journal.db):
                self.record(journal)
                self.record(journal)
                self.assertEqual(len(self.events(journal)), 1)
            journal = alerts.Journal(path)
            with closing(journal.db):
                self.record(journal, 1)
                self.record(journal, 2, gap=True)
                self.record(journal, 3)
                self.assertEqual(len(self.events(journal)), 1)
                self.record(journal, 4, close='100')
                self.record(journal, 5)
                self.assertEqual(len(self.events(journal)), 2)

    def test_outage_and_restoration_separate_from_market_alert(self):
        journal = alerts.Journal(':memory:')
        with closing(journal.db):
            health = alerts.FeedHealth()
            assets = alerts.live.ASSETS
            fresh = {asset: evaluate() for asset in assets}
            blind = {asset: evaluate(delay=121, ticker=False) for asset in assets}
            self.assertEqual(health.poll(journal, RUN_ID, fresh, END), 'MONITORING')
            self.assertEqual(health.poll(journal, RUN_ID, blind, END + alerts.MINUTE), 'DATA_OUTAGE')
            self.assertEqual(health.poll(journal, RUN_ID, blind, END + 2 * alerts.MINUTE), 'DATA_OUTAGE')
            self.assertIn('行情数据中断', alerts.message(self.events(journal)[0]))
            self.assertEqual(len(self.events(journal)[0]['input']['unavailable']), 4)
            self.record(journal, 2)
            self.assertEqual(health.poll(journal, RUN_ID, fresh, END + 3 * alerts.MINUTE), 'MONITORING')
            self.assertEqual([item['kind'] for item in self.events(journal)],
                             ['DATA_BLIND', 'MARKET_ALERT', 'DATA_RECOVERED'])

    def test_startup_without_capture_or_qualified_data_never_queues_an_alert(self):
        journal = alerts.Journal(':memory:')
        with closing(journal.db):
            health = alerts.FeedHealth()
            blind = {asset: evaluate(delay=121, ticker=False) for asset in alerts.live.ASSETS}
            self.assertEqual(health.poll(journal, None, blind, END), 'WAITING_FOR_CAPTURE')
            self.assertEqual(health.poll(journal, None, blind, END + 3 * alerts.MINUTE), 'WAITING_FOR_CAPTURE')
            self.assertEqual(health.poll(journal, RUN_ID, blind, END + 4 * alerts.MINUTE),
                             'WAITING_FOR_QUALIFIED_DATA')
            partial = {ASSET: evaluate(ticker=False), alerts.live.ASSETS[0]: blind[alerts.live.ASSETS[0]]}
            self.assertEqual(health.poll(journal, RUN_ID, partial, END + 5 * alerts.MINUTE), 'MONITORING')
            self.assertEqual(self.events(journal), [])

    def test_expected_end_is_quiet_but_unexpected_loss_alerts_once(self):
        journal = alerts.Journal(':memory:')
        with closing(journal.db):
            fresh = {asset: evaluate() for asset in alerts.live.ASSETS}
            blind = {asset: evaluate(delay=121, ticker=False) for asset in alerts.live.ASSETS}
            health = alerts.FeedHealth()
            health.poll(journal, RUN_ID, fresh, END)
            with patch.object(alerts, 'expected_end', return_value=True):
                self.assertEqual(health.poll(journal, None, blind, END + alerts.MINUTE), 'WAITING_FOR_CAPTURE')
                self.assertEqual(self.events(journal), [])
            health.poll(journal, RUN_ID, fresh, END + 2 * alerts.MINUTE)
            with patch.object(alerts, 'expected_end', return_value=False):
                health.poll(journal, None, blind, END + 3 * alerts.MINUTE)
                health.poll(journal, None, blind, END + 4 * alerts.MINUTE)
                self.assertEqual([item['kind'] for item in self.events(journal)], ['DATA_BLIND'])

    def test_previous_pending_notifications_are_preserved_without_replay(self):
        journal = alerts.Journal(':memory:')
        with closing(journal.db), patch.object(alerts.subprocess, 'Popen') as launch:
            self.record(journal)
            dispatcher = alerts.Notifications(journal)
            dispatcher.poll()
            self.assertEqual(journal.db.execute('SELECT delivery FROM alerts').fetchone()[0], 'SUPERSEDED')
            launch.assert_not_called()

    def test_dispatch_receipt_and_interrupted_attempt(self):
        journal = alerts.Journal(':memory:')
        with closing(journal.db), patch.object(alerts, 'now', return_value=END), \
                patch.object(alerts.subprocess, 'Popen') as launch:
            launch.return_value.poll.return_value = 0
            dispatcher = alerts.Notifications(journal)
            self.record(journal)
            dispatcher.poll()
            self.assertEqual(journal.db.execute('SELECT delivery FROM alerts').fetchone()[0], 'ATTEMPT_STARTED')
            dispatcher.poll()
            self.assertEqual(journal.db.execute('SELECT delivery FROM alerts').fetchone()[0], 'ACKNOWLEDGED')
            self.record(journal, 1, close='100')
            self.record(journal, 2)
            dispatcher.poll()
            alerts.Notifications(journal)
            self.assertEqual(journal.db.execute('SELECT delivery FROM alerts ORDER BY rowid DESC').fetchone()[0],
                             'DELIVERY_UNKNOWN')
            self.assertEqual(launch.call_count, 2)


class MicrostructureSweepAlertTests(unittest.TestCase):
    def _make_1h_bars(self, specs, end_dt):
        bars = []
        n = len(specs)
        for idx, (o, h, l, c, v) in enumerate(specs):
            close_dt = end_dt - alerts.timedelta(hours=(n - 1 - idx))
            open_dt = close_dt - alerts.timedelta(hours=1)
            bars.append(dict(
                open_at=alerts.crypto.iso(open_dt),
                close_at=alerts.crypto.iso(close_dt),
                open=str(o), high=str(h), low=str(l), close=str(c), volume=str(v),
            ))
        return bars

    def test_tonight_sunday_bart_spike_fires_before_dump(self):
        # Replays 2026-12-20 21:00 Beijing (13:00Z Sunday) ETH 1554.55 -> 1585.00 spike with 4.12M vol
        cutoff = datetime(2026, 12, 20, 14, 1, tzinfo=timezone.utc)  # Sunday 22:01+08 (right after 21:00 bar closed)
        bars = self._make_1h_bars([
            (1546.8, 1553.0, 1541.3, 1550.3, 1044842),
            (1550.3, 1553.3, 1546.5, 1551.6, 668178),
            (1551.6, 1558.4, 1543.5, 1549.0, 1419801),
            (1549.0, 1552.0, 1545.1, 1546.7, 638019),
            (1546.7, 1553.4, 1543.8, 1551.9, 647716),
            (1551.9, 1557.6, 1548.7, 1554.6, 853968),
            (1554.55, 1585.00, 1554.01, 1563.72, 4118887),
        ], datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc))
        oi = [
            dict(event_time=alerts.crypto.iso(cutoff - alerts.timedelta(minutes=45)), value='7238132'),
            dict(event_time=alerts.crypto.iso(cutoff - alerts.timedelta(minutes=1)), value='7100000'),
        ]
        micro = alerts.evaluate_microstructure(bars, oi, [], cutoff)
        self.assertTrue(micro['is_weekend_thin_book'])
        self.assertTrue(micro['signals']['LIQUIDITY_SWEEP_TRAP'])
        self.assertEqual(micro['sweep_kind'], 'UP_SPIKE_BART_RISK')

        obs = alerts.observation([], [], [], [], cutoff, microstructure=micro)
        self.assertTrue(obs['signals']['LIQUIDITY_SWEEP_TRAP'])
        payload = dict(kind='MARKET_ALERT', instrument='ETH-USDT-SWAP', condition='LIQUIDITY_SWEEP_TRAP', input=obs)
        msg = alerts.message(payload)
        self.assertIn('周末薄盘口', msg)
        self.assertIn('谨防反手画门', msg)

    def test_weekday_two_sided_sweep_also_fires(self):
        # Tuesday (weekday) volatile sweep + OI drop (-2.5%) must fire without weekend flag
        cutoff = datetime(2026, 12, 22, 14, 2, tzinfo=timezone.utc)
        bars = self._make_1h_bars([
            (1540, 1548, 1538, 1545, 1000000),
            (1545, 1552, 1542, 1549, 1100000),
            (1549, 1555, 1545, 1550, 950000),
            (1550, 1556, 1546, 1552, 1050000),
            (1552, 1558, 1549, 1554, 1000000),
            (1554, 1588, 1525, 1556, 1500000),  # 4.1% two-sided sweep, OI drops -2.5%
        ], datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc))
        oi = [
            dict(event_time=alerts.crypto.iso(cutoff - alerts.timedelta(minutes=30)), value='7200000'),
            dict(event_time=alerts.crypto.iso(cutoff - alerts.timedelta(minutes=2)), value='7020000'),
        ]
        micro = alerts.evaluate_microstructure(bars, oi, [], cutoff)
        self.assertFalse(micro['is_weekend_thin_book'])
        self.assertTrue(micro['signals']['LIQUIDITY_SWEEP_TRAP'])
        self.assertEqual(micro['sweep_kind'], 'TWO_SIDED_SWEEP_BART')

    def test_negative_funding_crowding_and_dead_water_breakout(self):
        # Dec 18 ETH -0.00584% negative funding + dead-water 3-bar compression -> breakout
        cutoff = datetime(2026, 12, 18, 14, 2, tzinfo=timezone.utc)
        bars = self._make_1h_bars([
            (1425, 1429, 1424, 1427, 800000),  # 0.35% range (dead water)
            (1427, 1431, 1426, 1429, 750000),  # 0.35% range (dead water)
            (1429, 1433, 1428, 1430, 700000),  # 0.35% range (dead water)
            (1430, 1455, 1429, 1452, 1200000),  # 1.82% breakout!
        ], datetime(2026, 12, 18, 14, 0, tzinfo=timezone.utc))
        funding = [
            dict(kind='SETTLED_FUNDING', event_time=alerts.crypto.iso(cutoff - alerts.timedelta(hours=1)),
                 value='-0.0000584178526154'),
        ]
        micro = alerts.evaluate_microstructure(bars, [], funding, cutoff)
        self.assertTrue(micro['signals']['FUNDING_CROWDING'])
        self.assertEqual(micro['funding_kind'], 'SHORT_SQUEEZE_RISK')
        self.assertTrue(micro['signals']['DEAD_WATER_BREAKOUT'])

        # Verify journal records & dedups microstructure alerts cleanly
        journal = alerts.Journal(':memory:')
        with closing(journal.db):
            obs = alerts.observation([], [], [], [], cutoff, microstructure=micro)
            journal.record(RUN_ID, 'ETH-USDT-SWAP', obs, cutoff)
            journal.record(RUN_ID, 'ETH-USDT-SWAP', obs, cutoff)
            evts = [json.loads(r['payload']) for r in journal.db.execute('SELECT payload FROM alerts')]
            conds = {e['condition'] for e in evts}
            self.assertIn('FUNDING_CROWDING', conds)
            self.assertIn('DEAD_WATER_BREAKOUT', conds)
            for e in evts:
                txt = alerts.message(e)
                self.assertIn('无交易指令', txt)

    def _make_basis_snaps(self, pairs, end_dt, *, step_seconds=75, pair_skew_seconds=2):
        snaps = []
        n = len(pairs)
        for idx, (trade_px, mark_px) in enumerate(pairs):
            t_dt = end_dt - alerts.timedelta(seconds=(n - 1 - idx) * step_seconds + pair_skew_seconds)
            m_dt = t_dt + alerts.timedelta(seconds=pair_skew_seconds)
            snaps.append(dict(price_basis='TRADE', event_time=alerts.crypto.iso(t_dt), price=str(trade_px)))
            snaps.append(dict(price_basis='MARK', event_time=alerts.crypto.iso(m_dt), price=str(mark_px)))
        return snaps

    def test_basis_extreme_discount_and_premium_dislocation(self):
        cutoff = datetime(2026, 12, 23, 0, 35, tzinfo=timezone.utc)
        # -15.0 bps extreme discount (perp trade well below mark)
        disc_snaps = self._make_basis_snaps([(1527.70, 1530.00)], cutoff)
        micro_disc = alerts.evaluate_microstructure([], [], [], cutoff, basis_snapshots=disc_snaps)
        self.assertTrue(micro_disc['signals']['BASIS_DISLOCATION'])
        self.assertEqual(micro_disc['basis_bias'], 'EXTREME_DISCOUNT_DISLOCATION')
        obs = alerts.observation([], [], [], [], cutoff, microstructure=micro_disc)
        msg = alerts.message(dict(kind='MARKET_ALERT', instrument='ETH-USDT-SWAP', condition='BASIS_DISLOCATION', input=obs))
        self.assertIn('永续成交价极端低于标记价', msg)
        self.assertIn('非独立现货基差', msg)
        self.assertIn('无交易指令', msg)

        # +14.0 bps extreme premium (perp trade well above mark)
        prem_snaps = self._make_basis_snaps([(1532.14, 1530.00)], cutoff)
        micro_prem = alerts.evaluate_microstructure([], [], [], cutoff, basis_snapshots=prem_snaps)
        self.assertTrue(micro_prem['signals']['BASIS_DISLOCATION'])
        self.assertEqual(micro_prem['basis_bias'], 'EXTREME_PREMIUM_DISLOCATION')
        obs2 = alerts.observation([], [], [], [], cutoff, microstructure=micro_prem)
        msg2 = alerts.message(dict(kind='MARKET_ALERT', instrument='ETH-USDT-SWAP', condition='BASIS_DISLOCATION', input=obs2))
        self.assertIn('永续成交价极端高于标记价', msg2)

    def test_basis_sustained_pressure_vs_normal_noise_and_skew_rejection(self):
        cutoff = datetime(2026, 12, 23, 0, 35, tzinfo=timezone.utc)
        # 3 consecutive aligned pairs within 10m window at ~ -5.2 bps -> SUSTAINED_DISCOUNT_DISLOCATION
        sustained = self._make_basis_snaps([(1529.20, 1530.00), (1529.10, 1529.90), (1529.00, 1529.80)], cutoff)
        m_sus = alerts.evaluate_microstructure([], [], [], cutoff, basis_snapshots=sustained)
        self.assertTrue(m_sus['signals']['BASIS_DISLOCATION'])
        self.assertEqual(m_sus['basis_bias'], 'SUSTAINED_DISCOUNT_DISLOCATION')
        self.assertEqual(m_sus['basis_pair_count'], 3)

        # Duplicate same-timestamp revisions MUST dedup to 1 pair (never fake 3 sustained pairs!)
        dup_snaps = [
            dict(price_basis='TRADE', event_time=alerts.crypto.iso(cutoff - alerts.timedelta(seconds=5)), price='1529.00', revision=1),
            dict(price_basis='TRADE', event_time=alerts.crypto.iso(cutoff - alerts.timedelta(seconds=5)), price='1529.00', revision=2),
            dict(price_basis='TRADE', event_time=alerts.crypto.iso(cutoff - alerts.timedelta(seconds=5)), price='1529.00', revision=3),
            dict(price_basis='MARK', event_time=alerts.crypto.iso(cutoff - alerts.timedelta(seconds=3)), price='1529.80', revision=1),
            dict(price_basis='MARK', event_time=alerts.crypto.iso(cutoff - alerts.timedelta(seconds=3)), price='1529.80', revision=2),
            dict(price_basis='MARK', event_time=alerts.crypto.iso(cutoff - alerts.timedelta(seconds=3)), price='1529.80', revision=3),
        ]
        m_dup = alerts.evaluate_microstructure([], [], [], cutoff, basis_snapshots=dup_snaps)
        self.assertEqual(m_dup['basis_pair_count'], 1)
        self.assertFalse(m_dup['signals']['BASIS_DISLOCATION'])

        # Optimal 1-to-1 matching: TRADE@0s,8s + MARK@9s,17s MUST yield 2 pairs (not 1!)
        base = cutoff - alerts.timedelta(seconds=30)
        interleaved = [
            dict(price_basis='TRADE', event_time=alerts.crypto.iso(base), price='1529.00'),
            dict(price_basis='TRADE', event_time=alerts.crypto.iso(base + alerts.timedelta(seconds=8)), price='1529.00'),
            dict(price_basis='MARK', event_time=alerts.crypto.iso(base + alerts.timedelta(seconds=9)), price='1530.00'),
            dict(price_basis='MARK', event_time=alerts.crypto.iso(base + alerts.timedelta(seconds=17)), price='1530.00'),
        ]
        m_inter = alerts.evaluate_microstructure([], [], [], cutoff, basis_snapshots=interleaved)
        self.assertEqual(m_inter['basis_pair_count'], 2)

        # Min-skew tie-break: TRADE@0s (1500) / TRADE@8s (1530) + MARK@9s (1530) MUST pick (8s, 9s) 1s skew (0 bps), NOT (0s, 9s) 9s skew!
        tie_snaps = [
            dict(price_basis='TRADE', event_time=alerts.crypto.iso(base), price='1500.00'),
            dict(price_basis='TRADE', event_time=alerts.crypto.iso(base + alerts.timedelta(seconds=8)), price='1530.00'),
            dict(price_basis='MARK', event_time=alerts.crypto.iso(base + alerts.timedelta(seconds=9)), price='1530.00'),
        ]
        m_tie = alerts.evaluate_microstructure([], [], [], cutoff, basis_snapshots=tie_snaps)
        self.assertEqual(m_tie['basis_pair_count'], 1)
        self.assertEqual(m_tie['latest_basis_bps'], '0.00')
        self.assertFalse(m_tie['signals']['BASIS_DISLOCATION'])

        # Stale pair outside 10m window MUST NOT count toward sustained 3-pair rule
        stale_mix = [
            dict(price_basis='TRADE', event_time=alerts.crypto.iso(cutoff - alerts.timedelta(minutes=15, seconds=2)), price='1529.00'),
            dict(price_basis='MARK', event_time=alerts.crypto.iso(cutoff - alerts.timedelta(minutes=15)), price='1530.00'),
        ] + self._make_basis_snaps([(1529.10, 1529.90), (1529.00, 1529.80)], cutoff)
        m_stale = alerts.evaluate_microstructure([], [], [], cutoff, basis_snapshots=stale_mix)
        self.assertEqual(m_stale['basis_pair_count'], 2)
        self.assertFalse(m_stale['signals']['BASIS_DISLOCATION'])

        # Normal ±2.5 bps noise -> MUST stay silent (False)
        noise = self._make_basis_snaps([(1529.70, 1530.00), (1530.20, 1530.00), (1529.65, 1530.00)], cutoff)
        m_noise = alerts.evaluate_microstructure([], [], [], cutoff, basis_snapshots=noise)
        self.assertFalse(m_noise['signals']['BASIS_DISLOCATION'])
        self.assertEqual(m_noise['basis_bias'], 'SLIGHT_DISCOUNT')

        # Cross-poll 60s timestamp skew -> MUST be rejected (0 aligned pairs, no false alert)
        skewed = self._make_basis_snaps([(1500.00, 1530.00)], cutoff, pair_skew_seconds=60)
        m_skew = alerts.evaluate_microstructure([], [], [], cutoff, basis_snapshots=skewed)
        self.assertEqual(m_skew['basis_pair_count'], 0)
        self.assertNotIn('BASIS_DISLOCATION', m_skew['signals'])

    def test_per_condition_clocks_rearm_basis_independently_of_1h_and_handle_null_episode(self):
        # 1H bar stays fixed at 00:00Z while 75s basis transitions active -> inactive -> active across 00:35Z, 00:36:15Z, 00:37:30Z
        bar_end = datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc)
        bars_1h = self._make_1h_bars([(1530, 1535, 1528, 1532, 1000000)], bar_end)
        journal = alerts.Journal(':memory:')
        with closing(journal.db):
            # Seed a legacy NULL close_at episode row to verify no TypeError on upgrade
            with journal.db:
                journal.db.execute(
                    "INSERT INTO episodes (run_id, asset, condition, active, close_at, clock_version) VALUES (?,?,?,?,?,?)",
                    (RUN_ID, 'ETH-USDT-SWAP', 'FUNDING_CROWDING', 0, None, 1),
                )
                # Seed a legacy v1 mixed-clock episode with a FUTURE 1m timestamp (00:45Z) on BASIS_DISLOCATION (active=0)
                # Upgrading to v2 must preserve active=0 and accept the genuine 00:35Z basis clock instead of blocking it!
                journal.db.execute(
                    "INSERT INTO episodes (run_id, asset, condition, active, close_at, clock_version) VALUES (?,?,?,?,?,?)",
                    (RUN_ID, 'ETH-USDT-SWAP', 'BASIS_DISLOCATION', 0, '2026-12-23T00:45:00.000000+00:00', 1),
                )
            t1 = datetime(2026, 12, 23, 0, 35, tzinfo=timezone.utc)
            fr_only = [dict(kind='PREDICTED_FUNDING', event_time=alerts.crypto.iso(t1 - alerts.timedelta(minutes=5)), value='-0.00005')]
            snaps_active = self._make_basis_snaps([(1527.50, 1530.00)], t1)
            m1 = alerts.evaluate_microstructure(bars_1h, [], fr_only, t1, basis_snapshots=snaps_active)
            obs1 = alerts.observation([], [], [], [], t1, microstructure=m1)
            journal.record(RUN_ID, 'ETH-USDT-SWAP', obs1, t1)

            # Rearm basis to False at t2 (still same 1H bar!)
            t2 = t1 + alerts.timedelta(seconds=75)
            snaps_clear = self._make_basis_snaps([(1530.00, 1530.00)], t2)
            m2 = alerts.evaluate_microstructure(bars_1h, [], fr_only, t2, basis_snapshots=snaps_clear)
            obs2 = alerts.observation([], [], [], [], t2, microstructure=m2)
            journal.record(RUN_ID, 'ETH-USDT-SWAP', obs2, t2)

            # Re-fire basis True at t3 (still same 1H bar!) -> MUST produce a 2nd BASIS_DISLOCATION alert!
            t3 = t2 + alerts.timedelta(seconds=75)
            snaps_refire = self._make_basis_snaps([(1527.00, 1530.00)], t3)
            m3 = alerts.evaluate_microstructure(bars_1h, [], fr_only, t3, basis_snapshots=snaps_refire)
            obs3 = alerts.observation([], [], [], [], t3, microstructure=m3)
            journal.record(RUN_ID, 'ETH-USDT-SWAP', obs3, t3)

            evts = [json.loads(r['payload']) for r in journal.db.execute('SELECT payload FROM alerts ORDER BY rowid')]
            basis_evts = [e for e in evts if e['condition'] == 'BASIS_DISLOCATION']
            funding_evts = [e for e in evts if e['condition'] == 'FUNDING_CROWDING']
            self.assertEqual(len(basis_evts), 2)
            self.assertEqual(len(funding_evts), 1)
            self.assertEqual(funding_evts[0]['kind'], 'MARKET_ALERT')
            self.assertEqual(basis_evts[0]['evaluated_close_at'], m1['last_basis_at'])
            self.assertEqual(basis_evts[1]['evaluated_close_at'], m3['last_basis_at'])
            self.assertNotEqual(basis_evts[0]['evaluated_close_at'], m1['last_1h_close_at'])
            # Verify message formatting works cleanly using evaluated_close_at
            self.assertIn('永续成交价极端低于标记价', alerts.message(basis_evts[1]))
            self.assertIn('负费率空头拥挤', alerts.message(funding_evts[0]))


if __name__ == '__main__':
    unittest.main()
