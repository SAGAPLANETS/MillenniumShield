"""Causal, deterministic acceptance for the research addendum only."""
import copy
from base64 import b64encode
from hashlib import sha256
import sqlite3
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from .adapter import SyntheticScenario
from .countertrend_handoff import projection, sandbox
from .countertrend_study import BEGIN, Evidence, _classification, _cohort_proof
from ..forecast import countertrend as ct
from ..forecast import step05_offline as v2
from ..regime import countertrend_inputs as inputs
from ..regime import countertrend_real as real


ETH = 'ETH-USDT-SWAP'
BTC = 'BTC-USDT-SWAP'
T = v2.stamp(BEGIN)
DAY = 25*96
ISSUE = v2.iso(T+DAY*inputs.QUARTER+timedelta(seconds=5))
MODEL = 'a'*64
PCT = ct.THRESHOLDS[1]


def data(daily, future, *, last_hour=None, instrument=ETH, gap=0.):
    prices = [1900*(1+daily*.0001)**n if daily else 1900*(1+(-1.)**n*.006) for n in range(DAY+1)]
    if last_hour is not None:
        for index, rate in enumerate(last_hour, DAY+1-len(last_hour)):
            prices[index] = prices[index-1]*(1+rate)
    base = prices[-1]
    prices.extend(base*(1+r) for r in [gap, *future])
    bars = []
    for i, (a, b) in enumerate(zip(prices, prices[1:])):
        start = T+inputs.QUARTER*i
        end = start+inputs.QUARTER
        bars.append(inputs.Candle(instrument, v2.iso(start), v2.iso(end), v2.iso(end+timedelta(seconds=2)),
                                  a, max(a,b)*1.0001, min(a,b)*.9999, b, 9+(i % 11)))
    return inputs.Series(instrument, bars)


def sample(daily, future, horizon, **options):
    source = data(daily, future, **options)
    state, past = ct.prepare(source, inputs.snapshot(source, ISSUE))
    measured = ct.outcome(source, state, horizon, v2.iso(max(source.received)), past)
    return source, state, measured


def analogs(state, outcomes):
    issue = v2.stamp(state['issued_at'])
    return [dict(row, snapshot=dict(state, issued_at=v2.iso(issue-timedelta(days=30*(i+2)))),
                 target_start=v2.iso(issue-timedelta(days=30*(i+2))+timedelta(minutes=15)),
                 available_at=v2.iso(issue-timedelta(days=30*(i+2)-21)),
                 target_end=v2.iso(issue-timedelta(days=30*(i+2)-20)), reference=state['reference'])
            for i, row in enumerate(outcomes)]


class Scenarios(unittest.TestCase):
    def test_A_long_decline_continues_without_countertrend(self):
        _, state, result = sample(-1, [-.001*(i+1) for i in range(48)], '12H')
        self.assertEqual(state['anchor'], 'DOWN')
        self.assertEqual(result['direction'], 'DOWN')
        self.assertFalse(result['events']['PCT']['event'])

    def test_B_bear_rebound_and_bear_resumption(self):
        _, state, result = sample(-1, [.006]*8+[-.008]*40, '12H')
        event = result['events']['PCT']
        self.assertEqual((state['anchor'], result['direction']), ('DOWN', 'DOWN'))
        self.assertTrue(event['resumed'])
        self.assertEqual(event['kind'], 'PERSISTENT')
        self.assertGreater(event['magnitude'], .005)
        self.assertFalse(event['censored'])
        conflict = inputs.snapshot(data(-1, [], last_hour=[.001]*32), ISSUE)
        self.assertEqual(conflict['tracks']['1H']['direction'], 'UP')
        self.assertEqual(conflict['anchor'], 'DOWN')
        self.assertTrue(conflict['conflict'])

    def test_C_bull_pullback_and_bull_resumption(self):
        _, state, result = sample(1, [-.005]*9+[.008]*39, '12H')
        event = result['events']['PCT']
        self.assertEqual((state['anchor'], result['direction']), ('UP', 'UP'))
        self.assertTrue(event['resumed'])
        self.assertFalse(event['reversal'])
        self.assertGreater(event['magnitude'], 0)

    def test_D_large_reversal_requires_persistence_and_event_duration_is_censored(self):
        _, state, result = sample(-1, [.018]*288, '3D')
        event = result['events']['PCT']
        self.assertEqual(state['anchor'], 'DOWN')
        self.assertEqual(event['kind'], 'REVERSAL')
        self.assertTrue(event['reversal'])
        self.assertTrue(event['censored'])
        km = ct._duration([(event, 1.)])
        self.assertEqual(km['curve'][-1]['survival'], 1.)
        self.assertEqual(km['quantiles_minutes'], {})
        self.assertEqual(ct._resolution([(event, 1.)])['reversal'], 1.)

    def test_E_range_abstains_on_event_without_suppressing_path_distribution(self):
        _, state, result = sample(0, [.02, -.02]*24, '12H')
        self.assertEqual(state['anchor'], 'RANGE')
        self.assertIsNone(result['events']['PCT']['event'])
        rows = analogs(state, [result]*12)
        prediction = ct.predict(rows, state, '12H', 'M0', 0., ct.fit_profile(rows, 'M0'), PCT)
        self.assertEqual(prediction['trend_event']['reason'], 'AMBIGUOUS_DAILY_TREND')
        self.assertAlmostEqual(sum(prediction['first_touch'].values()), 1.)
        self.assertTrue(prediction['mae_mfe']['LONG_MAE']['0.9'] > 0.)

    def test_F_same_endpoint_different_intrabar_risk_and_action_costs(self):
        _, state, mild = sample(-1, [-.01]*96, '24H')
        _, _, harsh = sample(-1, [.2]*20+[-.01]*76, '24H')
        self.assertEqual(mild['endpoint'], harsh['endpoint'])
        self.assertEqual(mild['direction'], 'DOWN')
        self.assertGreater(harsh['high'], .19)
        rows = analogs(state, [mild, harsh]*6)
        prediction = ct.predict(rows, state, '24H', 'M0', 0., ct.fit_profile(rows, 'M0'), PCT)
        record = ct.issue(state, '24H', 'M0', PCT, {}, prediction, MODEL)
        result = projection(record, lower_offset=.03, upper_offset=.03, inventory=SyntheticScenario('SHORT', '1850'))
        self.assertEqual(result['step06']['official_route'], 'WAIT')
        self.assertIsNone(result['step06']['route_override'])
        self.assertTrue(result['step07']['crossings']['HIGH_EXTENSION:LOW_FIRST']['upper'])
        self.assertFalse(result['step07']['crossings']['ENDPOINT:LOW_FIRST']['upper'])
        actions = result['step09']['actions']
        self.assertIsNone(result['step09']['final_action'])
        self.assertEqual(set(actions), {'CONTINUE', 'STOP_ADD', 'REDUCE', 'EXIT_NOW', 'EXIT_REARM'})
        self.assertEqual(actions['EXIT_REARM']['status'], 'BLOCKED_UNVERIFIED_REARM')
        paths = {p['path']: p for p in actions['CONTINUE']['paths']}
        past, stressed = paths['ENDPOINT:LOW_FIRST'], paths['HIGH_EXTENSION:LOW_FIRST']
        self.assertAlmostEqual(past['endpoint']['mark'], stressed['endpoint']['mark'])
        self.assertLess(stressed['minimum_net_equity'], past['minimum_net_equity'])
        self.assertEqual(result['step12']['vintage_sha256'], record['vintage_sha256'])
        self.assertFalse(result['step10']['dispatch'])

    def test_G_missing_late_and_low_support_abstain(self):
        self.assertEqual(inputs.snapshot(inputs.Series(ETH, []), ISSUE)['reason'], 'NO_BARS')
        source, state, result = sample(-1, [.006]*4, '1H')
        delayed = list(source.candles)
        delayed[DAY-1] = replace(delayed[DAY-1], received_at=v2.iso(v2.stamp(ISSUE)+timedelta(seconds=1)))
        built = inputs.snapshot(inputs.Series(ETH, delayed), ISSUE)
        self.assertEqual(built['reason'], 'REFERENCE_WINDOW_LATE_OR_MISSING')
        rows = analogs(state, [result]*10)
        self.assertEqual(ct.predict(rows[:1], state, '1H', 'M0', 0., ct.fit_profile(rows[:1], 'M0'), PCT)['status'],
                         'ABSTAIN')
        mixed = rows[:1] + [dict(row, snapshot=dict(row['snapshot'], anchor='UP')) for row in rows[1:]]
        pred = ct.predict(mixed, state, '1H', 'M1', 0., ct.fit_profile(mixed, 'M1'), PCT)
        self.assertEqual(pred['trend_event']['reason'], 'INSUFFICIENT_INDEPENDENT_WINDOWS')


class EvidenceTests(unittest.TestCase):
    def test_future_and_late_context_do_not_change_the_vintage_features(self):
        source = data(-1, [.012]*12)
        prefix = inputs.Series(ETH, source.candles[:DAY])
        issued = v2.stamp(ISSUE)
        late = inputs.Observation(ETH, 'oi_change', 9000., ISSUE, v2.iso(issued+timedelta(seconds=1)))
        after = replace(late, observed_at=late.received_at)
        stale = replace(late, observed_at=v2.iso(issued-timedelta(hours=2)), received_at=ISSUE)
        self.assertEqual(inputs.snapshot(prefix, ISSUE), inputs.snapshot(source, ISSUE, observations=[late, after, stale]))
        with self.assertRaisesRegex(ValueError, 'NAIVE_TIME'):
            inputs.snapshot(source, '2026-12-12T00:00:00')
        with self.assertRaisesRegex(ValueError, 'RESEARCH_SOURCE_REQUIRED'):
            inputs.Series(ETH, [replace(source.candles[0], source_grade='DIRECT_REAL_UNVERIFIED')])

    def test_natural_score_has_positive_lead_and_rejects_late_or_wrong_truth(self):
        source, state, result = sample(-1, [.007]*4, '1H')
        _, _, no_event = sample(-1, [-.007]*4, '1H')
        rows = analogs(state, [result, no_event]*6)
        pred = ct.predict(rows, state, '1H', 'M0', 0., ct.fit_profile(rows, 'M0'), PCT)
        vintage = ct.issue(state, '1H', 'M0', PCT, {}, pred, MODEL)
        with TemporaryDirectory() as folder:
            target = Path(folder)/'study.sqlite'
            with Evidence(target) as db:
                with self.assertRaisesRegex(ValueError, 'VINTAGE_NOT_PUBLISHED'):
                    db.score(vintage, source, result['available_at'])
                db.publish(vintage)
                db.publish(vintage)
            with Evidence(target, create=False) as db:
                self._assert_natural_settlement(db, vintage, source, result)

    def _assert_natural_settlement(self, db, vintage, source, result):
        with self.assertRaisesRegex(ValueError, 'NOT_NATURALLY_MATURE'):
            db.score(vintage, source, ISSUE)
        with self.assertRaisesRegex(ValueError, 'TRUTH_NOT_RECEIVED'):
            db.score(vintage, source, vintage['target_end'])
        with self.assertRaisesRegex(ValueError, 'TRUTH_INSTRUMENT_MISMATCH'):
            db.score(vintage, data(-1, [.007]*4, instrument=BTC), result['available_at'])
        blocked = copy.deepcopy(vintage)
        blocked['prediction']['trend_event']['probability'] = 0.
        with self.assertRaisesRegex(ValueError, 'VINTAGE_DIGEST_MISMATCH'):
            db.publish(blocked)
        score = db.score(vintage, source, result['available_at'])
        self.assertGreater(score['lead_minutes'], 0.)
        self.assertGreaterEqual(score['event_scores']['onset']['brier'], 0.)
        self.assertEqual(score, db.score(vintage, source, result['available_at']))
        for statement, params in (
            ('UPDATE vintages SET payload=? WHERE id=?', ('{}', vintage['vintage_sha256'])),
            ('DELETE FROM scores WHERE id=?', (vintage['vintage_sha256'],)),
            ('INSERT OR REPLACE INTO vintages VALUES (?, ?)', (vintage['vintage_sha256'], '{}')),
        ):
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'IMMUTABLE'):
                db.db.execute(statement, params)

    def test_out_of_sample_purge_proof_refuses_receipt_later_than_fit(self):
        _, state, result = sample(-1, [.007]*4, '1H')
        row = dict(result, snapshot=state)
        with self.assertRaisesRegex(ValueError, 'PURGE_BOUNDARY_VIOLATION'):
            _cohort_proof([row], v2.stamp(result['target_end']))
        self.assertEqual(_cohort_proof([row], v2.stamp(result['available_at']))['n'], 1)
        rows = analogs(state, [result]*12)
        rows[-1] = dict(rows[-1], available_at=result['available_at'])
        with self.assertRaisesRegex(ValueError, 'TRAINING_COHORT_NOT_CAUSAL_OR_UNIQUE'):
            ct.predict(rows, state, '1H', 'M0', 0., ct.fit_profile(rows, 'M0'), PCT)
        stats = _classification([(.8, True), (.8, False), (.2, True), (.1, False)])
        self.assertAlmostEqual(stats['pr_auc_average_precision'], (1/2+2/3)/2)

    def test_threshold_changes_event_labels_and_preserves_first_touch_partition(self):
        _, state, result = sample(1, [-.006]*8+[.004]*4, '3H')
        self.assertNotEqual(ct.threshold(state, ct.THRESHOLDS[0]), ct.threshold(state, PCT))
        self.assertFalse(result['events']['PRICE']['event'])
        self.assertTrue(result['events']['PCT']['event'])
        _, _, outcome = sample(1, [-.006, -.006, 0., 0., 0., 0.]+[.002]*6, '3H')
        both = outcome['events']['PCT']
        self.assertEqual(both['kind'], 'EFFECTIVE')
        self.assertTrue(both['resumed'])


class AuditV2(unittest.TestCase):
    def test_CT01_short_critical_and_censored_reversal(self):
        _, _, short = sample(-1, [.02]*4, '1H')
        _, _, exact = sample(-1, [.02]*96, '24H')
        _, _, short_by_one = sample(-1, [0.]+[.02]*95, '24H')
        _, _, censored = sample(-1, [.007]*96, '24H')
        for outcome, expected in ((short, 'NOT_CONFIRMABLE'), (exact, 'CONFIRMED'),
                                  (short_by_one, 'NOT_CONFIRMABLE'), (censored, 'RIGHT_CENSORED')):
            self.assertEqual(outcome['events']['PCT']['reversal_state'], expected)
        _, state, quiet = sample(-1, [-.002]*4, '1H')
        rows = analogs(state, [short, quiet]*6)
        result = ct.predict(rows, state, '1H', 'M0', 0., ct.fit_profile(rows, 'M0'), PCT)
        reversal = result['trend_event']['reversal']
        self.assertIsNone(reversal['probability'])
        self.assertEqual(reversal['reason'], 'HORIZON_CANNOT_CONFIRM_96_BARS')
        self.assertIsNone(result['trend_event']['resolution_conditional']['reversal'])

    def test_CT01_first_new_episode_is_not_relabelled_by_later_reversal(self):
        _, _, row = sample(-1, [.007]*2+[-.007]*5+[.02]*105+[-.01]*176, '3D')
        event = row['events']['PCT']
        self.assertEqual(event['onset'], 0)
        self.assertEqual(event['additional_target_events'], 1)
        self.assertEqual(event['reversal_state'], 'NOT_OCCURRED')
        self.assertTrue(event['resumed'])

    def test_CT02_active_after_drawdown_even_though_4h_net_move_is_small(self):
        sequence = [-.001]*11+[.003]*3+[0., 0.]
        source, state, row = sample(-1, [0.]*48, '12H', last_hour=sequence)
        self.assertLess(abs(state['recent_4h_return']), .005)
        self.assertEqual(state['episode_context']['phase'], 'ACTIVE')
        self.assertGreater(state['episode_context']['threshold_touches'], 0)
        event = row['events']['PCT']
        self.assertEqual(event['onset_state'], 'EXISTING_EPISODE_AT_ISSUANCE')
        self.assertTrue(event['continuation'])
        self.assertFalse(event['ending'])
        vintage = ct.issue(state, '12H', 'M0', PCT, {}, dict(status='ABSTAIN'), MODEL)
        scoring = ct.settle(vintage, source, row['available_at'])
        self.assertIsNone(scoring['lead_minutes'])
        self.assertEqual(scoring['gap_seconds'], 895.)
        _, _, ending = sample(-1, [-.01]*48, '12H', last_hour=sequence)
        self.assertFalse(ending['events']['PCT']['continuation'])
        self.assertTrue(ending['events']['PCT']['ending'])

    def test_CT02_gap_and_historical_intrabar_crossing_do_not_earn_lead(self):
        _, state, result = sample(-1, [.01]*4, '1H', gap=.01)
        self.assertEqual(state['episode_context']['phase'], 'QUIET')
        self.assertEqual(result['events']['PCT']['onset_state'], 'EPISODE_IN_GAP_OR_PENDING_AT_ISSUANCE')
        source = data(-1, [.012]*4)
        bars = list(source.candles)
        bars[DAY-1] = replace(bars[DAY-1], high=bars[DAY-1].close*1.015)
        series = inputs.Series(ETH, bars)
        state, past = ct.prepare(series, inputs.snapshot(series, ISSUE))
        self.assertEqual(state['episode_context']['phase'], 'INTRABAR_PENDING')
        event = ct.outcome(series, state, '1H', v2.iso(max(series.received)), past)['events']['PCT']
        self.assertIsNone(event['event'])

    def test_CT03_extreme_class_support_and_overlapping_weights(self):
        _, state, positive = sample(-1, [.01]*4, '1H')
        _, _, negative = sample(-1, [-.01]*4, '1H')
        for outcome in (positive, negative):
            rows = analogs(state, [outcome]*12)
            trend = ct.predict(rows, state, '1H', 'M0', 0., ct.fit_profile(rows, 'M0'), PCT)['trend_event']
            self.assertEqual(trend['reason'], 'SINGLE_CLASS_INDEPENDENT_SUPPORT')
            self.assertIsNone(trend['probability'])
            self.assertGreater(trend['interval_95_diagnostic'][1], trend['interval_95_diagnostic'][0])
        rows = analogs(state, [positive, negative]*6)
        shared_end = v2.iso(v2.stamp(ISSUE)-timedelta(days=1))
        for row in rows:
            row['target_end'] = row['available_at'] = shared_end
        event = ct.predict(rows, state, '1H', 'M0', 0., ct.fit_profile(rows, 'M0'), PCT)['trend_event']
        self.assertAlmostEqual(event['similarity_effective_n'], 12)
        self.assertEqual(event['independent_windows'], 1)
        self.assertEqual(event['reason'], 'INSUFFICIENT_INDEPENDENT_WINDOWS')

    def test_CT03_disjoint_windows_do_not_recount_same_active_episode(self):
        sequence = [-.001]*11+[.003]*3+[0., 0.]
        _, state, evidence = sample(-1, [0.]*48, '12H', last_hour=sequence)
        self.assertEqual(state['episode_context']['phase'], 'ACTIVE')
        rows = analogs(state, [evidence]*12)
        prediction = ct.predict(rows, state, '12H', 'M0', 0., ct.fit_profile(rows, 'M0'), PCT)
        continuation = prediction['tasks']['continuation']
        self.assertAlmostEqual(continuation['similarity_effective_n'], 12)
        self.assertEqual(continuation['independent_windows'], 1)
        self.assertIsNone(continuation['probability'])

    def test_CT04_frozen_definition_and_live_threshold_across_models(self):
        _, state, positive = sample(-1, [.01]*4, '1H')
        _, _, negative = sample(-1, [-.01]*4, '1H')
        _, _, quiet_bull = sample(1, [.01]*4, '1H')
        self.assertFalse(negative['events']['PCT']['event'])
        self.assertFalse(quiet_bull['events']['PCT']['event'])
        rows = analogs(state, [positive, negative]*6)
        for model in (*ct.MODELS, *ct.BASELINES):
            prediction = ct.predict(rows, state, '1H', model, 0., ct.fit_profile(rows, model), PCT)
            self.assertEqual(prediction['tasks']['onset']['status'], 'RESEARCH_READY')
            self.assertEqual(ct.issue(state, '1H', model, PCT, {}, prediction, MODEL)['event_definition'],
                             ct.events.LABEL_ID)
            with self.assertRaisesRegex(ValueError, 'RESEARCH_ISSUANCE_NOT_QUALIFIED'):
                ct.issue(state, '1H', model, ct.THRESHOLDS[0], {}, prediction, MODEL)
        self.assertEqual(_classification([(.5, False), (.499, True)])['fp'], 1)

    def test_CT05_execution_once_and_funding_for_residual_inventory_only(self):
        _, state, mild = sample(-1, [-.01]*96, '24H')
        _, _, harsh = sample(-1, [.2]*20+[-.01]*76, '24H')
        inventory = SyntheticScenario('SHORT', '1850')
        rows = analogs(state, [mild, harsh]*6)
        pred = ct.predict(rows, state, '24H', 'M0', 0., ct.fit_profile(rows, 'M0'), PCT)
        vintage = ct.issue(state, '24H', 'M0', PCT, {}, pred, MODEL)
        with patch.object(sandbox, 'simulate_five_actions', wraps=sandbox.simulate_five_actions) as opening:
            result = projection(vintage, lower_offset=.03, upper_offset=.03, inventory=inventory)
        self.assertEqual(opening.call_count, 1)
        actions = result['step09']['actions']
        get = lambda action: actions[action]['paths'][-1]['points']
        closed, reduced, ongoing = get('EXIT_NOW'), get('REDUCE'), get('CONTINUE')
        self.assertEqual(sum(float(p['closed_contracts_this_node']) > 0 for p in closed), 1)
        self.assertEqual(sum(float(p['closed_contracts_this_node']) > 0 for p in reduced), 1)
        self.assertEqual(len({p['net_equity'] for p in closed}), 1)
        self.assertTrue(all(float(p['open_contracts']) == p['notional'] == p['funding_cost_reserve'] == 0 for p in closed))
        self.assertTrue(all(p['initial_margin'] == p['maintenance_margin'] == 0 for p in closed))
        self.assertGreater(ongoing[-1]['funding_cost_reserve'], reduced[-1]['funding_cost_reserve'])
        self.assertGreater(reduced[-1]['funding_cost_reserve'], 0)
        for point in reduced:
            self.assertAlmostEqual(point['cash']+point['unrealized_pnl']-
                                   point['fee_exit_reserve']-point['slippage_exit_reserve'], point['net_equity'])
        self.assertEqual(get('STOP_ADD'), ongoing)
        self.assertTrue(actions['STOP_ADD']['stop_add_flag'])
        self.assertNotEqual(actions['EXIT_REARM']['status'], 'RESEARCH_READY')
        self.assertEqual(get('EXIT_REARM'), closed)

    def test_CT06_real_adapter_fail_closed_and_never_writes(self):
        # Protocol fixture only. Its bytes are never installed as market data.
        with TemporaryDirectory() as folder:
            path = Path(folder)/'protocol-fixture.json'
            self.assertEqual(real.qualify(path)['reasons'], ['INDEPENDENT_PROVENANCE_PIN_REQUIRED'])
            manifest = dict(schema=real.SCHEMA, instrument=ETH, source=inputs.GRADE,
                            decision_as_of=ISSUE, audited_at=ISSUE, decision_captures=[], settlements=[])
            raw = v2.encode(manifest).encode()
            path.write_bytes(raw)
            self.assertEqual(real.qualify(path, authority_sha256=MODEL)['reasons'], ['REAL_EVIDENCE_HASH_MISMATCH'])
            self.assertEqual(real.qualify(path, authority_sha256=sha256(raw).hexdigest())['reasons'],
                             ['REAL_MANIFEST_IDENTITY'])
            manifest['source'] = real.SOURCE
            opening = v2.stamp(ISSUE).replace(second=0)
            body = v2.encode(dict(code='0', data=[[str(int(opening.timestamp()*1000)), '1', '2', '1',
                                                   '2', '1', '1', '1', '1']])).encode()
            captures = manifest['decision_captures']
            captures.append(dict(source=real.SOURCE, instrument=ETH, host='www.okx.com',
                                 path='/api/v5/market/candles', query=dict(instId=ETH, bar='15m'),
                                 http_status=200, request_id='UNIT_PROTOCOL_NOT_MARKET',
                                 sent_at=ISSUE, received_at=ISSUE,
                                 raw_body_b64=b64encode(body).decode(), raw_body_sha256=sha256(body).hexdigest()))
            raw = v2.encode(manifest).encode()
            path.write_bytes(raw)
            result = real.qualify(path, authority_sha256=sha256(raw).hexdigest())
            self.assertEqual(result['reasons'], ['REAL_CANDLE_CLOCK'])
            self.assertEqual((result['PIT_VALID'], result['NEW_GETS'], result['STEP05_REAL_FORECAST'],
                              result['STEP06_REAL_ROUTE'], result['AUTO_TRADE']), (0, 0, 'ABSTAIN', 'WAIT', 'PROHIBITED'))
            self.assertEqual(path.read_bytes(), raw)

    def test_CT06_real_protocol_replay_checks_every_natural_window(self):
        # All captures are protocol test fixtures, never real observation claims.
        issued = v2.stamp(ISSUE)
        close = issued.replace(second=0)

        def capture(start, count, received, sequence):
            rows = [[str(int((start+inputs.QUARTER*i).timestamp()*1000)), '100', '101', '99', '100',
                     '1', '1', '1', '1'] for i in range(count)]
            raw = v2.encode(dict(code='0', data=list(reversed(rows)))).encode()
            return dict(source=real.SOURCE, instrument=ETH, host='www.okx.com',
                        path='/api/v5/market/history-candles', query=dict(instId=ETH, bar='15m'),
                        http_status=200, request_id=f'FIXTURE-{sequence}', sent_at=v2.iso(received-timedelta(seconds=1)),
                        received_at=v2.iso(received), raw_body_b64=b64encode(raw).decode(),
                        raw_body_sha256=sha256(raw).hexdigest())

        start = close+inputs.QUARTER
        opening = close-timedelta(days=24)
        origin = [capture(opening+inputs.QUARTER*i, min(100, 2304-i), issued, i)
                  for i in range(0, 2304, 100)]
        reference = real._series(origin, ETH, issued)[-1]
        settlements = []
        for name, duration in v2.HORIZONS.items():
            end = start+duration
            available = end+timedelta(seconds=2)
            remaining = duration//inputs.QUARTER
            captures = [capture(start+inputs.QUARTER*i, min(100, remaining-i), available, f'{name}-{i}')
                        for i in range(0, remaining, 100)]
            vintage = dict(instrument=ETH, horizon=name, source_grade=real.SOURCE, issued_at=ISSUE,
                           reference_close_at=reference['close_at'], reference_price=100.,
                           reference_receipt_sha256=reference['receipt_sha256'],
                           target_start=v2.iso(start), target_end=v2.iso(end))
            pin = v2.digest(vintage)
            contract = dict(vintage, vintage_id=pin, mode='RESEARCH_ONLY_RETROACTIVE', up_pct=.005, down_pct=.005)
            truth = v2.truth_payload(contract, real._series(captures, ETH, available), v2.iso(available), real.TRUTH)
            settlements.append(dict(vintage=dict(vintage, vintage_sha256=pin), captures=captures,
                                    matured_at=v2.iso(available), truth_bars_sha256=truth['truth_bars_sha256']))
        doc = dict(schema=real.SCHEMA, instrument=ETH, source=real.SOURCE, decision_as_of=ISSUE,
                   audited_at=v2.iso(start+timedelta(days=20, seconds=5)),
                   decision_captures=origin, settlements=settlements)
        with TemporaryDirectory() as folder:
            path = Path(folder)/'fixture.json'

            def replay():
                raw = v2.encode(doc).encode()
                path.write_bytes(raw)
                return real.qualify(path, authority_sha256=sha256(raw).hexdigest())

            result = replay()
            self.assertEqual(result['status'], 'OFFLINE_EVIDENCE_READY_FOR_AUDIT')
            self.assertEqual((result['natural_maturity_records'], result['PIT_VALID']), (9, 0))
            omitted = settlements.pop()
            self.assertEqual(replay()['reasons'], ['REAL_NATURAL_MATURITY_INCOMPLETE'])
            settlements.append(omitted)
            settlements[0]['matured_at'] = ISSUE
            self.assertEqual(replay()['reasons'], ['REAL_NATURAL_MATURITY_UNPROVEN'])
