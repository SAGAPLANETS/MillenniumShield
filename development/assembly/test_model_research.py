"""Phase02 integration, provenance, and causal negative controls."""
from dataclasses import asdict
from datetime import timedelta
from decimal import Decimal
from http.client import HTTPConnection
from http.server import HTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from . import app, model_research as model
from ..forecast import path_research as paths, step05_offline as v2
from ..regime import research_inputs as inputs
from ..step06 import path_router
from ..step08 import path_equity
from ..step09 import path_actions, sandbox


class Phase02(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name) / 'replay'
        cls.cutoff = v2.stamp(inputs.SYNTHETIC_AS_OF)
        denied = AssertionError('unexpected network use')
        with (patch('socket.getaddrinfo', side_effect=denied),
              patch('socket.socket.connect', side_effect=denied),
              patch('socket.socket.sendto', side_effect=denied)):
            cls.report = model.run(cls.root)
        cls.cases = cls.report['scenarios']

    def test_archives_remain_distinct_and_blocked(self):
        self.assertEqual(self.report['status'], 'COMPLETED_OFFLINE')
        a, w = self.report['archive_594'], self.report['win01']
        self.assertEqual(a['02']['output_summary']['total_bars'], 594)
        self.assertEqual(w['bars'], 1196)
        self.assertEqual({tuple(x) for x in w['missing_tracks']}, {('ETH-USDT-SWAP','1H'), ('ETH-USDT-SWAP','1D')})
        self.assertEqual((a['04']['status'], w['status']), ('BLOCKED','BLOCKED'))
        self.assertEqual((a['05']['status'], a['06']['status']), ('ABSTAIN','WAIT'))
        self.assertEqual((self.report['step11'], self.report['step12']), ('NOT_IMPLEMENTED',)*2)
        for key, value in model.SAFETY.items():
            self.assertEqual(self.report[key], value)

    def test_five_scenarios_pass_actual_changes_downstream(self):
        expected = dict(UPTREND='LONG_GRID', DOWNTREND='SHORT_GRID', RANGE='NEUTRAL_GRID',
                        HIGH_VOL='WAIT', INVALID='WAIT')
        for name, direction in expected.items():
            with self.subTest(name=name):
                case = self.cases[name]
                self.assertEqual(case['step06']['decision'], direction)
                if name == 'INVALID':
                    self.assertEqual(case['step04']['reason'], 'VISIBLE_BAR_GAP_OR_OVERLAP')
                    self.assertEqual((case['step05']['status'], case['step08']['status']), ('ABSTAIN','BLOCKED'))
                    continue
                self.assertEqual(case['step05']['branches'], {'A':9,'B':9})
                self.assertEqual(case['step10']['delivery'], 'NOT_SENT')
                self.assertEqual(case['step10']['actions_sha256'], v2.digest(case['step09']))
                self.assertEqual(set(case['step09']['worst_net_equity']), set(sandbox.ACTIONS))
                self.assertFalse(case['step09']['executable'])
        up, down = self.cases['UPTREND'], self.cases['DOWNTREND']
        self.assertNotEqual(up['step05']['forecasts']['24H']['direction'], down['step05']['forecasts']['24H']['direction'])
        self.assertNotEqual(up['step07']['lower'], down['step07']['lower'])
        self.assertTrue(up['step08']['grid_candidates'])
        self.assertTrue(down['step08']['grid_candidates'])
        self.assertNotEqual(up['step09']['worst_net_equity'], down['step09']['worst_net_equity'])
        self.assertNotEqual(up['step09']['research_action'], down['step09']['research_action'])
        self.assertEqual(self.cases['HIGH_VOL']['step07']['candidates'], [])
        self.assertTrue(self.cases['HIGH_VOL']['step08']['existing_paths'])

    def test_vintages_rebind_persisted_bars_and_separated_cohorts(self):
        base = self.root/'RANGE'
        sets = json.loads((base/'cohorts.json').read_bytes())
        branches = json.loads((base/'vintages.json').read_bytes())
        receipts = [json.loads(row) for row in (base/'synthetic-receipts.jsonl').read_bytes().splitlines()]
        pins = {r['receipt_sha256']:r for r in receipts}
        for name, rows in branches.items():
            self.assertEqual({item['horizon'] for item in rows}, set(v2.HORIZONS))
            for row in rows:
                body = {k:v for k,v in row.items() if k!='vintage_sha256'}
                self.assertEqual(row['vintage_sha256'], v2.digest(body))
                self.assertEqual(row['branch'], name)
                source = pins[row['reference']['receipt_sha256']]
                self.assertEqual(row['v2']['reference_price'], source['close'])
                self.assertEqual(row['v2']['source_receipt_sha256'], source['receipt_sha256'])
                self.assertLessEqual(v2.stamp(source['received_at']), v2.stamp(row['as_of']))
                cohorts = sets[row['horizon']]
                for cohort, records in cohorts.items():
                    self.assertEqual(row['cohort_sha256'][cohort], v2.digest(records))
                    self.assertGreaterEqual(len(records), 5)
                    for record in records:
                        ref = record['reference']
                        self.assertLessEqual(v2.stamp(pins[ref['receipt_sha256']]['received_at']),
                                             v2.stamp(ref['issued_at']))
                self.assertLess(v2.stamp(cohorts['training'][-1]['matured_at']),
                                v2.stamp(cohorts['calibration'][0]['reference']['issued_at']))
                self.assertLess(v2.stamp(cohorts['calibration'][-1]['matured_at']),
                                v2.stamp(cohorts['holdout'][0]['reference']['issued_at']))
                self.assertEqual(row['oos']['count'], len(cohorts['holdout']))
                self.assertEqual(row['v2']['calibration_receipt_sha256'], row['calibration_sha256'])
                dist = row['distribution']
                self.assertAlmostEqual(sum(p['probability'] for p in dist['price_distribution']), 1)
                self.assertAlmostEqual(sum(dist['first_touch'].values()), 1)
                self.assertAlmostEqual(dist['any_touch']['any'], 1-dist['first_touch']['NONE'])
                self.assertAlmostEqual(dist['any_touch']['any'],
                                       dist['any_touch']['up']+dist['any_touch']['down']-dist['any_touch']['both'])

    def test_same_bar_dual_touch_keeps_unknown_order(self):
        start = self.cutoff.replace(second=0)+paths.HOUR
        close = start+paths.HOUR
        bar = paths.Bar.seal(open_at=v2.iso(start), close_at=v2.iso(close), received_at=v2.iso(close),
                             open=100.0, high=102.0, low=98.0, close=101.0, volume=100.0, signed_volume=5.0)
        ref = dict(price=100.0, issued_at=v2.iso(self.cutoff), drift=0.0, volatility=0.002)
        row = paths.path_labels(ref, [bar], start, close, close, 0.01)
        self.assertEqual(row['first'], 'ORDER_UNRESOLVED')
        self.assertTrue(row['any'] and row['both'])
        dist = paths.distribution([dict(row, reference=ref)], ref, 0.5)
        self.assertEqual(dist['first_touch']['ORDER_UNRESOLVED'], 1)
        self.assertEqual(dist['any_touch']['any'], 1)

    def test_delayed_reference_is_rejected_and_future_payload_is_inert(self):
        generated = inputs.synthetic_history('RANGE', self.cutoff)[-200:]
        values = asdict(generated[-1])
        late = paths.Bar.seal(**{k:v for k,v in values.items()
                                if k not in ('receipt_sha256','instrument','source_grade','received_at')},
                             received_at=v2.iso(self.cutoff+timedelta(seconds=1)))
        with self.assertRaisesRegex(ValueError, 'REFERENCE_RECEIPT_AFTER_ISSUANCE'):
            paths.reference_snapshot([*generated[:-1],late], len(generated)-1, self.cutoff)
        future = inputs.synthetic_history('RANGE', self.cutoff+paths.HOUR)[-1]
        before,_ = inputs.synthetic_regime(generated,self.cutoff)
        after,_ = inputs.synthetic_regime([*generated,future],self.cutoff)
        self.assertEqual(before,after)

    def test_router_refuses_tampered_vintage(self):
        case = self.cases['UPTREND']
        root = self.root/'UPTREND'
        branches = json.loads((root/'vintages.json').read_bytes())
        vintage = branches['B'][0]
        vintage['distribution']['direction']['UP'] = 0.123
        with v2.ForecastLedger(root/'v2-projections.sqlite') as ledger:
            route = path_router.route(ledger, branches, case['step04'], self.cutoff)
        self.assertEqual(route['decision'], 'WAIT')
        self.assertEqual(route['reason'], 'VINTAGE_HASH_MISMATCH')

    def test_research_bus_and_source_gate_feed_step04(self):
        case = self.cases['UPTREND']
        self.assertEqual(case['step01']['status'], 'READY')
        self.assertEqual(case['step02']['source_type'], 'SYNTHETIC_REPLAY')
        self.assertEqual(case['step02']['count'], inputs.COUNT)
        self.assertEqual(case['step03']['status'], 'DEGRADED')
        self.assertEqual(case['step03']['source_gate_sha256'], case['step04']['math']['step03']['sha256'])
        blocked, visible = inputs.synthetic_regime([], self.cutoff, source_gate={'status': 'BLOCKED'})
        self.assertEqual((blocked['reason'], visible), ('STEP03_EVIDENCE_UNAVAILABLE', []))

    def test_archive_backed_validation_rejects_missing_or_inconsistent_fields(self):
        root = self.root/'UPTREND'
        contents = (root/'vintages.json').read_bytes()
        raw = (root/'synthetic-receipts.jsonl').read_bytes()
        gate = json.loads((root/'source-gate.json').read_bytes())
        case = self.cases['UPTREND']
        source_sha = case['step02']['source_sha256']
        with v2.ForecastLedger(root/'v2-projections.sqlite') as ledger:
            def route(branches, *, source=raw, decision=self.cutoff):
                return path_router.route(ledger, branches, case['step04'], decision, source_raw=source,
                                         trusted_source_sha256=source_sha, source_gate=gate)

            self.assertEqual(route(json.loads(contents), decision=self.cutoff+timedelta(seconds=5))['decision'],
                             'LONG_GRID')
            branches = json.loads(contents)
            del branches['B'][0]['horizon']
            self.assertEqual(route(branches)['reason'], 'MISSING_REQUIRED_FIELD')
            self.assertEqual(route(json.loads(contents), source=raw+b'\n')['reason'], 'INPUT_HASH_MISMATCH')
            branches = json.loads(contents)
            vintage = branches['B'][0]
            vintage['distribution']['price_distribution'] = []
            vintage['vintage_sha256'] = v2.digest({k:v for k,v in vintage.items() if k != 'vintage_sha256'})
            actual = route(branches)
            self.assertEqual((actual['decision'], actual['reason']), ('WAIT', 'PATH_DISTRIBUTION_MISMATCH'))

    def test_timed_funding_and_grid_fill_accounting(self):
        decision = '2026-11-26T12:00:30Z'
        evidence = 'a'*64
        first = dict(at=decision, price=100, role='ISSUANCE_REFERENCE', evidence_sha256=evidence)
        def forecast(at, price, fill_limit=None):
            return dict(at=at, price=price, role='SYNTHETIC_FORECAST', issued_at=decision,
                        evidence_sha256=evidence, **({'fill_limit_contracts': fill_limit} if fill_limit else {}))
        marks = path_equity.timed_path(
            [first, forecast('2026-11-26T14:00:00Z', 89, 1), forecast('2026-11-26T18:00:00Z', 101)], decision)
        self.assertEqual([x['at'] for x in marks if x['funding_tick']], ['2026-11-26T16:00:00.000000Z'])
        result = path_equity._grid_path([(1, 90, 100), (1, 95, 105)], marks, Decimal(2), Decimal(1), Decimal(1))
        fills = [x for x in result['events'] if x['action'] in ('OPEN', 'CLOSE')]
        self.assertEqual([(x['action'], x['level'], x['contracts']) for x in fills], [('OPEN', 1, '1')])
        self.assertTrue(fills[0]['partial'])
        self.assertEqual(result['points'][-1]['open_contracts'], '1')
        self.assertTrue(any(e['action']=='CANCEL_OPEN' for e in result['events']))
        self.assertGreater(result['points'][-1]['funding_reserve'], 0)
        with self.assertRaisesRegex(ValueError, 'FUTURE_OBSERVATION'):
            path_equity.timed_path([first, dict(marks[-1], role='OBSERVATION')], decision)
        with self.assertRaisesRegex(ValueError, 'INVALID_TIMESTAMP'):
            path_equity.timed_path([first, dict(marks[-1], issued_at=marks[-1]['at'])], decision)

    def test_maintenance_breach_selects_exit_when_reduction_is_unsafe(self):
        case = self.cases['HIGH_VOL']
        inventory = model.adapter.SyntheticScenario('SHORT', '1880')
        route = case['step06']
        grid = dict(case['step07'], stress_paths={})
        points = [
            dict(at=v2.iso(self.cutoff), price=1880, role='ISSUANCE_REFERENCE',
                 evidence_sha256=case['step05']['source_receipt_sha256']),
            dict(at='2026-11-27T13:00:00Z', price=1000000, role='SYNTHETIC_FORECAST',
                 issued_at=v2.iso(self.cutoff), evidence_sha256=case['step05']['source_receipt_sha256']),
        ]
        grid['stress_paths']['EXTREME'] = points
        equity = path_equity.evaluate(inventory, grid, route)
        actions = path_actions.compare(inventory, grid, equity, route)
        self.assertEqual(actions['research_action'], 'EXIT_NOW')
        self.assertEqual(actions['exit_rearm'], 'BLOCKED_UNVERIFIED_REARM')

    def test_w6_consumes_the_exact_completed_run(self):
        model_report = model.load(self.root/model.RECEIPT_NAME)
        with HTTPServer(('127.0.0.1',0), app.handler(self.root/'archive',model_receipt=model_report)) as server:
            thread = Thread(target=server.serve_forever,daemon=True)
            thread.start()
            client = HTTPConnection('127.0.0.1',server.server_port,timeout=20)
            try:
                client.request('GET','/api/models')
                response = client.getresponse()
                self.assertEqual(response.status,200)
                self.assertEqual(json.loads(response.read()),self.report)
                client.request('GET','/api/status')
                response = client.getresponse()
                self.assertEqual(json.loads(response.read())['core_models'], model.workbench_summary(self.report))
                client.request('GET','/')
                response = client.getresponse()
                self.assertEqual(response.status, 200)
                self.assertIn(b'NEUTRAL_GRID', response.read())
            finally:
                client.close()
                server.shutdown()
                thread.join()

    def test_rejects_invalid_scenario_before_creating_state(self):
        invalid = self.root/'rejected'
        with self.assertRaisesRegex(ValueError, 'INVALID_OR_DUPLICATE_SCENARIOS'):
            model.run(invalid, ('UPTREND', '../not-a-scenario'))
        self.assertFalse(invalid.exists())


class FeatureStudy(unittest.TestCase):
    def test_feature_snapshot_ignores_future_bars_and_rejects_late_lookback(self):
        bars = inputs.synthetic_history('RANGE', v2.stamp(inputs.SYNTHETIC_AS_OF))
        at = v2.stamp(bars[-2].close_at)+timedelta(seconds=30)
        historical = inputs.feature_snapshot(bars, len(bars)-2, at)
        self.assertEqual(historical, inputs.feature_snapshot(bars[:-1], len(bars)-2, at))
        self.assertEqual(set(historical['families']), set(inputs.FEATURE_FAMILIES))
        self.assertLessEqual(v2.stamp(historical['latest_received_at']), at)
        late = asdict(bars[-30])
        for key in ('receipt_sha256', 'instrument', 'source_grade'):
            late.pop(key)
        late['received_at'] = v2.iso(at+timedelta(seconds=1))
        bars[-30] = paths.Bar.seal(**late)
        with self.assertRaisesRegex(ValueError, 'FEATURE_WINDOW_NOT_VISIBLE'):
            inputs.feature_snapshot(bars, len(bars)-2, at)

    def test_c_uses_same_samples_and_reaches_the_workbench(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)/'features'
            denied = AssertionError('unexpected network use')
            with (patch('socket.getaddrinfo', side_effect=denied),
                  patch('socket.socket.connect', side_effect=denied),
                  patch('socket.socket.sendto', side_effect=denied)):
                report = model.run(root, ('RANGE', 'INVALID'), include_feature_candidate=True)
            self.assertEqual(report['status'], 'COMPLETED_OFFLINE', report['scenarios'])
            case = report['scenarios']['RANGE']
            study = case['feature_study']
            self.assertEqual(case['step05']['branches'], {'A':9,'B':9,'C':9})
            self.assertEqual(case['step06']['decision'], 'NEUTRAL_GRID')
            self.assertEqual(study['status'], 'READY', study)
            archive = json.loads((root/'RANGE'/study['artifact']).read_bytes())
            self.assertEqual(v2.digest(archive), study['body_sha256'])
            horizon = archive['horizons']['20D']
            self.assertEqual(set(horizon['ablation']), set(inputs.FEATURE_FAMILIES))
            self.assertEqual([r['count'] for r in horizon['oos_scores'].values()], [6,6,6])
            self.assertEqual(study['step07']['route_sha256'], v2.digest(study['step06']))
            self.assertEqual(study['step10']['actions_sha256'], v2.digest(study['step09']))
            self.assertEqual(report['scenarios']['INVALID']['feature_study']['step06']['decision'], 'WAIT')

            with HTTPServer(('127.0.0.1', 0), app.handler(root/'archive', model_receipt=report)) as server:
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                client = HTTPConnection('127.0.0.1', server.server_port, timeout=20)
                try:
                    client.request('GET', '/api/status')
                    response = client.getresponse()
                    self.assertEqual(response.status, 200)
                    summary = json.loads(response.read())['core_models']
                    self.assertEqual(summary, model.workbench_summary(report))
                    client.request('GET', '/')
                    response = client.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertIn('多特征离线研究'.encode(), response.read())
                finally:
                    client.close()
                    server.shutdown()
                    thread.join()
