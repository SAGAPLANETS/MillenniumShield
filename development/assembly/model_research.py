"""Phase02 experiment on the existing offline pipeline and W6 entry point."""
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile

from . import adapter, pipeline, win01_recovery
from .architecture import RunConfig, SAFETY
from ..bus import schema as bus
from ..forecast import feature_study, path_research, step05_offline as v2
from ..regime import research_inputs
from ..step06 import path_router
from ..step07 import path_grid
from ..step08 import path_equity
from ..step09 import path_actions
from ..step10.sentinel import Observation, OfflineSentinel


RECEIPT_NAME = 'model-receipt.json'
SCHEMA = 'MILLENNIUMSHIELD_OFFLINE_MODEL_RESEARCH_V1'
SCENARIOS = research_inputs.SCENARIOS


def _win01(cutoff):
    with win01_recovery.sealed_input() as (database, manifest, _members):
        if v2.stamp(manifest['reception_anchor_utc']) > cutoff:
            return dict(scope='HISTORICAL_WIN01', status='BLOCKED', reason='ARCHIVE_AFTER_CUTOFF')
        audited = win01_recovery.audit_database(database)
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / 'win01.sqlite'
            shutil.copyfile(database, copy)
            gate = adapter.regime.evaluate(adapter.regime.bus.Bus(copy), v2.iso(cutoff),
                                           manifest['approved_receipt_pins'])
            archive = adapter.regime.evaluate(adapter.regime.bus.Bus(copy), manifest['reception_anchor_utc'],
                                              manifest['approved_receipt_pins'])
        return dict(scope='HISTORICAL_WIN01', status=gate['gate_status'], reason=gate['reason'],
                    archive_anchor=manifest['reception_anchor_utc'], at_archive_anchor=archive['reason'],
                    archive_sha256=win01_recovery.ZIP_SHA, database_sha256=audited['database_sha256'],
                    source_role=audited['source_role'], bars=audited['total_closed_bars'],
                    tracks=audited['tracks'], missing_tracks=audited['missing_tracks'],
                    features=gate['features'])


def _sentinel(bars, grid, actions, cutoff):
    symbol = path_research.ASSET
    bounds = {symbol: (str(grid['lower']), str(grid['upper']))} if grid['status'] == 'READY' else None
    engine = OfflineSentinel(bounds=bounds)
    # This evaluation uses the grid at decision time, with the latest received
    # synthetic observation. It does not replay prior observations under new bounds.
    latest = bars[-1]
    engine.ingest(Observation(symbol, 'TRADE', str(latest.close), latest.close_at, latest.received_at,
                              latest.receipt_sha256), decision_at=v2.iso(cutoff))
    return dict(status='READY', scope='SYNTHETIC', health=engine.health(now=v2.iso(cutoff)),
                alerts=engine.checkpoint()['outbox'], actions_sha256=v2.digest(actions), delivery='NOT_SENT')


def _synthetic_bus(state, source, cutoff):
    database = bus.Bus(state / 'synthetic-bus.sqlite')
    database.initialize()
    with database.submit() as writer:
        for bar in source:
            body = v2.encode(asdict(bar)).encode('utf-8')
            raw_id = writer.raw(receipt_key=bar.receipt_sha256, source_type='SYNTHETIC_REPLAY',
                                source='OFFLINE_SYNTHETIC_KLINES', request={'scope': 'SYNTHETIC'},
                                http_status=None, system_received_at=bar.received_at,
                                sha256=bus.digest(body), body=body)
            writer.append('market_bars', record_key=bar.open_at, revision=1, raw_id=raw_id,
                          event_time=bar.close_at, first_published_at=bar.close_at,
                          system_received_at=bar.received_at, exchange='SYNTHETIC',
                          instrument=bar.instrument, interval='1H', price_basis='TRADE', closed=1,
                          open_at=bar.open_at, close_at=bar.close_at, open=str(bar.open),
                          high=str(bar.high), low=str(bar.low), close=str(bar.close), volume=str(bar.volume))
    with database.read() as reader:
        rows = reader.execute(
            """SELECT r.body, r.sha256 FROM market_bars m JOIN raw_payloads r ON r.id = m.raw_id
               WHERE m.source_type = 'SYNTHETIC_REPLAY' AND r.source_type = 'SYNTHETIC_REPLAY'
                     AND m.closed = 1 AND m.system_received_at <= ? AND m.close_at <= ?
               ORDER BY m.close_at""",
            (bus.stamp(v2.iso(cutoff)),) * 2,
        )
    v2.require(all(bus.digest(row['body']) == row['sha256'] for row in rows), 'SYNTHETIC_BUS_RECEIPT_MISMATCH')
    bars = [path_research.Bar(**json.loads(row['body'])) for row in rows]
    gate = pipeline.macro.evaluate(database, v2.iso(cutoff), pipeline.macro.DEFAULT_MODES, {})
    return bars, gate


def _downstream(route, vintages, visible, cutoff):
    policy = path_equity.POLICY
    grid = path_grid.plan(route, vintages, policy['fee'], policy['slippage'])
    if 'stress_paths' not in grid:
        actions = dict(status='BLOCKED', reason='NO_ADMITTED_EQUITY_PATHS', executable=False)
        return dict(step07=grid, step08=dict(status='BLOCKED', reason='NO_ADMITTED_PRICE_PATHS'),
                    step09=actions, step10=_sentinel(visible, grid, actions, cutoff))
    inventory = adapter.SyntheticScenario('SHORT', '1880')
    equity = path_equity.evaluate(inventory, grid, route)
    actions = path_actions.compare(inventory, grid, equity, route)
    return dict(step07=grid, step08=equity, step09=actions, step10=_sentinel(visible, grid, actions, cutoff))


def run_scenario(scenario, state, cutoff, *, seed=7105, include_feature_candidate=False):
    """Publish hash-linked artifacts for one synthetic research scenario."""
    state.mkdir()
    source = research_inputs.synthetic_history(scenario, cutoff, seed=seed)
    source, source_gate = _synthetic_bus(state, source, cutoff)
    pipeline._write_json(state / 'source-gate.json', source_gate)
    source_path = state / 'synthetic-receipts.jsonl'
    raw = ''.join(v2.encode(asdict(bar)) + '\n' for bar in source).encode('utf-8')
    source_sha256 = hashlib.sha256(raw).hexdigest()
    with source_path.open('xb') as out:
        out.write(raw)
    regime, visible = research_inputs.synthetic_regime(source, cutoff, source_gate=source_gate)
    result = dict(scenario=scenario, seed=seed, scope='SYNTHETIC', input_file=source_path.name,
                  input_file_sha256=source_sha256,
                  step01=dict(status='READY', scope='SYNTHETIC', schema_version=bus.VERSION,
                              schema_sha256=bus.expected_schema_hash()),
                  step02=dict(status='READY', scope='SYNTHETIC', source_type='SYNTHETIC_REPLAY',
                              count=len(source), source_sha256=source_sha256),
                  step03=dict(status=source_gate['status'], scope='SYNTHETIC', source_gate_sha256=v2.digest(source_gate),
                              reason=source_gate.get('reason'), features=source_gate['features']),
                  step04=regime)
    if regime['status'] != 'READY':
        route = path_router.route(None, {}, regime, cutoff, trusted_source_sha256=source_sha256,
                                 input_run_id=state.parent.name)
        if include_feature_candidate:
            result['feature_study'] = dict(status='BLOCKED', reason=regime['reason'], step06=route)
        return dict(result, step05=dict(status='ABSTAIN', reason=regime['reason'], vintages=0),
                    step06=route, step07=path_grid.plan(route, [], 0, 0),
                    step08=dict(status='BLOCKED', reason='NO_ADMITTED_PRICE_PATHS'),
                    step09=dict(status='BLOCKED', reason='NO_ADMITTED_EQUITY_PATHS', executable=False),
                    step10=dict(status='BLOCKED', reason='NO_ADMITTED_OBSERVATION', delivery='NOT_SENT'))

    bundle_path = state / 'vintages.json'
    sample_path = state / 'cohorts.json'
    study_sha256 = None
    with v2.ForecastLedger(state / 'v2-projections.sqlite', create=True) as ledger:
        vintages, cohorts = path_research.issue(ledger, visible, cutoff, regime, regime['input_sha256'])
        if include_feature_candidate:
            vintages['C'], study = feature_study.run(ledger, visible, cutoff, regime, vintages, cohorts)
            study_path = state / 'feature-study.json'
            pipeline._write_json(study_path, study)
            study_sha256 = v2.digest(json.loads(study_path.read_bytes()))
        pipeline._write_json(sample_path, cohorts)
        pipeline._write_json(bundle_path, vintages)
        saved = json.loads(bundle_path.read_bytes())
        chosen = saved['B']
        route = path_router.route(ledger, saved, regime, cutoff, source_raw=source_path.read_bytes(),
                                 trusted_source_sha256=source_sha256, source_gate=source_gate,
                                 input_run_id=state.parent.name, include_feature_candidate=include_feature_candidate,
                                 study_sha256=study_sha256)
        candidate_route = route.pop('feature_candidate', None)
    step05 = dict(status='READY', scope='SYNTHETIC', branches={k:len(v) for k,v in saved.items()},
                  artifact=bundle_path.name, artifact_sha256=adapter.sha(bundle_path),
                  cohort_artifact=sample_path.name, cohort_artifact_sha256=adapter.sha(sample_path),
                  source_receipt_sha256=chosen[0]['reference']['receipt_sha256'],
                  forecasts={v['horizon']:dict(direction=v['distribution']['direction'],
                                                price_quantiles=v['distribution']['price_quantiles'],
                                                first_touch=v['distribution']['first_touch'],
                                                oos=v['oos'], vintage_sha256=v['vintage_sha256']) for v in chosen})
    result.update(step05=step05, step06=route, **_downstream(route, chosen, visible, cutoff))
    if include_feature_candidate:
        research = dict(status='READY' if candidate_route is not None else 'BLOCKED',
                        reason=None if candidate_route is not None else route['reason'],
                        artifact=study_path.name, artifact_sha256=adapter.sha(study_path),
                        body_sha256=study_sha256,
                        snapshot_sha256=study['current_snapshot_sha256'],
                        oos_24h=study['horizons']['24H']['oos_scores'],
                        step06=candidate_route if candidate_route is not None else route)
        if candidate_route is not None:
            candidate = saved['C']
            research['forecast_24h'] = next(row['distribution']['direction'] for row in candidate
                                            if row['horizon'] == '24H')
            research.update(_downstream(candidate_route, candidate, visible, cutoff))
        result['feature_study'] = research
    return result


def run(destination, scenarios=SCENARIOS, *, include_feature_candidate=False):
    scenarios = tuple(scenarios)
    v2.require(bool(scenarios) and all(name in SCENARIOS for name in scenarios)
               and len(set(scenarios))==len(scenarios), 'INVALID_OR_DUPLICATE_SCENARIOS')
    config = RunConfig(as_of=research_inputs.SYNTHETIC_AS_OF)
    cutoff = v2.stamp(config.as_of)
    adapter.verify_sources()
    state = adapter._safe_new_root(destination)
    base = pipeline.run(state / 'archive', config)
    historical = {row['step']:row['historical'] for row in base['steps']}
    errors = (ValueError, KeyError, TypeError, OSError, sqlite3.Error, ArithmeticError)
    try:
        win01 = _win01(cutoff)
    except errors as exc:
        win01 = dict(scope='HISTORICAL_WIN01', status='ERROR', reason=f'{type(exc).__name__}: {exc}')
    cases = {}
    for name in scenarios:
        try:
            cases[name] = run_scenario(name, state / name, cutoff, include_feature_candidate=include_feature_candidate)
        except errors as exc:
            cases[name] = dict(scenario=name, scope='SYNTHETIC', status='ERROR',
                               reason=f'{type(exc).__name__}: {exc}')
    status = ('ERROR' if win01['status']=='ERROR' or any(c.get('status')=='ERROR' for c in cases.values())
              else base['status'])
    result = dict(schema=SCHEMA, status=status, **SAFETY,
                  as_of=config.as_of, archive_receipt_sha256=base['receipt_body_sha256'],
                  archive_594=historical, win01=win01, scenarios=cases,
                  step11='NOT_IMPLEMENTED', step12='NOT_IMPLEMENTED')
    result['receipt_body_sha256'] = v2.digest(result)
    pipeline._write_json(state / RECEIPT_NAME, result)
    return result


def load(path):
    report = json.loads(Path(path).read_bytes())
    v2.require(isinstance(report, dict), 'MODEL_RECEIPT_INVALID')
    supplied = report.pop('receipt_body_sha256', None)
    v2.require(report.get('schema') == SCHEMA and supplied == v2.digest(report)
               and all(type(report.get(k)) is type(value) and report[k] == value
                       for k,value in SAFETY.items()), 'MODEL_RECEIPT_INVALID')
    report['receipt_body_sha256'] = supplied
    return report


def workbench_summary(report):
    rows = []
    for name, case in report['scenarios'].items():
        if case.get('status') == 'ERROR':
            rows.append(dict(scenario=name, state='ERROR', reason=case['reason']))
            continue
        forecast = case['step05'].get('forecasts', {}).get('24H', {})
        optimum = case['step08'].get('optimal_grid') or {}
        row = dict(
            scenario=name, state=case['step04']['status'], route=case['step06']['decision'],
            forecast_24h=forecast.get('direction'), vintage_sha256=forecast.get('vintage_sha256'),
            lower=case['step07'].get('lower'), upper=case['step07'].get('upper'),
            grid_count=optimum.get('grid_count'), spacing=optimum.get('spacing'),
            worst_net_equity=case['step09'].get('worst_net_equity', {}).get('CONTINUE'),
            action=case['step09'].get('research_action'), reason=case['step06']['reason'],
        )
        if study := case.get('feature_study'):
            row['feature_study'] = dict(status=study['status'], reason=study.get('reason'),
                                        route=study['step06']['decision'], forecast_24h=study.get('forecast_24h'),
                                        action=study.get('step09', {}).get('research_action'),
                                        artifact_sha256=study.get('artifact_sha256'))
        rows.append(row)
    return dict(scope='SYNTHETIC', receipt_sha256=report['receipt_body_sha256'], scenarios=rows)
