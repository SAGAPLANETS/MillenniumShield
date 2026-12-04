"""Independent Step 10-B read-only market observation ingestion/access layer for Offline Assembly V1.

Reuses frozen development/step10/ws_connector.py (Sink, STREAMS, TTL=120s, REAL='REAL_OBSERVED_UNVERIFIED',
ingest(), health(), checkpoint(), invalidate(), research_observations()) and frozen development/bus/schema.py
without modifying any frozen source or initiating external market connections unless separately authorized.

Strictly separates three market observation provenance categories:
1. LIVE_OBSERVATION: public WSS real-time observation (blocked by default offline without authorization;
   never fakes FRESH or real-time prices; supports read-only inspection of an existing REAL_OBSERVED_UNVERIFIED
   Step 10-B SQLite database with strict 120s TTL / disconnect BLIND enforcement).
2. ARCHIVED_HISTORY_OBSERVATION: archived real OKX WSS Trade/Mark frames (development/step10/ws_smoke_samples.json,
   Run 44877162049 / Artifact 14696457044) replayed through ws_connector.Sink(db, mode='RESEARCH_IMPORT_UNVERIFIED')
   into an isolated SQLite v4 database (step10b_observations.sqlite), or an attached read-only RESEARCH_IMPORT_UNVERIFIED DB.
3. SYNTHETIC_DRILL: isolated SYNTHETIC_REPLAY Step 10-B wiring drill in an independent SQLite v4 database,
   never mixed with archived history or live observation databases (SEPARATE_DATABASE_PER_SOURCE_MODE).
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import sys
import types
from pathlib import Path

from ..bus import schema as bus


def _ensure_offline_websockets_shim():
    """Allow importing frozen development.step10.ws_connector in pure-stdlib offline Python environments.

    Frozen ws_connector.py and ws_smoke.py have top-level `import websockets` /
    `from websockets.asyncio.client import connect`. In stdlib-only offline environments where
    the optional `websockets` package is not installed, this fail-closed shim satisfies the
    module import so `ws_connector.Sink` runs with zero external dependencies, while raising
    `PermissionError('OFFLINE_WEBSOCKETS_TRANSPORT_DISABLED')` if any code ever attempts to instantiate
    or connect a live WebSocket client.
    """
    try:
        import websockets.asyncio.client  # noqa: F401
        return
    except ModuleNotFoundError:
        pass

    class _OfflineDisabledConnect:
        def __init__(self, *args, **kwargs):
            raise PermissionError('OFFLINE_WEBSOCKETS_TRANSPORT_DISABLED')

        async def __aenter__(self):
            raise PermissionError('OFFLINE_WEBSOCKETS_TRANSPORT_DISABLED')

        async def __aexit__(self, *exc):
            return False

    ws_mod = types.ModuleType('websockets')
    ws_mod.__version__ = 'OFFLINE_STDLIB_SHIM_NO_NETWORK'
    ws_asyncio = types.ModuleType('websockets.asyncio')
    ws_client = types.ModuleType('websockets.asyncio.client')
    ws_client.connect = _OfflineDisabledConnect
    ws_asyncio.client = ws_client
    ws_mod.asyncio = ws_asyncio
    sys.modules.setdefault('websockets', ws_mod)
    sys.modules.setdefault('websockets.asyncio', ws_asyncio)
    sys.modules.setdefault('websockets.asyncio.client', ws_client)


_ensure_offline_websockets_shim()
from ..step10 import ws_connector as wss  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SAMPLES_PATH = ROOT / 'development/step10/ws_smoke_samples.json'
SAMPLES_SHA256 = '6a3203b079774b0dabf8fd0a2412d1c31d65a1d6506bcf9de21aef3f8430bdae'
WS_CONNECTOR_PATH = ROOT / 'development/step10/ws_connector.py'
WS_CONNECTOR_SHA256 = json.loads((HERE / 'source_manifest.json').read_text(encoding='utf-8'))['files']['development/step10/ws_connector.py']['sha256']

PROVENANCE_CATEGORIES = (
    'LIVE_OBSERVATION',
    'ARCHIVED_HISTORY_OBSERVATION',
    'SYNTHETIC_DRILL',
)

TRACK_KEYS = tuple(sorted(wss.STREAMS))
TRACK_NAMES = tuple('|'.join(k) for k in TRACK_KEYS)


def _sha256_file(path):
    p = Path(path)
    if p.is_symlink() or not p.is_file():
        raise ValueError('INVALID_FILE_PATH:' + str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()


def ack_frame(inst_id, channel):
    """Build standard OKX subscribe ACK frame accepted by ws_connector.Sink.ingest()."""
    if (inst_id, channel) not in wss.STREAMS:
        raise ValueError('UNREQUESTED_STREAM')
    return json.dumps(dict(event='subscribe', arg=dict(instId=inst_id, channel=channel)))


def data_frame(inst_id, channel, *, price, ts_ms, trade_id='1', sz='1'):
    """Build deterministic OKX Trade/Mark frame for offline wiring verification (SYNTHETIC_REPLAY / historical test)."""
    if (inst_id, channel) not in wss.STREAMS:
        raise ValueError('UNREQUESTED_STREAM')
    row = dict(instId=inst_id, ts=str(ts_ms))
    if channel == 'trades':
        row.update(dict(px=str(price), tradeId=str(trade_id), sz=str(sz)))
    else:
        row.update(dict(markPx=str(price)))
    return json.dumps(dict(arg=dict(instId=inst_id, channel=channel), data=[row]))


class Step10BObservationSession:
    """Offline session wrapper around frozen ws_connector.Sink for verifiable data status updates into V1."""

    def __init__(self, db_path, *, mode, provenance_category=None, initialize=True):
        if mode not in bus.SOURCES:
            raise ValueError('SOURCE_MODE')
        self.db_path = Path(db_path)
        self.db = bus.Bus(self.db_path)
        if initialize and not self.db_path.exists():
            self.db.initialize()
        self.mode = mode
        if provenance_category is None:
            provenance_category = (
                'LIVE_OBSERVATION' if mode == wss.REAL else
                'ARCHIVED_HISTORY_OBSERVATION' if mode == 'RESEARCH_IMPORT_UNVERIFIED' else
                'SYNTHETIC_DRILL'
            )
        if provenance_category not in PROVENANCE_CATEGORIES:
            raise ValueError('INVALID_PROVENANCE_CATEGORY')
        self.provenance_category = provenance_category
        self.sink = wss.Sink(self.db, mode=mode)
        self.transitions = []

    def start_session(self, *, connected=True, at=None, monotonic=0.0):
        self.sink.reset(connected=connected)
        if at is not None:
            dt = wss.when(at) if isinstance(at, str) else at
            cp = self.sink.checkpoint(dt, float(monotonic))
            self.transitions.append(dict(
                action='START_SESSION',
                connected=connected,
                at=bus.stamp(dt.isoformat()),
                monotonic=float(monotonic),
                health_state=cp['state'],
                tracks=dict(cp['tracks']),
            ))
        return self.sink.session

    def ingest_ack(self, inst_id, channel, *, received, monotonic):
        dt = wss.when(received) if isinstance(received, str) else received
        return self.sink.ingest(ack_frame(inst_id, channel), dt, float(monotonic))

    def ingest_all_acks(self, *, received, monotonic):
        dt = wss.when(received) if isinstance(received, str) else received
        results = []
        for inst_id, channel in TRACK_KEYS:
            results.append(self.sink.ingest(ack_frame(inst_id, channel), dt, float(monotonic)))
        return results

    def ingest_raw(self, raw_frame, *, received, monotonic):
        dt = wss.when(received) if isinstance(received, str) else received
        return self.sink.ingest(raw_frame, dt, float(monotonic))

    def checkpoint(self, *, now, monotonic, label='CHECKPOINT'):
        dt = wss.when(now) if isinstance(now, str) else now
        status = self.sink.checkpoint(dt, float(monotonic))
        self.transitions.append(dict(
            action=label,
            connected=self.sink.connected,
            invalidated=self.sink.invalidated,
            at=bus.stamp(dt.isoformat()),
            monotonic=float(monotonic),
            health_state=status['state'],
            tracks=dict(status['tracks']),
            observations=self.sink.research_observations(),
        ))
        return status

    def disconnect(self, *, now, monotonic, label='DISCONNECT'):
        self.sink.connected = False
        return self.checkpoint(now=now, monotonic=monotonic, label=label)

    def invalidate(self, *, now=None, monotonic=None, label='INVALIDATE'):
        self.sink.invalidate()
        if now is not None and monotonic is not None:
            return self.checkpoint(now=now, monotonic=monotonic, label=label)
        return None

    def health(self, *, now, monotonic):
        dt = wss.when(now) if isinstance(now, str) else now
        return self.sink.health(dt, float(monotonic))


def prepare_step10b_observations(state_dir):
    """Materialize archived Step 10-B Trade/Mark observations into state_dir/step10b_observations.sqlite.

    Replays the 4 official archived OKX WSS frames from development/step10/ws_smoke_samples.json
    through frozen ws_connector.Sink(db, mode='RESEARCH_IMPORT_UNVERIFIED'), records reception-time
    FRESH checkpoint and disconnect BLIND checkpoint, and writes step10b_materialization.json.
    """
    state_dir = Path(state_dir)
    if _sha256_file(WS_CONNECTOR_PATH) != WS_CONNECTOR_SHA256:
        raise ValueError('WS_CONNECTOR_SHA_MISMATCH')
    if _sha256_file(SAMPLES_PATH) != SAMPLES_SHA256:
        raise ValueError('WS_SMOKE_SAMPLES_SHA_MISMATCH')

    fixture = json.loads(SAMPLES_PATH.read_text(encoding='utf-8'))
    db_path = state_dir / 'step10b_observations.sqlite'
    session = Step10BObservationSession(
        db_path,
        mode='RESEARCH_IMPORT_UNVERIFIED',
        provenance_category='ARCHIVED_HISTORY_OBSERVATION',
        initialize=True,
    )

    sample_times = [wss.when(item['received_at_utc']) for item in fixture['samples'].values()]
    anchor_dt = min(sample_times)
    anchor_iso = bus.stamp(anchor_dt.isoformat())

    # 1. Initial disconnected state is BLIND
    session.start_session(connected=False, at=anchor_dt, monotonic=0.0)
    initial_blind = session.transitions[-1]

    # 2. Connect session, ingest 4 subscribe ACKs and 4 archived real Trade/Mark frames
    session.sink.reset(connected=True)
    session.ingest_all_acks(received=anchor_dt, monotonic=1.0)

    ingested_frames = []
    for key_str in sorted(fixture['samples']):
        sample = fixture['samples'][key_str]
        raw_text = sample['raw']
        actual_sha = hashlib.sha256(raw_text.encode('utf-8')).hexdigest()
        if actual_sha != sample['sha256']:
            raise ValueError('SAMPLE_RAW_SHA_MISMATCH:' + key_str)
        rx_dt = wss.when(sample['received_at_utc'])
        res = session.ingest_raw(raw_text, received=rx_dt, monotonic=1.0)
        ingested_frames.append(dict(
            stream=key_str,
            received_at_utc=bus.stamp(rx_dt.isoformat()),
            sha256=actual_sha,
            raw_id=res['raw_id'],
            rows=res['rows'],
        ))

    # 3. Reception-time checkpoint (at 2026-11-21T06:47:00.306000+00:00, mono=1.0): 4 tracks FRESH, live_candidate=False
    reception_cp = session.checkpoint(now=anchor_dt, monotonic=1.0, label='ARCHIVE_RECEPTION_FRESH')
    reception_dtos = session.sink.research_observations()

    # 4. Offline archive replay ends immediately after capture -> session closed -> deterministic BLIND checkpoint
    disconnect_cp = session.disconnect(
        now=anchor_dt + timedelta(microseconds=1),
        monotonic=1.000001,
        label='ARCHIVE_REPLAY_CLOSED_BLIND',
    )

    db_sha = _sha256_file(db_path)
    summary = dict(
        schema='STEP10B_ARCHIVED_OBSERVATION_MATERIALIZATION_V1',
        provenance_category='ARCHIVED_HISTORY_OBSERVATION',
        role=fixture['role'],
        source_type='RESEARCH_IMPORT_UNVERIFIED',
        source_run=fixture['source_run'],
        source_artifact=fixture['source_artifact'],
        source_artifact_zip_sha256=fixture['source_artifact_zip_sha256'],
        samples_file_sha256=SAMPLES_SHA256,
        ws_connector_sha256=WS_CONNECTOR_SHA256,
        database_file='step10b_observations.sqlite',
        database_sha256=db_sha,
        archive_received_at=anchor_iso,
        initial_state=initial_blind['health_state'],
        reception_time_health=reception_cp,
        post_close_health=disconnect_cp,
        ingested_frames=ingested_frames,
        reception_observations=reception_dtos,
        network_requests=0,
        live_candidate=False,
        **wss.SAFETY,
    )
    (state_dir / 'step10b_materialization.json').write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8',
    )
    return summary


def inspect_step10b_db(db_path, now, *, expected_db_sha256=None, active_session=None, provenance_category=None):
    """Read and verify a Step 10-B SQLite v4 database (raw_payloads, market_snapshots, track_heartbeats).

    Enforces:
    - Raw receipt body SHA256 verification for every referenced raw_payloads entry.
    - Single OKX source_type per database (SEPARATE_DATABASE_PER_SOURCE_MODE).
    - 120-second TTL and active connection check: if no active connected session is attached,
      or if any of the 4 required tracks (BTC/ETH Trade/Mark) is older than 120s or missing,
      current health state is deterministically BLIND.
    """
    db_path = Path(db_path)
    if db_path.is_symlink() or not db_path.is_file():
        raise ValueError('STEP10B_DB_MISSING_OR_SYMLINK')
    actual_db_sha = _sha256_file(db_path)
    if expected_db_sha256 is not None and actual_db_sha != expected_db_sha256:
        raise ValueError('STEP10B_DB_SHA_MISMATCH')

    now_iso = bus.stamp(now)
    now_dt = datetime.fromisoformat(now_iso)
    db = bus.Bus(db_path)

    with db.read() as rd:
        integrity = rd.execute('PRAGMA integrity_check')[0][0]
        fk = [list(r) for r in rd.execute('PRAGMA foreign_key_check')]
        if integrity != 'ok' or fk:
            raise ValueError('STEP10B_DB_INTEGRITY_FAILED')

        raw_rows = [dict(r) for r in rd.execute("SELECT * FROM raw_payloads WHERE source='OKX' ORDER BY id")]
        source_types = sorted({r['source_type'] for r in raw_rows})
        if len(source_types) > 1:
            raise ValueError('SEPARATE_DATABASE_PER_SOURCE_MODE')
        source_type = source_types[0] if source_types else None

        raw_by_id = {}
        receipts = []
        for r in raw_rows:
            body_sha = hashlib.sha256(r['body']).hexdigest()
            if body_sha != r['sha256']:
                raise ValueError('STEP10B_RAW_BODY_SHA_MISMATCH:' + r['receipt_key'])
            req = json.loads(r['request_json'])
            raw_by_id[r['id']] = r
            receipts.append(dict(
                id=r['id'],
                receipt_key=r['receipt_key'],
                source_type=r['source_type'],
                source=r['source'],
                transport=req.get('transport'),
                ingest_role=req.get('ingest_role'),
                system_received_at=r['system_received_at'],
                sha256=r['sha256'],
                bytes=len(r['body']),
            ))

        snap_rows = [dict(r) for r in rd.execute(
            "SELECT * FROM market_snapshots WHERE exchange='OKX' ORDER BY id"
        )]
        for s in snap_rows:
            if s['raw_id'] not in raw_by_id:
                raise ValueError('SNAPSHOT_RAW_RECEIPT_MISSING')
            if s['first_published_at'] is not None:
                raise ValueError('UNVERIFIED_FIRST_PUBLISHED_AT_MUST_BE_NULL')

        hb_rows = [dict(r) for r in rd.execute(
            """SELECT * FROM track_heartbeats AS a
               WHERE revision=(SELECT MAX(revision) FROM track_heartbeats WHERE record_key=a.record_key)
               ORDER BY record_key"""
        )]
        for h in hb_rows:
            if h['raw_id'] not in raw_by_id:
                raise ValueError('HEARTBEAT_RAW_RECEIPT_MISSING')

    # Group latest snapshot per (instrument, price_basis) by (event_time, id) matching ws_connector.Sink
    latest_by_track = {}
    for s in snap_rows:
        channel = 'trades' if s['price_basis'] == 'TRADE' else 'mark-price'
        key = (s['instrument'], channel)
        if key not in wss.STREAMS:
            continue
        event_dt = datetime.fromisoformat(s['event_time'])
        candidate = (event_dt, s['id'], s)
        prev = latest_by_track.get(key)
        if prev is None or (candidate[0], candidate[1]) > (prev[0], prev[1]):
            latest_by_track[key] = candidate

    # Evaluate current freshness at `now`
    if active_session is not None and active_session.db_path.resolve() == db_path.resolve():
        mono_now = (active_session.sink.last_clock[1] if active_session.sink.last_clock else 1.0)
        sink_health = active_session.sink.health(now_dt, mono_now)
        current_track_states = dict(sink_health['tracks'])
        current_state = sink_health['state']
        connected = bool(active_session.sink.connected and not active_session.sink.invalidated)
        session_id = active_session.sink.session
    else:
        connected = False
        session_id = None
        current_track_states = {}
        for key in TRACK_KEYS:
            track_name = '|'.join(key)
            current_track_states[track_name] = 'BLIND'
        current_state = 'BLIND'

    tracks_detail = []
    streams_table = {
        'BTC-USDT-SWAP': {'TRADE': None, 'MARK': None},
        'ETH-USDT-SWAP': {'TRADE': None, 'MARK': None},
    }
    for inst_id, channel in TRACK_KEYS:
        track_name = f'{inst_id}|{channel}'
        basis = 'TRADE' if channel == 'trades' else 'MARK'
        entry = latest_by_track.get((inst_id, channel))
        hb = next((h for h in hb_rows if h['record_key'] == 'WSS|' + track_name), None)
        if entry is None:
            tracks_detail.append(dict(
                stream=track_name,
                instrument=inst_id,
                channel=channel,
                price_basis=basis,
                price=None,
                event_time=None,
                system_received_at=None,
                age_seconds=None,
                within_120s_ttl=False,
                current_freshness='BLIND',
                heartbeat_health=hb['health'] if hb else 'UNAVAILABLE',
                heartbeat_revision=hb['revision'] if hb else 0,
                last_success_at=hb['last_success_at'] if hb else None,
                receipt_key=None,
                receipt_sha256=None,
                record_key=None,
            ))
            continue
        _, _, snap = entry
        raw = raw_by_id[snap['raw_id']]
        event_dt = datetime.fromisoformat(snap['event_time'])
        rx_dt = datetime.fromisoformat(snap['system_received_at'])
        age_sec = round(max((now_dt - event_dt).total_seconds(), (now_dt - rx_dt).total_seconds()), 3)
        within_ttl = (timedelta(0) <= (now_dt - event_dt) <= wss.TTL and
                      timedelta(0) <= (now_dt - rx_dt) <= wss.TTL)
        track_fresh = current_track_states.get(track_name, 'BLIND')
        streams_table[inst_id][basis] = snap['price']
        tracks_detail.append(dict(
            stream=track_name,
            instrument=inst_id,
            channel=channel,
            price_basis=basis,
            price=snap['price'],
            event_time=snap['event_time'],
            system_received_at=snap['system_received_at'],
            first_published_at=snap['first_published_at'],
            age_seconds=age_sec,
            within_120s_ttl=within_ttl,
            current_freshness=track_fresh,
            heartbeat_health=hb['health'] if hb else 'UNAVAILABLE',
            heartbeat_revision=hb['revision'] if hb else 0,
            last_success_at=hb['last_success_at'] if hb else None,
            receipt_key=raw['receipt_key'],
            receipt_sha256=raw['sha256'],
            record_key=snap['record_key'],
            source_type=snap['source_type'],
        ))

    if provenance_category is None:
        provenance_category = (
            'LIVE_OBSERVATION' if source_type == wss.REAL else
            'ARCHIVED_HISTORY_OBSERVATION' if source_type == 'RESEARCH_IMPORT_UNVERIFIED' else
            'SYNTHETIC_DRILL'
        )

    return dict(
        provenance_category=provenance_category,
        source_type=source_type,
        database_sha256=actual_db_sha,
        integrity=integrity,
        foreign_keys=fk,
        connected=connected,
        session=session_id,
        current_health_state=current_state,
        current_tracks=current_track_states,
        ttl_seconds=int(wss.TTL.total_seconds()),
        total_raw_receipts=len(receipts),
        total_snapshots=len(snap_rows),
        four_streams_populated=len(latest_by_track) == 4,
        streams=streams_table,
        tracks=tracks_detail,
        heartbeats=[dict(
            track=h['track'],
            revision=h['revision'],
            health=h['health'],
            market_state=h['market_state'],
            last_success_at=h['last_success_at'],
            system_received_at=h['system_received_at'],
            ttl_seconds=h['ttl_seconds'],
        ) for h in hb_rows],
        receipts=receipts,
        live_candidate=(source_type == wss.REAL),
        **wss.SAFETY,
    )


def run_synthetic_step10b_drill(state_dir):
    """Execute an isolated offline Step 10-B multi-stage state transition drill in synthetic_step10b_drill.sqlite.

    Verifies the complete ws_connector.Sink pipeline end-to-end without network requests:
    Stage 0 (INITIAL_BLIND) -> Stage 1 (INGEST_4_STREAMS_FRESH) -> Stage 2 (PRICE_UPDATE_FRESH)
    -> Stage 3 (TTL_121S_EXPIRED_BLIND) -> Stage 4 (DISCONNECT_BLIND).
    """
    state_dir = Path(state_dir)
    drill_db = state_dir / 'synthetic_step10b_drill.sqlite'
    if drill_db.exists():
        drill_db.unlink()
    for suffix in ('-wal', '-shm'):
        aux = Path(str(drill_db) + suffix)
        if aux.exists():
            aux.unlink()

    session = Step10BObservationSession(
        drill_db,
        mode='SYNTHETIC_REPLAY',
        provenance_category='SYNTHETIC_DRILL',
        initialize=True,
    )
    t0 = datetime(2026, 11, 21, 8, 0, 0, tzinfo=timezone.utc)
    ts0_ms = int(t0.timestamp() * 1000)

    # Stage 0: Initial disconnected state -> BLIND
    session.start_session(connected=False, at=t0, monotonic=0.0)

    # Stage 1: Connect, ingest 4 subscribe ACKs + 4 initial Trade/Mark frames -> FRESH
    session.sink.reset(connected=True)
    session.ingest_all_acks(received=t0, monotonic=1.0)
    stage1_prices = {
        ('BTC-USDT-SWAP', 'trades'): ('58100.5', '9001'),
        ('BTC-USDT-SWAP', 'mark-price'): ('58095.2', '9001'),
        ('ETH-USDT-SWAP', 'trades'): ('1680.25', '9002'),
        ('ETH-USDT-SWAP', 'mark-price'): ('1679.90', '9002'),
    }
    for key, (px, tid) in sorted(stage1_prices.items()):
        raw = data_frame(key[0], key[1], price=px, ts_ms=ts0_ms, trade_id=tid)
        session.ingest_raw(raw, received=t0, monotonic=1.0)
    session.checkpoint(now=t0, monotonic=1.0, label='STAGE1_FOUR_STREAM_FRESH')

    # Stage 2: At T+15s, ingest updated Trade/Mark frames -> prices, raw_ids, and timestamps advance while FRESH
    t1 = t0 + timedelta(seconds=15)
    ts1_ms = int(t1.timestamp() * 1000)
    stage2_prices = {
        ('BTC-USDT-SWAP', 'trades'): ('58250.0', '9003'),
        ('BTC-USDT-SWAP', 'mark-price'): ('58240.8', '9003'),
        ('ETH-USDT-SWAP', 'trades'): ('1695.50', '9004'),
        ('ETH-USDT-SWAP', 'mark-price'): ('1694.80', '9004'),
    }
    for key, (px, tid) in sorted(stage2_prices.items()):
        raw = data_frame(key[0], key[1], price=px, ts_ms=ts1_ms, trade_id=tid)
        session.ingest_raw(raw, received=t1, monotonic=16.0)
    session.checkpoint(now=t1, monotonic=16.0, label='STAGE2_PRICE_UPDATED_FRESH')

    # Stage 3: At T+15s+121s (age 121s > 120s TTL) -> deterministic transition to BLIND
    t2 = t1 + timedelta(seconds=121)
    session.checkpoint(now=t2, monotonic=137.0, label='STAGE3_TTL_121S_EXPIRED_BLIND')

    # Stage 4: Explicit disconnect checkpoint -> BLIND
    t3 = t2 + timedelta(seconds=1)
    session.disconnect(now=t3, monotonic=138.0, label='STAGE4_DISCONNECTED_BLIND')

    inspected = inspect_step10b_db(
        drill_db,
        t3.isoformat(),
        provenance_category='SYNTHETIC_DRILL',
    )
    return dict(
        status='SYNTHETIC_STEP10B_DRILL_ONLY',
        provenance_category='SYNTHETIC_DRILL',
        source_type='SYNTHETIC_REPLAY',
        warning='SYNTHETIC_REPLAY_WIRING_DRILL_ONLY; NOT_REAL_MARKET; NEVER_MIXED_WITH_ARCHIVE_OR_LIVE',
        transitions=session.transitions,
        database=inspected,
    )


def read_observation_state(state_dir, now, *, active_session=None, external_step10b_db=None):
    """Build the complete three-category Step 10-B market observation state for V1 adapter.snapshot()."""
    state_dir = Path(state_dir)
    mat_path = state_dir / 'step10b_materialization.json'
    if not mat_path.exists():
        raise ValueError('STEP10B_MATERIALIZATION_MISSING')
    mat = json.loads(mat_path.read_text(encoding='utf-8'))
    archive_db_path = state_dir / mat['database_file']

    expected_sha = None if (
        active_session is not None and active_session.db_path.resolve() == archive_db_path.resolve()
    ) else mat['database_sha256']

    archived_view = inspect_step10b_db(
        archive_db_path,
        now,
        expected_db_sha256=expected_sha,
        active_session=active_session if (
            active_session is not None and active_session.db_path.resolve() == archive_db_path.resolve()
        ) else None,
        provenance_category='ARCHIVED_HISTORY_OBSERVATION',
    )
    archived_view.update(
        status='ARCHIVED_REAL_SAMPLE_REPLAY_NOT_LIVE',
        role=mat['role'],
        source_run=mat['source_run'],
        source_artifact=mat['source_artifact'],
        source_artifact_zip_sha256=mat['source_artifact_zip_sha256'],
        archive_received_at=mat['archive_received_at'],
        reception_time_health_state=mat['reception_time_health']['state'],
        reception_time_tracks=mat['reception_time_health']['tracks'],
        post_close_health_state=mat['post_close_health']['state'],
    )

    live_view = dict(
        provenance_category='LIVE_OBSERVATION',
        status='BLOCKED_LIVE_NOT_AUTHORIZED_OFFLINE',
        source_type=wss.REAL,
        connected=False,
        current_health_state='BLIND',
        current_tracks={name: 'BLIND' for name in TRACK_NAMES},
        reason='OFFLINE_DEFAULT_NO_UNAUTHORIZED_PUBLIC_WSS_CONNECTION',
        network_requests=0,
        live_candidate=False,
        streams={'BTC-USDT-SWAP': {'TRADE': None, 'MARK': None}, 'ETH-USDT-SWAP': {'TRADE': None, 'MARK': None}},
        tracks=[],
        **wss.SAFETY,
    )
    if external_step10b_db is not None:
        ext_view = inspect_step10b_db(
            external_step10b_db,
            now,
            active_session=active_session if (
                active_session is not None and active_session.db_path.resolve() == Path(external_step10b_db).resolve()
            ) else None,
        )
        if ext_view['source_type'] == wss.REAL:
            live_view = dict(
                ext_view,
                provenance_category='LIVE_OBSERVATION',
                status='ATTACHED_STEP10B_REAL_DB_READONLY' if not ext_view['connected'] else 'ACTIVE_STEP10B_SESSION',
                reason='READONLY_STEP10B_SQLITE_INSPECTION_NO_NEW_NETWORK_REQUEST',
                network_requests=0,
            )
        elif ext_view['source_type'] == 'RESEARCH_IMPORT_UNVERIFIED':
            archived_view = dict(
                ext_view,
                provenance_category='ARCHIVED_HISTORY_OBSERVATION',
                status='ATTACHED_STEP10B_RESEARCH_DB_READONLY' if not ext_view['connected'] else 'ACTIVE_STEP10B_RESEARCH_SESSION',
                role='ATTACHED_RESEARCH_IMPORT_UNVERIFIED_NOT_LIVE',
                source_run=mat['source_run'],
                source_artifact=mat['source_artifact'],
                reception_time_health_state=mat['reception_time_health']['state'],
            )

    synth_db_path = state_dir / 'synthetic_step10b_drill.sqlite'
    if active_session is not None and active_session.mode == 'SYNTHETIC_REPLAY':
        synth_inspected = inspect_step10b_db(
            active_session.db_path,
            now,
            active_session=active_session,
            provenance_category='SYNTHETIC_DRILL',
        )
        synthetic_view = dict(
            status='SYNTHETIC_STEP10B_ACTIVE_SESSION_DRILL',
            provenance_category='SYNTHETIC_DRILL',
            source_type='SYNTHETIC_REPLAY',
            warning='SYNTHETIC_REPLAY_WIRING_DRILL_ONLY; NOT_REAL_MARKET',
            transitions=active_session.transitions,
            database=synth_inspected,
        )
    elif synth_db_path.exists():
        synth_inspected = inspect_step10b_db(
            synth_db_path,
            now,
            provenance_category='SYNTHETIC_DRILL',
        )
        drill_meta_path = state_dir / 'synthetic_step10b_drill.json'
        transitions = json.loads(drill_meta_path.read_text(encoding='utf-8'))['transitions'] if drill_meta_path.exists() else []
        synthetic_view = dict(
            status='SYNTHETIC_STEP10B_DRILL_ONLY',
            provenance_category='SYNTHETIC_DRILL',
            source_type='SYNTHETIC_REPLAY',
            warning='SYNTHETIC_REPLAY_WIRING_DRILL_ONLY; NOT_REAL_MARKET',
            transitions=transitions,
            database=synth_inspected,
        )
    else:
        synthetic_view = run_synthetic_step10b_drill(state_dir)
        (state_dir / 'synthetic_step10b_drill.json').write_text(
            json.dumps(dict(transitions=synthetic_view['transitions']), ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8',
        )

    if live_view.get('four_streams_populated'):
        active_surface = live_view
        surface_label = '实时观测库（只读核验）' if not live_view['connected'] else '实时观测会话'
    else:
        active_surface = archived_view
        surface_label = '归档实采回放（非实时）'

    w6_s1_streams = {}
    for inst in ('BTC-USDT-SWAP', 'ETH-USDT-SWAP'):
        t_px = active_surface['streams'].get(inst, {}).get('TRADE')
        m_px = active_surface['streams'].get(inst, {}).get('MARK')
        w6_s1_streams[inst] = dict(
            TRADE=f"{t_px} [{surface_label} · {active_surface['current_health_state']}]" if t_px else '未验证',
            MARK=f"{m_px} [{surface_label} · {active_surface['current_health_state']}]" if m_px else '未验证',
        )

    return dict(
        schema='STEP10B_V1_MARKET_OBSERVATION_LAYER_V1',
        gateway_module='development/step10/ws_connector.py',
        gateway_sha256=WS_CONNECTOR_SHA256,
        ttl_seconds=int(wss.TTL.total_seconds()),
        provenance_separation=dict(
            live_observation='REAL_OBSERVED_UNVERIFIED (Public WSS; blocked offline without authorization; strict 120s TTL -> BLIND)',
            archived_history_observation='RESEARCH_IMPORT_UNVERIFIED (Verified archived OKX WSS frames replayed via ws_connector.Sink)',
            synthetic_drill='SYNTHETIC_REPLAY (Isolated offline wiring & state-transition drill; never mixed with real/archived DBs)',
        ),
        live_observation=live_view,
        archived_observation=archived_view,
        synthetic_drill=synthetic_view,
        w6_s1_projection=dict(
            status=live_view['current_health_state'] if live_view.get('connected') else 'BLIND',
            freshness=(
                'FRESH_LIVE_SESSION' if live_view.get('current_health_state') == 'FRESH' else
                'FRESH_ARCHIVE_SESSION_NOT_LIVE' if archived_view['current_health_state'] == 'FRESH' else
                'ARCHIVED_STEP10B_OBSERVATION_NOT_LIVE'
            ),
            reason=(
                'STEP10B_CONNECTED_FOUR_STREAMS_FRESH'
                if (live_view.get('current_health_state') == 'FRESH' or archived_view['current_health_state'] == 'FRESH')
                else 'LIVE_BLOCKED_OFFLINE_SHOWING_ARCHIVED_STEP10B_RECEIPTS_BLIND'
            ),
            streams=w6_s1_streams,
        ),
        step04_gate_bypassed=False,
        step05_gate_bypassed=False,
        network_requests=0,
        **wss.SAFETY,
    )
