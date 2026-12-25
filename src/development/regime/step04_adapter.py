"""Step 04 offline adapter; no collector execution or trading surface.

Run the isolated tests from the repository root:
    python -m unittest -v development.regime.test_step04_regime

Research availability is bounded by receipt time, not certified PIT.
"""
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import asdict
from datetime import datetime, timedelta
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
import statistics
import sys
from urllib.parse import parse_qs, urlsplit

from . import aegis_w3_regime as w3

# Frozen collectors themselves use top-level imports. Only pure readers/decoders
# are used below; no collector, scheduler or transport is instantiated.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'collectors'))
import causal_receipts as causal
import crypto_collector as crypto
import crypto_warmup as warmup
import step03_consumer_gate as macro
from crypto_collector import bus

WINDOW = 152
PERIODS = ('1H', '4H', '1D')
W3_SHA = '0459a8f375924cea581d5b6a72f5e15b0b521c216a3cd2e65b3ddaa2fffaaf43'
MODE = 'RESEARCH_ONLY_RETROACTIVE'
GRADE = 'RESEARCH_IMPORT_UNVERIFIED'
POLICY = 'STEP04_RESEARCH_V1'
SOURCE_TYPES = {crypto.REAL, GRADE}
APP_ID = 0x53303452
SAFETY = dict(PIT_VALID=0, pit_status='UNVERIFIED', REAL_ACCOUNT_VALIDATED='NO',
              PREDICTIVE_EDGE='INSUFFICIENT_EVIDENCE', FORMAL_TRADE_PERMISSION='DENY',
              AUTO_TRADE='PROHIBITED')


class Blocked(ValueError):
    pass


def need(ok, reason):
    if not ok:
        raise Blocked(reason)


def _json(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _sha(obj):
    return sha256(_json(obj).encode('utf-8')).hexdigest()


def _request_cursor(request, inst, period):
    need(request.get('host') == crypto.HOST and request.get('method') == 'GET'
         and request.get('kind') == 'BARS' and 'error' in request and request['error'] is None
         and request.get('bounded_body_complete', True) is True,
         'BLOCKED_REQUEST_CONTRACT')
    path = request.get('path', '')
    query = parse_qs(urlsplit(path).query, strict_parsing=True)
    after = query.get('after', [None])[0]
    need(after is None or re.fullmatch(r'[0-9]{13}', after), 'BLOCKED_REQUEST_CURSOR')
    cursor = int(after) if after is not None else None
    role = request.get('ingest_role', 'DIRECT')
    need(role in ('DIRECT', 'HISTORICAL_IMPORT'), 'BLOCKED_REQUEST_ROLE')
    historical = role == 'HISTORICAL_IMPORT'
    expected = (warmup.target if historical else crypto.request_path)('BARS', inst, period, cursor)
    need(path == expected, 'BLOCKED_REQUEST_SCOPE')
    if not historical:
        need(request.get('bounded_body_complete') is True, 'BLOCKED_INCOMPLETE_RECEIPT')
    return historical, cursor


def _approved_bars_page(row, pins, inst, period, cache):
    need(row['raw_type'] in SOURCE_TYPES and row['source'] == 'OKX'
         and row['http_status'] == 200, 'BLOCKED_SOURCE_IDENTITY')
    # Same frozen receipt verification as as_known(), inside the Bus.read
    # snapshot and applied only to scoped rows. BARS is never DIRECT_RECEIPT.
    key = row['raw_id']
    if key not in cache:
        need(isinstance(row['body'], bytes) and 0 < len(row['body']) <= crypto.CAP,
             'BLOCKED_RAW_BODY')
        receipt = causal._receipt(row, pins)
        need(receipt is not None, 'BLOCKED_MISSING_APPROVED_RECEIPT')
        request, _, received = receipt
        historical, cursor = _request_cursor(request, inst, period)
        need(row['raw_type'] != GRADE or historical, 'BLOCKED_RESEARCH_ROLE_MISMATCH')
        decoder = warmup.decode if historical else crypto.decode
        parsed, _ = decoder(row['body'], 'BARS', inst, period, received, cursor)
        # The frozen normalizers retain only confirm='1'. Explicitly reject
        # duplicates in these raw pages rather than accepting decoder dedup.
        raw = json.loads(row['body'], object_pairs_hook=crypto.unique_pairs,
                         parse_constant=lambda _: (_ for _ in ()).throw(ValueError('NONFINITE')))
        seen = set()
        for entry in raw['data']:
            need(entry[0] not in seen, 'BLOCKED_DUPLICATE_RAW_OPEN')
            seen.add(entry[0])
        cache[key] = {fields['open_at']: (event, fields) for _, event, fields in parsed}
    return cache[key]


def _verify_row(row, pins, inst, period, cache):
    page = _approved_bars_page(row, pins, inst, period, cache)
    need(row['system_received_at'] == row['receipt_time'] and row['source_type'] == row['raw_type']
         and (row['first_published_at'] is None
              or bus.stamp(row['first_published_at']) <= row['receipt_time']),
         'BLOCKED_RECEIPT_CLOCK')
    found = page.get(row['open_at'])
    need(found is not None, 'BLOCKED_RAW_CONFIRM_OR_ROW_MISSING')
    event, fields = found
    need(row['event_time'] == event and all(row[k] == v for k, v in fields.items()),
         'BLOCKED_RAW_NORMALIZED_MISMATCH')


def _check_causal_row(reader, raw_id, record_key, at):
    rows = reader.execute(
        'SELECT qualification_status, effective_available_at FROM causal_time_records WHERE raw_id=? AND record_key=?',
        (raw_id, record_key),
    )
    if not rows:
        return
    rec = rows[0]
    need(rec['qualification_status'] == 'QUALIFIED', 'BLOCKED_CAUSAL_QUARANTINED:' + rec['qualification_status'])
    need(rec['effective_available_at'] <= at, 'BLOCKED_CAUSAL_EFFECTIVE_AVAILABLE_AFTER_CUTOFF')


def _series(reader, inst, period, at, decision, pins):
    scope = inst + '|BARS|' + period
    # Select the latest visible heartbeat before authenticating it. Filtering
    # out invalid receipts in SQL would turn a bad latest state into fallback.
    hb = reader.execute("""SELECT d.*,r.receipt_key,r.sha256,r.body,r.request_json,r.http_status,
               r.system_received_at AS receipt_time,r.source_type AS raw_type,r.source
        FROM track_heartbeats d LEFT JOIN raw_payloads r ON r.id=d.raw_id
        WHERE d.track=? AND d.system_received_at<=?
        ORDER BY d.system_received_at DESC,d.revision DESC,d.id DESC LIMIT 1""",
                        (scope, at))
    heartbeat = hb[0] if hb else None
    cache = {}
    if heartbeat is not None:
        need(heartbeat['record_key'] == scope, 'BLOCKED_BAR_HEARTBEAT_SCOPE')
        try:
            # Research imports can supply bars, never collector health.
            need(heartbeat['raw_type'] == crypto.REAL, 'HEARTBEAT_REQUIRES_REAL_SOURCE')
            request = json.loads(heartbeat['request_json'])
            need(request.get('ingest_role', 'DIRECT') == 'DIRECT',
                 'HISTORICAL_IMPORT_IS_NOT_HEALTH_EVIDENCE')
            page = _approved_bars_page(heartbeat, pins, inst, period, cache)
            need(page, 'BLOCKED_HEARTBEAT_NO_CLOSED_BARS')
            need(heartbeat['event_time'] == heartbeat['receipt_time'],
                 'BLOCKED_HEARTBEAT_CLOCK')
        except (ValueError, TypeError, KeyError, IndexError, AttributeError,
                ArithmeticError, RecursionError) as exc:
            raise Blocked('BLOCKED_BAR_HEARTBEAT_EVIDENCE') from exc
        need(bus.freshness(heartbeat, at) == 'FRESH', 'BLOCKED_BAR_TRACK_HEALTH')
        _check_causal_row(reader, heartbeat['raw_id'], heartbeat['record_key'], at)
    # A backfill may have no collector heartbeat. Its observation freshness
    # still has to satisfy this explicit bar-clock contract.
    width = crypto.WIDTH[period]
    end = crypto.boundary(decision, period)
    first = crypto.iso(crypto.when(end - (WINDOW + 2) * width))
    last = crypto.iso(crypto.when(end - width))
    rows = reader.execute("""SELECT b.*,r.receipt_key,r.sha256,r.body,r.request_json,r.http_status,
               r.system_received_at AS receipt_time,r.source_type AS raw_type,r.source
        FROM market_bars b LEFT JOIN raw_payloads r ON b.raw_id=r.id
        WHERE b.exchange='OKX' AND b.instrument=? AND b.interval=? AND b.price_basis='TRADE'
          AND b.open_at BETWEEN ? AND ? AND b.system_received_at<=?
          AND (r.system_received_at<=? OR r.id IS NULL)
        ORDER BY b.open_at,b.revision""", (inst, period, first, last, at, at))
    need(rows, 'BLOCKED_BAR_SOURCE_MISSING')
    groups = defaultdict(list)
    for row in rows:
        groups[row['open_at']].append(row)
    opens = sorted(groups)
    latest = datetime.fromisoformat(opens[-1]) + timedelta(seconds=width)
    need(0 <= (decision - latest).total_seconds() <= 2 * width + 180, 'BLOCKED_BAR_TTL')
    need(len(opens) >= WINDOW, 'BLOCKED_BAR_GAP_DETECTED')
    opens = opens[-WINDOW:]
    result = []
    heartbeat_success_verified = False
    previous = None
    for point in opens:
        start = datetime.fromisoformat(point)
        secs = crypto.boundary(start, period)
        need(crypto.iso(crypto.when(secs)) == point, 'BLOCKED_BAR_ALIGNMENT')
        need(previous is None or secs - previous == width, 'BLOCKED_BAR_GAP_DETECTED')
        previous = secs
        close = crypto.iso(crypto.when(secs + width))
        revisions = groups[point]
        prior = None
        for index, row in enumerate(revisions, 1):
            need(row['revision'] == index and (prior is None or
                 (prior['record_key'] == row['record_key']
                  and prior['system_received_at'] <= row['system_received_at']
                  and prior['source_type'] == row['source_type'])),
                 'BLOCKED_BAR_REVISION')
            need(row['closed'] == 1 and close == row['close_at'] and close <= row['event_time'] <= at
                 and row['event_time'] <= row['system_received_at'], 'BLOCKED_BAR_NOT_CLOSED_OR_FUTURE')
            _check_causal_row(reader, row['raw_id'], row['record_key'], at)
            _verify_row(row, pins, inst, period, cache)
            if (heartbeat is not None and row['event_time'] == heartbeat['last_success_at']
                    and row['system_received_at'] <= heartbeat['receipt_time']):
                heartbeat_success_verified = True
            prior = row
        result.append({k: prior[k] for k in ('exchange','instrument','interval','price_basis',
                       'open_at','close_at','event_time','system_received_at','first_published_at',
                       'open','high','low','close','volume','record_key','revision',
                       'receipt_key','sha256','source_type')})
    if heartbeat is not None:
        # The collector attaches the final page of a paginated scan to its
        # heartbeat; last_success_at can name a bar from an earlier page.
        need(heartbeat_success_verified, 'BLOCKED_BAR_HEARTBEAT_LAST_SUCCESS')
    return result


def down_share(rows, window):
    """Contract-volume down bars and downside log return energy, separately."""
    need(type(window) is int and window > 0, 'INVALID_DOWN_SHARE_WINDOW')
    if len(rows) < window + 1:
        return {k: dict(value=None, status='UNAVAILABLE', reason='WARMUP')
                for k in ('volume', 'semivariance')}
    tail = rows[-window:]
    volumes = [w3.finite(r['volume'], nonnegative=True) for r in tail]
    total = math.fsum(volumes)
    down = math.fsum(v for r, v in zip(tail, volumes)
                     if w3.finite(r['close'], positive=True) < w3.finite(r['open'], positive=True))
    logs = [math.log(w3.finite(r['close'], positive=True)) for r in rows[-window-1:]]
    returns = [b - a for a, b in zip(logs, logs[1:])]
    energy = math.fsum(x*x for x in returns)

    def ratio(numerator, denominator, reason):
        return dict(value=numerator/denominator if denominator else None,
                    status='DESCRIPTIVE_ONLY' if denominator else 'UNAVAILABLE',
                    reason=None if denominator else reason)

    return dict(volume=ratio(down,total,'ZERO_TOTAL_VOLUME'),
                semivariance=ratio(math.fsum(x*x for x in returns if x < 0),energy,'ZERO_RETURN_ENERGY'))


def ou_df(levels, cfg):
    """Candidate AR(1) intercept-only t statistic, no critical value or p-value."""
    n = len(levels)-1
    t = None
    if n >= cfg.ou_min_pairs:
        x, y = levels[:-1], levels[1:]
        mx, my = statistics.fmean(x), statistics.fmean(y)
        xx = math.fsum((v-mx)**2 for v in x)
        if xx/n > cfg.variance_floor:
            phi = math.fsum((a-mx)*(b-my) for a,b in zip(x,y))/xx
            rss = math.fsum(((b-my)-phi*(a-mx))**2 for a,b in zip(x,y))
            if rss/(n-2) > cfg.variance_floor:
                t = (phi-1)/math.sqrt(rss/(n-2)/xx)
    return dict(ou_t_df=t, status='STATIONARITY_UNPROVEN',
                critical_value=None, pvalue=None, lagged_differences=0)


def vr_robust(logs, q, floor):
    """Lo–MacKinlay overlapping VR with intercept and heteroskedastic variance.

    With n returns, m=q(n-q+1)(1-q/n). Delta_j is the sum of
    lagged squared centered return products divided by squared total energy
    (no n factor under the z scaling here).
    """
    need(type(q) is int and q >= 2, 'INVALID_VR_Q')
    n = len(logs)-1
    base = dict(q=q, n=max(0,n), vr=None, variance=None, vr_z_robust=None, status='UNAVAILABLE')
    if n <= q:
        return dict(base, reason='INSUFFICIENT_RETURNS')
    returns = [b-a for a,b in zip(logs, logs[1:])]
    mu = statistics.fmean(returns)
    squares = [(x-mu)**2 for x in returns]
    ss = math.fsum(squares)
    if ss/(n-1) <= floor:
        return dict(base, reason='ZERO_ONE_STEP_VARIANCE')
    m = q*(n-q+1)*(1-q/n)
    vr = (math.fsum((logs[i]-logs[i-q]-q*mu)**2 for i in range(q,n+1))/m)/(ss/(n-1))
    weights = [x/ss for x in squares]
    variance = math.fsum((2*(q-j)/q)**2 * math.fsum(
        weights[i]*weights[i-j] for i in range(j,n)) for j in range(1,q))
    return dict(base, vr=vr, variance=variance, overlap_denominator=m,
                vr_z_robust=(vr-1)/math.sqrt(variance) if variance > 0 else None,
                status='DESCRIPTIVE_ONLY' if variance > 0 else 'UNAVAILABLE',
                reason=None if variance > 0 else 'ZERO_ROBUST_VARIANCE')


def _features(rows, period, at, cfg):
    prices = [w3.finite(r['close'],positive=True) for r in rows]
    volumes = [w3.finite(r['volume'],nonnegative=True) for r in rows]
    logs = [math.log(p) for p in prices]
    hrs = crypto.WIDTH[period] // 3600
    legacy = None
    if period == '1H':
        legacy = w3.analyze([dict(event_time=r['event_time'], available_at=r['system_received_at'],
                                  close=r['close'], volume=r['volume']) for r in rows],
                            at,cfg,mode='RESEARCH_DECLARED_AVAILABILITY',source_grade=GRADE)
        need(legacy['status'] == 'RESEARCH_ONLY', 'BLOCKED_LEGACY_INPUT')
        features = legacy['features']
        # Use the very same filtered center used by the legacy W3 analysis.
        trace = [item['features'] for item in legacy['trace']]
    else:
        # Same pure primitives, sample-count configuration per cadence, with
        # no transplanted R1–R4 thresholds or hour-by-hour analyze() replay.
        trace = []
        up = lo = 0.
        for i,y in enumerate(logs):
            vm = w3.vwma(prices[:i+1],volumes[:i+1],cfg.vwma_window)
            if i == 0:
                k = dict(mean_log=y,p=cfg.kalman_initial_p,innovation_z=None,gain=None,
                         initialization='FIRST_LOG_CLOSE_NO_DOUBLE_UPDATE')
            else:
                prev = trace[-1]['kalman']
                k = w3.kalman_step(y,prev['mean_log'],prev['p'],cfg.kalman_q,cfg.kalman_r)
            ready = i+1 >= cfg.kalman_warmup
            k.update(status='AVAILABLE' if ready else 'WARMUP',
                     price=w3.finite(math.exp(k['mean_log']),positive=True),observations=i+1)
            cu = (w3.cusum_step(k['innovation_z'],up,lo,cfg.cusum_k,cfg.cusum_h)
                  if ready and k['innovation_z'] is not None else
                  dict(upper=0.,lower=0.,alarm=None,next_upper=0.,next_lower=0.))
            up,lo = cu['next_upper'],cu['next_lower']
            trace.append(dict(vwma=vm,kalman=k,cusum=cu))
        features = dict(trace[-1],residual_center=cfg.residual_center,
                        vr=w3.variance_ratio(logs[-cfg.analysis_window:],cfg.vr_q,cfg.variance_floor),
                        drift_noise=w3.unavailable('MULTISCALE_CLASSIFICATION_UNCALIBRATED'))

    residuals = []
    for y, f in zip(logs,trace):
        vm,k = f['vwma'],f['kalman']
        center = (math.log(vm['price']) if cfg.residual_center == 'VWMA' and vm['status']=='AVAILABLE'
                  else k['mean_log'] if cfg.residual_center == 'KALMAN' else None)
        residuals.append(y-center if center is not None and k['status']=='AVAILABLE' else None)
    tail = residuals[-cfg.analysis_window:]
    ready = len(tail)==cfg.analysis_window and all(x is not None for x in tail)
    if not legacy:
        features['ou'] = (w3.ou_fit(tail,min_pairs=cfg.ou_min_pairs,
                                    variance_floor=cfg.variance_floor,phi_margin=cfg.phi_margin,
                                    dt_hours=hrs) if ready else
                          w3.unavailable('RESIDUAL_WINDOW_WARMUP',required=cfg.analysis_window))
    return dict(cadence_hours=hrs, vr_horizon_hours=hrs*cfg.vr_q, last_close_at=rows[-1]['close_at'],
                window_bars=len(rows), features=features,
                classification=(legacy['classification'] if legacy else
                                w3.unavailable('MULTISCALE_CLASSIFICATION_UNCALIBRATED')),
                legacy_visible_prefix_sha256=legacy['visible_prefix_sha256'] if legacy else None,
                down_share=down_share(rows,cfg.vwma_window),
                ou_diagnostic=ou_df(tail if ready else [],cfg),
                variance_ratio_diagnostic=vr_robust(logs[-cfg.analysis_window:],cfg.vr_q,cfg.variance_floor))


def evaluate(db, decision_asof, approved_receipts, *, config=None, macro_modes=None, require_macro=True):
    """Read only; return no numeric features if any required dependency fails."""
    cfg = w3.research_config() if config is None else config
    tracks = [inst+'|'+period for inst in crypto.ASSETS for period in PERIODS]
    result = dict(mode=MODE,source_grade=GRADE,evidence_role='RESEARCH_AS_RECEIVED',
                  policy=POLICY,asof_time=None,features=None,gate_status='BLOCKED',
                  blocked_track=None,reason=None,input_bars_sha256=None,feature_sha256=None,
                  model_sha256=None,adapter_sha256=None,config_sha256=None,source_sha256=None,**SAFETY)
    if not require_macro:
        result['macro_gate_mode'] = 'OPTIONAL_ADVISORY'
    try:
        at = bus.stamp(decision_asof)
        result['asof_time'] = at
        need(type(db) is bus.Bus, 'BLOCKED_BUS_REQUIRED')
        need(isinstance(approved_receipts,Mapping), 'BLOCKED_INVALID_RECEIPT_MAP')
        pins = dict(approved_receipts)
        need(all(isinstance(k,str) and k and isinstance(v,str) and re.fullmatch(r'[a-f0-9]{64}',v)
                 for k,v in pins.items()), 'BLOCKED_INVALID_RECEIPT_MAP')
        need(isinstance(cfg,w3.Config), 'BLOCKED_INVALID_CONFIG')
        need(cfg.vwma_window < WINDOW and cfg.analysis_window <= WINDOW,
             'BLOCKED_CONFIG_EXCEEDS_WINDOW')
        modes = dict(macro.DEFAULT_MODES) if macro_modes is None else macro_modes
        need(isinstance(modes,Mapping), 'BLOCKED_INVALID_MACRO_CONFIG')
        modes = dict(modes)
        model = sha256(Path(w3.__file__).read_bytes()).hexdigest()
        need(model==W3_SHA, 'BLOCKED_W3_SHA_MISMATCH')
        adapter_sha = sha256(Path(__file__).read_bytes()).hexdigest()
        cfg_doc = dict(policy=POLICY,adapter=adapter_sha,model=asdict(cfg),
                       window=WINDOW,extra_ttl_seconds=180,tracks=tracks,macro=modes)
        if not require_macro:
            cfg_doc['require_macro'] = False
        result.update(model_sha256=model,adapter_sha256=adapter_sha,
                      config_sha256=_sha(cfg_doc))
        # Run the frozen macro gate using the same pinned SQLite read snapshot.
        with db.read() as reader:
            dependency = macro.evaluate(macro.Snapshot(reader),at,modes,pins)
            if require_macro:
                need(dependency['status'] not in ('BLOCKED','BLIND'), 'BLOCKED_MACRO_DEPENDENCY')
            rows = {}
            for inst in crypto.ASSETS:
                for period in PERIODS:
                    result['blocked_track'] = inst+'|'+period
                    rows[result['blocked_track']] = _series(
                        reader,inst,period,at,datetime.fromisoformat(at),pins)
        features = {k:_features(rows[k],k.split('|')[1],at,cfg) for k in tracks}
        input_sha = _sha(rows)
        feature_sha = _sha(features)
        source_sha = _sha(dict(bars=sorted({(r['receipt_key'],r['sha256'],r['source_type'])
                          for series in rows.values() for r in series}),macro=dependency))
        gate_status = ('READY' if not require_macro else
                       ('DEGRADED' if dependency['status']=='DEGRADED' else 'READY'))
        result.update(features=features,gate_status=gate_status,
                      blocked_track=None,macro=dependency,input_bars_sha256=input_sha,
                      feature_sha256=feature_sha,source_sha256=source_sha)
    except Blocked as exc:
        result['reason'] = str(exc)
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,ArithmeticError,RecursionError,
            OSError,sqlite3.Error):
        result['reason'] = 'BLOCKED_READ_OR_EVIDENCE_ERROR'
    return result



_DDL = (
    """CREATE TABLE regime_states (
       state_id TEXT PRIMARY KEY NOT NULL,
       asof_time TEXT NOT NULL,
       input_bars_sha256 TEXT NOT NULL,
       feature_sha256 TEXT NOT NULL,
       gate_status TEXT NOT NULL CHECK(gate_status IN ('READY','DEGRADED')),
       pit_status TEXT NOT NULL CHECK(pit_status='UNVERIFIED'),
       model_sha256 TEXT NOT NULL,
       config_sha256 TEXT NOT NULL,
       source_sha256 TEXT NOT NULL,
       source_grade TEXT NOT NULL CHECK(source_grade='RESEARCH_IMPORT_UNVERIFIED'),
       payload_json TEXT NOT NULL) STRICT""",
    """CREATE TRIGGER regime_states_no_update BEFORE UPDATE ON regime_states
       BEGIN SELECT RAISE(ABORT,'APPEND_ONLY'); END""",
    """CREATE TRIGGER regime_states_no_delete BEFORE DELETE ON regime_states
       BEGIN SELECT RAISE(ABORT,'APPEND_ONLY'); END""",
)
_FIELDS = ('asof_time','input_bars_sha256','feature_sha256','gate_status','pit_status',
           'model_sha256','config_sha256','source_sha256','source_grade')


def evaluate_and_store(db, sidecar_path, decision_asof, approved_receipts, **kwargs):
    """Evaluate the actual gate before append; blocked results never write."""
    result = evaluate(db,decision_asof,approved_receipts,**kwargs)
    if result['gate_status'] == 'BLOCKED':
        return dict(result,state_id=None)
    path = bus.local_path(sidecar_path)
    original = bus.local_path(db.path)
    files = [original, *(Path(str(original)+suffix) for suffix in ('-wal','-shm','-journal'))]
    need(path not in files and
         not any(path.exists() and f.exists() and path.samefile(f) for f in files),
         'SIDECAR_ALIASES_BUS')
    payload = _json(result)
    identity = sha256(payload.encode('utf-8')).hexdigest()
    con = sqlite3.connect(path,isolation_level=None)
    try:
        con.execute('PRAGMA busy_timeout=3000')
        con.execute('PRAGMA recursive_triggers=ON')
        con.execute('BEGIN IMMEDIATE')
        app = con.execute('PRAGMA application_id').fetchone()[0]
        version = con.execute('PRAGMA user_version').fetchone()[0]
        def objects():
            return {row[0] for row in con.execute(
                "SELECT sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'")}
        if app == version == 0 and not objects():
            for ddl in _DDL:
                con.execute(ddl)
            con.execute(f'PRAGMA application_id={APP_ID}')
            con.execute('PRAGMA user_version=1')
        need(con.execute('PRAGMA application_id').fetchone()[0] == APP_ID and
             con.execute('PRAGMA user_version').fetchone()[0] == 1 and objects() == set(_DDL),
             'SIDECAR_SCHEMA_OR_IDENTITY')
        values = (identity,*(result[k] for k in _FIELDS),payload)
        old = con.execute('SELECT * FROM regime_states WHERE state_id=?',(identity,)).fetchone()
        if old is None:
            con.execute('INSERT INTO regime_states VALUES (?,?,?,?,?,?,?,?,?,?,?)',values)
        else:
            need(old == values, 'SIDECAR_REPLAY_CONFLICT')
        con.execute('COMMIT')
    finally:
        con.close()  # an uncommitted transaction rolls back even on exceptions
    return dict(result,state_id=identity)
