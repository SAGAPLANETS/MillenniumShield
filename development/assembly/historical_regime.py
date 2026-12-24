"""Step 02 -> Step 04 real historical coverage, continuity, receipt authentication, Plan B 6-track collector, and regime integration for V1.

Reuses frozen development/collectors/crypto_collector.py, development/collectors/crypto_warmup.py,
development/bus/schema.py, development/forecast/evidence/step05_phase4/verify_archive.py,
development/forecast/step05_phase5_bridge.py, development/regime/step04_adapter.py, and
development/regime/aegis_w3_regime.py without modifying any frozen source or initiating
unauthorized external HTTP requests.

Strict Synthetic vs. Real Provenance Boundary (Requirement 4):
- Synthetic 152-bar test fixtures MUST carry explicit synthetic markers (e.g., source_type='SYNTHETIC_REPLAY'
  or request['synthetic_test_only']=True / receipt_key prefix 'SYNTHETIC_TEST_ONLY|') and MUST NEVER
  impersonate real OKX receipts or be admitted as real Step 04 evidence in `evaluate_step02_to_step04()`.
- If an attached external database (--step02-db) contains any synthetic receipt or synthetic marker,
  it is strictly rejected from real Step 04 admission (`REJECTED_SYNTHETIC_TEST_DATA_NOT_REAL_OKX_RECEIPT`).
- Real Step 04 admission requires verified OKX HTTP receipts (raw bytes SHA256 match, HTTP 200, Date header
  clock check <= 15s, OHLCV domain & confirm='1' validation via frozen crypto_collector.decode / crypto_warmup.decode,
  exact interval boundary alignment, and step-by-step continuity across >= 152 closed bars per track).

Plan B Controlled Latest 6-Track Window Collection (Steps 2-4):
- Reuses frozen `crypto_warmup.Transport(approval_record)` and `crypto_warmup.Backfill(db, transport, limit=6).page('BARS', inst, period, None)`
  (or `crypto_warmup.target('BARS', inst, period, None)` + `crypto_warmup.decode`) ONLY for the 6 required tracks:
  `BTC-USDT-SWAP` x (`1H`, `4H`, `1D`) and `ETH-USDT-SWAP` x (`1H`, `4H`, `1D`).
- NEVER calls `crypto_warmup.main()`, which would collect extra intervals (`15m`, `1Dutc`), `OI_1H`, and `SETTLED_FUNDING`.
- Enforces hard budget: at most 1 request per track, max 6 GET requests total, max 4 MiB (4,194,304 bytes) cumulative response body,
  0 automatic retries, 0 pagination (`cursor=None`), 0 fallback providers, and mandatory explicit `--teacher-approval-record` before any GET.
"""
import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import email.utils
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from urllib.parse import parse_qs, urlsplit

from ..forecast import step05_phase5_bridge as bridge
from ..forecast.evidence.step05_phase4 import verify_archive as archive
from ..regime import aegis_w3_regime as w3
from ..regime import step04_adapter as regime
bus = regime.bus

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STEP02_ZIP_PATH = HERE / 'inputs/step02-original.zip'
STEP02_ZIP_SHA256 = archive.ZIP_SHA
STEP02_LIVE_DB_SHA256 = archive.DB_SHA
STEP04_ADAPTER_PATH = ROOT / 'development/regime/step04_adapter.py'
STEP04_ADAPTER_SHA256 = json.loads((HERE / 'source_manifest.json').read_text(encoding='utf-8'))['files']['development/regime/step04_adapter.py']['sha256']
W3_REGIME_PATH = ROOT / 'development/regime/aegis_w3_regime.py'
W3_REGIME_SHA256 = regime.W3_SHA

REQUIRED_BARS_PER_TRACK = regime.WINDOW  # 152
TRACK_LIST = tuple((inst, period) for inst in regime.crypto.ASSETS for period in regime.PERIODS)

PLAN_B_MAX_GET_REQUESTS = 6
PLAN_B_MAX_REQUESTS_PER_TRACK = 1
PLAN_B_MAX_CUMULATIVE_BYTES = 4 * 1024 * 1024  # 4 MiB = 4,194,304 bytes
PLAN_B_TRACKS = (
    ('BTC-USDT-SWAP', '1H'),
    ('BTC-USDT-SWAP', '4H'),
    ('BTC-USDT-SWAP', '1D'),
    ('ETH-USDT-SWAP', '1H'),
    ('ETH-USDT-SWAP', '4H'),
    ('ETH-USDT-SWAP', '1D'),
)
PLAN_B_REQUEST_MANIFEST = tuple(
    dict(
        order=idx,
        instrument=inst,
        interval=period,
        host=regime.crypto.HOST,
        method='GET',
        endpoint_path=regime.warmup.target('BARS', inst, period, None),
        full_url=f"https://{regime.crypto.HOST}{regime.warmup.target('BARS', inst, period, None)}",
        limit=regime.warmup.LIMITS['BARS'],
        cursor=None,
        max_requests=PLAN_B_MAX_REQUESTS_PER_TRACK,
        retries=0,
    )
    for idx, (inst, period) in enumerate(PLAN_B_TRACKS, 1)
)

BACKFILL_PLAN_A_ANCHOR_20261115 = (
    dict(instrument='ETH-USDT-SWAP', interval='1H', existing_closed_bars=99, missing_closed_bars=53,
         existing_first_open_utc='2026-11-10T22:00:00.000000+00:00', existing_last_close_utc='2026-11-15T01:00:00.000000+00:00',
         required_older_open_utc='2026-11-08T17:00:00.000000+00:00', required_older_close_utc='2026-11-10T22:00:00.000000+00:00',
         after_cursor_ms=1794348000000),
    dict(instrument='ETH-USDT-SWAP', interval='4H', existing_closed_bars=99, missing_closed_bars=53,
         existing_first_open_utc='2026-10-29T12:00:00.000000+00:00', existing_last_close_utc='2026-11-15T00:00:00.000000+00:00',
         required_older_open_utc='2026-10-20T16:00:00.000000+00:00', required_older_close_utc='2026-10-29T12:00:00.000000+00:00',
         after_cursor_ms=1793275200000),
    dict(instrument='ETH-USDT-SWAP', interval='1D', existing_closed_bars=99, missing_closed_bars=53,
         existing_first_open_utc='2026-08-07T16:00:00.000000+00:00', existing_last_close_utc='2026-11-14T16:00:00.000000+00:00',
         required_older_open_utc='2026-06-15T16:00:00.000000+00:00', required_older_close_utc='2026-08-07T16:00:00.000000+00:00',
         after_cursor_ms=1786118400000),
    dict(instrument='BTC-USDT-SWAP', interval='1H', existing_closed_bars=99, missing_closed_bars=53,
         existing_first_open_utc='2026-11-10T22:00:00.000000+00:00', existing_last_close_utc='2026-11-15T01:00:00.000000+00:00',
         required_older_open_utc='2026-11-08T17:00:00.000000+00:00', required_older_close_utc='2026-11-10T22:00:00.000000+00:00',
         after_cursor_ms=1794348000000),
    dict(instrument='BTC-USDT-SWAP', interval='4H', existing_closed_bars=99, missing_closed_bars=53,
         existing_first_open_utc='2026-10-29T12:00:00.000000+00:00', existing_last_close_utc='2026-11-15T00:00:00.000000+00:00',
         required_older_open_utc='2026-10-20T16:00:00.000000+00:00', required_older_close_utc='2026-10-29T12:00:00.000000+00:00',
         after_cursor_ms=1793275200000),
    dict(instrument='BTC-USDT-SWAP', interval='1D', existing_closed_bars=99, missing_closed_bars=53,
         existing_first_open_utc='2026-08-07T16:00:00.000000+00:00', existing_last_close_utc='2026-11-14T16:00:00.000000+00:00',
         required_older_open_utc='2026-06-15T16:00:00.000000+00:00', required_older_close_utc='2026-08-07T16:00:00.000000+00:00',
         after_cursor_ms=1786118400000),
)


def _sha256_file(path):
    p = Path(path)
    if p.is_symlink() or not p.is_file():
        raise ValueError('INVALID_FILE_PATH:' + str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()


def is_synthetic_receipt(raw_row):
    """Detect any synthetic or test-generated receipt so it can NEVER be admitted as real OKX history."""
    if raw_row['source_type'] == 'SYNTHETIC_REPLAY':
        return True
    key = str(raw_row['receipt_key'] or '')
    if key.startswith(('SYNTHETIC', 'TEST', 'fixture-', 'warmup152-')):
        return True
    try:
        req = json.loads(raw_row['request_json'])
    except Exception:
        return True
    if req.get('synthetic_test_only') is True or req.get('ingest_role') == 'SYNTHETIC_FIXTURE':
        return True
    if raw_row['source_type'] in (regime.crypto.REAL, regime.GRADE):
        is_transport_error = (
            req.get('error') is not None
            and raw_row['http_status'] is None
            and len(raw_row['body'] or b'') == 0
        )
        if not is_transport_error and not req.get('http_date'):
            return True
    return False


def authenticate_real_bars_receipt(raw_row, inst, period):
    """Authenticate a single OKX BARS raw receipt and verify every closed bar (OHLC, boundary, continuity)."""
    if is_synthetic_receipt(raw_row):
        raise ValueError('SYNTHETIC_RECEIPT_REJECTED_FROM_REAL_STEP04:' + str(raw_row['receipt_key']))
    if raw_row['source'] != 'OKX' or raw_row['http_status'] != 200:
        raise ValueError('INVALID_OKX_HTTP_RECEIPT_STATUS')
    if raw_row['source_type'] not in (regime.crypto.REAL, regime.GRADE):
        raise ValueError('INVALID_REAL_SOURCE_TYPE:' + str(raw_row['source_type']))
    body = raw_row['body']
    if not isinstance(body, bytes) or not (0 < len(body) <= regime.crypto.CAP):
        raise ValueError('INVALID_RAW_BODY_BYTES')
    actual_sha = hashlib.sha256(body).hexdigest()
    if actual_sha != raw_row['sha256']:
        raise ValueError('RAW_BODY_SHA_MISMATCH:' + str(raw_row['receipt_key']))

    req = json.loads(raw_row['request_json'])
    if (req.get('host') != regime.crypto.HOST or req.get('method') != 'GET'
            or req.get('kind') != 'BARS' or req.get('error') is not None):
        raise ValueError('INVALID_REQUEST_CONTRACT:' + str(raw_row['receipt_key']))

    http_date_str = req.get('http_date')
    if not http_date_str:
        raise ValueError('MISSING_OKX_HTTP_DATE_HEADER:' + str(raw_row['receipt_key']))
    try:
        http_dt = email.utils.parsedate_to_datetime(http_date_str)
    except (TypeError, ValueError, IndexError) as exc:
        raise ValueError('INVALID_OKX_HTTP_DATE_HEADER') from exc
    rx_dt = datetime.fromisoformat(bus.stamp(raw_row['system_received_at']))
    if http_dt.tzinfo is None or abs((http_dt - rx_dt).total_seconds()) > 15:
        raise ValueError('HTTP_DATE_CLOCK')
    started_str = req.get('started_at')
    if started_str:
        started_dt = datetime.fromisoformat(bus.stamp(started_str))
        if started_dt > rx_dt:
            raise ValueError('RECEIPT_STARTED_AFTER_RECEIVED')

    historical, cursor = regime._request_cursor(req, inst, period)
    decoder = regime.warmup.decode if historical else regime.crypto.decode
    parsed, oldest_cursor = decoder(body, 'BARS', inst, period, rx_dt, cursor)

    payload = json.loads(body, object_pairs_hook=regime.crypto.unique_pairs)
    seen_ms = set()
    closed_count_raw = 0
    unclosed_count_raw = 0
    for entry in payload['data']:
        ts_ms = int(entry[0])
        if ts_ms in seen_ms:
            raise ValueError('DUPLICATE_RAW_BAR_OPEN_MS')
        seen_ms.add(ts_ms)
        if entry[8] == '1':
            closed_count_raw += 1
        elif entry[8] == '0':
            unclosed_count_raw += 1
        else:
            raise ValueError('INVALID_CONFIRM_FLAG')
        o, h, l, c, vol = map(Decimal, entry[1:6])
        if not (0 < l <= min(o, c) <= max(o, c) <= h and vol >= 0):
            raise ValueError('INVALID_BAR_OHLCV_DOMAIN')

    return dict(
        raw_id=raw_row['id'],
        receipt_key=raw_row['receipt_key'],
        sha256=actual_sha,
        source_type=raw_row['source_type'],
        source=raw_row['source'],
        http_status=raw_row['http_status'],
        system_received_at=raw_row['system_received_at'],
        http_date=http_date_str,
        http_date_skew_seconds=round(abs((http_dt - rx_dt).total_seconds()), 6),
        request_path=req.get('path'),
        ingest_role=req.get('ingest_role', 'DIRECT'),
        approval_record=req.get('approval_record'),
        historical=historical,
        cursor_ms=cursor,
        raw_total_rows=len(payload['data']),
        raw_closed_rows=closed_count_raw,
        raw_unclosed_rows=unclosed_count_raw,
        closed_bars_decoded=len(parsed),
        oldest_open_ms=oldest_cursor,
        parsed_rows=parsed,
    )


PLAN_B_STREAM_CHUNK_BYTES = 16 * 1024  # 16 KiB streaming chunks
PLAN_B_HTTP_TIMEOUT_SECONDS = 20


def diagnose_plan_b_network_environment(host=regime.crypto.HOST, port=443, *, probe_dns=False):
    """Diagnose runtime environment variables and optional DNS resolution status for Plan B."""
    import socket
    managed_keys = ('CODEX_PRIMARY_RUNTIME_ROOT', 'CODEX_NETWORK_PROXY_ACTIVE', 'CODEX_SANDBOX_NETWORK_DISABLED')
    proxy_keys = ('HTTPS_PROXY', 'https_proxy', 'ALL_PROXY', 'all_proxy', 'HTTP_PROXY', 'http_proxy')
    managed_vars = sorted(k for k in managed_keys if k in os.environ)
    proxy_vars = sorted(k for k in proxy_keys if k in os.environ)
    resolv_nameservers = []
    resolv_path = Path('/etc/resolv.conf')
    if resolv_path.is_file():
        for line in resolv_path.read_text(encoding='utf-8', errors='replace').splitlines():
            s = line.strip()
            if s.startswith('nameserver'):
                parts = s.split()
                if len(parts) >= 2:
                    resolv_nameservers.append(parts[1])
    dns_status = 'NOT_PROBED'
    dns_error = None
    dns_errno = None
    if probe_dns:
        try:
            socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            dns_status = 'RESOLVED'
        except socket.gaierror as exc:
            dns_status = 'DNS_UNRESOLVABLE_GAIERROR'
            dns_errno = getattr(exc, 'errno', None)
            dns_error = str(exc)
        except OSError as exc:
            dns_status = 'SOCKET_OSERROR:' + type(exc).__name__
            dns_errno = getattr(exc, 'errno', None)
            dns_error = str(exc)
    return dict(
        target_host=host,
        target_port=port,
        managed_env_detected=managed_vars,
        proxy_env_detected=proxy_vars,
        public_transport_env_clear=(not managed_vars and not proxy_vars),
        resolv_nameservers=resolv_nameservers,
        dns_status=dns_status,
        dns_errno=dns_errno,
        dns_error=dns_error,
    )


def _read_bounded_stream_chunks(
    read_callable,
    *,
    cumulative_bytes_read,
    max_cumulative_bytes,
    chunk_size=PLAN_B_STREAM_CHUNK_BYTES,
    per_response_cap=regime.crypto.CAP,
    content_length=None,
):
    """Read from a response stream in bounded chunks with exact byte accounting.

    Fixes the 1-byte cumulative counting discrepancy when a single response exceeds `per_response_cap` (262,144 bytes):
    computes `allowed_cap = max(0, cap + 1 - len(buf))` and `taken = chunk[:allowed_cap]` BEFORE mutating `buf`,
    so `cumulative_bytes_read` is incremented by the exact `len(taken)` bytes appended to `buf` (e.g. +1 byte when
    transitioning from 262,144 to 262,145 bytes), keeping `cumulative_bytes_read` 100% equal to the sum of stored
    response body lengths.
    """
    buf = bytearray()
    stream_budget_exceeded = False
    while True:
        remaining_global = max_cumulative_bytes - cumulative_bytes_read
        steps = [chunk_size, max(1, remaining_global + 1)]
        if per_response_cap is not None:
            remaining_cap = per_response_cap - len(buf)
            steps.append(max(1, remaining_cap + 1))
        step = min(steps)
        chunk = read_callable(step)
        if not chunk:
            break
        if per_response_cap is not None and len(buf) + len(chunk) > per_response_cap:
            allowed_cap = max(0, per_response_cap + 1 - len(buf))
            if cumulative_bytes_read + allowed_cap <= max_cumulative_bytes:
                taken = chunk[:allowed_cap]
                buf.extend(taken)
                cumulative_bytes_read += len(taken)
                return bytes(buf), 'HISTORY_HTTP_OR_SIZE', cumulative_bytes_read, False
        if cumulative_bytes_read + len(chunk) > max_cumulative_bytes:
            allowed = max(0, max_cumulative_bytes - cumulative_bytes_read)
            if allowed > 0:
                taken = chunk[:allowed]
                buf.extend(taken)
                cumulative_bytes_read += len(taken)
            stream_budget_exceeded = True
            return bytes(buf), 'PLAN_B_4MIB_STREAM_BUDGET_EXCEEDED', cumulative_bytes_read, stream_budget_exceeded
        buf.extend(chunk)
        cumulative_bytes_read += len(chunk)
    # HTTPResponse.length is captured BEFORE reads. Non-zero means a declared
    # body size, not an incomplete response; compare the bytes actually read.
    if content_length is not None and len(buf) != content_length:
        return bytes(buf), 'INCOMPLETE_HTTP_BODY', cumulative_bytes_read, False
    return bytes(buf), None, cumulative_bytes_read, False


class PlanBStreamingBudgetTransport(regime.warmup.Transport):
    """Subclass of frozen crypto_warmup.Transport that enforces per-response 262,144B CAP and 4 MiB cumulative budget in-stream."""

    def __init__(self, approval_record, *, max_cumulative_bytes=PLAN_B_MAX_CUMULATIVE_BYTES,
                 chunk_size=PLAN_B_STREAM_CHUNK_BYTES, per_response_cap=regime.crypto.CAP):
        super().__init__(approval_record)
        self.max_cumulative_bytes = max_cumulative_bytes
        self.chunk_size = chunk_size
        self.per_response_cap = per_response_cap
        self.cumulative_bytes_read = 0
        self.stream_budget_exceeded = False

    def read_stream_with_budget(self, read_callable, content_length=None):
        """Read from an HTTP response stream in bounded chunks, cutting off immediately if 4 MiB or 262,144B CAP is exceeded."""
        data, err, self.cumulative_bytes_read, exceeded = _read_bounded_stream_chunks(
            read_callable,
            cumulative_bytes_read=self.cumulative_bytes_read,
            max_cumulative_bytes=self.max_cumulative_bytes,
            chunk_size=self.chunk_size,
            per_response_cap=self.per_response_cap,
            content_length=content_length,
        )
        if exceeded:
            self.stream_budget_exceeded = True
        return data, err

    def get(self, kind, inst, bar, cursor):
        import http.client
        path = regime.warmup.target(kind, inst, bar, cursor)
        conn = http.client.HTTPSConnection(regime.crypto.HOST, 443, timeout=PLAN_B_HTTP_TIMEOUT_SECONDS)
        try:
            conn.request('GET', path, headers={'Accept': 'application/json', 'Accept-Encoding': 'identity'})
            res = conn.getresponse()
            try:
                data, stream_err = self.read_stream_with_budget(res.read, getattr(res, 'length', None))
            except http.client.IncompleteRead as e:
                partial = e.partial or b''
                allowed = max(0, self.max_cumulative_bytes - self.cumulative_bytes_read)
                clipped = partial[:allowed]
                self.cumulative_bytes_read += len(clipped)
                err = 'PLAN_B_4MIB_STREAM_BUDGET_EXCEEDED' if len(partial) > allowed else 'INCOMPLETE_HTTP_BODY'
                if err == 'PLAN_B_4MIB_STREAM_BUDGET_EXCEEDED':
                    self.stream_budget_exceeded = True
                return res.status, clipped, res.getheader('Date'), err
            return res.status, data, res.getheader('Date'), stream_err
        finally:
            conn.close()


class PlanBStreamingTransportWrapper:
    """Wrap any injected transport so streaming chunk reads enforce per-response CAP (262,144B) and 4 MiB cumulative cap mid-stream."""

    def __init__(self, inner_transport, *, max_cumulative_bytes=PLAN_B_MAX_CUMULATIVE_BYTES,
                 chunk_size=PLAN_B_STREAM_CHUNK_BYTES):
        self.inner = inner_transport
        self.mode = getattr(inner_transport, 'mode', None)
        self.approval = getattr(inner_transport, 'approval', None)
        self.max_cumulative_bytes = getattr(inner_transport, 'max_cumulative_bytes', max_cumulative_bytes)
        self.chunk_size = getattr(inner_transport, 'chunk_size', chunk_size)
        self.per_response_cap = getattr(inner_transport, 'per_response_cap', regime.crypto.CAP)
        self.cumulative_bytes_read = 0
        self.stream_budget_exceeded = False

    def _consume_stream_or_bytes(self, body_or_stream):
        import io
        if hasattr(body_or_stream, 'read'):
            read_fn = body_or_stream.read
        elif isinstance(body_or_stream, (list, tuple)):
            read_fn = io.BytesIO(b''.join(bytes(c) for c in body_or_stream)).read
        else:
            read_fn = io.BytesIO(bytes(body_or_stream or b'')).read
        data, err, self.cumulative_bytes_read, exceeded = _read_bounded_stream_chunks(
            read_fn,
            cumulative_bytes_read=self.cumulative_bytes_read,
            max_cumulative_bytes=self.max_cumulative_bytes,
            chunk_size=self.chunk_size,
            per_response_cap=self.per_response_cap,
            content_length=None,
        )
        if exceeded:
            self.stream_budget_exceeded = True
        return data, err

    def get(self, kind, inst, bar, cursor):
        res = self.inner.get(kind, inst, bar, cursor)
        status, body_or_stream, server_date = res[:3]
        err = res[3] if len(res) >= 4 else None
        data, stream_err = self._consume_stream_or_bytes(body_or_stream)
        return status, data, server_date, (stream_err or err)


def collect_plan_b_six_tracks_and_evaluate(
    db_path,
    *,
    authorized=False,
    approval_record=None,
    transport_factory=None,
    clock=regime.crypto.utcnow,
    sleep=time.sleep,
    evaluation_now=None,
    requested_tracks=None,
):
    """Execute Plan B latest 6-track K-line collection, receipt authentication, and frozen Step04 calculation.

    Rules enforced (Steps 2, 3, 4 & V1 Targeted Fix Requirements):
    1. Refuses to execute any network GET unless `authorized=True` and a valid `approval_record` string is provided.
    2. Uses a brand-new isolated Bus v4 database (`db_path` must not exist); never touches the 2026-11-15 archive.
    3. Reuses frozen `crypto_warmup.Transport(approval_record)` (via `PlanBStreamingBudgetTransport`) and
       `crypto_warmup.Backfill(db, transport, limit=6).page('BARS', inst, period, None)` ONLY for the 6 required tracks
       (`BTC-USDT-SWAP` & `ETH-USDT-SWAP` x `1H`, `4H`, `1D`, `cursor=None`, `limit=300`). Never calls `crypto_warmup.main()`.
    4. Enforces the 4 MiB (4,194,304 bytes) cumulative response budget IN-STREAM during chunk reception,
       and aborts immediately on the first unresolvable host DNS failure (`gaierror`) instead of mechanically
       repeating 5 more failed attempts against the same unresolvable host.
    5. Explicitly separates `transport_failure_receipts` (`http_status is None`) from `http_response_error_receipts`
       (`http_status is not None` but failed status/budget/clock/bar validation) and `track_receipts` (authenticated HTTP 200).
    6. Calls unchanged frozen `step04_adapter.evaluate_and_store()` at the actual reception anchor (`decision_asof`)
       and `step04_adapter.evaluate()` at `evaluation_now`, while locking Step05 to ABSTAIN, direction to WAIT,
       and FORMAL_TRADE_PERMISSION to DENY.
    """
    if not authorized or not approval_record:
        raise PermissionError('PLAN_B_NOT_AUTHORIZED_BY_TEACHER_YET')
    selected = PLAN_B_TRACKS if requested_tracks is None else tuple(tuple(t) for t in requested_tracks)
    if not selected or len(set(selected))!=len(selected) or any(t not in PLAN_B_TRACKS for t in selected):
        raise ValueError('INVALID_PLAN_B_REQUESTED_TRACK_SUBSET')
    request_limit = len(selected)
    db_path = Path(db_path)
    if db_path.exists() or any(Path(str(db_path) + s).exists() for s in ('-wal', '-shm', '-journal')):
        raise ValueError('PLAN_B_DB_ALREADY_EXISTS_USE_NEW_ISOLATED_DB')

    raw_transport = (
        transport_factory(approval_record)
        if transport_factory is not None
        else PlanBStreamingBudgetTransport(approval_record)
    )
    if getattr(raw_transport, 'mode', None) != regime.crypto.REAL:
        raise ValueError('PLAN_B_REQUIRES_REAL_OBSERVED_UNVERIFIED_TRANSPORT_MODE')
    transport = (
        raw_transport
        if isinstance(raw_transport, PlanBStreamingBudgetTransport)
        else PlanBStreamingTransportWrapper(raw_transport)
    )

    db = bus.Bus(db_path)
    db.initialize()
    backfill = regime.warmup.Backfill(
        db,
        transport,
        clock=clock,
        sleep=sleep,
        limit=request_limit,
    )

    cumulative_bytes = 0
    requests_sent = 0
    track_receipts = []
    transport_failure_receipts = []
    http_response_error_receipts = []
    track_errors = []
    aborted_early = False
    abort_reason = None
    skipped_tracks = []
    pins = {}

    for idx, (inst, period) in enumerate(selected):
        track_key = f'{inst}|{period}'
        if requests_sent >= request_limit:
            track_errors.append(dict(track=track_key, error='PLAN_B_MAX_6_GET_BUDGET_EXHAUSTED'))
            skipped_tracks.extend(f'{i}|{p}' for i, p in selected[idx:])
            break
        # Exactly 1 request for this track via frozen Backfill.page('BARS', inst, period, None)
        rid, received_dt, obs, older_cursor, page_error = backfill.page('BARS', inst, period, None)
        requests_sent = backfill.requests
        with db.read() as rd:
            raw_row = dict(rd.execute('SELECT * FROM raw_payloads WHERE id=?', (rid,))[0])
        req_meta = json.loads(raw_row['request_json'])
        body_len = len(raw_row['body'])
        cumulative_bytes = transport.cumulative_bytes_read

        if getattr(transport, 'stream_budget_exceeded', False) or page_error == 'PLAN_B_4MIB_STREAM_BUDGET_EXCEEDED':
            err_entry = dict(
                track=track_key,
                raw_id=rid,
                receipt_key=raw_row['receipt_key'],
                sha256=raw_row['sha256'],
                http_status=raw_row['http_status'],
                http_date=req_meta.get('http_date'),
                system_received_at=raw_row['system_received_at'],
                bytes=body_len,
                cumulative_bytes=cumulative_bytes,
                receipt_category=(
                    'TRANSPORT_FAILURE_NO_HTTP_RESPONSE'
                    if raw_row['http_status'] is None
                    else 'RECEIVED_HTTP_RESPONSE_REJECTED'
                ),
                error='PLAN_B_4MIB_STREAM_BUDGET_EXCEEDED',
            )
            track_errors.append(err_entry)
            if raw_row['http_status'] is None:
                transport_failure_receipts.append(err_entry)
            else:
                http_response_error_receipts.append(err_entry)
            aborted_early = True
            abort_reason = 'ABORTED_STREAM_4MIB_BUDGET_EXCEEDED'
            skipped_tracks = [f'{i}|{p}' for i, p in selected[idx + 1:]]
            break

        if page_error is not None:
            is_transport_failure = (raw_row['http_status'] is None)
            err_entry = dict(
                track=track_key,
                raw_id=rid,
                receipt_key=raw_row['receipt_key'],
                sha256=raw_row['sha256'],
                http_status=raw_row['http_status'],
                http_date=req_meta.get('http_date'),
                system_received_at=raw_row['system_received_at'],
                bytes=body_len,
                receipt_category=(
                    'TRANSPORT_FAILURE_NO_HTTP_RESPONSE'
                    if is_transport_failure
                    else 'RECEIVED_HTTP_RESPONSE_REJECTED'
                ),
                error=page_error,
            )
            track_errors.append(err_entry)
            if is_transport_failure:
                transport_failure_receipts.append(err_entry)
            else:
                http_response_error_receipts.append(err_entry)
            # If the target host DNS cannot be resolved (gaierror), abort immediately without exhausting remaining tracks
            if page_error == 'gaierror':
                aborted_early = True
                abort_reason = 'ABORTED_SAME_HOST_DNS_UNRESOLVABLE_GAIERROR'
                skipped_tracks = [f'{i}|{p}' for i, p in selected[idx + 1:]]
                break
            continue

        try:
            auth = authenticate_real_bars_receipt(raw_row, inst, period)
            if auth['closed_bars_decoded'] < REQUIRED_BARS_PER_TRACK:
                raise ValueError(f"INSUFFICIENT_CLOSED_BARS:{auth['closed_bars_decoded']}<{REQUIRED_BARS_PER_TRACK}")
            # Normalize closed bars into market_bars within the same isolated Bus v4 database
            with db.submit() as w:
                for table, event, fields in auth['parsed_rows']:
                    key = '|'.join(('OKX', inst, 'BARS', period, event))
                    old = w.latest(table, key)
                    if old and all(old[k] == v for k, v in fields.items()):
                        continue
                    w.append(
                        table,
                        record_key=key,
                        revision=old['revision'] + 1 if old else 1,
                        raw_id=rid,
                        event_time=event,
                        first_published_at=None,
                        system_received_at=raw_row['system_received_at'],
                        **fields,
                    )
            pins[raw_row['receipt_key']] = raw_row['sha256']
            track_receipts.append(dict(
                track=track_key,
                instrument=inst,
                interval=period,
                raw_id=rid,
                receipt_key=raw_row['receipt_key'],
                sha256=raw_row['sha256'],
                source_type=raw_row['source_type'],
                receipt_category='AUTHENTICATED_REAL_HTTP_200_RECEIPT',
                http_status=raw_row['http_status'],
                http_date=auth['http_date'],
                http_date_skew_seconds=auth['http_date_skew_seconds'],
                system_received_at=raw_row['system_received_at'],
                request_path=auth['request_path'],
                bytes=body_len,
                raw_total_rows=auth['raw_total_rows'],
                raw_closed_rows=auth['raw_closed_rows'],
                raw_unclosed_rows=auth['raw_unclosed_rows'],
                closed_bars_stored=auth['closed_bars_decoded'],
            ))
        except Exception as exc:
            err_entry = dict(
                track=track_key,
                raw_id=rid,
                receipt_key=raw_row['receipt_key'],
                sha256=raw_row['sha256'],
                http_status=raw_row['http_status'],
                http_date=req_meta.get('http_date'),
                system_received_at=raw_row['system_received_at'],
                bytes=body_len,
                receipt_category='RECEIVED_HTTP_RESPONSE_REJECTED',
                error=str(exc),
            )
            track_errors.append(err_entry)
            http_response_error_receipts.append(err_entry)

    db.checkpoint()

    # Determine reception anchor time (max system_received_at across the 6 receipts)
    if track_receipts:
        reception_asof = max(r['system_received_at'] for r in track_receipts)
    else:
        reception_asof = regime.crypto.iso(clock())
    eval_now = regime.crypto.iso(clock()) if evaluation_now is None else bus.stamp(evaluation_now)

    sidecar_path = db_path.with_name(db_path.stem + '_step04_sidecar.sqlite')
    regime_at_reception = regime.evaluate_and_store(db, sidecar_path, reception_asof, pins)
    regime_at_eval_now = regime.evaluate(db, eval_now, pins)

    net_diag = diagnose_plan_b_network_environment(
        probe_dns=False,
    )
    if any(e.get('error') == 'gaierror' for e in transport_failure_receipts):
        net_diag['dns_status'] = 'DNS_UNRESOLVABLE_GAIERROR_ON_FIRST_TRACK'

    return dict(
        schema='STEP02_TO_STEP04_PLAN_B_COLLECTION_RESULT_V1',
        status='PLAN_B_SIX_TRACK_STEP04_COMPUTED' if (
            not track_errors and len(track_receipts) == 6
            and regime_at_reception['gate_status'] in ('READY', 'DEGRADED')
        ) else 'PLAN_B_BLOCKED_OR_INCOMPLETE',
        approval_record=approval_record,
        database_path=str(db_path),
        database_sha256=_sha256_file(db_path),
        sidecar_path=str(sidecar_path) if sidecar_path.exists() else None,
        sidecar_sha256=_sha256_file(sidecar_path) if sidecar_path.exists() else None,
        sidecar_state_id=regime_at_reception.get('state_id'),
        requests_sent=requests_sent,
        max_requests_budget=request_limit,
        requested_tracks=[list(t) for t in selected],
        cumulative_response_bytes=cumulative_bytes,
        max_bytes_budget=PLAN_B_MAX_CUMULATIVE_BYTES,
        aborted_early=aborted_early,
        abort_reason=abort_reason,
        skipped_tracks=skipped_tracks,
        network_environment_diagnosis=net_diag,
        reception_anchor_utc=reception_asof,
        evaluation_wall_clock_utc=eval_now,
        track_receipts=track_receipts,
        transport_failure_receipts=transport_failure_receipts,
        http_response_error_receipts=http_response_error_receipts,
        track_errors=track_errors,
        approved_receipt_pins=pins,
        regime_at_reception=regime_at_reception,
        regime_at_evaluation_now=regime_at_eval_now,
        regime_feature_summary=_summarize_step04_features(regime_at_reception),
        distinction_contract=dict(
            historical_research_calculation=(
                'SUCCEEDED_AT_RECEPTION_ANCHOR'
                if regime_at_reception['gate_status'] in ('READY', 'DEGRADED')
                else 'BLOCKED:' + str(regime_at_reception.get('reason'))
            ),
            current_data_freshness=(
                'WITHIN_STEP04_BAR_TTL_AT_EVALUATION_NOW'
                if regime_at_eval_now['gate_status'] in ('READY', 'DEGRADED')
                else 'STALE_OR_BLOCKED_AT_EVALUATION_NOW:' + str(regime_at_eval_now.get('reason'))
            ),
            realtime_continuous_operation='NOT_RUNNING_ONE_SHOT_BOUNDED_POLL_ONLY',
            real_forecast_qualification='NOT_QUALIFIED_STEP05_ABSTAIN_LOCKED',
        ),
        step05_real_forecast='ABSTAIN',
        real_direction='WAIT',
        **regime.SAFETY,
    )


def import_authorized_real_backfill_receipts(source_zip_path, supplement_bundle_path, destination_db_path):
    """Build an isolated real historical Bus v4 research database combining Step 02 archive + authorized OKX backfill receipts."""
    source_zip_path = Path(source_zip_path)
    supplement_bundle_path = Path(supplement_bundle_path)
    destination_db_path = Path(destination_db_path)

    base_summary = bridge.materialize(source_zip_path, destination_db_path)
    db = bus.Bus(destination_db_path)
    pins = dict(base_summary['original_receipt_hashes'])

    bundle = json.loads(supplement_bundle_path.read_text(encoding='utf-8'))
    if not isinstance(bundle, dict) or 'receipts' not in bundle:
        raise ValueError('INVALID_SUPPLEMENT_BUNDLE_FORMAT')

    imported_receipts = []
    for item in bundle['receipts']:
        body_bytes = item['body'].encode('utf-8') if isinstance(item['body'], str) else bytes.fromhex(item['body_hex'])
        raw_candidate = dict(
            id=None,
            receipt_key=item['receipt_key'],
            source_type=item['source_type'],
            source=item.get('source', 'OKX'),
            http_status=item.get('http_status', 200),
            system_received_at=bus.stamp(item['system_received_at']),
            sha256=item['sha256'],
            request_json=bus.json_text(item['request']),
            body=body_bytes,
        )
        inst = item['instrument']
        period = item['interval']
        auth = authenticate_real_bars_receipt(raw_candidate, inst, period)
        with db.submit() as w:
            rid = w.raw(
                receipt_key=raw_candidate['receipt_key'],
                source_type=raw_candidate['source_type'],
                source=raw_candidate['source'],
                request=item['request'],
                http_status=raw_candidate['http_status'],
                system_received_at=raw_candidate['system_received_at'],
                sha256=raw_candidate['sha256'],
                body=body_bytes,
            )
            for table, event, fields in auth['parsed_rows']:
                key = '|'.join(('OKX', inst, 'BARS', period, event))
                old = w.latest(table, key)
                if old and all(old[k] == v for k, v in fields.items()):
                    continue
                w.append(
                    table,
                    record_key=key,
                    revision=old['revision'] + 1 if old else 1,
                    raw_id=rid,
                    event_time=event,
                    first_published_at=None,
                    system_received_at=raw_candidate['system_received_at'],
                    **fields,
                )
        pins[raw_candidate['receipt_key']] = raw_candidate['sha256']
        imported_receipts.append(dict(
            instrument=inst,
            interval=period,
            raw_id=rid,
            receipt_key=raw_candidate['receipt_key'],
            sha256=raw_candidate['sha256'],
            source_type=raw_candidate['source_type'],
            system_received_at=raw_candidate['system_received_at'],
            closed_bars_decoded=auth['closed_bars_decoded'],
        ))

    db.checkpoint()
    return dict(
        database_path=str(destination_db_path),
        database_sha256=_sha256_file(destination_db_path),
        approved_receipt_pins=pins,
        imported_receipts=imported_receipts,
    )


def inventory_saved_historical_sources():
    """Inventory all saved historical data sources in the repository and state whether they can supply Step 02->04 bars."""
    step02_exists = STEP02_ZIP_PATH.is_file() and not STEP02_ZIP_PATH.is_symlink()
    step02_sha = _sha256_file(STEP02_ZIP_PATH) if step02_exists else None
    if step02_sha != STEP02_ZIP_SHA256:
        raise ValueError('STEP02_ORIGINAL_ZIP_SHA_MISMATCH')

    ws_samples_path = ROOT / 'development/step10/ws_smoke_samples.json'
    ws_samples_sha = _sha256_file(ws_samples_path) if ws_samples_path.is_file() else None

    w8_demo_db_path = HERE / 'evidence/w6-demo/w8.sqlite'
    w8_demo_sha = _sha256_file(w8_demo_db_path) if w8_demo_db_path.is_file() else None

    return [
        dict(
            source_id='STEP02_ORIGINAL_ARCHIVE_ZIP',
            path='development/assembly/inputs/step02-original.zip',
            sha256=step02_sha,
            inner_database='live.sqlite',
            inner_database_sha256=STEP02_LIVE_DB_SHA256,
            source_type='REAL_OBSERVED_UNVERIFIED',
            origin='CI Run 43661835045 / Artifact 14140611257 (2026-11-15T01:10:53Z..59Z OKX public GET)',
            admitted_for_step02_04_bars=True,
            recovery_action=(
                'Originally stored only 3 closed bars/track (18 total) due to cold-start bootstrap=3 filter; '
                'frozen step05_phase5_bridge.materialize() recovers all 99 closed bars/track (594 total) '
                'from the 6 verified raw HTTP history-candles receipts (excluding 6 unclosed confirm=0 bars).'
            ),
            closed_bars_per_track=99,
            total_closed_bars_6_tracks=594,
        ),
        dict(
            source_id='STEP02_RAW_15M_AND_1DUTC_RECEIPTS',
            path='development/assembly/inputs/step02-original.zip::live.sqlite(raw_payloads id=5,9,13,17)',
            sha256=STEP02_LIVE_DB_SHA256,
            source_type='REAL_OBSERVED_UNVERIFIED',
            origin='Same 2026-11-15 Step 02 capture (15m and 1Dutc intervals, 99 closed bars each)',
            admitted_for_step02_04_bars=False,
            exclusion_reason=(
                'Different bar intervals (15m and 1Dutc); cannot supply or impute missing 1H, 4H, or UTC+8 1D '
                'bars from before 2026-11-10 / 2026-10-29 / 2026-08-07.'
            ),
            closed_bars_per_track=0,
            total_closed_bars_6_tracks=0,
        ),
        dict(
            source_id='STEP10B_ARCHIVED_WSS_SAMPLES',
            path='development/step10/ws_smoke_samples.json',
            sha256=ws_samples_sha,
            source_type='RESEARCH_IMPORT_UNVERIFIED',
            origin='CI Run 44877162049 / Artifact 14696457044 (2026-11-21T06:47:00.306Z OKX public WSS)',
            admitted_for_step02_04_bars=False,
            exclusion_reason='Contains 4 instant Trade/Mark WSS snapshots (market_snapshots), 0 OHLCV market_bars.',
            closed_bars_per_track=0,
            total_closed_bars_6_tracks=0,
        ),
        dict(
            source_id='W2_NORMALIZED_1H_HISTORICAL_ARCHIVE_METADATA',
            path='W2_NORMALIZED_DATA_AND_EVIDENCE.zip (referenced in aegis_w3_regime.py#L10-L12; binary not in repo/Drive)',
            sha256=w3.W2_ZIP_SHA,
            source_type='RESEARCH_IMPORT_UNVERIFIED',
            origin='Historical 1H-only dataset (2026-03-12T06:00:00Z to 2026-09-10T20:00:00Z, 4,383 1H bars)',
            admitted_for_step02_04_bars=False,
            exclusion_reason=(
                'Binary archive is not present in workspace/Drive; contains 1H bars only (no 4H or 1D raw OKX receipts); '
                'and ends 2026-09-10T20:00:00Z, leaving a >61-day gap before Step 02 1H start (2026-11-10T22:00:00Z).'
            ),
            closed_bars_per_track=0,
            total_closed_bars_6_tracks=0,
        ),
        dict(
            source_id='W8_DEMO_SYNTHETIC_SQLITE',
            path='development/assembly/evidence/w6-demo/w8.sqlite',
            sha256=w8_demo_sha,
            source_type='SYNTHETIC_REPLAY',
            origin='W6/W8 demo fixture (reconstructed from development/s1/fixtures/issue5/w8.sqlite.gz.part00..03)',
            admitted_for_step02_04_bars=False,
            exclusion_reason='SYNTHETIC_REPLAY forecast entries only (0 market_bars); strictly forbidden to mix with real history.',
            closed_bars_per_track=0,
            total_closed_bars_6_tracks=0,
        ),
    ]


def _audit_single_track(rd, inst, period, archive_track_meta, asof_dt, *, allow_empty=False):
    """Audit coverage, continuity, timestamps, receipts, and Step 04 152-bar deficit for one (inst, period) track."""
    width_sec = regime.crypto.WIDTH[period]
    rows = [dict(r) for r in rd.execute(
        """SELECT * FROM market_bars
           WHERE exchange='OKX' AND instrument=? AND interval=? AND price_basis='TRADE' AND closed=1
           ORDER BY open_at, revision""",
        (inst, period),
    )]
    if not rows:
        if not allow_empty:
            raise ValueError(f'EMPTY_TRACK_BARS:{inst}|{period}')
        raw_candidates = [dict(r) for r in rd.execute(
            "SELECT * FROM raw_payloads WHERE source='OKX' ORDER BY id"
        )]
        receipts = []
        contains_synthetic_receipt = False
        for raw in raw_candidates:
            actual_sha = hashlib.sha256(raw['body']).hexdigest()
            if actual_sha != raw['sha256']:
                raise ValueError('RAW_BODY_SHA_MISMATCH:' + raw['receipt_key'])
            req = json.loads(raw['request_json'])
            if req.get('inst_id') != inst or req.get('period') != period or req.get('kind') != 'BARS':
                continue
            synth = is_synthetic_receipt(raw)
            contains_synthetic_receipt = contains_synthetic_receipt or synth
            receipts.append(dict(
                raw_id=raw['id'],
                receipt_key=raw['receipt_key'],
                sha256=raw['sha256'],
                source_type=raw['source_type'],
                source=raw['source'],
                http_status=raw['http_status'],
                system_received_at=raw['system_received_at'],
                request_path=req.get('path'),
                ingest_role=req.get('ingest_role', 'DIRECT'),
                http_date=req.get('http_date'),
                approval_record=req.get('approval_record'),
                error=req.get('error'),
                is_synthetic_test_data=synth,
            ))
        return dict(
            track=f'{inst}|{period}',
            instrument=inst,
            period=period,
            price_basis='TRADE',
            source_type=receipts[-1]['source_type'] if receipts else 'NONE',
            contains_synthetic_test_data=contains_synthetic_receipt,
            source_role='TRANSPORT_BLOCKED_0_BARS',
            freshness='BLOCKED_NO_BARS_RECEIVED',
            originally_stored_in_v2_live_sqlite=0,
            recovered_closed_from_raw_receipts=0,
            excluded_unclosed_from_raw_receipts=0,
            count=0,
            required_for_step04=REQUIRED_BARS_PER_TRACK,
            missing_for_step04=REQUIRED_BARS_PER_TRACK,
            meets_step04_152_bar_window=False,
            start=None,
            end=None,
            last_close=None,
            received_at=receipts[-1]['system_received_at'] if receipts else None,
            first_published_at=None,
            continuity=dict(
                contiguous_within_saved_window=False,
                internal_gap_count=0,
                internal_gaps=[],
                misaligned_bars=0,
                unclosed_or_bad_clock_bars=0,
                bar_width_seconds=width_sec,
                daily_boundary_note='UTC+8_00:00_BOUNDARY_DISPLAYED_AS_16:00Z' if period == '1D' else 'UTC_ALIGNED',
            ),
            step04_ttl_check=dict(
                step04_bar_ttl_seconds=2 * width_sec + 180,
                age_at_evaluation_seconds=None,
                within_ttl_at_evaluation=False,
            ),
            receipts=receipts,
            unauthorized_backfill_request=None,
            descriptive_vwma24=dict(status='INSUFFICIENT_DATA', price=None),
            closes=[],
            times=[],
        )

    by_open = {}
    for r in rows:
        by_open[r['open_at']] = r
    points = [by_open[k] for k in sorted(by_open)]

    internal_gaps = []
    misaligned_bars = 0
    unclosed_or_bad_clock = 0
    prev_open_sec = None
    for p in points:
        open_dt = datetime.fromisoformat(p['open_at'])
        close_dt = datetime.fromisoformat(p['close_at'])
        event_dt = datetime.fromisoformat(p['event_time'])
        rx_dt = datetime.fromisoformat(p['system_received_at'])
        open_sec = int(open_dt.timestamp())
        expected_boundary = regime.crypto.boundary(open_dt, period)
        if open_sec != expected_boundary or int((close_dt - open_dt).total_seconds()) != width_sec:
            misaligned_bars += 1
        if p['closed'] != 1 or close_dt != event_dt or event_dt > rx_dt or p['first_published_at'] is not None:
            unclosed_or_bad_clock += 1
        if prev_open_sec is not None and (open_sec - prev_open_sec) != width_sec:
            missing_cnt = ((open_sec - prev_open_sec) // width_sec) - 1
            internal_gaps.append(dict(
                gap_open_at=regime.crypto.iso(regime.crypto.when(prev_open_sec + width_sec)),
                gap_end_at=p['open_at'],
                missing_bars=missing_cnt,
            ))
        prev_open_sec = open_sec

    raw_ids = sorted({p['raw_id'] for p in points})
    receipts = []
    contains_synthetic_receipt = False
    for rid in raw_ids:
        raw = dict(rd.execute('SELECT * FROM raw_payloads WHERE id=?', (rid,))[0])
        actual_sha = hashlib.sha256(raw['body']).hexdigest()
        if actual_sha != raw['sha256']:
            raise ValueError('RAW_BODY_SHA_MISMATCH:' + raw['receipt_key'])
        req = json.loads(raw['request_json'])
        synth = is_synthetic_receipt(raw)
        contains_synthetic_receipt = contains_synthetic_receipt or synth
        receipts.append(dict(
            raw_id=rid,
            receipt_key=raw['receipt_key'],
            sha256=raw['sha256'],
            source_type=raw['source_type'],
            source=raw['source'],
            http_status=raw['http_status'],
            system_received_at=raw['system_received_at'],
            request_path=req.get('path'),
            ingest_role=req.get('ingest_role', 'DIRECT'),
            http_date=req.get('http_date'),
            approval_record=req.get('approval_record'),
            is_synthetic_test_data=synth,
        ))

    first_bar = points[0]
    last_bar = points[-1]
    first_open_dt = datetime.fromisoformat(first_bar['open_at'])
    last_close_dt = datetime.fromisoformat(last_bar['close_at'])
    first_open_ms = int(first_open_dt.timestamp() * 1000)

    count = len(points)
    missing_for_152 = max(0, REQUIRED_BARS_PER_TRACK - count)

    if missing_for_152 > 0:
        needed_first_open_dt = first_open_dt - timedelta(seconds=missing_for_152 * width_sec)
        needed_last_close_dt = first_open_dt
        warmup_request_path = regime.warmup.target('BARS', inst, period, first_open_ms)
        collector_request_path = regime.crypto.request_path('BARS', inst, period, first_open_ms)
        unauthorized_backfill_request = dict(
            status='UNAUTHORIZED_NOT_SENT',
            instrument=inst,
            interval=period,
            missing_closed_bars=missing_for_152,
            required_older_window_open_utc=regime.crypto.iso(needed_first_open_dt),
            required_older_window_close_utc=regime.crypto.iso(needed_last_close_dt),
            exclusive_after_cursor_ms=first_open_ms,
            exclusive_after_open_utc=first_bar['open_at'],
            host=regime.crypto.HOST,
            method='GET',
            warmup_endpoint_path=warmup_request_path,
            warmup_limit=regime.warmup.LIMITS['BARS'],
            collector_endpoint_path=collector_request_path,
            collector_limit=regime.crypto.PAGE,
            fresh_152_warmup_endpoint_path=regime.warmup.target('BARS', inst, period, None),
            minimum_http_get_requests=1,
            reason='REQUIRES_SEPARATE_USER_AUTHORIZATION_FOR_EXTERNAL_OKX_GET',
        )
    else:
        unauthorized_backfill_request = None

    step04_ttl_sec = 2 * width_sec + 180
    age_at_asof_sec = round((asof_dt - last_close_dt).total_seconds(), 3)
    within_step04_ttl_at_asof = (0 <= age_at_asof_sec <= step04_ttl_sec)

    vwma24 = w3.vwma([p['close'] for p in points], [p['volume'] for p in points], 24)

    return dict(
        track=f'{inst}|{period}',
        instrument=inst,
        period=period,
        price_basis=last_bar['price_basis'],
        source_type=last_bar['source_type'],
        contains_synthetic_test_data=contains_synthetic_receipt,
        source_role='SYNTHETIC_TEST_FIXTURE_NOT_REAL_HISTORY' if contains_synthetic_receipt else 'RETROSPECTIVE_ARCHIVE_REPLAY_ONLY',
        freshness='SYNTHETIC_TEST_ONLY' if contains_synthetic_receipt else 'STALE_ARCHIVE_NOT_LIVE',
        originally_stored_in_v2_live_sqlite=(
            archive_track_meta['stored_closed'] if archive_track_meta else count
        ),
        recovered_closed_from_raw_receipts=count,
        excluded_unclosed_from_raw_receipts=(
            100 - archive_track_meta['closed_raw'] if archive_track_meta else 0
        ),
        count=count,
        required_for_step04=REQUIRED_BARS_PER_TRACK,
        missing_for_step04=missing_for_152,
        meets_step04_152_bar_window=(
            count >= REQUIRED_BARS_PER_TRACK and not internal_gaps and not contains_synthetic_receipt
        ),
        start=first_bar['open_at'],
        end=last_bar['close_at'],
        last_close=last_bar['close'],
        received_at=last_bar['system_received_at'],
        first_published_at=last_bar['first_published_at'],
        continuity=dict(
            contiguous_within_saved_window=(len(internal_gaps) == 0 and misaligned_bars == 0),
            internal_gap_count=len(internal_gaps),
            internal_gaps=internal_gaps,
            misaligned_bars=misaligned_bars,
            unclosed_or_bad_clock_bars=unclosed_or_bad_clock,
            bar_width_seconds=width_sec,
            daily_boundary_note='UTC+8_00:00_BOUNDARY_DISPLAYED_AS_16:00Z' if period == '1D' else 'UTC_ALIGNED',
        ),
        step04_ttl_check=dict(
            step04_bar_ttl_seconds=step04_ttl_sec,
            age_at_evaluation_seconds=age_at_asof_sec,
            within_ttl_at_evaluation=within_step04_ttl_at_asof,
        ),
        receipts=receipts,
        unauthorized_backfill_request=unauthorized_backfill_request,
        descriptive_vwma24=vwma24,
        closes=[p['close'] for p in points],
        times=[p['close_at'] for p in points],
    )


def _summarize_step04_features(step04_result):
    """Extract a clean, human- and API-auditable summary of all 8 Step 04 6-track mathematical feature families when gate_status != BLOCKED."""
    features = step04_result.get('features')
    if not features:
        return None
    summary_rows = []
    for inst, period in TRACK_LIST:
        key = f'{inst}|{period}'
        tf = features.get(key)
        if not tf:
            continue
        inner = tf['features']
        vwma_info = inner.get('vwma', {})
        kalman_info = inner.get('kalman', {})
        drift_info = inner.get('drift_noise', {})
        cusum_info = inner.get('cusum', {})
        ou_info = inner.get('ou', {})
        vr_info = inner.get('vr', {})
        cls_info = tf.get('classification', {})
        ou_diag = tf.get('ou_diagnostic', {})
        vr_diag = tf.get('variance_ratio_diagnostic', {})
        down_info = tf.get('down_share', {})
        summary_rows.append(dict(
            track=key,
            instrument=inst,
            period=period,
            window_bars=tf['window_bars'],
            last_close_at=tf['last_close_at'],
            cadence_hours=tf['cadence_hours'],
            vwma_status=vwma_info.get('status'),
            vwma24_price=round(vwma_info['price'], 6) if vwma_info.get('price') is not None else None,
            kalman_status=kalman_info.get('status'),
            kalman_price=round(kalman_info['price'], 6) if kalman_info.get('price') is not None else None,
            kalman_innovation_z=round(kalman_info['innovation_z'], 4) if kalman_info.get('innovation_z') is not None else None,
            drift_to_noise_status=drift_info.get('status'),
            drift_to_noise_ratio=round(drift_info['ratio'], 6) if drift_info.get('ratio') is not None else None,
            drift_signed_log_change=round(drift_info['signed_log_change'], 6) if drift_info.get('signed_log_change') is not None else None,
            drift_to_noise_reason=drift_info.get('reason'),
            cusum_upper=round(cusum_info['upper'], 4) if cusum_info.get('upper') is not None else None,
            cusum_lower=round(cusum_info['lower'], 4) if cusum_info.get('lower') is not None else None,
            cusum_alarm=cusum_info.get('alarm'),
            ou_status=ou_info.get('status'),
            ou_reason=ou_info.get('reason'),
            ou_half_life_hours=round(ou_info['half_life_hours'], 4) if ou_info.get('half_life_hours') is not None else None,
            ou_kappa_per_hour=round(ou_info['kappa_per_hour'], 6) if ou_info.get('kappa_per_hour') is not None else None,
            ou_t_df=round(ou_diag['ou_t_df'], 4) if ou_diag.get('ou_t_df') is not None else None,
            vr_status=vr_info.get('status'),
            vr_q4=round(vr_info['vr'], 4) if vr_info.get('vr') is not None else None,
            vr_z_robust=round(vr_diag['vr_z_robust'], 4) if vr_diag.get('vr_z_robust') is not None else None,
            down_volume_share=round(down_info.get('volume', {}).get('value'), 4) if down_info.get('volume', {}).get('value') is not None else None,
            down_semivariance_share=round(down_info.get('semivariance', {}).get('value'), 4) if down_info.get('semivariance', {}).get('value') is not None else None,
            candidate_regime_code=cls_info.get('code'),
            candidate_regime_label=cls_info.get('label'),
            candidate_regime_status=cls_info.get('status'),
            candidate_regime_reason=cls_info.get('reason'),
            full_system_regime=cls_info.get('full_system_regime'),
            missing_full_system_inputs=cls_info.get('missing_full_system_inputs'),
        ))
    return summary_rows


def evaluate_step02_to_step04(state_dir, now, *, external_step02_db=None, external_asof=None):
    """Run complete Step 02 -> Step 04 coverage, continuity, receipt, and regime evaluation for V1."""
    state_dir = Path(state_dir)
    if _sha256_file(STEP04_ADAPTER_PATH) != STEP04_ADAPTER_SHA256:
        raise ValueError('STEP04_ADAPTER_SHA_MISMATCH')
    if _sha256_file(W3_REGIME_PATH) != W3_REGIME_SHA256:
        raise ValueError('W3_REGIME_SHA_MISMATCH')

    summary = json.loads((state_dir / 'materialization.json').read_text(encoding='utf-8'))
    db_path = state_dir / 'research.sqlite'
    if db_path.is_symlink() or _sha256_file(db_path) != summary['database_sha256']:
        raise ValueError('RESEARCH_DB_SHA_MISMATCH')

    archive_inspection = archive.inspect(STEP02_ZIP_PATH, include_mapping=False)
    archive_tracks_by_key = {
        (t['instrument'], t['interval']): t for t in archive_inspection['tracks']
    }

    db = regime.bus.Bus(db_path)
    asof_archive = summary['asof']
    asof_archive_dt = datetime.fromisoformat(asof_archive)

    tracks = []
    unauthorized_requests = []
    with db.read() as rd:
        for inst, period in bridge.TRACKS:
            t_meta = archive_tracks_by_key.get((inst, period))
            track_report = _audit_single_track(rd, inst, period, t_meta, asof_archive_dt)
            tracks.append(track_report)
            if track_report['unauthorized_backfill_request'] is not None:
                unauthorized_requests.append(track_report['unauthorized_backfill_request'])
        integrity = rd.execute('PRAGMA integrity_check')[0][0]
        fk = [list(r) for r in rd.execute('PRAGMA foreign_key_check')]

    sidecar_path = state_dir / 'step04_regime_sidecar.sqlite'
    pins = summary['original_receipt_hashes']
    archive_gate = regime.evaluate_and_store(db, sidecar_path, asof_archive, pins)
    current_gate = regime.evaluate(db, now, pins)

    attached_evaluation = None
    if external_step02_db is not None:
        ext_path = Path(external_step02_db)
        if ext_path.is_symlink() or not ext_path.is_file():
            raise ValueError('EXTERNAL_STEP02_DB_INVALID')
        ext_db = regime.bus.Bus(ext_path)
        with ext_db.read() as rd:
            ext_integrity = rd.execute('PRAGMA integrity_check')[0][0]
            ext_fk = [list(r) for r in rd.execute('PRAGMA foreign_key_check')]
            if ext_integrity != 'ok' or ext_fk:
                raise ValueError('EXTERNAL_STEP02_DB_INTEGRITY_FAILED')
            raw_rows = [dict(r) for r in rd.execute("SELECT * FROM raw_payloads WHERE source='OKX' ORDER BY id")]
            ext_pins = {}
            ext_sources = set()
            ext_raw_receipts = []
            has_synthetic = False
            for r in raw_rows:
                if hashlib.sha256(r['body']).hexdigest() != r['sha256']:
                    raise ValueError('EXTERNAL_RAW_BODY_SHA_MISMATCH')
                req = json.loads(r['request_json'])
                ext_sources.add(r['source_type'])
                if is_synthetic_receipt(r):
                    has_synthetic = True
                elif req.get('error') is None:
                    ext_pins[r['receipt_key']] = r['sha256']
                if is_synthetic_receipt(r):
                    rcat = 'SYNTHETIC_TEST_FIXTURE'
                elif r['http_status'] is None:
                    rcat = 'TRANSPORT_FAILURE_NO_HTTP_RESPONSE'
                elif r['http_status'] != 200 or req.get('error') is not None:
                    rcat = 'RECEIVED_HTTP_RESPONSE_REJECTED'
                else:
                    rcat = 'AUTHENTICATED_REAL_HTTP_200_RECEIPT'
                ext_raw_receipts.append(dict(
                    raw_id=r['id'],
                    receipt_key=r['receipt_key'],
                    sha256=r['sha256'],
                    source_type=r['source_type'],
                    receipt_category=rcat,
                    http_status=r['http_status'],
                    system_received_at=r['system_received_at'],
                    bytes=len(r['body']),
                    inst_id=req.get('inst_id'),
                    period=req.get('period'),
                    request_path=req.get('path'),
                    ingest_role=req.get('ingest_role'),
                    approval_record=req.get('approval_record'),
                    http_date=req.get('http_date'),
                    error=req.get('error'),
                ))
            max_rx = rd.execute("SELECT max(system_received_at) FROM market_bars WHERE exchange='OKX'")[0][0]
            if not max_rx:
                max_rx = rd.execute("SELECT max(system_received_at) FROM raw_payloads WHERE source='OKX'")[0][0]
            eval_asof = external_asof or max_rx or now
            eval_asof_dt = datetime.fromisoformat(regime.bus.stamp(eval_asof))
            ext_tracks = [
                _audit_single_track(rd, inst, period, None, eval_asof_dt, allow_empty=True)
                for inst, period in bridge.TRACKS
            ]

        if has_synthetic:
            ext_gate_at_asof = dict(
                mode=regime.MODE,
                source_grade='SYNTHETIC_TEST_ONLY',
                evidence_role='SYNTHETIC_TEST_REJECTED_FROM_REAL_STEP04',
                policy=regime.POLICY,
                asof_time=regime.bus.stamp(eval_asof),
                features=None,
                gate_status='BLOCKED',
                blocked_track='ALL_TRACKS_SYNTHETIC',
                reason='REJECTED_SYNTHETIC_TEST_DATA_NOT_REAL_OKX_RECEIPT',
                state_id=None,
                **regime.SAFETY,
            )
            ext_gate_at_now = dict(
                ext_gate_at_asof,
                asof_time=regime.bus.stamp(now),
            )
            attached_evaluation = dict(
                database_path=ext_path.name,
                database_sha256=_sha256_file(ext_path),
                source_types=sorted(ext_sources),
                contains_synthetic=True,
                provenance_classification='SYNTHETIC_TEST_ONLY_NEVER_REAL_EVIDENCE',
                evaluation_asof=regime.bus.stamp(eval_asof),
                current_wall_clock_utc=regime.bus.stamp(now),
                replay_mode='SYNTHETIC_TEST_ONLY_REJECTED_FOR_REAL_STEP04',
                realtime_status='SYNTHETIC_TEST_NOT_REAL_MARKET',
                total_bars=sum(t['count'] for t in ext_tracks),
                all_tracks_meet_152=False,
                tracks=[{k: v for k, v in t.items() if k not in ('closes', 'times')} for t in ext_tracks],
                regime_at_asof=ext_gate_at_asof,
                regime_at_current_time=ext_gate_at_now,
                regime_feature_summary=None,
                sidecar_written=False,
                sidecar_state_id=None,
            )
        else:
            with ext_db.read() as rd:
                for inst, period in bridge.TRACKS:
                    track_raw_ids = sorted({
                        r[0] for r in rd.execute(
                            "SELECT DISTINCT raw_id FROM market_bars WHERE exchange='OKX' AND instrument=? AND interval=?",
                            (inst, period),
                        )
                    })
                    for rid in track_raw_ids:
                        raw_row = dict(rd.execute("SELECT * FROM raw_payloads WHERE id=?", (rid,))[0])
                        authenticate_real_bars_receipt(raw_row, inst, period)
            ext_sidecar = state_dir / 'external_step04_regime_sidecar.sqlite'
            ext_gate_at_asof = regime.evaluate_and_store(ext_db, ext_sidecar, eval_asof, ext_pins)
            ext_gate_at_now = regime.evaluate(ext_db, now, ext_pins)
            total_ext_bars = sum(t['count'] for t in ext_tracks)
            attached_evaluation = dict(
                database_path=ext_path.name,
                database_sha256=_sha256_file(ext_path),
                source_types=sorted(ext_sources),
                contains_synthetic=False,
                provenance_classification=(
                    'AUTHENTICATED_REAL_OKX_HTTP_RECEIPTS'
                    if total_ext_bars > 0
                    else 'REAL_OKX_TRANSPORT_ATTEMPT_BLOCKED_NO_BARS'
                ),
                evaluation_asof=regime.bus.stamp(eval_asof),
                current_wall_clock_utc=regime.bus.stamp(now),
                replay_mode='HISTORICAL_REPLAY_NOT_LIVE',
                realtime_status='NOT_LIVE_HISTORICAL_EVALUATION',
                total_bars=total_ext_bars,
                all_tracks_meet_152=all(t['meets_step04_152_bar_window'] for t in ext_tracks),
                raw_receipts=ext_raw_receipts,
                tracks=[{k: v for k, v in t.items() if k not in ('closes', 'times')} for t in ext_tracks],
                regime_at_asof=ext_gate_at_asof,
                regime_at_current_time=ext_gate_at_now,
                regime_feature_summary=_summarize_step04_features(ext_gate_at_asof),
                sidecar_written=ext_sidecar.exists() and ext_gate_at_asof.get('state_id') is not None,
                sidecar_state_id=ext_gate_at_asof.get('state_id'),
            )

    active_regime = (
        attached_evaluation['regime_at_asof']
        if (attached_evaluation is not None and not attached_evaluation['contains_synthetic']
            and attached_evaluation['regime_at_asof']['gate_status'] in ('READY', 'DEGRADED'))
        else archive_gate
    )
    active_feature_summary = _summarize_step04_features(active_regime)

    total_bars = sum(t['count'] for t in tracks)
    total_missing = sum(t['missing_for_step04'] for t in tracks)

    return dict(
        status='HISTORICAL_REPLAY_ONLY',
        replay_marker='HISTORICAL_REPLAY_NOT_LIVE',
        data_timestamp_utc=asof_archive,
        evaluation_wall_clock_utc=regime.bus.stamp(now),
        realtime_status='STALE_ARCHIVE_NOT_LIVE',
        tracks=tracks,
        integrity=integrity,
        foreign_keys=fk,
        total_bars=total_bars,
        originally_stored_total_bars=18,
        recovered_from_raw_receipts_total_bars=total_bars,
        excluded_unclosed_total_bars=6,
        required_bars_per_track=REQUIRED_BARS_PER_TRACK,
        required_total_bars_6_tracks=REQUIRED_BARS_PER_TRACK * len(TRACK_LIST),
        missing_bars_per_track=53,
        total_missing_bars_6_tracks=total_missing,
        archive_regime=archive_gate,
        current_regime=current_gate,
        active_regime_gate_status=active_regime['gate_status'],
        active_regime_reason=active_regime['reason'],
        active_regime_state_id=active_regime.get('state_id'),
        active_regime_feature_summary=active_feature_summary,
        sidecar_written=(sidecar_path.exists() and archive_gate.get('state_id') is not None),
        saved_sources_inventory=inventory_saved_historical_sources(),
        plan_b_collection_spec=dict(
            strategy='PLAN_B_LATEST_COMPLETE_WINDOW_6_TRACKS',
            authorization_status='AWAITING_EXPLICIT_TEACHER_AUTHORIZATION_FOR_THIS_BATCH',
            endpoint='/api/v5/market/history-candles',
            limit_per_request=300,
            cursor=None,
            max_requests_per_track=PLAN_B_MAX_REQUESTS_PER_TRACK,
            max_total_requests=PLAN_B_MAX_GET_REQUESTS,
            max_cumulative_response_bytes=PLAN_B_MAX_CUMULATIVE_BYTES,
            retries=0,
            crypto_warmup_main_forbidden=True,
            requests=list(PLAN_B_REQUEST_MANIFEST),
        ),
        unauthorized_backfill_requests=unauthorized_requests,
        unauthorized_requests_needed_count=len(unauthorized_requests),
        network_requests_executed=0,
        attached_step02_database=attached_evaluation,
        original_archive_sha256=summary['input_archive_sha256'],
        original_database_sha256=summary['input_database_sha256'],
        research_database_sha256=summary['database_sha256'],
        archive_received_asof=asof_archive,
        step04_adapter_sha256=STEP04_ADAPTER_SHA256,
        w3_regime_sha256=W3_REGIME_SHA256,
        **regime.SAFETY,
    )


def main():
    parser = argparse.ArgumentParser(description='Controlled Plan B 6-track OKX history-candles collector & Step04 evaluator.')
    parser.add_argument('--db', type=Path, required=True, help='New isolated SQLite v4 database path (must not exist)')
    parser.add_argument('--out-json', type=Path, required=True, help='Output JSON evidence report path')
    parser.add_argument('--authorize-plan-b-6-gets', action='store_true',
                        help='Explicit authorization flag required before executing the 6 OKX GET requests')
    parser.add_argument('--teacher-approval-record', type=str, default=None,
                        help='Explicit teacher approval record label for this batch')
    args = parser.parse_args()
    try:
        result = collect_plan_b_six_tracks_and_evaluate(
            args.db,
            authorized=args.authorize_plan_b_6_gets,
            approval_record=args.teacher_approval_record,
        )
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(dict(
            status=result['status'],
            requests_sent=result['requests_sent'],
            cumulative_response_bytes=result['cumulative_response_bytes'],
            reception_gate=result['regime_at_reception']['gate_status'],
            sidecar_state_id=result['sidecar_state_id'],
            **regime.SAFETY,
        ), ensure_ascii=False))
        return 0 if result['status'] == 'PLAN_B_SIX_TRACK_STEP04_COMPUTED' else 2
    except (PermissionError, ValueError, OSError, sqlite3.Error) as exc:
        print('PLAN_B_ABORTED: ' + str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
