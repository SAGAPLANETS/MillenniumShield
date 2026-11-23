"""Read-only integration of existing W6, Bus, Step04–10 candidates.

No network transport is invoked. Real historical archive and synthetic
account experiments have separate identities and never share features.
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
from ..regime import step04_adapter as regime
from ..regime import aegis_w3_regime as w3
from ..step06 import router
from ..step07 import survival
from ..step08 import optimizer
from ..step09 import sandbox
from ..step10.sentinel import OfflineSentinel, Observation
from ..a6 import grid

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
    return state


def market(state, now):
    summary = json.loads((state/'materialization.json').read_text())
    db_path = state/'research.sqlite'
    if db_path.is_symlink() or sha(db_path) != summary['database_sha256']:
        raise ValueError('RESEARCH_DB_SHA_MISMATCH')
    db = regime.bus.Bus(db_path)
    tracks = []
    with db.read() as rd:
        for inst, period in bridge.TRACKS:
            rows = rd.execute('SELECT * FROM market_bars WHERE instrument=? AND interval=? ORDER BY open_at', (inst,period))
            points = [dict(r) for r in rows]
            last = points[-1]
            track = dict(instrument=inst,period=period,count=len(points),
                         start=points[0]['open_at'],end=last['close_at'],
                         price_basis=last['price_basis'],last_close=last['close'],
                         received_at=last['system_received_at'],first_published_at=last['first_published_at'],
                         source_role='RETROSPECTIVE_ARCHIVE_REPLAY_ONLY',
                         freshness='STALE_ARCHIVE_NOT_LIVE',
                         closes=[p['close'] for p in points],times=[p['close_at'] for p in points])
            raw_ids = sorted({p['raw_id'] for p in points})
            track['receipts'] = []
            for rid in raw_ids:
                raw = dict(rd.execute('SELECT * FROM raw_payloads WHERE id=?',(rid,))[0])
                if hashlib.sha256(raw['body']).hexdigest()!=raw['sha256']:
                    raise ValueError('RAW_BODY_SHA_MISMATCH')
                track['receipts'].append({k:raw[k] for k in ('receipt_key','sha256','source_type','source','system_received_at')})
            # Descriptive statistic only; never bypass Step04's 152-bar gate.
            track['descriptive_vwma24'] = w3.vwma([p['close'] for p in points],[p['volume'] for p in points],24)
            tracks.append(track)
        integrity = rd.execute('PRAGMA integrity_check')[0][0]
        fk = [list(r) for r in rd.execute('PRAGMA foreign_key_check')]
    archive_gate = regime.evaluate(db,summary['asof'],summary['original_receipt_hashes'])
    current_gate = regime.evaluate(db,now,summary['original_receipt_hashes'])
    return dict(status='HISTORICAL_REPLAY_ONLY',tracks=tracks,integrity=integrity,foreign_keys=fk,
                total_bars=sum(t['count'] for t in tracks),archive_regime=archive_gate,
                current_regime=current_gate,original_archive_sha256=summary['input_archive_sha256'],
                original_database_sha256=summary['input_database_sha256'],
                research_database_sha256=summary['database_sha256'],archive_received_asof=summary['asof'])


def unavailable_forecasts(market_result, now):
    """Call frozen admission function, not a replacement prediction model.

    These are dry-run refusals, NOT issued real vintages or numeric forecasts.
    """
    issued = forecast.stamp(now)
    start = issued.replace(minute=0,second=0,microsecond=0)+timedelta(hours=1)
    tracks = market_result['tracks']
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
                upstream_gate='BLOCKED',source_grade='DIRECT_REAL_UNVERIFIED',
                calibration_status='MISSING',mode='RESEARCH_ONLY_RETROACTIVE'))
            result.append(payload)
    return dict(status='ABSTAIN',mode='ADMISSION_DRY_RUN_NOT_ISSUANCE',real_vintage_count=0,rows=result)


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


def snapshot(state,case='SHORT',target='1880'):
    now = forecast.iso(datetime.now(timezone.utc))
    out = dict(schema='AEGIS_OFFLINE_ASSEMBLY_V1',as_of=now,**SAFETY,real_account='NONE',
               live_transport='DISABLED_OFFLINE',windows_native='NOT_RUN',
               modules={},source_manifest_sha256=sha(HERE/'source_manifest.json'))
    try:
        verify_sources()
    except (OSError,ValueError) as exc:
        out['modules']['integrity']=dict(status='BLOCKED',reason=str(exc))
        return out
    try:
        m=market(Path(state),now)
        out['modules']['market']=m
        out['modules']['forecast']=unavailable_forecasts(m,now)
    except (OSError,ValueError,KeyError,sqlite3.Error) as exc:
        out['modules']['market']=dict(status='UNAVAILABLE',reason=str(exc))
        out['modules']['forecast']=dict(status='ABSTAIN',reason='MARKET_INPUT_UNAVAILABLE',real_vintage_count=0)
    out['modules']['real_direction']=dict(status='ABSTAIN',decision='WAIT',reason='NO_ADMITTED_REAL_FORECAST')
    try:
        out['modules']['scenario']=synthetic_chain(case,target)
    except (OSError,ValueError,KeyError,sqlite3.Error,ArithmeticError) as exc:
        out['modules']['scenario']=dict(status='UNAVAILABLE',reason=str(exc))
    out['modules']['sentinel']=sentinel_demo()
    return out
