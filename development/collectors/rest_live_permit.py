"""One-use desktop grant and durable, fail-closed public REST request ledger."""

from contextlib import closing
import ctypes
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from . import rest_clock, rest_candidate_tracks as tracks
from . import rest_clock_preflight as preflight


ROOT = Path(__file__).resolve().parents[3]/'MS_REST_LIVE_RUNTIME'
GRANTS = ROOT/'grants'
RUNS = ROOT/'captures'
FEEDS = ROOT/'feeds'
HOST = 'www.okx.com'
ASSETS = ('ETH-USDT-SWAP','BTC-USDT-SWAP')
PERIODS = ('1H','4H','1D')
PROBE = tuple((kind, asset) for _ in range(2) for asset in ASSETS for kind in ('TRADE','MARK','OI'))
PROBE_POLICIES = ('strict', 'track-coverage')
RUN_SCOPES = ('full','candles-only',*tracks.EXPANDED_SCOPES)
SCOPE = 'MILLENNIUMSHIELD_DESKTOP_REST_LIVE_V1'
SUSTAINED_MINUTES = 24*60
SUSTAINED_GETS = 12500
SUSTAINED_RESTARTS = 3
MANAGED_FLAGS = ('CODEX_PRIMARY_RUNTIME_ROOT','CODEX_NETWORK_PROXY_ACTIVE','CODEX_SANDBOX_NETWORK_DISABLED',
                 'HTTPS_PROXY','https_proxy','ALL_PROXY','all_proxy','HTTP_PROXY','http_proxy')


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def ordinary_desktop():
    need(os.name=='nt' and not any(name in os.environ for name in MANAGED_FLAGS), 'LIVE_REQUIRES_ORDINARY_WINDOWS_DESKTOP')


def boot_session_id():
    """Return a stable identifier for the current OS boot session (changes across reboot)."""
    if os.name == 'nt':
        tick_ms = ctypes.windll.kernel32.GetTickCount64()
        boot_epoch_bucket = round((time.time() - (tick_ms / 1000.0)) / 120.0)
        return f'winboot-{boot_epoch_bucket}'
    boot_epoch_bucket = round((time.time() - time.monotonic()) / 120.0)
    return f'posixboot-{boot_epoch_bucket}'


def utc(value):
    instant = datetime.fromisoformat(value)
    need(instant.utcoffset()==timedelta(0), 'LIVE_GRANT_UTC_REQUIRED')
    return instant


def identity(value):
    need(UUID(value).hex==value, 'LIVE_GRANT_ID_INVALID')
    return value


def safe_child(root, name):
    path = root/name
    need(path.parent==root and not any(p.is_symlink() or p.is_junction() for p in (path,*path.parents)), 'LIVE_PATH_ALIAS')
    return path


def approval_limits(run_scope):
    return (SUSTAINED_MINUTES, SUSTAINED_GETS) if run_scope==tracks.SUSTAINED else (60,300)


def issue(reference, minutes, max_gets, *, probe_policy='strict', run_scope='full', release_binding=None):
    ordinary_desktop()
    need(isinstance(reference,str) and re.fullmatch(r'[A-Za-z0-9_.-]{6,64}',reference)
         and not reference.startswith(('STEP02-30M-198GET','STEP02-STEP04-18GET')), 'NEW_INDEPENDENT_APPROVAL_REFERENCE_REQUIRED')
    need(run_scope in RUN_SCOPES and (run_scope!='candles-only' or probe_policy=='strict'), 'LIVE_GRANT_RUN_SCOPE')
    need((probe_policy=='per-track' if run_scope==tracks.SUSTAINED else probe_policy in PROBE_POLICIES),
         'LIVE_GRANT_PROBE_POLICY')
    max_minutes, cap = approval_limits(run_scope)
    need(type(minutes) is int and 1<=minutes<=max_minutes and type(max_gets) is int and 18<=max_gets<=cap,
         'LIVE_APPROVAL_LIMIT')
    need(not active_grants(), 'LIVE_GRANT_ALREADY_ACTIVE')
    if release_binding is not None:
        need(isinstance(release_binding, dict)
             and isinstance(release_binding.get('release_id'), str) and bool(release_binding['release_id'])
             and isinstance(release_binding.get('manifest_path'), str) and bool(release_binding['manifest_path'])
             and re.fullmatch(r'[a-f0-9]{64}', str(release_binding.get('manifest_sha256', '')))
             and re.fullmatch(r'[a-f0-9]{40}', str(release_binding.get('commit_sha', ''))),
             'LIVE_RELEASE_BINDING_INVALID')
    # An identified operator deliberately issues the bounded, local grant. The
    # collector has no code path that creates or renews an approval on its own.
    grant_id = uuid4().hex
    start = datetime.now(timezone.utc)
    data = dict(schema=SCOPE, grant_id=grant_id, operator_reference=reference, host=HOST, assets=list(ASSETS),
                methods=['GET'], valid_from=start.isoformat(), expires_at=(start+timedelta(minutes=minutes)).isoformat(),
                max_gets=max_gets, probe_policy=probe_policy, run_scope=run_scope)
    if release_binding is not None:
        data['release_binding'] = dict(
            release_id=release_binding['release_id'],
            manifest_path=release_binding['manifest_path'],
            manifest_sha256=release_binding['manifest_sha256'],
            commit_sha=release_binding['commit_sha'],
        )
    marker = safe_child(GRANTS,reference+'.issued')
    marker.parent.mkdir(parents=True,exist_ok=True)
    with marker.open('x',encoding='ascii') as output:
        output.write(grant_id+'\n')
        output.flush()
        os.fsync(output.fileno())
    path = safe_child(GRANTS,grant_id+'.json')
    with path.open('x',encoding='ascii') as output:
        json.dump(data,output,sort_keys=True)
        output.flush()
        os.fsync(output.fileno())
    return data


def read_grant(grant_id):
    file = safe_child(GRANTS,identity(grant_id)+'.json')
    raw = file.read_bytes()
    grant = json.loads(raw)
    run_scope = grant.get('run_scope','full')
    max_minutes, cap = approval_limits(run_scope)
    need(grant['schema']==SCOPE and grant['grant_id']==grant_id and grant['host']==HOST
         and grant['assets']==list(ASSETS) and grant['methods']==['GET'] and type(grant['max_gets']) is int
         and 18<=grant['max_gets']<=cap, 'LIVE_GRANT_SCOPE')
    reference = grant['operator_reference']
    need(isinstance(reference,str) and re.fullmatch(r'[A-Za-z0-9_.-]{6,64}',reference)
         and not reference.startswith(('STEP02-30M-198GET','STEP02-STEP04-18GET'))
         and safe_child(GRANTS,reference+'.issued').read_text(encoding='ascii').strip()==grant_id,
         'LIVE_GRANT_ISSUANCE_RECORD')
    need(timedelta(0)<utc(grant['expires_at'])-utc(grant['valid_from'])<=timedelta(minutes=max_minutes), 'LIVE_GRANT_DURATION')
    probe_policy = grant.get('probe_policy','strict')
    need((probe_policy=='per-track' if run_scope==tracks.SUSTAINED else probe_policy in PROBE_POLICIES),
         'LIVE_GRANT_PROBE_POLICY')
    need(run_scope in RUN_SCOPES and (run_scope!='candles-only' or grant.get('probe_policy','strict')=='strict'),
         'LIVE_GRANT_RUN_SCOPE')
    if 'release_binding' in grant:
        rb = grant['release_binding']
        need(isinstance(rb, dict)
             and isinstance(rb.get('release_id'), str) and bool(rb['release_id'])
             and isinstance(rb.get('manifest_path'), str) and bool(rb['manifest_path'])
             and re.fullmatch(r'[a-f0-9]{64}', str(rb.get('manifest_sha256', '')))
             and re.fullmatch(r'[a-f0-9]{40}', str(rb.get('commit_sha', ''))),
             'LIVE_RELEASE_BINDING_INVALID')
    return grant, sha256(raw).hexdigest()


def active_grants():
    now = datetime.now(timezone.utc)
    found = []
    for file in GRANTS.glob('*.json'):
        grant, _ = read_grant(file.stem)
        if cancelled(file.stem):
            continue
        if utc(grant['valid_from'])<=now<utc(grant['expires_at']):
            directory = safe_child(RUNS,file.stem)
            if directory.exists():
                try:
                    status = Ledger(file.stem).status()
                except (ValueError, OSError, sqlite3.Error):
                    continue
                if status['closed_reason'] is not None:
                    continue
                if status.get('boot_session_id') and status['boot_session_id'] != boot_session_id():
                    continue
            if not directory.exists() and safe_child(GRANTS,file.stem+'.opened').exists():
                continue
            found.append(file.stem)
    return found


def cancelled(grant_id):
    return safe_child(GRANTS,identity(grant_id)+'.cancelled').is_file()


def select():
    found = active_grants()
    need(len(found)==1, 'NEW_LIVE_AUTHORIZATION_REQUIRED' if not found else 'MULTIPLE_ACTIVE_LIVE_GRANTS')
    return found[0]


def candle_target(target):
    url = urlsplit(target)
    query = parse_qs(url.query)
    assets = query.get('instId',())
    periods = query.get('bar',())
    return (not (url.scheme or url.netloc or url.fragment) and url.path=='/api/v5/market/history-candles'
            and len(assets)==len(periods)==1 and assets[0] in ASSETS and periods[0] in PERIODS)


def expanded_target(target, kind=None, asset=None, *, sustained=False):
    url = urlsplit(target)
    q = parse_qs(url.query, keep_blank_values=True)
    assets = q.get('instId', [])
    if url.scheme or url.netloc or url.fragment or len(assets)!=1 or assets[0] not in ASSETS:
        return False
    if asset is not None and assets[0]!=asset:
        return False
    paths = {'/api/v5/market/ticker': 'TRADE', '/api/v5/public/mark-price': 'MARK',
             '/api/v5/public/open-interest': 'OI', '/api/v5/public/funding-rate': 'PREDICTED_FUNDING',
             '/api/v5/public/funding-rate-history': 'SETTLED_FUNDING',
             '/api/v5/market/candles': 'BARS', '/api/v5/market/history-candles': 'BARS'}
    found = paths.get(url.path)
    if found is None or (kind is not None and kind!=found):
        return False
    if url.path==tracks.MINUTE_PATH:
        return (target==tracks.minute_target(assets[0])
                or sustained and target==tracks.minute_history_target(assets[0]))
    if found=='BARS':
        return (len(q.get('bar', []))==1 and q['bar'][0] in (*PERIODS,*tracks.EXTRA_FROZEN_BARS)
                and set(q)<= {'instId','bar','limit','after'})
    allowed = {'instId','instType'} if found in ('MARK','OI') else (
        {'instId','limit'} if found=='SETTLED_FUNDING' else {'instId'})
    return set(q)<=allowed


class Ledger:
    def __init__(self, grant_id, *, create=False):
        self.grant, self.grant_sha = read_grant(grant_id)
        self.id = grant_id
        self.run = safe_child(RUNS, grant_id)
        self.path = safe_child(self.run,'request-budget.sqlite')
        self.start = utc(self.grant['valid_from'])
        self.end = utc(self.grant['expires_at'])
        self.cap = self.grant['max_gets']
        self.probe_policy = self.grant.get('probe_policy','strict')
        self.run_scope = self.grant.get('run_scope','full')
        self.release_binding = self.grant.get('release_binding')
        if create and not self.run.exists():
            self.window(rest_clock.capture())
            with safe_child(GRANTS,self.id+'.opened').open('x',encoding='ascii') as stream:
                stream.write(self.grant_sha+'\n')
                stream.flush()
                os.fsync(stream.fileno())
            self.run.mkdir(parents=True)
            anchor_sample = rest_clock.capture()
            anchor_json = json.dumps(anchor_sample)
            boot_id = boot_session_id()
            rel_id = self.release_binding['release_id'] if self.release_binding else None
            rel_sha = self.release_binding['manifest_sha256'] if self.release_binding else None
            # A partially created run cannot be reopened as a fresh budget.
            with closing(self.db(create=True)) as db, db:
                db.execute('PRAGMA journal_mode=WAL')
                db.executescript('''CREATE TABLE grant_state (
                    id INTEGER PRIMARY KEY CHECK(id=1), sha TEXT NOT NULL, anchor TEXT NOT NULL,
                    supervisor INTEGER, collector INTEGER, qualified INTEGER NOT NULL DEFAULT 0,
                    clock_epoch INTEGER NOT NULL DEFAULT 1, instance_id TEXT, boot_session_id TEXT,
                    preflight_path TEXT, preflight_sha256 TEXT, preflight_at TEXT, preflight_expires_at TEXT,
                    epoch_quarantined INTEGER NOT NULL DEFAULT 0, epoch_quarantine_reason TEXT,
                    release_id TEXT, release_manifest_sha256 TEXT,
                    closed_reason TEXT) STRICT;
                    CREATE TABLE slots (seq INTEGER PRIMARY KEY, target TEXT NOT NULL,
                    owner INTEGER NOT NULL, reserved_at TEXT NOT NULL, claimed INTEGER NOT NULL DEFAULT 0) STRICT;
                    CREATE TABLE clock_epochs (
                    epoch INTEGER PRIMARY KEY, anchor TEXT NOT NULL, boot_session_id TEXT NOT NULL,
                    instance_id TEXT, preflight_path TEXT, preflight_sha256 TEXT,
                    preflight_at TEXT, preflight_expires_at TEXT,
                    quarantined INTEGER NOT NULL DEFAULT 0, reason TEXT) STRICT;
                    CREATE TABLE clock_preflight_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    epoch INTEGER NOT NULL,
                    recorded_at TEXT NOT NULL,
                    anchor TEXT NOT NULL,
                    instance_id TEXT,
                    preflight_path TEXT NOT NULL,
                    preflight_sha256 TEXT NOT NULL,
                    preflight_at TEXT NOT NULL,
                    preflight_expires_at TEXT NOT NULL,
                    uncertainty_seconds REAL) STRICT;''')
                db.execute('''INSERT INTO grant_state(id,sha,anchor,clock_epoch,boot_session_id,release_id,release_manifest_sha256)
                              VALUES(1,?,?,1,?,?,?)''',
                           (self.grant_sha, anchor_json, boot_id, rel_id, rel_sha))
                db.execute('INSERT INTO clock_epochs(epoch,anchor,boot_session_id) VALUES(1,?,?)',
                           (anchor_json, boot_id))
                if self.run_scope==tracks.SUSTAINED:
                    db.execute('CREATE TABLE sustained_restarts (id INTEGER PRIMARY KEY, at TEXT NOT NULL) STRICT')
            with (self.run/'permit.json').open('x',encoding='utf-8') as stream:
                json.dump(dict(run_id=self.id, source=SCOPE, **self.grant),stream)
        need(self.path.is_file() and (self.run/'permit.json').is_file(), 'LIVE_LEDGER_MISSING_OR_INCOMPLETE')
        with closing(self.db(readonly=True)) as db:
            self.state(db)

    def db(self, *, create=False, readonly=False):
        mode = 'ro' if readonly else 'rwc' if create else 'rw'
        db = sqlite3.connect(self.path.as_uri()+'?mode='+mode, uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        if not readonly:
            db.execute('PRAGMA synchronous=FULL')
        return db

    def state(self, db):
        row = db.execute('SELECT * FROM grant_state WHERE id=1').fetchone()
        need(row is not None and row['sha']==self.grant_sha, 'LIVE_LEDGER_GRANT_MISMATCH')
        return row

    def window(self, sample, anchor=None):
        now = utc(sample['utc'])
        need(self.start<=now<self.end, 'LIVE_WINDOW_CLOSED')
        if anchor is not None:
            first = json.loads(anchor)
            rule = rest_clock.qualification({'anchor':first,'now':sample})
            need(not rule['error'], 'LIVE_GRANT_CLOCK_CHANGED:'+str(rule['error']))
        return (self.end-now).total_seconds()

    def active(self, row, at, *, allow_quarantined_reanchor: bool = False):
        need(row['closed_reason'] is None, 'LIVE_GRANT_FINISHED:'+str(row['closed_reason']))
        need(not cancelled(self.id), 'SUSTAINED_OPERATOR_CANCELLED' if self.run_scope==tracks.SUSTAINED else 'LIVE_GRANT_CANCELLED')
        row_keys = set(row.keys())
        if 'boot_session_id' in row_keys and row['boot_session_id']:
            need(row['boot_session_id'] == boot_session_id(), 'LIVE_SYSTEM_REBOOT_INVALIDATES_GRANT')
        if 'epoch_quarantined' in row_keys and not allow_quarantined_reanchor:
            need(not row['epoch_quarantined'], 'LIVE_CLOCK_EPOCH_QUARANTINED:'+str(row['epoch_quarantine_reason'] or 'UNKNOWN'))
        return self.window(at, None if allow_quarantined_reanchor else row['anchor'])

    def register(self, role, owner, parent=None, *, instance_id=None, allow_quarantined_reanchor: bool = False):
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = self.state(db)
            allow_q = bool(allow_quarantined_reanchor and role == 'supervisor' and self.run_scope == tracks.SUSTAINED)
            left = self.active(row, rest_clock.capture(), allow_quarantined_reanchor=allow_q)
            if role=='supervisor':
                if self.run_scope==tracks.SUSTAINED and row['supervisor'] is not None:
                    restart = db.execute('SELECT count(*) FROM sustained_restarts').fetchone()[0]
                    need(restart<SUSTAINED_RESTARTS, 'SUSTAINED_RESTART_LIMIT')
                    db.execute('INSERT INTO sustained_restarts(at) VALUES(?)',(rest_clock.capture()['utc'],))
                if instance_id is not None and 'instance_id' in row.keys():
                    db.execute('UPDATE grant_state SET supervisor=?,collector=NULL,instance_id=? WHERE id=1',(owner, instance_id))
                else:
                    db.execute('UPDATE grant_state SET supervisor=?,collector=NULL WHERE id=1',(owner,))
            else:
                need(role=='collector' and row['supervisor']==parent, 'LIVE_COLLECTOR_PARENT_MISMATCH')
                db.execute('UPDATE grant_state SET collector=? WHERE id=1',(owner,))
            return left

    def _require_sustained_preflight_row(self, row, *, now=None):
        if self.run_scope != tracks.SUSTAINED:
            return None
        row_keys = set(row.keys())
        p_path = row['preflight_path'] if 'preflight_path' in row_keys else None
        p_sha = row['preflight_sha256'] if 'preflight_sha256' in row_keys else None
        ok, err, meta = self._validate_preflight_blob(p_path, p_sha, row, now=now)
        need(ok, f'LIVE_SEND_GATE_BLOCKED:{err}')
        return meta

    def require_sustained_send_gate(self, *, now=None):
        """Enforce sustained clock-preflight gate; non-sustained scopes rely on active()+claim() probe rules."""
        if self.run_scope != tracks.SUSTAINED:
            with closing(self.db(readonly=True)) as db:
                db.execute('BEGIN')
                row = self.state(db)
                self.active(row, rest_clock.capture())
                return dict(ok=True, reason=None, qualified=bool(row['qualified']), sustained_preflight_ok=False)
        gate = self.live_gate_status(now=now)
        need(gate['ok'], f"LIVE_SEND_GATE_BLOCKED:{gate['reason']}")
        need(gate.get('sustained_preflight_ok') is True, f"LIVE_SEND_GATE_BLOCKED:{gate.get('reason') or 'CLOCK_PREFLIGHT_REQUIRED'}")
        return gate

    def authorize_send(self, seq, target, owner):
        """Consume one worker claim durably before any network I/O, including retries."""
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = self.state(db)
            sample = rest_clock.capture()
            self.active(row, sample)
            need(row['collector'] == owner, 'LIVE_COLLECTOR_OWNER_MISMATCH')
            need(not (self.run / 'stop.requested').exists(), 'OPERATOR_STOP')
            if self.run_scope == 'candles-only':
                need(candle_target(target), 'LIVE_CANDLES_SCOPE_ONLY')
            if self.run_scope == 'full':
                url = urlsplit(target)
                need(url.path in ('/api/v5/market/ticker', '/api/v5/public/mark-price',
                                  '/api/v5/public/open-interest', '/api/v5/market/history-candles')
                     and (url.path != '/api/v5/market/history-candles' or candle_target(target)),
                     'LIVE_TARGET_OUT_OF_SCOPE')
            probe = (None, None)
            if self.run_scope in ('full', tracks.EXPANDED) and not row['qualified']:
                need(1 <= seq <= len(PROBE), 'LIVE_FAST_PROBE_BLOCKED')
                probe = PROBE[seq - 1]
            need(expanded_target(target, *probe, sustained=self.run_scope == tracks.SUSTAINED),
                 'LIVE_TARGET_OUT_OF_SCOPE')
            self._require_sustained_preflight_row(row)
            need(db.execute("SELECT 1 FROM sqlite_master WHERE name='worker_dispatch' AND type='table'").fetchone()
                 is not None, 'LIVE_SLOT_NOT_CLAIMED_FOR_SEND')
            updated = db.execute(
                """UPDATE worker_dispatch SET authorized_at=?
                   WHERE seq=? AND worker=? AND authorized_at IS NULL AND clock_epoch=?
                   AND EXISTS (SELECT 1 FROM slots
                       WHERE seq=? AND target=? AND owner=? AND claimed=1)""",
                (sample['utc'], seq, os.getpid(), row['clock_epoch'], seq, target, owner),
            )
            need(updated.rowcount == 1, 'LIVE_SLOT_NOT_CLAIMED_FOR_SEND')

    def reserve(self, kind, asset, target, owner):
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = self.state(db)
            sample = rest_clock.capture()
            self.active(row,sample)
            self._require_sustained_preflight_row(row)
            need(row['collector']==owner, 'LIVE_COLLECTOR_OWNER_MISMATCH')
            seq = db.execute('SELECT COALESCE(max(seq),0)+1 FROM slots').fetchone()[0]
            need(seq<=self.cap, 'REQUEST_LIMIT')
            if self.run_scope=='candles-only':
                need(kind=='BARS' and asset in ASSETS and candle_target(target), 'LIVE_CANDLES_SCOPE_ONLY')
            if self.run_scope in tracks.EXPANDED_SCOPES:
                need(expanded_target(target,kind,asset,sustained=self.run_scope==tracks.SUSTAINED),
                     'LIVE_EXPANDED_TARGET_OUT_OF_SCOPE')
            if self.run_scope in ('full',tracks.EXPANDED) and not row['qualified']:
                need(seq<=len(PROBE) and PROBE[seq-1]==(kind,asset), 'LIVE_FAST_PROBE_BLOCKED')
            db.execute('INSERT INTO slots(seq,target,owner,reserved_at) VALUES(?,?,?,?)',(seq,target,owner,sample['utc']))
            return seq

    def claim(self, seq, target, parent):
        if self.run_scope=='candles-only':
            need(candle_target(target), 'LIVE_CANDLES_SCOPE_ONLY')
        if self.run_scope in tracks.EXPANDED_SCOPES:
            need(expanded_target(target,sustained=self.run_scope==tracks.SUSTAINED),
                 'LIVE_EXPANDED_TARGET_OUT_OF_SCOPE')
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = self.state(db)
            self.active(row,rest_clock.capture())
            self._require_sustained_preflight_row(row)
            need(row['collector']==parent and db.execute('''UPDATE slots SET claimed=1
                 WHERE seq=? AND target=? AND owner=? AND claimed=0''',(seq,target,parent)).rowcount==1,
                 'LIVE_REQUEST_RESERVATION_NOT_CLAIMABLE')
            # Historical claims without this row cannot be sent again after an upgrade.
            db.execute("""CREATE TABLE IF NOT EXISTS worker_dispatch (
                       seq INTEGER PRIMARY KEY, worker INTEGER NOT NULL,
                       clock_epoch INTEGER NOT NULL, authorized_at TEXT) STRICT""")
            db.execute('INSERT INTO worker_dispatch(seq,worker,clock_epoch) VALUES(?,?,?)',
                       (seq, os.getpid(), row['clock_epoch']))

    def qualify(self, owner, *, observations=()):
        need(self.run_scope!='candles-only', 'LIVE_CANDLES_CANNOT_QUALIFY_FAST_TRACKS')
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = self.state(db)
            need(row['collector']==owner and not row['qualified'], 'LIVE_PROBE_OWNER')
            self.active(row,rest_clock.capture())
            need(db.execute('SELECT count(*) FROM slots WHERE seq BETWEEN 1 AND 12 AND claimed=1').fetchone()[0]==12,
                 'LIVE_FAST_PROBE_NOT_COMPLETE')
            if self.probe_policy=='track-coverage':
                need(len(observations)==len(PROBE), 'LIVE_FAST_PROBE_OBSERVATIONS_REQUIRED')
                accepted = set()
                raw_ids = set()
                for slot, ((kind,asset), observed) in enumerate(zip(PROBE,observations),1):
                    need((observed['slot'],observed['kind'],observed['instrument'])==(slot,kind,asset)
                         and type(observed['raw_id']) is int and observed['raw_id']>0
                         and observed['raw_id'] not in raw_ids,
                         'LIVE_FAST_PROBE_OBSERVATION_MISMATCH')
                    raw_ids.add(observed['raw_id'])
                    if observed['accepted'] is True and observed['reason'] is None:
                        accepted.add((kind,asset))
                    else:
                        need(observed['accepted'] is False and observed['reason']=='FUTURE_MARKET_EVENT',
                             'LIVE_FAST_PROBE_UNQUALIFIED_OBSERVATION')
                missing = set(PROBE)-accepted
                need(not missing, 'LIVE_FAST_PROBE_MISSING_TRACKS:'+','.join(f'{asset}|{kind}' for kind,asset in sorted(missing)))
            db.execute('UPDATE grant_state SET qualified=1 WHERE id=1')

    def _validate_preflight_blob(self, path_text, expected_sha, row, *, now=None):
        if not path_text or not expected_sha:
            return False, 'CLOCK_PREFLIGHT_MISSING', None
        try:
            preflight_root = safe_child(ROOT, 'clock-preflights')
            target = safe_child(preflight_root, Path(path_text).name)
            if target.resolve() != Path(path_text).resolve() or not target.is_file():
                return False, 'CLOCK_PREFLIGHT_FILE_MISSING', None
            raw = target.read_bytes()
        except (OSError, ValueError):
            return False, 'CLOCK_PREFLIGHT_READ_ERROR', None
        if sha256(raw).hexdigest() != expected_sha:
            return False, 'CLOCK_PREFLIGHT_SHA256_MISMATCH', None
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return False, 'CLOCK_PREFLIGHT_CORRUPT_JSON', None
        if not isinstance(data, dict):
            return False, 'CLOCK_PREFLIGHT_INVALID_OBJECT', None
        if (data.get('grant_id') != self.id or data.get('status') != 'CLOCK_REFERENCE_QUORUM_OK'
                or data.get('changed_system_clock') is not False or data.get('NEW_GETS') != 0):
            return False, 'CLOCK_PREFLIGHT_CLAIM_INVALID', None
        row_keys = set(row.keys())
        expected_instance = row['instance_id'] if 'instance_id' in row_keys else None
        expected_epoch = row['clock_epoch'] if 'clock_epoch' in row_keys else 1
        if expected_instance is not None and data.get('instance_id') != expected_instance:
            return False, 'CLOCK_PREFLIGHT_INSTANCE_MISMATCH', None
        if data.get('clock_epoch') is not None and data.get('clock_epoch') != expected_epoch:
            return False, 'CLOCK_PREFLIGHT_EPOCH_MISMATCH', None
        try:
            at_dt = utc(data['at_utc'])
            exp_text = data.get('expires_at_utc')
            ttl = int(data.get('ttl_seconds', preflight.DEFAULT_TTL_SECONDS))
            exp_dt = utc(exp_text) if exp_text else (at_dt + timedelta(seconds=ttl))
            check_now = now if now is not None else datetime.now(timezone.utc)
            if not (self.start - timedelta(seconds=60) <= at_dt < self.end):
                return False, 'CLOCK_PREFLIGHT_OUTSIDE_GRANT_WINDOW', None
            if not (timedelta(0) < exp_dt - at_dt <= timedelta(seconds=3600)):
                return False, 'CLOCK_PREFLIGHT_INVALID_TTL', None
            if check_now >= exp_dt:
                return False, 'CLOCK_PREFLIGHT_EXPIRED', None
            status, peers = preflight.assess(data.get('results') or {})
            if status != 'CLOCK_REFERENCE_QUORUM_OK':
                return False, f'CLOCK_PREFLIGHT_ASSESS_FAILED:{status}', None
            elapsed = max(0.0, (check_now - at_dt).total_seconds())
            uncertainty = preflight.compute_uncertainty_budget(peers, elapsed_since_preflight_seconds=elapsed)
            if uncertainty is None or uncertainty > 0.250:
                return False, 'CLOCK_PREFLIGHT_UNCERTAINTY_EXCEEDED', None
        except (KeyError, TypeError, ValueError):
            return False, 'CLOCK_PREFLIGHT_MALFORMED_TIME_OR_PEERS', None
        return True, None, dict(at=at_dt.isoformat(), expires_at=exp_dt.isoformat(), uncertainty=uncertainty)

    def record_clock_preflight(self, owner, *, path, expected_sha, instance_id=None, clock_epoch=None, now=None):
        need(self.run_scope == tracks.SUSTAINED, 'LIVE_CLOCK_PREFLIGHT_SUSTAINED_ONLY')
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = self.state(db)
            need(row['supervisor'] == owner, 'LIVE_SUPERVISOR_OWNER_MISMATCH')
            anchor_sample = rest_clock.capture()
            self.active(row, anchor_sample)
            if instance_id is not None and row['instance_id'] != instance_id:
                db.execute('UPDATE grant_state SET instance_id=? WHERE id=1', (instance_id,))
                row = self.state(db)
            if clock_epoch is not None:
                need(row['clock_epoch'] == clock_epoch, 'LIVE_CLOCK_EPOCH_MISMATCH')
            ok, err, meta = self._validate_preflight_blob(str(path), expected_sha, row, now=now)
            need(ok, f'LIVE_CLOCK_PREFLIGHT_INVALID:{err}')
            anchor_json = json.dumps(anchor_sample)
            db.execute(
                '''UPDATE grant_state
                   SET anchor=?, preflight_path=?, preflight_sha256=?, preflight_at=?, preflight_expires_at=?
                   WHERE id=1''',
                (anchor_json, str(path), expected_sha, meta['at'], meta['expires_at']),
            )
            db.execute(
                '''UPDATE clock_epochs
                   SET anchor=?, instance_id=?, preflight_path=?, preflight_sha256=?, preflight_at=?, preflight_expires_at=?
                   WHERE epoch=?''',
                (anchor_json, row['instance_id'], str(path), expected_sha, meta['at'], meta['expires_at'], row['clock_epoch']),
            )
            db.execute(
                '''CREATE TABLE IF NOT EXISTS clock_preflight_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    epoch INTEGER NOT NULL,
                    recorded_at TEXT NOT NULL,
                    anchor TEXT NOT NULL,
                    instance_id TEXT,
                    preflight_path TEXT NOT NULL,
                    preflight_sha256 TEXT NOT NULL,
                    preflight_at TEXT NOT NULL,
                    preflight_expires_at TEXT NOT NULL,
                    uncertainty_seconds REAL) STRICT'''
            )
            db.execute(
                '''INSERT INTO clock_preflight_history(
                    epoch, recorded_at, anchor, instance_id, preflight_path, preflight_sha256,
                    preflight_at, preflight_expires_at, uncertainty_seconds)
                   VALUES(?,?,?,?,?,?,?,?,?)''',
                (
                    row['clock_epoch'],
                    anchor_sample['utc'],
                    anchor_json,
                    row['instance_id'],
                    str(path),
                    expected_sha,
                    meta['at'],
                    meta['expires_at'],
                    meta.get('uncertainty'),
                ),
            )

    def quarantine_clock_epoch(self, reason, *, expected_epoch=None):
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = self.state(db)
            if expected_epoch is not None:
                need(row['clock_epoch'] == expected_epoch, 'LIVE_CLOCK_EPOCH_MISMATCH')
            db.execute(
                'UPDATE grant_state SET epoch_quarantined=1, epoch_quarantine_reason=? WHERE id=1',
                (reason,),
            )
            db.execute(
                'UPDATE clock_epochs SET quarantined=1, reason=? WHERE epoch=?',
                (reason, row['clock_epoch']),
            )

    def reanchor_clock_epoch(self, owner, *, instance_id, path, expected_sha, anchor_sample, now=None):
        need(self.run_scope == tracks.SUSTAINED, 'LIVE_CLOCK_EPOCH_REANCHOR_SUSTAINED_ONLY')
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = self.state(db)
            need(row['closed_reason'] is None, 'LIVE_GRANT_FINISHED:'+str(row['closed_reason']))
            need(not cancelled(self.id), 'SUSTAINED_OPERATOR_CANCELLED')
            need(row['boot_session_id'] == boot_session_id(), 'LIVE_SYSTEM_REBOOT_INVALIDATES_GRANT')
            need(row['supervisor'] == owner, 'LIVE_SUPERVISOR_OWNER_MISMATCH')
            self.window(anchor_sample)
            new_epoch = int(row['clock_epoch']) + 1
            anchor_json = json.dumps(anchor_sample)
            fake_row = dict(row)
            fake_row['instance_id'] = instance_id
            fake_row['clock_epoch'] = new_epoch
            ok, err, meta = self._validate_preflight_blob(str(path), expected_sha, fake_row, now=now)
            need(ok, f'LIVE_CLOCK_PREFLIGHT_INVALID:{err}')
            db.execute(
                '''INSERT INTO clock_epochs(epoch,anchor,boot_session_id,instance_id,preflight_path,
                                            preflight_sha256,preflight_at,preflight_expires_at,quarantined,reason)
                   VALUES(?,?,?,?,?,?,?,?,0,NULL)''',
                (new_epoch, anchor_json, row['boot_session_id'], instance_id, str(path), expected_sha,
                 meta['at'], meta['expires_at']),
            )
            db.execute(
                '''UPDATE grant_state
                   SET anchor=?, clock_epoch=?, instance_id=?, preflight_path=?, preflight_sha256=?,
                       preflight_at=?, preflight_expires_at=?, epoch_quarantined=0, epoch_quarantine_reason=NULL
                   WHERE id=1''',
                (anchor_json, new_epoch, instance_id, str(path), expected_sha, meta['at'], meta['expires_at']),
            )
            return new_epoch

    def live_gate_status(self, *, now=None):
        try:
            with closing(self.db(readonly=True)) as db:
                db.execute('BEGIN')
                row = self.state(db)
        except (ValueError, OSError, sqlite3.Error, json.JSONDecodeError) as exc:
            return dict(ok=False, reason='LIVE_LEDGER_UNREADABLE:'+str(exc), qualified=False,
                        sustained_preflight_ok=False, clock_epoch=None, preflight_sha256=None,
                        preflight_expires_at=None, uncertainty_seconds=None)

        row_keys = set(row.keys())
        clock_epoch = row['clock_epoch'] if 'clock_epoch' in row_keys else 1
        preflight_sha = row['preflight_sha256'] if 'preflight_sha256' in row_keys else None
        preflight_exp = row['preflight_expires_at'] if 'preflight_expires_at' in row_keys else None
        qualified = bool(row['qualified'])

        def deny(reason):
            return dict(ok=False, reason=reason, qualified=qualified, sustained_preflight_ok=False,
                        clock_epoch=clock_epoch, preflight_sha256=preflight_sha,
                        preflight_expires_at=preflight_exp, uncertainty_seconds=None)

        if row['closed_reason'] is not None:
            return deny('LIVE_GRANT_FINISHED:' + str(row['closed_reason']))
        try:
            if cancelled(self.id):
                return deny('SUSTAINED_OPERATOR_CANCELLED' if self.run_scope == tracks.SUSTAINED else 'LIVE_GRANT_CANCELLED')
        except (ValueError, OSError) as exc:
            return deny(str(exc))
        if 'boot_session_id' in row_keys and row['boot_session_id'] and row['boot_session_id'] != boot_session_id():
            return deny('LIVE_SYSTEM_REBOOT_INVALIDATES_GRANT')
        if 'epoch_quarantined' in row_keys and row['epoch_quarantined']:
            return deny('LIVE_CLOCK_EPOCH_QUARANTINED:' + str(row['epoch_quarantine_reason'] or 'UNKNOWN'))

        check_now = now if now is not None else datetime.now(timezone.utc)
        if not (self.start <= check_now < self.end):
            return deny('LIVE_WINDOW_CLOSED')

        if self.run_scope == 'candles-only':
            return dict(ok=True, reason=None, qualified=qualified, sustained_preflight_ok=False,
                        clock_epoch=clock_epoch, preflight_sha256=preflight_sha,
                        preflight_expires_at=preflight_exp, uncertainty_seconds=None)

        if self.run_scope == tracks.SUSTAINED:
            p_path = row['preflight_path'] if 'preflight_path' in row_keys else None
            ok, err, meta = self._validate_preflight_blob(p_path, preflight_sha, row, now=check_now)
            if not ok:
                return deny(err)
            return dict(ok=True, reason=None, qualified=qualified, sustained_preflight_ok=True,
                        clock_epoch=clock_epoch, preflight_sha256=preflight_sha,
                        preflight_expires_at=meta['expires_at'], uncertainty_seconds=meta['uncertainty'])

        if not qualified:
            return deny('FAST_TIME_QUALIFICATION')
        return dict(ok=True, reason=None, qualified=True, sustained_preflight_ok=False,
                    clock_epoch=clock_epoch, preflight_sha256=preflight_sha,
                    preflight_expires_at=preflight_exp, uncertainty_seconds=None)

    def verify_clock_preflight(self, *, now=None):
        gate = self.live_gate_status(now=now)
        return bool(gate['ok'] and gate['sustained_preflight_ok'])

    def close(self, reason):
        with closing(self.db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('UPDATE grant_state SET closed_reason=COALESCE(closed_reason,?),collector=NULL WHERE id=1',(reason,))

    def status(self):
        with closing(self.db(readonly=True)) as db:
            row = self.state(db)
            row_keys = set(row.keys())
            spent = db.execute('SELECT count(*) FROM slots').fetchone()[0]
            return dict(spent=spent, qualified=bool(row['qualified']), closed_reason=row['closed_reason'],
                        collector=row['collector'], anchor=row['anchor'],
                        clock_epoch=row['clock_epoch'] if 'clock_epoch' in row_keys else 1,
                        instance_id=row['instance_id'] if 'instance_id' in row_keys else None,
                        boot_session_id=row['boot_session_id'] if 'boot_session_id' in row_keys else None,
                        preflight_sha256=row['preflight_sha256'] if 'preflight_sha256' in row_keys else None,
                        preflight_expires_at=row['preflight_expires_at'] if 'preflight_expires_at' in row_keys else None,
                        epoch_quarantined=bool(row['epoch_quarantined']) if 'epoch_quarantined' in row_keys else False,
                        release_id=row['release_id'] if 'release_id' in row_keys else None,
                        release_manifest_sha256=row['release_manifest_sha256'] if 'release_manifest_sha256' in row_keys else None)
