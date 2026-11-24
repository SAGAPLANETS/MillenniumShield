"""Read-only integration of existing W6, Bus, Step04–10 candidates.

No network transport is invoked. Real historical archive, Step 10-B Trade/Mark
market observations, and synthetic account experiments have separate identities
and never share features.
"""
import hashlib
import json
import sqlite3
import tempfile
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path

from ..forecast import step05_offline as forecast
from ..forecast import step05_phase5_bridge as bridge
from ..forecast import external_event_quantifier as ext_event
from ..regime import step04_adapter as regime
from ..regime import aegis_w3_regime as w3
from ..regime import capital_flow_detector as cap_flow
from ..step06 import router
from ..step07 import survival
from ..step08 import optimizer
from ..step09 import sandbox
from ..step10.sentinel import OfflineSentinel, Observation
from ..a6 import grid
from . import historical_regime as hist
from . import market_observation as obs

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SAFETY = dict(PIT_VALID=0, REAL_ACCOUNT_VALIDATED='NO',
              PREDICTIVE_EDGE='INSUFFICIENT_EVIDENCE',
              FORMAL_TRADE_PERMISSION='DENY', AUTO_TRADE='PROHIBITED',
              STEP05_REAL_FORECAST='ABSTAIN', ACTUAL_LIQUIDATION_PRICE='UNAVAILABLE')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def serial(value):
    return json.loads(json.dumps(value, default=lambda x: str(x) if isinstance(x, Decimal) else vars(x),
                                 ensure_ascii=False, allow_nan=False))


def verify_sources():
    manifest = json.loads((HERE/'source_manifest.json').read_text())
    for name, item in manifest['files'].items():
        path = ROOT/name
        if path.is_symlink() or not path.is_file() or sha(path) != item['sha256']:
            raise ValueError('SOURCE_SHA_MISMATCH:'+name)
    return manifest


def _safe_new_root(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('STATE_SYMLINK_FORBIDDEN')
    if path.exists():
        raise ValueError('STATE_ALREADY_EXISTS_USE_NEW_DIRECTORY')
    path.mkdir(parents=True)
    return path


def prepare(path):
    """One new local research instance. Never write the evidence archive."""
    verify_sources()
    state = _safe_new_root(path)
    summary = bridge.materialize(HERE/'inputs/step02-original.zip', state/'research.sqlite')
    (state/'materialization.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    obs.prepare_step10b_observations(state)
    drill = obs.run_synthetic_step10b_drill(state)
    (state/'synthetic_step10b_drill.json').write_text(
        json.dumps(dict(transitions=drill['transitions']),ensure_ascii=False,indent=2)+'\n')
    return state


def market(state, now, *, external_step02_db=None, external_asof=None):
    return hist.evaluate_step02_to_step04(
        Path(state), now, external_step02_db=external_step02_db, external_asof=external_asof)


def unavailable_forecasts(market_result, now):
    """Call frozen admission function, not a replacement prediction model.

    These are dry-run refusals, NOT issued real vintages or numeric forecasts.
    Frozen step05_offline.issue_payload() accepts upstream_gate in ('READY','BLOCKED','BLIND');
    any non-READY Step04 state (including 'DEGRADED' when macro is unpopulated) maps to 'BLOCKED'
    for Step05 admission, and calibration_status='MISSING' ensures deterministic ABSTAIN.
    """
    issued = forecast.stamp(now)
    start = issued.replace(minute=0,second=0,microsecond=0)+timedelta(hours=1)
    tracks = market_result['tracks']
    raw_step04_gate = market_result.get('active_regime_gate_status', 'BLOCKED')
    step05_upstream_gate = 'READY' if raw_step04_gate == 'READY' else 'BLOCKED'
    result = []
    for inst in regime.crypto.ASSETS:
        t = next(t for t in tracks if t['instrument']==inst and t['period']=='1H')
        for h, width in forecast.HORIZONS.items():
            payload = forecast.issue_payload(dict(instrument=inst,horizon=h,issued_at=now,
                target_start=forecast.iso(start),target_end=forecast.iso(start+width),
                reference_price=float(t['last_close']),reference_price_basis='TRADE',
                model_version='NO_ADMITTED_PREDICTIVE_MODEL',up_pct=.02,down_pct=.02,
                feature_asof=t['end'],source_received_at=t['received_at'],
                source_receipt_sha256=t['receipts'][0]['sha256'],
                model_sha256=sha(ROOT/'development/regime/aegis_w3_regime.py'),
                upstream_gate=step05_upstream_gate,source_grade='DIRECT_REAL_UNVERIFIED',
                calibration_status='MISSING',mode='RESEARCH_ONLY_RETROACTIVE'))
            result.append(payload)
    return dict(status='ABSTAIN',mode='ADMISSION_DRY_RUN_NOT_ISSUANCE',real_vintage_count=0,
                upstream_step04_gate=raw_step04_gate,step05_mapped_upstream_gate=step05_upstream_gate,rows=result)


def synthetic_chain(case, target):
    examples = json.loads((HERE/'inputs/examples.json').read_text())
    if case not in examples['cases']:
        raise ValueError('UNKNOWN_SYNTHETIC_CASE')
    mark = optimizer.dec(target,'target',positive=True)
    if mark>100000:
        raise ValueError('TARGET_OUTSIDE_DEMO_LIMIT')
    item = examples['cases'][case]
    with tempfile.TemporaryDirectory(prefix='aegis-synthetic-') as tmp:
        ledger = forecast.ForecastLedger(Path(tmp)/'demo.sqlite',create=True)
        try:
            ids = [ledger.issue(s) for s in item['forecast_specs']]
            decision_at = item['forecast_specs'][0]['issued_at']
            direction = router.route(ledger,ids,decision_at,allow_synthetic=True)
            ranges = survival.research(ledger,ids,decision_at,item['range_policy'],item['events'],allow_synthetic=True)
            forecasts = [ledger.forecast(i) for i in ids]
        finally:
            ledger.close()
    raw = grid.encoded(item['ledger'])
    args = dict(ledger_raw=raw,ledger_sha256=grid.sha(raw),contract_spec=item['contract_spec'])
    equity = optimizer.evaluate_net_equity(**args,stress_mark=str(mark),exit_fee_rate='0.0005',exit_slippage_rate='0.001')
    actions = sandbox.simulate_five_actions(**args,target_mark=str(mark),exit_fee_rate='0.0005',exit_slippage_rate='0.001')
    original = grid.calculate(raw,grid.sha(raw))
    return serial(dict(status='SYNTHETIC_TEST_ONLY',case=case,target_mark=str(mark),
        real_account='NONE',input_sha256=grid.sha(raw),vintage_ids=ids,forecasts=forecasts,
        direction=direction,range=ranges,equity=equity,five_actions=actions,
        a6_last_row=original['rows'][-1],execution_assumption='NO_INTRABAR_FILL_EVIDENCE',
        warning='SCENARIO_ONLY; NOT_A_TRADE_RECOMMENDATION; FUTURE_FUNDING_UNKNOWN'))


def sentinel_demo():
    engine = OfflineSentinel()
    anchor = datetime(2026,11,21,tzinfo=timezone.utc)
    for i in range(17):
        at = forecast.iso(anchor+timedelta(minutes=i))
        for inst in regime.crypto.ASSETS:
            for channel in ('TRADE','MARK'):
                price = '97' if i==16 else '100'
                engine.ingest(Observation(inst,channel,price,at,at,f'demo:{i}:{inst}:{channel}'),decision_at=at)
    checkpoint = engine.checkpoint()
    return dict(status='SYNTHETIC_REPLAY_NOT_LIVE',alerts=checkpoint['outbox'],
                health=engine.health(now=at),delivery='NOT_SENT',remote_notification='DISABLED',
                real_monitoring='NOT_RUNNING',real_health='BLIND_NO_LIVE_INPUT')


def snapshot(state,case='SHORT',target='1880',*,as_of=None,active_session=None,external_step10b_db=None,
             external_step02_db=None,external_step02_asof=None,
             capital_flow_enabled=True,capital_flow_payload=None,
             external_event_enabled=True,external_event_payload=None):
    now = forecast.iso(datetime.now(timezone.utc)) if as_of is None else forecast.iso(forecast.stamp(as_of))
    out = dict(schema='AEGIS_OFFLINE_ASSEMBLY_V1',as_of=now,**SAFETY,real_account='NONE',
               live_transport='DISABLED_OFFLINE',windows_native='NOT_RUN',
               modules={},source_manifest_sha256=sha(HERE/'source_manifest.json'))
    try:
        verify_sources()
    except (OSError,ValueError) as exc:
        out['modules']['integrity']=dict(status='BLOCKED',reason=str(exc))
        return out
    try:
        m=market(Path(state),now,external_step02_db=external_step02_db,external_asof=external_step02_asof)
        out['modules']['market']=m
        out['modules']['forecast']=unavailable_forecasts(m,now)
    except (OSError,ValueError,KeyError,sqlite3.Error) as exc:
        out['modules']['market']=dict(status='UNAVAILABLE',reason=str(exc))
        out['modules']['forecast']=dict(status='ABSTAIN',reason='MARKET_INPUT_UNAVAILABLE',real_vintage_count=0)
    try:
        out['modules']['market_observation']=obs.read_observation_state(
            Path(state),now,active_session=active_session,external_step10b_db=external_step10b_db)
    except (OSError,ValueError,KeyError,sqlite3.Error) as exc:
        out['modules']['market_observation']=dict(status='UNAVAILABLE',reason=str(exc))
    out['modules']['real_direction']=dict(status='ABSTAIN',decision='WAIT',reason='NO_ADMITTED_REAL_FORECAST')
    out['modules']['capital_flow_detector']=cap_flow.evaluate_internal_capital_flow(
        capital_flow_payload if capital_flow_payload is not None else dict(
            instrument='BTC-USDT-SWAP',
            asof_utc=now,
            window_seconds=3600,
            source_type='REAL_OBSERVED_UNVERIFIED',
        ),
        enabled=capital_flow_enabled,
    )
    out['modules']['external_event_quantifier']=ext_event.quantify_external_event_incremental_impact(
        external_event_payload if external_event_payload is not None else dict(
            instrument='BTC-USDT-SWAP',
            source_type='REAL_OBSERVED_UNVERIFIED',
        ),
        enabled=external_event_enabled,
    )
    out['modules']['joint_research_synthesis']=dict(
        synthesis=ext_event.synthesize_internal_and_external_research(
            step04_regime_result=out['modules'].get('market',{}).get('archive_regime'),
            capital_flow_result=out['modules']['capital_flow_detector'],
            external_event_result=out['modules']['external_event_quantifier'],
        ),
        ownership_and_maturity_matrix=ext_event.get_twelve_step_ownership_and_maturity_matrix(),
    )
    try:
        out['modules']['scenario']=synthetic_chain(case,target)
    except (OSError,ValueError,KeyError,sqlite3.Error,ArithmeticError) as exc:
        out['modules']['scenario']=dict(status='UNAVAILABLE',reason=str(exc))
    out['modules']['sentinel']=sentinel_demo()
    return out
