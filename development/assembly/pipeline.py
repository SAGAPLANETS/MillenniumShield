"""Run the registered offline steps and write one provenance-bound receipt."""
from contextlib import ExitStack
from dataclasses import asdict
from datetime import timedelta
import gzip
import json
import sqlite3
from tempfile import TemporaryDirectory
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from zipfile import ZipFile

from ..s1 import runtime as s1
from ..w6 import evidence_adapter as w6
from ..w8.live import review_trust as w8
from . import adapter
from .architecture import Outcome, RESEARCH_ANCHOR, RunConfig, SAFETY, SCENARIO_EXIT_COSTS, STEPS, Status


forecast = adapter.forecast
bridge = adapter.bridge
bus = bridge.bus
macro = adapter.regime.macro
obs = adapter.obs
ARCHIVE = adapter.HERE / 'inputs' / 'step02-original.zip'
S1_FIXTURES = adapter.ROOT / 'development' / 's1' / 'fixtures'
STEP10B_DRILL_END = forecast.stamp('2026-11-21T08:02:17Z')
RECEIPT_NAME = 'run-receipt.json'


def _write_json(path, value):
    with path.open('x', encoding='utf-8') as out:
        json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')


def _prepare_workbench(root, cutoff):
    """Use the existing W6 readers and the S1 package already pinned by the project."""
    bundle = S1_FIXTURES / 'issue5'
    pins = json.loads((bundle / 'pins.json').read_bytes())
    if set(pins) != {'a6.json', 's1.json', 's1-config.json', 'w8.sqlite'}:
        raise ValueError('WORKBENCH_FIXTURE_SET_MISMATCH')
    package = S1_FIXTURES / 'AEGIS_S1_LOCAL_ONECLICK_20261113.zip'
    if adapter.sha(package) != s1.PACKAGE:
        raise ValueError('S1_PACKAGE_SHA_MISMATCH')
    with ZipFile(package) as archive:
        for name, member in (
            ('s1.json', 'evidence/OFFLINE_DRILL.json'),
            ('s1-config.json', 'runtime/S1_CONFIG.json'),
        ):
            raw = archive.read('S1_E2E_CANDIDATE/' + member)
            if s1.sha(raw) != pins[name]:
                raise ValueError('S1_PACKAGE_FIXTURE_SHA_MISMATCH')

    root.mkdir()
    for name, expected in pins.items():
        direct = bundle / name
        if direct.exists():
            raw = direct.read_bytes()
        else:
            parts = sorted(bundle.glob(name + '.gz.part*'))
            compressed = (b''.join(part.read_bytes() for part in parts) if parts
                          else (bundle / (name + '.gz')).read_bytes())
            raw = gzip.decompress(compressed)
        if w6.sha(raw) != expected:
            raise ValueError('WORKBENCH_FIXTURE_SHA_MISMATCH:' + name)
        with (root / name).open('xb') as out:
            out.write(raw)
    _write_json(root / 'pins.json', pins)
    return w6.snapshot(root, cutoff)


class OfflineRun:
    def __init__(self, state, config, resources):
        self.state = state
        self.config = config
        self.cutoff = forecast.stamp(config.as_of)
        self.resources = resources
        self.history = {}
        self.synthetic = {}
        self.workbench = None
        self.archive_ids = {}

    def ledger(self, name):
        path = self.state / (name + '.sqlite')
        return self.resources.enter_context(forecast.ForecastLedger(path, create=True))

    def bus_contract(self):
        adapter.verify_sources()
        try:
            ZoneInfo(macro.macro.ET_NAME)
        except ZoneInfoNotFoundError as exc:
            raise ValueError('IANA_TIMEZONE_REQUIRED: set PYTHONTZPATH or install local tzdata') from exc
        return Outcome(Status.READY, output=dict(
            schema_version=bus.VERSION, application_id=bus.APP_ID,
            schema_sha256=bus.expected_schema_hash(),
            source_manifest_sha256=adapter.sha(adapter.HERE / 'source_manifest.json'),
        ))

    def materialize(self):
        inspected = bridge.archive.inspect(ARCHIVE)
        anchor = inspected['archive_anchor_utc']
        inputs = dict(archive=ARCHIVE.name, archive_sha256=inspected['zip_sha256'])
        if forecast.stamp(anchor) > self.cutoff:
            return Outcome(Status.BLOCKED, 'ARCHIVE_AFTER_CUTOFF', executed=False, inputs=inputs)
        imported = adapter.prepare_market(self.state)
        self.db = bus.Bus(self.state / 'research.sqlite')
        with self.db.read() as reader:
            schema = reader.execute('PRAGMA user_version')[0][0]
            app_id = reader.execute('PRAGMA application_id')[0][0]
        contract = self.history['01'].output
        if (schema, app_id) != (contract['schema_version'], contract['application_id']):
            raise ValueError('STEP02_BUS_CONTRACT_MISMATCH')
        self.pins = imported['original_receipt_hashes']
        return Outcome(Status.READY, output={key: imported[key] for key in (
            'asof', 'counts', 'total_bars', 'raw_receipts', 'original_receipt_hashes',
            'excluded_unclosed', 'source_role', 'original_source_grade',
            'input_archive_sha256', 'input_database_sha256', 'database_sha256',
        )}, inputs=inputs)

    def external_sources(self):
        report = macro.evaluate(self.db, self.config.as_of, macro.DEFAULT_MODES, self.pins)
        available = sorted(key for key, row in report['sources'].items()
                           if row['status'] == 'AVAILABLE')
        missing = {key: row['reason'] for key, row in report['sources'].items()
                   if row['mode'] != 'DISABLED' and row['status'] != 'AVAILABLE'}
        return Outcome(Status(report['status']),
                       report['reason'] or ('OPTIONAL_SOURCES_UNAVAILABLE' if missing else None),
                       dict(available=available, unavailable=missing, evaluated_as_of=self.config.as_of),
                       report['status'])

    def regime(self):
        self.market = adapter.market(self.state, self.config.as_of)
        result = self.market['current_regime']
        return Outcome(Status(result['gate_status']), result['reason'], dict(
            evaluated_as_of=result['asof_time'], blocked_track=result['blocked_track'],
            feature_sha256=result['feature_sha256'], source_sha256=result['source_sha256'],
            at_archive_anchor=self.market['archive_regime']['gate_status'],
            archive_anchor_reason=self.market['archive_regime']['reason'],
        ), result['gate_status'])

    def forecast_admission(self):
        if not self.history['04'].executed or self.history['04'].status == Status.ERROR:
            return Outcome(Status.ABSTAIN, 'STEP04_EVIDENCE_UNAVAILABLE', executed=False)
        # The legacy workbench also shows the gate at the original archive
        # anchor. Admission here uses the registered cutoff's actual gate.
        market = dict(self.market, active_regime_gate_status=self.history['04'].status.value)
        admission = adapter.unavailable_forecasts(market, self.config.as_of)
        self.archive_ledger = self.ledger('archive-abstentions')
        for row in admission['rows']:
            if row['status'] != 'ABSTAIN' or row['probabilities'] is not None:
                raise ValueError('UNEXPECTED_REAL_FORECAST')
            vintage_id = self.archive_ledger.issue(row)
            sealed = self.archive_ledger.forecast(vintage_id)
            if sealed['status'] != 'ABSTAIN' or sealed['probabilities'] is not None:
                raise ValueError('UNEXPECTED_SEALED_REAL_FORECAST')
            self.archive_ids.setdefault(row['instrument'], []).append(vintage_id)
        return Outcome(Status.ABSTAIN, 'NO_INDEPENDENT_PIT_OR_CALIBRATION', dict(
            admitted_real_vintages=0, sealed_abstentions=self.archive_ids,
            upstream_gate=admission['upstream_step04_gate'],
            reasons=sorted({reason for row in admission['rows'] for reason in row['abstain_reasons']}),
            w8_real_admission=w8.REAL_ADMISSION,
        ), admission['status'])

    def direction(self):
        if self.history['05'].status != Status.ABSTAIN or not self.archive_ids:
            return Outcome(Status.WAIT, 'STEP05_NO_FORECAST_COHORT', executed=False)
        self.archive_routes = {
            instrument: adapter.router.route(self.archive_ledger, ids, self.config.as_of)
            for instrument, ids in self.archive_ids.items()
        }
        if any(route['decision'] != 'WAIT' for route in self.archive_routes.values()):
            raise ValueError('UNEXPECTED_REAL_ROUTE')
        return Outcome(Status.WAIT, 'NO_ADMITTED_REAL_FORECAST', dict(routes=self.archive_routes))

    def survival(self):
        if not self.history['06'].executed or self.history['06'].status != Status.WAIT:
            return Outcome(Status.ABSTAIN, 'STEP06_NO_ROUTE_RESULT', executed=False)
        plans = {instrument: adapter.survival.research(
            self.archive_ledger, self.archive_ids[instrument], route['asof'], {}, [],
        ) for instrument, route in self.archive_routes.items()}
        if any(plan['status'] != 'ABSTAIN' or plan['executable'] for plan in plans.values()):
            raise ValueError('UNEXPECTED_REAL_SURVIVAL_PLAN')
        return Outcome(Status.ABSTAIN, 'STEP06_REAL_ROUTE_WAIT', dict(plans=plans))

    @staticmethod
    def account_unavailable():
        return Outcome(Status.BLOCKED, 'NO_ADMITTED_ACCOUNT_LEDGER', executed=False)

    def observations(self):
        inputs = dict(samples=obs.SAMPLES_PATH.name, samples_file_sha256=obs.SAMPLES_SHA256)
        if adapter.sha(obs.SAMPLES_PATH) != obs.SAMPLES_SHA256:
            raise ValueError('WS_SMOKE_SAMPLES_SHA_MISMATCH')
        samples = json.loads(obs.SAMPLES_PATH.read_bytes())['samples']
        latest = max(forecast.stamp(row['received_at_utc']) for row in samples.values())
        if latest + timedelta(microseconds=1) > self.cutoff:
            return Outcome(Status.BLOCKED, 'OBSERVATION_ARCHIVE_AFTER_CUTOFF', executed=False,
                           inputs=inputs)
        report = obs.prepare_step10b_observations(self.state)
        return Outcome(Status.READY, output=dict(
            archive_received_at=report['archive_received_at'],
            source_role=report['provenance_category'], source_type=report['source_type'],
            source_artifact_zip_sha256=report['source_artifact_zip_sha256'],
            samples_file_sha256=report['samples_file_sha256'], database_sha256=report['database_sha256'],
            frames=len(report['ingested_frames']), live_candidate=report['live_candidate'],
            monitoring='BLIND_NO_LIVE_INPUT',
        ), native_status=report['post_close_health']['state'], inputs=inputs)

    def scenario_forecast(self):
        with TemporaryDirectory(prefix='millenniumshield-workbench-') as temp:
            self.workbench = _prepare_workbench(Path(temp) / 'fixtures', self.cutoff)
        self.scenario = adapter.SyntheticScenario(self.config.case, self.config.target)
        inputs = dict(fixture='examples.json', fixture_sha256=self.scenario.fixture_sha256,
                      case=self.config.case)
        if forecast.stamp(self.scenario.decision_at) > self.cutoff:
            return Outcome(Status.BLOCKED, 'SYNTHETIC_VINTAGES_AFTER_CUTOFF', executed=False,
                           inputs=inputs)
        self.scenario_ledger = self.ledger('synthetic-vintages')
        self.scenario_ids = self.scenario.issue(self.scenario_ledger, cutoff=self.cutoff)
        if any(self.scenario_ledger.forecast(ident)['status'] != 'SYNTHETIC_ESTIMATE_TEST_ONLY'
               for ident in self.scenario_ids):
            return Outcome(Status.ABSTAIN, 'SYNTHETIC_COHORT_NOT_ADMITTED')
        w8_panel = self.workbench['w8']
        return Outcome(Status.READY, output=dict(
            fixture_sha256=self.scenario.fixture_sha256, issued_at=self.scenario.decision_at,
            vintage_ids=self.scenario_ids, w8=dict(
                status=w8_panel['status'], file_sha256=w8_panel.get('file_sha256'),
                horizons=len(w8_panel['horizons']), real_vintages=w8_panel['real_vintage_count'],
            ),
        ), native_status='SYNTHETIC_ESTIMATE_TEST_ONLY', inputs=inputs)

    def scenario_direction(self):
        report = self.scenario.route(self.scenario_ledger, self.scenario_ids)
        if report['decision'] == 'WAIT':
            return Outcome(Status.WAIT, report['reasons'][0], report, report['status'])
        return Outcome(Status.READY, output=report, native_status=report['status'])

    def scenario_survival(self):
        report = self.scenario.range(self.scenario_ledger, self.scenario_ids, cutoff=self.cutoff)
        if report['status'] == 'ABSTAIN':
            return Outcome(Status.ABSTAIN, report['reason'], report, report['status'])
        if report['source_sha256'] != self.synthetic['06'].output['output_sha256']:
            raise ValueError('SYNTHETIC_ROUTE_IDENTITY_MISMATCH')
        return Outcome(Status.READY, output=report, native_status=report['status'])

    def scenario_equity(self):
        as_of = self.scenario.item['ledger']['as_of']
        if forecast.stamp(as_of) > self.cutoff:
            return Outcome(Status.BLOCKED, 'SYNTHETIC_ACCOUNT_AFTER_CUTOFF', executed=False)
        report = self.scenario.equity(cutoff=self.cutoff)
        return Outcome(Status.READY, output=report, native_status=report['status'])

    def scenario_actions(self):
        report = self.scenario.actions()
        equity = self.synthetic['08'].output
        if (report['evidence_sha256'] != equity['evidence_sha256']
                or report['actions']['CONTINUE']['marked_equity'] != equity['marked_equity']):
            raise ValueError('SYNTHETIC_ACTION_EQUITY_MISMATCH')
        return Outcome(Status.READY, output=report, native_status=report['status'])

    def scenario_sentinel(self):
        if adapter.SENTINEL_DEMO_END > self.cutoff:
            return Outcome(Status.BLOCKED, 'SYNTHETIC_SENTINEL_AFTER_CUTOFF', executed=False)
        range_report = self.synthetic['07'].output
        # Replay only after the account and range inputs used by the sentinel
        # were available. Steps 07/09 may be replayed at a later run cutoff.
        last_input = max(
            [forecast.stamp(self.synthetic['08'].output['as_of']), forecast.stamp(range_report['decision_at'])]
            + [forecast.stamp(row['received_at']) for row in self.scenario.item['events']
               if forecast.stamp(row['received_at']) <= self.cutoff]
        )
        if last_input > adapter.SENTINEL_DEMO_START:
            return Outcome(Status.BLOCKED, 'SYNTHETIC_SENTINEL_INPUT_FROM_FUTURE', executed=False)
        instrument = range_report['instrument']
        candidate = range_report['candidate']
        actions = self.synthetic['09'].output
        report = adapter.sentinel_demo(
            bounds={instrument: (str(candidate['lower']), str(candidate['upper']))},
            reference_prices={instrument: str(actions['source_current_mark'])},
        )
        drill_transitions = None
        if self.cutoff >= STEP10B_DRILL_END:
            drill_transitions = len(adapter.prepare_observation_drill(self.state)['transitions'])
        s1_panel = self.workbench['s1']
        return Outcome(Status.READY, output=dict(
            alerts=report['alerts'], health=report['health'], delivery=report['delivery'],
            observation_drill_transitions=drill_transitions,
            s1=dict(status=s1_panel['status'], alerts=len(s1_panel['alerts']),
                    file_sha256=s1_panel.get('file_sha256'), delivery=s1_panel['delivery']),
        ), native_status=report['status'])

    def invoke(self, method):
        try:
            return getattr(self, method)()
        except (OSError, ValueError, sqlite3.Error, ArithmeticError, KeyError, TypeError) as exc:
            return Outcome(Status.ERROR, f'{type(exc).__name__}: {exc}')

    def historical_outcome(self, step):
        if not step.historical:
            return Outcome(Status.NOT_IMPLEMENTED, 'STEP_NOT_IMPLEMENTED', executed=False)
        if step.id != '01' and self.history['01'].status != Status.READY:
            return Outcome(Status.BLOCKED, 'STEP01_INTEGRITY_OR_RUNTIME_ERROR', executed=False)
        # Refusals at Step 04–07 and archived Step 10 remain observable when
        # business admission is blocked. Only their required data can skip them.
        if step.requires_historical_inputs:
            for key in step.dependencies:
                if self.history[key].status not in (Status.READY, Status.DEGRADED):
                    return Outcome(Status.BLOCKED, f'UPSTREAM_STEP_{key}_{self.history[key].status}',
                                   executed=False)
        return self.invoke(step.historical)

    def synthetic_outcome(self, step):
        if self.history['01'].status != Status.READY:
            return Outcome(Status.BLOCKED, 'STEP01_INTEGRITY_OR_RUNTIME_ERROR', executed=False)
        for key in step.synthetic_dependencies:
            if self.synthetic[key].status != Status.READY:
                return Outcome(Status.BLOCKED, f'UPSTREAM_STEP_{key}_{self.synthetic[key].status}',
                               executed=False)
        return self.invoke(step.synthetic)

    def receipt(self):
        steps = []
        for step in STEPS:
            self.history[step.id] = self.historical_outcome(step)
            history = _record(self.history[step.id], 'HISTORICAL_ARCHIVE',
                              self.history, step.dependencies, self.config.as_of)
            synthetic = None
            if step.synthetic:
                self.synthetic[step.id] = self.synthetic_outcome(step)
                synthetic = _record(self.synthetic[step.id], 'SYNTHETIC',
                                    self.synthetic, step.synthetic_dependencies, self.config.as_of)
            steps.append(dict(step=step.id, name=step.name, modules=step.modules,
                              dependencies=step.dependencies, synthetic_dependencies=step.synthetic_dependencies,
                              historical=history, synthetic=synthetic))
        status = 'ERROR' if any(o.status == Status.ERROR for o in
                                (*self.history.values(), *self.synthetic.values())) else 'COMPLETED_OFFLINE'
        not_implemented_steps = sorted(
            step['step'] for step in steps if step['historical']['status'] == Status.NOT_IMPLEMENTED.value
        )
        coverage_status = (
            'ERROR' if status == 'ERROR'
            else ('PARTIAL_OFFLINE' if not_implemented_steps else 'FULL_OFFLINE')
        )
        workbench = self.workbench or w6.snapshot(None, self.cutoff)
        config = dict(asdict(self.config), macro_modes=dict(macro.DEFAULT_MODES),
                      scenario_exit_costs=dict(SCENARIO_EXIT_COSTS))
        return dict(schema='MILLENNIUMSHIELD_OFFLINE_RUN_V1', status=status,
                    coverage_status=coverage_status,
                    not_implemented_steps=not_implemented_steps,
                    implemented_step_count=len(steps) - len(not_implemented_steps),
                    total_step_count=len(steps),
                    **SAFETY,
                    research_anchor=RESEARCH_ANCHOR,
                    config=config, config_sha256=forecast.digest(config),
                    steps=steps, workbench=workbench)


def _record(outcome, source, previous, dependencies, cutoff):
    output = adapter.serial(outcome.output)
    return dict(source=source, status=outcome.status.value, native_status=outcome.native_status,
                executed=outcome.executed, reason=outcome.reason,
                input_summary=dict(as_of=cutoff, sources=outcome.inputs, upstream={
                    key: dict(status=previous[key].status.value,
                              output_sha256=forecast.digest(adapter.serial(previous[key].output)))
                    for key in dependencies
                }),
                output_summary=output, output_sha256=forecast.digest(output))


def run(destination: Path, config: RunConfig | None = None):
    """Run in a new directory and persist the receipt after closing all ledgers."""
    config = config or RunConfig()
    state = adapter._safe_new_root(destination)
    with ExitStack() as resources:
        receipt = adapter.serial(OfflineRun(state, config, resources).receipt())
    receipt['receipt_body_sha256'] = forecast.digest(receipt)
    _write_json(state / RECEIPT_NAME, receipt)
    return receipt
