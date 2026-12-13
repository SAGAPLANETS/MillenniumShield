"""Bounded live Step02 collector owned by the ordinary Windows RUN process."""
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

if __package__:
    from . import release_binding, rest_backoff, rest_clock, rest_candidate_tracks as tracks, rest_http_client, rest_time_engine
else:
    import release_binding
    import rest_backoff
    import rest_clock
    import rest_candidate_tracks as tracks
    import rest_http_client
    import rest_time_engine


REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
WORKSPACE = REPO.parent
P0 = WORKSPACE / 'MS_P0_PUBLIC_REST_20261130'
CONTINUITY = WORKSPACE / 'MS_STEP02_CONTINUITY_20261130'
RUN = None
BASE = '4a2d7ff2421cd62e89418a2922b02be86092cb5f'
HOST = 'www.okx.com'
ASSETS = ('ETH-USDT-SWAP', 'BTC-USDT-SWAP')
PERIODS = ('1H', '4H', '1D')
SUSTAINED_FAST_INTERVAL_SECONDS = 75
SUSTAINED_SLOW_INTERVAL_SECONDS = 900
SUSTAINED_HIGH_PERIOD_INTERVAL_SECONDS = 3600
REQUEST_WALL_SECONDS = 15
CANDLE_IDLE_HEARTBEAT_SECONDS = 60
RECOVERABLE_BAR_TRANSPORT_ERRORS = {
    'TimeoutError', 'INCOMPLETE_HTTP_BODY', 'RemoteDisconnected',
    'ConnectionResetError', 'ConnectionAbortedError',
}
SOURCE_PINS = {
    P0 / 'source-integrity.json': '2744ababcdf10e2853c71b57e8d52243fbe7560249af5b3d656657a3be9cf5e8',
    P0 / 'run_public_rest_once.py': '07da860431b8ad6c4eb786b80e48a535334ef72e2ae2f827822b5df5a41f106d',
    CONTINUITY / 'step02_process.py': '28b8c48c9d0411c54c8d91f2f98399b6acbcb7ec82b75383a8e8d324723c890c',
}


@dataclass(frozen=True)
class TrialProfile:
    approval: str
    duration_seconds: int
    max_gets: int


PROFILE = None
LIVE = None


class TrialStop(RuntimeError):
    """Stop the scheduler before it can start another request."""


class TrackUnavailable(RuntimeError):
    """An unverified request affects its track and does not advance freshness."""


def watch_track(transport, instrument, kind, operation, *args, period=None, **kwargs):
    try:
        return operation(*args,**kwargs)
    except TrackUnavailable as exc:
        transport.log('SUSTAINED_TRACK_UNAVAILABLE',instrument=instrument,kind=kind,period=period,reason=str(exc))
        return None


def require(condition, code):
    if not condition:
        raise ValueError(code)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def save(path, data):
    staging = path.with_name(path.name+'.pending-'+uuid4().hex)
    with staging.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    # Windows rename fails if the target already exists. An interrupted write
    # leaves its evidence under .pending instead of a partial JSON receipt.
    staging.rename(path)


def dependencies():
    # Pin the previously audited code before importing it in either process.
    for path, expected in SOURCE_PINS.items():
        require(digest(path)==expected, 'EXISTING_SOURCE_PIN_CHANGED:'+path.name)
    pins = load(P0 / 'source-integrity.json')['frozen']
    require(len(pins)==79, 'FREEZE_PINS_REQUIRED')
    for pin in pins:
        if pin['path'] in release_binding.STAGE4_FCR_AUTHORIZED_DELTAS:
            continue
        require(digest(REPO/pin['path'])==pin['sha256'], 'FROZEN_FILE_CHANGED:'+pin['path'])
    search_path = sys.path.copy()
    try:
        sys.path[:0] = [str(REPO), str(CONTINUITY)]
        # Legacy helpers set their own project path on import. Bind the frozen
        # adapter to this worktree first and restore the search path afterwards.
        from development.regime import step04_adapter
        require(Path(step04_adapter.__file__).resolve().is_relative_to(REPO), 'TRIAL_ADAPTER_OUTSIDE_WORKTREE')
        import step02_process as scope
    finally:
        sys.path[:] = search_path
    require(scope.crypto is step04_adapter.crypto, 'TRIAL_WRONG_CRYPTO_ADAPTER')
    require(scope.crypto.HOST==HOST and scope.crypto.ASSETS==ASSETS and scope.PERIODS==PERIODS,
            'FROZEN_SOURCE_SCOPE_CHANGED')
    # Retain the original managed-runtime, proxy and authorization-label checks.
    scope.crypto.PublicTransport(PROFILE.approval)
    return scope, rest_http_client.read_http


def request_path(scope, kind, instrument, bar, cursor, role, *, expanded=False, sustained=False):
    extra_kinds = tracks.FUNDING if expanded else ()
    extra_bars = ('1m',*tracks.EXTRA_FROZEN_BARS) if expanded and role=='DIRECT' else (
        ('1m',) if sustained and role==tracks.MINUTE_HISTORY_ROLE else ())
    require(instrument in ASSETS and kind in ('TRADE', 'MARK', 'BARS', 'OI', *extra_kinds),
            'REQUEST_OUTSIDE_TRIAL_SCOPE')
    require((kind=='BARS' and bar in (*PERIODS,*extra_bars)) or
            (kind!='BARS' and bar is None and cursor is None),
            'REQUEST_PERIOD_OUTSIDE_TRIAL_SCOPE')
    if role == 'HISTORICAL_IMPORT':
        require(kind=='BARS', 'TRIAL_HISTORY_BARS_ONLY')
        return scope.warmup.target(kind, instrument, bar, cursor)
    if role==tracks.MINUTE_HISTORY_ROLE:
        require(sustained and kind=='BARS' and bar=='1m' and cursor is None, 'MINUTE_BACKFILL_SCOPE')
        return tracks.minute_history_target(instrument)
    require(role=='DIRECT', 'TRIAL_REQUEST_ROLE')
    if bar=='1m':
        require(cursor is None, 'MINUTE_PAGINATION_NOT_AUTHORIZED')
        return tracks.minute_target(instrument)
    return scope.crypto.request_path(kind, instrument, bar, cursor)


def worker(sequence):
    require(LIVE is not None, 'NEW_LIVE_AUTHORIZATION_REQUIRED')
    scope, read_http = dependencies()
    permit = load(RUN/'permit.json')
    require(permit['host']==HOST and 1 <= sequence <= PROFILE.max_gets, 'TRIAL_WORKER_WITHOUT_ACTIVE_PERMIT')
    directory = RUN/'requests'/f'{sequence:03d}'
    request = load(directory/'request.json')
    require(request['run_id']==permit['run_id'] and request['sequence']==sequence
            and request['host']==HOST and request['request_id']==f"{permit['run_id']}/{sequence:03d}",
            'TRIAL_REQUEST_ID_MISMATCH')
    target = request_path(scope, request['kind'], request['instrument'], request['period'],
                          request['cursor'], request['ingest_role'], expanded=LIVE.run_scope in tracks.EXPANDED_SCOPES,
                          sustained=LIVE.run_scope==tracks.SUSTAINED)
    require(request['target']==target, 'TRIAL_REQUEST_TARGET_MISMATCH')
    require(LIVE.run_scope!='candles-only' or request['kind']=='BARS', 'LIVE_CANDLES_SCOPE_ONLY')
    LIVE.claim(sequence,target,os.getppid())
    started_clock = rest_clock.capture()
    save(directory/'worker-started.json', dict(pid=os.getpid(), at=started_clock['utc'], clock=started_clock))

    def mark_sent():
        clock = rest_clock.capture()
        save(directory/'sent.json', dict(request_id=request['request_id'], at=clock['utc'], clock=clock))

    status, date, retry_after, error = None, None, None, None
    http_started = None
    auth_token = rest_http_client.HttpAuthorizationToken(
        grant_id=LIVE.id,
        run_id=permit['run_id'],
        sequence=sequence,
        target=target,
        host=HOST,
        slot_claimed=True,
        approval_record=request.get('approval_record'),
    )
    with (directory/'response.bin').open('xb', buffering=0) as body:
        try:
            http_started = rest_clock.capture()
            state = LIVE.status()
            require(state['collector']==os.getppid() and state['closed_reason'] is None, 'LIVE_COLLECTOR_OWNER_MISMATCH')
            require(not (RUN/'stop.requested').is_file(), 'OPERATOR_STOP')
            require(LIVE.window(http_started,state['anchor'])>=REQUEST_WALL_SECONDS, 'DURATION_LIMIT_BEFORE_REQUEST')
            LIVE.require_sustained_send_gate()
            def _verify_send_gate(tok):
                LIVE.verify_send_authorization(tok.sequence, tok.target, os.getppid())
            result = read_http(
                target,
                body.write,
                mark_sent,
                host=HOST,
                cap=scope.crypto.CAP,
                auth_token=auth_token,
                gate_verifier=_verify_send_gate,
            )
            status, date, retry_after, error = result.status, result.http_date, result.retry_after, result.error
        except (OSError, http.client.HTTPException) as exc:
            error = type(exc).__name__
        observed_clock = rest_clock.capture()
    save(directory/'wire.json', dict(http_status=status, http_date=date, http_retry_after=retry_after,
                                    transport_error=error,
                                    received_at=observed_clock['utc'], observed_clock=observed_clock,
                                    started_clock=started_clock, http_started_clock=http_started))
    return 0


def qualify_wire(request, wire, sent, collected_clock, *, previous_clock=None):
    """Use the observed worker timestamp verbatim, or reject the transport."""
    require(isinstance(wire, dict) and {'http_status','http_date','transport_error',
                                        'received_at','observed_clock','started_clock','http_started_clock'} <= wire.keys(),
            'INCOMPLETE_WORKER_RECEIPT')
    require(request['started_at']==request['request_clock']['utc']
            and wire['received_at']==wire['observed_clock']['utc'], 'WIRE_CLOCK_TIME_MISMATCH')
    phases = {}
    if previous_clock is not None:
        phases['previous_collected'] = previous_clock
    phases.update(reserved=request['request_clock'], worker_started=wire['started_clock'])
    if wire['http_started_clock'] is not None:
        phases['http_started'] = wire['http_started_clock']
    if sent is not None:
        require(wire['http_started_clock'] is not None, 'WIRE_HTTP_START_REQUIRED')
        require(sent['request_id']==request['request_id'] and sent['at']==sent['clock']['utc'],
                'WIRE_SEND_IDENTITY_MISMATCH')
        phases['send_returned'] = sent['clock']
    else:
        require(wire['http_status'] is None and wire['transport_error'] is not None, 'WIRE_SEND_EVIDENCE_REQUIRED')
    phases.update(body_observed=wire['observed_clock'], parent_collected=collected_clock)
    return rest_clock.qualification(phases)


class TrialTransport:
    """Conserve a single request budget across polling, pagination and retries."""

    def __init__(self, scope, deadline, run_id, *, ledger=None):
        self.scope = scope
        self.crypto = scope.crypto
        self.mode = self.crypto.REAL
        self.approval = PROFILE.approval if PROFILE else 'UNAUTHORIZED_TEST_ONLY'
        self.cap = PROFILE.max_gets if PROFILE else 1
        self.deadline = deadline
        self.run_id = run_id
        self.requests = []
        self.stop_reason = None
        self.pending_receipt = None
        self.previous_collected_clock = None
        self.ingest_role = 'DIRECT'
        self.ledger = ledger
        self.last_idle_heartbeat = time.monotonic()
        self.backoff = rest_backoff.RateLimitBackoffController()
        self.epoch_monitor = None
        if ledger is not None and hasattr(ledger, 'start') and hasattr(ledger, 'end'):
            try:
                from . import rest_live_permit as permits
                self.epoch_monitor = rest_time_engine.EpochChainMonitor(
                    boot_session_id=permits.boot_session_id(),
                    grant_start=ledger.start,
                    grant_end=ledger.end,
                    clock_epoch=int(ledger.status().get('clock_epoch') or 1),
                )
            except (ValueError, OSError, sqlite3.Error, TypeError):
                self.epoch_monitor = None
        if ledger is not None:
            folders = (p for p in (RUN/'requests').glob('*') if p.is_dir() and p.name.isascii() and p.name.isdecimal())
            for folder in sorted(folders,key=lambda p:int(p.name)):
                receipt = folder/'receipt.json'
                if receipt.is_file():
                    self.requests.append(load(receipt))
                elif ledger.run_scope==tracks.SUSTAINED and (folder/'request.json').is_file():
                    request = load(folder/'request.json')
                    sent = load(folder/'sent.json') if (folder/'sent.json').is_file() else {}
                    require(request['run_id']==self.run_id and request['sequence']==int(folder.name),
                            'SUSTAINED_INCOMPLETE_REQUEST_ID')
                    raw = folder/'response.bin'
                    self.requests.append(dict(request, http_status=None, okx_code=None, received_at=None,
                                              send_confirmed=sent.get('request_id')==request['request_id'],
                                              transport_error='INTERRUPTED_BEFORE_RECEIPT',
                                              raw_sha256=digest(raw) if raw.is_file() else None))

    def log(self, event, **fields):
        row = {**fields, 'at': self.crypto.iso(self.crypto.utcnow()), 'run_id': self.run_id, 'event': event}
        with (RUN/'run.jsonl').open('a', encoding='utf-8', newline='\n') as log:
            log.write(json.dumps(row, ensure_ascii=False, allow_nan=False)+'\n')
            log.flush()
            os.fsync(log.fileno())

    def remaining(self):
        if self.stop_reason:
            raise TrialStop(self.stop_reason)
        if self.ledger and (RUN/'stop.requested').is_file():
            raise TrialStop('OPERATOR_STOP')
        if self.ledger and hasattr(self.ledger, 'id'):
            from . import rest_live_permit as permits
            if permits.cancelled(self.ledger.id):
                raise TrialStop('SUSTAINED_OPERATOR_CANCELLED' if self.ledger.run_scope == tracks.SUSTAINED else 'LIVE_GRANT_CANCELLED')
            try:
                gate_state = self.ledger.status()
                if gate_state.get('closed_reason') is not None:
                    raise TrialStop('LIVE_GRANT_FINISHED:' + str(gate_state['closed_reason']))
            except ValueError as exc:
                raise TrialStop(str(exc)) from exc
            spent = gate_state['spent']
        else:
            spent = len(self.requests)
        if spent >= self.cap:
            raise TrialStop('REQUEST_LIMIT')
        left = self.deadline-time.monotonic()
        if left <= 0:
            raise TrialStop('DURATION_LIMIT')
        return left

    def sleep(self, seconds):
        end = time.monotonic()+seconds
        while (now := time.monotonic()) < end:
            left = self.remaining()
            if (self.ledger is not None and self.ledger.run_scope in ('candles-only', tracks.SUSTAINED)
                    and now-self.last_idle_heartbeat>=CANDLE_IDLE_HEARTBEAT_SECONDS):
                # The supervisor watches this log. A quiet interval is healthy
                # progress, but must not update market track freshness.
                event_name = 'SUSTAINED_IDLE_HEARTBEAT' if self.ledger.run_scope == tracks.SUSTAINED else 'CANDLE_IDLE_HEARTBEAT'
                self.log(event_name,collector_pid=os.getpid())
                self.last_idle_heartbeat = now
            time.sleep(min(end-now,left,.5))
        self.remaining()

    def clock(self):
        # The frozen Collector reads its clock immediately on return from get().
        # Pass the wire receive timestamp to it, without adding process handoff delay.
        if self.pending_receipt is not None:
            received, self.pending_receipt = self.pending_receipt, None
            return received
        return self.crypto.utcnow()

    def fast_skew_cap_seconds(self, *, now=None):
        if self.ledger is None or self.ledger.run_scope != tracks.SUSTAINED:
            return 0.0
        gate = self.ledger.live_gate_status(now=now)
        if not gate.get('ok') or gate.get('uncertainty_seconds') is None:
            return 0.0
        return min(float(gate['uncertainty_seconds']) + 0.050, rest_time_engine.DEFAULT_MAX_SKEW_SECONDS)

    def causal_metadata(self, table, record_key, track, event_time, received, persisted_now):
        from decimal import Decimal
        from datetime import timedelta
        from . import rest_live_permit as permits
        is_fast_track = track.endswith(('|TRADE', '|MARK', '|OI'))
        skew_cap = self.fast_skew_cap_seconds(now=persisted_now) if is_fast_track else 0.0
        clock_epoch = 1
        unc_sec = Decimal('0.250000')
        q_status = 'QUALIFIED'
        q_reason = None
        if self.ledger is not None:
            gate = self.ledger.live_gate_status(now=persisted_now)
            clock_epoch = int(gate.get('clock_epoch') or 1)
            if gate.get('uncertainty_seconds') is not None:
                unc_sec = Decimal(str(round(float(gate['uncertainty_seconds']), 6)))
            if not gate['ok']:
                r = str(gate.get('reason') or 'UNQUALIFIED')
                if 'REBOOT' in r:
                    q_status = 'QUARANTINED_REBOOT'
                elif 'CANCEL' in r:
                    q_status = 'QUARANTINED_REVOKED'
                elif 'QUARANTINED' in r or 'CLOCK' in r:
                    q_status = 'QUARANTINED_CLOCK_JUMP'
                else:
                    q_status = 'UNQUALIFIED'
                q_reason = r
        ev_dt = datetime.fromisoformat(event_time)
        if q_status == 'QUALIFIED' and (ev_dt - received).total_seconds() > skew_cap:
            q_status = 'QUARANTINED_FUTURE_EVENT'
            q_reason = 'SKEW_EXCEEDS_BOUND'
        base_dt = max(ev_dt, received, persisted_now)
        eff = base_dt + timedelta(microseconds=int((unc_sec * Decimal(1_000_000)).to_integral_value()))
        return dict(
            track=track,
            exchange_event_at=event_time,
            local_received_at=self.crypto.iso(received),
            persisted_at=self.crypto.iso(persisted_now),
            clock_epoch=clock_epoch,
            uncertainty_seconds=f'{unc_sec:.6f}',
            effective_available_at=self.crypto.iso(eff),
            qualification_status=q_status,
            quarantine_reason=q_reason,
            boot_session_id=permits.boot_session_id(),
            allowed_skew_seconds=skew_cap,
        )

    def get(self, kind, instrument, bar, cursor):
        left = self.remaining()
        run_scope = self.ledger.run_scope if self.ledger else None
        sustained = run_scope==tracks.SUSTAINED
        if sustained:
            pending_wait = self.backoff.pending_cooldown_seconds(time.monotonic())
            if pending_wait > 0:
                self.backoff.wait_sliced(
                    pending_wait,
                    remaining_fn=self.remaining,
                    heartbeat_fn=lambda rem: self.log('BACKOFF_HEARTBEAT', collector_pid=os.getpid(), remaining_backoff_seconds=round(rem, 3)),
                )
                left = self.remaining()
            if self.ledger is not None:
                gate = self.ledger.live_gate_status()
                if not gate['ok']:
                    reason = str(gate.get('reason') or 'CLOCK_PREFLIGHT_BLOCKED')
                    if any(tok in reason for tok in ('CANCELLED', 'FINISHED', 'REBOOT', 'WINDOW_CLOSED', 'QUARANTINED')):
                        raise TrialStop(reason)
                    # Hold outbound GETs without burning slots while supervisor refreshes clock preflight
                    wait_deadline = min(self.deadline - REQUEST_WALL_SECONDS - 1.0, time.monotonic() + 90.0)
                    self.log('PREFLIGHT_GATE_HOLD', reason=reason, collector_pid=os.getpid())
                    while time.monotonic() < wait_deadline:
                        self.sleep(min(5.0, max(0.1, wait_deadline - time.monotonic())))
                        left = self.remaining()
                        gate = self.ledger.live_gate_status()
                        if gate['ok']:
                            self.log('PREFLIGHT_GATE_RESUMED', clock_epoch=gate.get('clock_epoch'))
                            break
                    if not gate['ok']:
                        raise TrackUnavailable('LIVE_SEND_GATE_BLOCKED:' + str(gate.get('reason') or reason))
                    left = self.remaining()
        if self.ledger and left <= REQUEST_WALL_SECONDS+1:
            raise TrialStop('DURATION_LIMIT')
        probing = run_scope in ('full',tracks.EXPANDED) and not self.ledger.status()['qualified']
        target = request_path(self.scope, kind, instrument, bar, cursor, self.ingest_role,
                              expanded=run_scope in tracks.EXPANDED_SCOPES,sustained=sustained)
        sequence = self.ledger.reserve(kind,instrument,target,os.getpid()) if self.ledger else len(self.requests)+1
        directory = RUN/'requests'/f'{sequence:03d}'
        directory.mkdir()
        self.approval = f"{'LIVE' if self.ledger else 'UNAUTHORIZED_TEST_ONLY'}:{self.run_id}:{sequence:03d}"
        url = urlsplit(target)
        request_clock = rest_clock.capture()
        request = dict(sequence=sequence, run_id=self.run_id, request_id=f'{self.run_id}/{sequence:03d}',
                       approval_record=self.approval, host=HOST, method='GET', target=target, path=url.path,
                       query=parse_qs(url.query), kind=kind, instrument=instrument, period=bar, cursor=cursor,
                       ingest_role=self.ingest_role,
                       started_at=request_clock['utc'], request_clock=request_clock)
        save(directory/'request.json', request)
        self.log('REQUEST_RESERVED', **request)
        # Count the reservation even if DNS, TLS or the helper fails before send.
        self.requests.append(request)
        wire_path = directory/'wire.json'
        child_error = None
        left = self.deadline-time.monotonic()
        if left <= 0:
            child_error = 'DURATION_LIMIT_BEFORE_WORKER_LAUNCH'
        else:
            try:
                child = subprocess.run([sys.executable, '-B', '-X', 'utf8', __file__,
                                        '--live-request' if self.ledger else '--worker', str(sequence),
                                        RUN.name],
                                       cwd=REPO, capture_output=True, timeout=min(REQUEST_WALL_SECONDS,left),
                                       creationflags=subprocess.CREATE_NO_WINDOW)
                if child.returncode:
                    child_error = 'REQUEST_WORKER_EXIT:'+str(child.returncode)
                    (directory/'worker-output.log').write_bytes(child.stdout+child.stderr)
            except subprocess.TimeoutExpired:
                child_error = 'REQUEST_WALL_TIMEOUT'
            except KeyboardInterrupt:
                self.stop_reason = child_error = 'OPERATOR_STOP'
            except OSError as exc:
                child_error = type(exc).__name__
        collected = rest_clock.capture()
        sent_path = directory/'sent.json'
        sent = None
        clock_evidence = None
        invalid_receipt = None
        try:
            sent = load(sent_path) if sent_path.is_file() else None
            wire = load(wire_path)
            clock_evidence = qualify_wire(request,wire,sent,collected,previous_clock=self.previous_collected_clock)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            invalid_receipt = child_error or (str(exc) if isinstance(exc, ValueError) else 'NO_VALID_WIRE_RECEIPT')
            wire = dict(http_status=None, http_date=None, transport_error=invalid_receipt, received_at=None)
        else:
            self.previous_collected_clock = collected
            wire = dict(wire, wire_transport_error=wire['transport_error'])
            if clock_evidence['error'] is not None:
                wire['transport_error'] = clock_evidence['error']
                self.stop_reason = 'TIME_CHAIN_UNSAFE:'+clock_evidence['error']
            elif sustained and self.epoch_monitor is not None:
                from . import rest_live_permit as permits
                epoch_res = self.epoch_monitor.step(
                    boot_session_id=permits.boot_session_id(),
                    utc_now=datetime.fromisoformat(collected['utc']),
                    mono_ns=collected['monotonic_after_ns'],
                    request_started_utc=datetime.fromisoformat(request_clock['utc']),
                    request_started_mono_ns=request_clock['monotonic_before_ns'],
                )
                if not epoch_res.get('ok'):
                    reason_code = epoch_res.get('reason') or 'CLOCK_EPOCH_UNSAFE'
                    if hasattr(self.ledger, 'quarantine_clock_epoch'):
                        try:
                            self.ledger.quarantine_clock_epoch(reason_code)
                        except (ValueError, OSError, sqlite3.Error):
                            pass
                    wire['transport_error'] = reason_code
                    self.stop_reason = 'TIME_CHAIN_UNSAFE:' + reason_code
        raw_path = directory/'response.bin'
        if not raw_path.is_file():
            raw_path.touch(exist_ok=False)
        raw = raw_path.read_bytes()
        try:
            document = json.loads(raw)
            if not isinstance(document, dict):
                document = {}
        except (ValueError, RecursionError):
            document = {}
        def text_field(key):
            value = document.get(key)
            return value if isinstance(value, str) else None
        receipt = dict(request, **wire, clock_evidence=clock_evidence, failure_observed_clock=collected if invalid_receipt else None,
                       send_confirmed=isinstance(sent,dict) and sent.get('request_id')==request['request_id'],
                       okx_code=text_field('code'), okx_message=text_field('msg'),
                       bytes_received=len(raw), raw_sha256=sha256(raw).hexdigest())
        save(directory/'receipt.json', receipt)
        self.requests[-1] = receipt
        self.log('REQUEST_FINISHED', sequence=sequence, http_status=wire['http_status'],
                 transport_error=wire['transport_error'], sha256=receipt['raw_sha256'])
        if invalid_receipt is not None:
            # The frozen Bus requires a receipt timestamp. Keep the failed
            # attempt and bytes in the ledger instead of manufacturing one.
            if sustained:
                raise TrackUnavailable('UNQUALIFIED_WIRE_RECEIPT:'+invalid_receipt)
            raise TrialStop('UNQUALIFIED_WIRE_RECEIPT:'+invalid_receipt)
        status = wire['http_status']
        if status in (401,403,451) or (status is not None and 300 <= status < 400):
            self.stop_reason = 'PROTECTIVE_HTTP_STOP:'+str(status)
        elif status == 429 or (sustained and self.stop_reason is None):
            rem_budget = (self.cap - self.ledger.status()['spent']) if self.ledger else (self.cap - len(self.requests))
            rem_seconds = max(0.0, self.deadline - time.monotonic())
            decision = self.backoff.record_outcome(
                status,
                mono_now=time.monotonic(),
                now_utc=datetime.fromisoformat(wire['received_at']),
                remaining_grant_seconds=rem_seconds,
                remaining_budget=rem_budget,
                retry_after_header=wire.get('http_retry_after'),
                sustained=sustained,
            )
            if decision['action'] == 'STOP':
                self.stop_reason = decision['reason']
                self.log('PROTECTIVE_RATE_LIMIT_STOP', **decision)
            elif decision['action'] == 'WAIT':
                ev_name = 'TRANSPORT_CIRCUIT_BREAKER_WAIT' if decision.get('reason') == 'TRANSPORT_OUTAGE_CIRCUIT_BREAKER' else 'HTTP_429_BACKOFF_SCHEDULED'
                self.log(ev_name, kind=kind, instrument=instrument, **decision)
                self.backoff.wait_sliced(
                    decision['wait_seconds'],
                    remaining_fn=self.remaining,
                    heartbeat_fn=lambda rem: self.log('BACKOFF_HEARTBEAT', collector_pid=os.getpid(), remaining_backoff_seconds=round(rem, 3)),
                )
        elif probing and self.stop_reason is None and (status is None or status>=500):
            # The shared Collector writes the raw receipt before its retry sleep.
            # Stop there so a retry cannot displace the next fixed probe slot.
            cause = wire['transport_error'] or ('NO_HTTP_STATUS' if status is None else f'HTTP_{status}')
            self.stop_reason = f'LIVE_FAST_PROBE_TRANSPORT:{cause}'
            self.log('FAST_TIME_PROBE_TRANSPORT_FAILED', sequence=sequence, kind=kind,
                     instrument=instrument, reason=cause)
        self.pending_receipt = datetime.fromisoformat(wire['received_at'])
        return status, raw, wire['http_date'], wire['transport_error']


def summarize(scope, db, transport, reason):
    crypto = scope.crypto
    now = crypto.utcnow()
    expanded = transport.ledger is not None and transport.ledger.run_scope in tracks.EXPANDED_SCOPES
    periods = (*PERIODS,*tracks.EXTRA_FROZEN_BARS,'1m') if expanded else PERIODS
    wanted = {inst+'|'+kind for inst in ASSETS for kind in ('TRADE','MARK','OI',*('BARS|'+p for p in periods))}
    if expanded:
        wanted.update(inst+'|'+kind for inst in ASSETS for kind in tracks.FUNDING)
    with db.read() as reader:
        integrity = reader.execute('PRAGMA integrity_check')[0][0]
        foreign_keys = [list(row) for row in reader.execute('PRAGMA foreign_key_check')]
        counts = {table:reader.execute('SELECT count(*) FROM '+table)[0][0]
                  for table in ('raw_payloads','market_snapshots','market_bars','derivatives')}
        linked = {json.loads(row['request_json']).get('approval_record'):dict(row)
                  for row in reader.execute('SELECT id,request_json,sha256 FROM raw_payloads')}
        bars = scope.bus.as_of(reader,'market_bars',crypto.iso(now),closed_only=True)
    receipts = []
    for record in transport.requests:
        match = linked.get(record['approval_record'])
        require(match is None or match['sha256']==record['raw_sha256'], 'BUS_RAW_RECEIPT_SHA256_MISMATCH')
        receipts.append(dict(record, sqlite_raw_id=match['id'] if match else None))
    health = crypto.status(db,now)
    return dict(run_id=transport.run_id, host=HOST, stop_reason=reason, captured_as_of=crypto.iso(now),
                requested_duration_seconds=PROFILE.duration_seconds, max_public_gets=PROFILE.max_gets,
                request_slots_consumed=transport.ledger.status()['spent'] if transport.ledger else len(receipts),
                get_send_confirmations=sum(r.get('send_confirmed',False)
                    for r in receipts), successful_http_okx=sum(r.get('http_status')==200
                    and r.get('okx_code')=='0' and r.get('transport_error') is None for r in receipts),
                request_receipts=receipts, sqlite_counts=counts, sqlite_integrity=integrity,
                sqlite_foreign_key_errors=foreign_keys, scoped_track_states={
                    key:health.get(key,dict(state='UNAVAILABLE',last_success_at=None,source_type=None))
                    for key in sorted(wanted)},
                closed_bars={inst+'|'+period:sum(row['instrument']==inst and row['interval']==period for row in bars)
                             for inst in ASSETS for period in periods},
                AUTHORIZATION='AUTH_EXHAUSTED', NEW_GETS=0, STEP05_REAL_FORECAST='ABSTAIN',
                STEP06_REAL_ROUTE='WAIT', **crypto.SAFETY)


def seal(result_summary=None):
    # Truncate-checkpoint any live shadow/paper SQLite ledgers and verify zero unhashed WAL bytes remain
    for ledger_name in ('shadow_forward_live.sqlite', 'step11_paper_journal_live.sqlite'):
        lpath = RUN / ledger_name
        if lpath.is_file():
            con = sqlite3.connect(lpath, timeout=5)
            try:
                chk = con.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
            finally:
                con.close()
            require(chk is not None and chk[0] == 0 and chk[1] == 0, f'LEDGER_WAL_CHECKPOINT_INCOMPLETE:{ledger_name}')
            wal_p = Path(str(lpath) + '-wal')
            require(not (wal_p.is_file() and wal_p.stat().st_size > 0), f'LEDGER_WAL_NOT_EMPTY:{ledger_name}')
    files = sorted(path for path in RUN.rglob('*') if path.is_file()
                   and path.name not in ('collector.log','supervisor.jsonl','stop.requested','SHA256SUMS.txt','SHA256SUMS.txt.tmp','SEALED.json','SEALED.json.tmp')
                   and not path.name.endswith(('-shm','.collector-lock')))
    tmp_manifest = RUN/'SHA256SUMS.txt.tmp'
    final_manifest = RUN/'SHA256SUMS.txt'
    with tmp_manifest.open('w', encoding='utf-8', newline='\n') as manifest:
        manifest.writelines(f'{digest(path)}  {path.relative_to(RUN).as_posix()}\n' for path in files)
        manifest.flush()
        os.fsync(manifest.fileno())
    os.replace(tmp_manifest, final_manifest)
    seal_marker = {
        'schema': 'MILLENNIUMSHIELD_CAPTURE_SEAL_V1',
        'run_id': RUN.name,
        'sha256sums_sha256': digest(final_manifest),
        'result_json_sha256': digest(RUN/'result.json') if (RUN/'result.json').is_file() else None,
        'sqlite_integrity': (result_summary or {}).get('sqlite_integrity'),
        'stop_reason': (result_summary or {}).get('stop_reason'),
        'file_count': len(files),
    }
    tmp_marker = RUN/'SEALED.json.tmp'
    with tmp_marker.open('w', encoding='utf-8', newline='\n') as fp:
        json.dump(seal_marker, fp, indent=2, sort_keys=True)
        fp.flush()
        os.fsync(fp.fileno())
    os.replace(tmp_marker, RUN/'SEALED.json')


def configure_live(grant_id):
    from development.collectors.rest_live_permit import Ledger, ordinary_desktop
    global RUN, PROFILE, LIVE
    ordinary_desktop()
    LIVE = Ledger(grant_id)
    RUN = LIVE.run
    PROFILE = TrialProfile('LIVE-'+LIVE.id, int((LIVE.end-LIVE.start).total_seconds()),LIVE.cap)


def recoverable_bar_track(db, result, real_source):
    """Identify an actual transport failure without changing the Step04 verdict."""
    if result.get('reason') != 'BLOCKED_BAR_HEARTBEAT_EVIDENCE':
        return None
    track = result.get('blocked_track')
    if track not in {f'{asset}|{period}' for asset in ASSETS for period in PERIODS}:
        return None
    asset, period = track.split('|')
    with db.read() as reader:
        rows = reader.execute('''SELECT r.source,r.source_type,r.request_json
            FROM track_heartbeats h LEFT JOIN raw_payloads r ON r.id=h.raw_id
            WHERE h.track=? AND h.system_received_at<=?
            ORDER BY h.system_received_at DESC,h.revision DESC,h.id DESC LIMIT 1''',
            (f'{asset}|BARS|{period}',result['asof_time']))
    if not rows or rows[0]['source']!='OKX' or rows[0]['source_type']!=real_source:
        return None
    try:
        request = json.loads(rows[0]['request_json'])
        target = urlsplit(request['path'])
        query = parse_qs(target.query)
    except (KeyError, TypeError, ValueError):
        return None
    if (request.get('error') in RECOVERABLE_BAR_TRANSPORT_ERRORS and request.get('kind')=='BARS'
            and request.get('method')=='GET' and request.get('host')==HOST
            and request.get('ingest_role','DIRECT')=='DIRECT'
            and target.path=='/api/v5/market/history-candles'
            and query.get('instId')==[asset] and query.get('bar')==[period]):
        return asset, period
    return None


class BarHeartbeatRecovery:
    """Give a failed scan at most two rechecks on separate fast ticks."""

    def __init__(self, db, transport, analyze):
        self.db = db
        self.transport = transport
        self.analyze = analyze
        self.track = None
        self.attempts = 0

    def after_scan(self, result):
        self.track = recoverable_bar_track(self.db,result,self.transport.mode)
        self.attempts = 0

    def tick(self, fetch_bars):
        if self.track is None:
            return
        asset, period = self.track
        self.transport.remaining()
        self.attempts += 1
        self.transport.log('BAR_HEARTBEAT_RECHECK_STARTED', instrument=asset, period=period, attempt=self.attempts)
        fetch_bars(asset,period)
        result = self.analyze('bar-heartbeat-recheck')
        self.transport.log('BAR_HEARTBEAT_RECHECK_RESULT', instrument=asset, period=period,
                           attempt=self.attempts, gate_status=result['gate_status'], reason=result.get('reason'))
        self.track = recoverable_bar_track(self.db,result,self.transport.mode) if self.attempts<2 else None


def synchronized_close_for_period(db, crypto_mod, assets, period, now_iso):
    with db.read() as reader:
        rows = reader.execute(
            """SELECT instrument, max(close_at) FROM market_bars
               WHERE exchange='OKX' AND interval=? AND price_basis='TRADE' AND closed=1 AND close_at<=?
               GROUP BY instrument""",
            (period, now_iso),
        )
    closes = dict(rows)
    return min(closes.values()) if set(closes) == set(assets) else None


def check_and_trigger_closed_bars(collector, db, crypto_mod, assets, periods, now_dt, analyze_fn, recovery):
    now_iso = crypto_mod.iso(now_dt)
    due = {}
    for period in periods:
        expected = crypto_mod.iso(crypto_mod.when(crypto_mod.boundary(now_dt, period)))
        current = synchronized_close_for_period(db, crypto_mod, assets, period, now_iso)
        if current is not None and current < expected:
            due[period] = current
    if not due:
        return []
    for period in due:
        for inst in assets:
            collector.bars(inst, period)
    advanced = []
    for period, previous_close in due.items():
        updated = synchronized_close_for_period(db, crypto_mod, assets, period, now_iso)
        if updated is not None and updated > previous_close:
            advanced.append(period)
    if advanced:
        recovery.after_scan(analyze_fn('new-bar-close-' + '+'.join(advanced)))
    return advanced


def zero_gap_single_page_eligible(db, crypto_mod, instrument, bar, now_dt):
    """Return True when steady-state zero-gap bar scan only needs 1 page (100 bars)."""
    track = f'{instrument}|BARS|{bar}'
    with db.read() as reader:
        scans = reader.execute(
            'SELECT missing_bars FROM collection_scans WHERE record_key=? ORDER BY revision DESC LIMIT 1',
            (track,),
        )
        if not scans or scans[0]['missing_bars'] != 0:
            return False
        latest = reader.execute(
            """SELECT max(open_at) FROM market_bars
               WHERE exchange='OKX' AND instrument=? AND interval=? AND price_basis='TRADE' AND closed=1""",
            (instrument, bar),
        )[0][0]
    if not latest:
        return False
    end_sec = crypto_mod.boundary(now_dt, bar)
    latest_sec = int(datetime.fromisoformat(latest).timestamp())
    return (end_sec - latest_sec) <= 50 * crypto_mod.WIDTH[bar]


def schedule_sustained(
    collector,
    *,
    fast_interval=SUSTAINED_FAST_INTERVAL_SECONDS,
    slow_interval=SUSTAINED_SLOW_INTERVAL_SECONDS,
    cycles=None,
):
    """Bounded sustained scheduler conserving 24h GET budget while honoring all track TTLs."""
    fast = slow = 0
    n = 0

    def fast_tick():
        nonlocal n, fast
        now = collector.mono()
        if now >= fast and (cycles is None or n < cycles):
            fast = now + fast_interval
            collector.fast()
            n += 1

    while cycles is None or n < cycles:
        fast_tick()
        now = collector.mono()
        if now >= slow:
            slow = now + slow_interval
            collector.slow(fast_tick)
        if cycles is None or n < cycles:
            collector.sleep(max(0, min(fast, slow) - collector.mono()))


def run_sustained_warmup(
    scope,
    db,
    transport,
    assets=ASSETS,
    periods=PERIODS,
    *,
    max_rounds=3,
    retry_sleep_seconds=2,
):
    """Run bounded 152-bar historical warmup with automatic retry for transient failures."""
    limit = len(assets) * len(periods) * scope.warmup.PAGES
    backfill = scope.warmup.Backfill(db, transport, clock=transport.clock, sleep=transport.sleep, limit=limit)
    tracks_map = {f'{instrument}|{bar}': None for instrument in assets for bar in periods}
    for round_idx in range(max_rounds):
        incomplete = [
            (instrument, bar)
            for instrument in assets
            for bar in periods
            if not isinstance(tracks_map[f'{instrument}|{bar}'], dict)
            or tracks_map[f'{instrument}|{bar}'].get('state') != 'COMPLETE'
        ]
        if not incomplete or backfill.remaining <= 0:
            break
        if round_idx > 0 and retry_sleep_seconds > 0:
            transport.sleep(retry_sleep_seconds)
        for instrument, bar in incomplete:
            if backfill.remaining <= 0:
                break
            tracks_map[f'{instrument}|{bar}'] = watch_track(
                transport, instrument, 'BARS', backfill.series, 'BARS', instrument, bar, period=bar
            )
    return dict(tracks=tracks_map, attempts=backfill.requests)


def heal_incomplete_warmup_tracks(scope, db, transport, assets=ASSETS, periods=PERIODS):
    """Self-heal any primary bar track with fewer than WARMUP (152) closed bars."""
    with db.read() as reader:
        rows = reader.execute(
            """SELECT instrument, interval, COUNT(DISTINCT open_at)
               FROM market_bars
               WHERE exchange='OKX' AND price_basis='TRADE' AND closed=1
               GROUP BY instrument, interval"""
        )
    counts = {(row[0], row[1]): int(row[2]) for row in rows}
    healed = []
    for instrument in assets:
        for period in periods:
            before = counts.get((instrument, period), 0)
            if before >= scope.warmup.WARMUP:
                continue
            prev_role = getattr(transport, 'ingest_role', 'DIRECT')
            transport.ingest_role = 'HISTORICAL_IMPORT'
            try:
                backfill = scope.warmup.Backfill(
                    db, transport, clock=transport.clock, sleep=transport.sleep, limit=scope.warmup.PAGES
                )
                res = watch_track(
                    transport, instrument, 'BARS', backfill.series, 'BARS', instrument, period, period=period
                )
            finally:
                transport.ingest_role = prev_role
            state = res.get('state') if isinstance(res, dict) else None
            transport.log(
                'WARMUP_TRACK_HEALED',
                instrument=instrument,
                period=period,
                before_bars=before,
                result_state=state,
                attempts=backfill.requests,
            )
            healed.append(dict(instrument=instrument, period=period, before_bars=before, result_state=state))
    return healed


def main():
    require(LIVE is not None, 'NEW_LIVE_AUTHORIZATION_REQUIRED')
    candles_only = LIVE.run_scope=='candles-only'
    sustained = LIVE.run_scope==tracks.SUSTAINED
    expanded = LIVE.run_scope in tracks.EXPANDED_SCOPES
    # Bind the candidate assembly before the compatibility helpers load. A
    # pinned helper imports the historical worktree's assembly on startup.
    from development.assembly import rest_analysis_feed
    from development.collectors import rest_live_permit as permits
    require(Path(rest_analysis_feed.__file__).resolve().is_relative_to(REPO), 'LIVE_PUBLISHER_OUTSIDE_WORKTREE')
    scope, _ = dependencies()
    from development.collectors.rest_step04_handoff import ensure_market_timezone, evaluate_rest_bars

    crypto = scope.crypto
    rb = LIVE.release_binding
    if rb is not None:
        release_binding.verify_manifest(
            REPO,
            Path(rb['manifest_path']),
            rb['manifest_sha256'],
            frozen_pins_path=P0 / 'source-integrity.json',
            expected_release_id=rb['release_id'],
            expected_commit_sha=rb['commit_sha'],
            check_git_head=True,
            require_signature=True,
        )
        head = rb['commit_sha']
    else:
        root, head = subprocess.check_output(
            ['git','--no-optional-locks','-c',f'safe.directory={REPO.as_posix()}',
             '-C',str(REPO),'rev-parse','--show-toplevel','HEAD'],
            cwd=REPO,text=True,timeout=5).splitlines()
        require(Path(root).resolve()==REPO and head==BASE, 'FIXED_REPOSITORY_MISMATCH')
    ensure_market_timezone()
    for path in (RUN,*RUN.parents):
        require(not (path.is_symlink() or path.is_junction()), 'OUTPUT_PATH_ALIAS')
    (RUN/'requests').mkdir(exist_ok=True)
    analysis_root = RUN/'step04-analysis'
    analysis_root.mkdir(exist_ok=True)
    db = scope.bus.Bus(RUN/'step02.sqlite')
    with scope.collector_lease(db.path):
        left = LIVE.register('collector',os.getpid(),parent=os.getppid())
        db.initialize()
        start = time.monotonic()
        transport = TrialTransport(scope,start+left,LIVE.id,ledger=LIVE)
        analyses = []

        def analyze(stage):
            now_dt = crypto.utcnow()
            with db.read() as reader:
                row = reader.execute(
                    "SELECT max(effective_available_at) FROM causal_time_records WHERE qualification_status='QUALIFIED'"
                )[0]
                max_eff = row[0] if row else None
            if max_eff:
                eff_dt = datetime.fromisoformat(max_eff)
                wait_sec = (eff_dt - now_dt).total_seconds()
                if 0.0 <= wait_sec <= 0.5:
                    transport.sleep(wait_sec + 0.005)
                    now_dt = crypto.utcnow()
            at = crypto.iso(now_dt)
            result = evaluate_rest_bars(db, analysis_root/'step04-states.sqlite', at,
                                        transport.requests, RUN/'requests', require_macro=not sustained)
            path = analysis_root/f'{uuid4().hex}-{stage}.json'
            save(path, dict(run_id=transport.run_id, trigger=stage, step04=result))
            entry = dict(trigger=stage, asof=at, gate_status=result['gate_status'],
                         reason=result.get('reason'), blocked_track=result.get('blocked_track'),
                         state_id=result.get('state_id'), path=path.relative_to(RUN).as_posix())
            analyses.append(entry)
            transport.log('STEP04_ANALYSIS', **entry)
            try:
                if rest_analysis_feed.publish(RUN,path,feed=permits.FEEDS/LIVE.id):
                    transport.log('STEP04_VIEW_UPDATED', asof=at, path=entry['path'])
            except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
                transport.log('STEP04_VIEW_ERROR', reason=str(exc), path=entry['path'])
            if sustained and '4H' in str(stage) and entry['gate_status'] == 'READY':
                try:
                    from development.assembly import paper_closed_loop_v2 as pcl2
                    hook_res = pcl2.run_live_4h_shadow_and_paper_hook(db, RUN, at, trigger=str(stage))
                    transport.log(
                        'LIVE_4H_SHADOW_PAPER_HOOK',
                        trigger=stage,
                        issued_baselines=hook_res['issued_baseline_vintages'],
                        issued_slim=hook_res['issued_slim_step05_vintages'],
                        settled=hook_res['newly_settled_vintages'],
                        chain_ok=hook_res['step11_chain_ok'],
                        chain_count=hook_res['step11_chain_count'],
                    )
                except Exception as exc:
                    transport.log('LIVE_4H_SHADOW_PAPER_HOOK_ERROR', trigger=stage, reason=str(exc))
            print('Step04', stage, entry['gate_status'], entry['reason'] or entry['state_id'], flush=True)
            return result

        recovery = BarHeartbeatRecovery(db,transport,analyze)

        class AnalyzingCollector(scope.ScopedCollector):
            full_scan_active = False
            last_high_period_scan = None

            def bars(self, instrument, bar, tick=lambda:None):
                if sustained and zero_gap_single_page_eligible(db, crypto, instrument, bar, self.clock()):
                    prev_pages = self.pages
                    self.pages = 1
                    try:
                        return watch_track(transport,instrument,'BARS',super().bars,instrument,bar,tick,period=bar)
                    finally:
                        self.pages = prev_pages
                return watch_track(transport,instrument,'BARS',super().bars,instrument,bar,tick,period=bar)

            def fast_observation(self, instrument, kind, ttl):
                result = watch_track(transport,instrument,kind,self.once,kind,instrument)
                if result is not None:
                    advanced = crypto.iso(result[1]) if kind=='SETTLED_FUNDING' and result[2] else None
                    self.heartbeat(instrument+'|'+kind,result,ttl,advanced=advanced)

            def fast(self):
                if not candles_only:
                    if sustained:
                        for instrument in ASSETS:
                            for kind in ('TRADE','MARK'):
                                self.fast_observation(instrument,kind,120)
                        oi_status = crypto.status(db, self.clock())
                        for instrument in ASSETS:
                            if oi_status.get(instrument+'|OI', {}).get('state') != 'FRESH':
                                self.fast_observation(instrument,'OI',1800)
                    else:
                        super().fast()
                    if expanded:
                        for instrument in ASSETS:
                            observation = watch_track(transport,instrument,'BARS',tracks.minute_scan,
                                                      self,transport,crypto,instrument,period='1m')
                            if observation is not None:
                                transport.log('MINUTE_TRACK',instrument=instrument,**observation)
                elif self.full_scan_active:
                    return
                # Scan promptly after any tracked period closes instead of waiting
                # for the 15-minute full sweep.
                if check_and_trigger_closed_bars(self, db, crypto, ASSETS, PERIODS, self.clock(), analyze, recovery):
                    return
                if not self.full_scan_active:
                    recovery.tick(self.bars)

            def repair_minute(self, instrument, tick):
                gaps = tracks.minute_gaps(db,crypto,instrument,self.clock())
                if gaps and any(gap['repairable'] for gap in gaps):
                    tick()
                    result = watch_track(transport,instrument,'BARS',tracks.minute_scan,
                                         self,transport,crypto,instrument,period='1m',backfill=True)
                    after = tracks.minute_gaps(db,crypto,instrument,self.clock())
                    transport.log('MINUTE_BACKFILL',instrument=instrument,before=gaps,after=after,result=result)
                elif gaps:
                    transport.log('MINUTE_UNRESOLVED_GAPS',instrument=instrument,gaps=gaps)

            def slow(self, tick):
                self.full_scan_active = True
                try:
                    if candles_only:
                        for instrument in ASSETS:
                            for period in PERIODS:
                                self.bars(instrument,period,tick)
                    elif sustained:
                        heal_incomplete_warmup_tracks(scope, db, transport, ASSETS, PERIODS)
                        mono_now = self.mono()
                        high_due = (
                            self.last_high_period_scan is None
                            or (mono_now - self.last_high_period_scan) >= SUSTAINED_HIGH_PERIOD_INTERVAL_SECONDS
                        )
                        for instrument in ASSETS:
                            for period in (*PERIODS,*tracks.EXTRA_FROZEN_BARS):
                                if period in ('4H', '1D') and not high_due and zero_gap_single_page_eligible(db, crypto, instrument, period, self.clock()):
                                    continue
                                self.bars(instrument,period,tick)
                            for kind in ('OI',*tracks.FUNDING):
                                tick()
                                self.fast_observation(instrument,kind,1800)
                            self.repair_minute(instrument,tick)
                        if high_due:
                            self.last_high_period_scan = mono_now
                        transport.log('SUSTAINED_TRACK_STATES',tracks=crypto.status(db,crypto.utcnow()))
                    else:
                        super().slow(tick)
                        if expanded:
                            for instrument in ASSETS:
                                for period in tracks.EXTRA_FROZEN_BARS:
                                    self.bars(instrument,period,tick)
                                for kind in tracks.FUNDING:
                                    tick()
                                    result = self.once(kind,instrument)
                                    advanced = crypto.iso(result[1]) if kind=='SETTLED_FUNDING' and result[2] else None
                                    self.heartbeat(instrument+'|'+kind,result,1800,advanced=advanced)
                    recovery.after_scan(analyze('candle-poll'))
                finally:
                    self.full_scan_active = False

        transport.log('LIVE_COLLECTOR_STARTED', max_gets=PROFILE.max_gets, remaining_seconds=left, head=head,
                      collector_pid=os.getpid(), prior_spent=LIVE.status()['spent'], run_scope=LIVE.run_scope)
        print('Step02 REST trial started:',RUN,flush=True)
        reason = 'SCHEDULER_RETURNED'
        history = None
        try:
            collector = AnalyzingCollector(db,transport,clock=transport.clock,sleep=transport.sleep,
                                           monotonic=time.monotonic)
            state = LIVE.status()
            if not (candles_only or sustained) and not state['qualified']:
                require(state['spent']==0, 'LIVE_FAST_PROBE_INTERRUPTED_REQUIRES_NEW_GRANT')
                observations = []
                for kind,instrument in permits.PROBE:
                    observation = collector.once(kind,instrument)
                    collector.heartbeat(instrument+'|'+kind,observation,1800 if kind=='OI' else 120)
                    data = dict(kind=kind,instrument=instrument,slot=LIVE.status()['spent'],
                                accepted=bool(observation[2]) and observation[4] is None,
                                reason=observation[4],raw_id=observation[0])
                    receipt = transport.requests[-1]
                    raw_file = RUN/'requests'/f"{receipt['sequence']:03d}"/'response.bin'
                    data.update(tracks.fast_clock_details(crypto,raw_file.read_bytes(),receipt))
                    observations.append(data)
                    transport.log('FAST_TIME_QUALIFICATION',**data)
                    if not data['accepted'] and (LIVE.probe_policy!='track-coverage' or data['reason']!='FUTURE_MARKET_EVENT'):
                        save(RUN/'fast-probe-observations.json',dict(policy=LIVE.probe_policy,slots=observations))
                        raise TrialStop('LIVE_FAST_TIME_REJECTED:'+str(observation[4]))
                save(RUN/'fast-probe-observations.json',dict(policy=LIVE.probe_policy,slots=observations))
                if LIVE.probe_policy=='track-coverage':
                    health = crypto.status(db,crypto.utcnow())
                    unavailable = sorted(f'{asset}|{kind}' for kind,asset in set(permits.PROBE)
                                         if health[f'{asset}|{kind}']['state']!='FRESH')
                    require(not unavailable, 'LIVE_FAST_PROBE_TRACK_NOT_FRESH:'+','.join(unavailable))
                LIVE.qualify(os.getpid(),observations=observations)
                transport.log('FAST_TIME_QUALIFIED', slots=12,policy=LIVE.probe_policy,
                              accepted=sum(row['accepted'] for row in observations))
            history_path = RUN/'historical-warmup.json'
            # The periodic collector caps its bootstrap at 100. Use the established
            # 152-bar historical importer before scheduling the periodic collector.
            if not history_path.is_file():
                transport.ingest_role = 'HISTORICAL_IMPORT'
                try:
                    limit = len(ASSETS)*len(PERIODS)*scope.warmup.PAGES
                    if sustained:
                        history = run_sustained_warmup(scope, db, transport, ASSETS, PERIODS)
                    else:
                        history = scope.historical_coverage(
                            db, transport, clock=transport.clock, sleep=transport.sleep,request_limit=limit)
                finally:
                    transport.ingest_role = 'DIRECT'
                save(history_path, history)
            else:
                history = load(history_path)
            recovery.after_scan(analyze('historical-warmup'))
            if sustained:
                schedule_sustained(collector)
            else:
                crypto.schedule(collector)
        except TrialStop as stop:
            reason = str(stop)
        except KeyboardInterrupt:
            reason = 'OPERATOR_STOP'
        except (ValueError,OSError,sqlite3.Error) as exc:
            reason = 'COLLECTOR_ERROR:'+str(exc)
        elapsed = round(time.monotonic()-start,3)
        final_clock_preflight_ok = LIVE.verify_clock_preflight() if sustained else None
        if candles_only or (sustained and final_clock_preflight_ok) or LIVE.status()['qualified']:
            analyze('trial-ended')
        LIVE.close(reason)
        transport.log('TRIAL_FINISHED', stop_reason=reason, request_slots=LIVE.status()['spent'])
        checkpoint = db.checkpoint()
        result = summarize(scope,db,transport,reason)
        result['polling_elapsed_seconds'] = elapsed
        result['historical_warmup'] = 'historical-warmup.json' if history is not None else None
        result['step04_analysis'] = analyses
        result['fast_time_qualified'] = LIVE.status()['qualified']
        result['clock_preflight_verified'] = final_clock_preflight_ok
        result['fast_probe_policy'] = None if candles_only else LIVE.probe_policy
        result['run_scope'] = LIVE.run_scope
        result['wal_checkpoint'] = dict(zip(('busy','log_frames','checkpointed_frames'),checkpoint))
        tmp_result = RUN/'result.json.tmp'
        save(tmp_result, result)
        os.replace(tmp_result, RUN/'result.json')
    seal(result)
    print(result.get('handoff_verdict',reason),'requests',result['request_slots_consumed'],
          'confirmed sends',result['get_send_confirmations'],
          RUN/'result.json',flush=True)
    return 0 if reason in ('DURATION_LIMIT','REQUEST_LIMIT','OPERATOR_STOP') else 2


if __name__=='__main__':
    try:
        if len(sys.argv)==3 and sys.argv[1]=='--live-collector':
            configure_live(sys.argv[2])
            raise SystemExit(main())
        if len(sys.argv)==4 and sys.argv[1]=='--live-request':
            configure_live(sys.argv[3])
            raise SystemExit(worker(int(sys.argv[2])))
        raise ValueError('USE_RUN_WITH_NEW_APPROVAL')
    except (ValueError,OSError,sqlite3.Error,subprocess.SubprocessError) as exc:
        print('BLOCKED',str(exc),file=sys.stderr)
        raise SystemExit(2)
