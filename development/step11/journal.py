"""Dedicated Step11 journal. Existing Bus and forecast schemas are untouched."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from ..forecast import step05_offline as evidence


VERSION = 1
APP_ID = 0x4D533131
FIRST, LAST = 4, 10
PERIOD = 15 * 60
SCHEMA = (
    """CREATE TABLE cycles (
           slot INTEGER PRIMARY KEY, contract_sha256 TEXT NOT NULL, completed INTEGER NOT NULL DEFAULT 0
           CHECK (completed IN (0, 1))) STRICT""",
    """CREATE TABLE payloads (
           sha256 TEXT PRIMARY KEY, payload TEXT NOT NULL) STRICT""",
    """CREATE TABLE checkpoints (
           slot INTEGER NOT NULL REFERENCES cycles(slot), step INTEGER NOT NULL, previous_hash TEXT,
           evidence_hash TEXT NOT NULL, payload_sha256 TEXT NOT NULL REFERENCES payloads(sha256),
           PRIMARY KEY(slot, step)) STRICT""",
    """CREATE TABLE worker_health (
           id INTEGER PRIMARY KEY CHECK(id = 1), generation TEXT NOT NULL,
           last_heartbeat_timestamp TEXT NOT NULL, status TEXT NOT NULL) STRICT""",
    """CREATE TABLE input_tapes (
           sha256 TEXT PRIMARY KEY, content BLOB NOT NULL) STRICT""",
    """CREATE TRIGGER checkpoint_no_update BEFORE UPDATE ON checkpoints
       BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY'); END""",
    """CREATE TRIGGER checkpoint_no_delete BEFORE DELETE ON checkpoints
       BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY'); END""",
)


class Journal:
    def __init__(self, state):
        root = Path(state).absolute()
        if os.name=='nt':
            import ctypes
            if len(root.drive)!=2 or ctypes.windll.kernel32.GetDriveTypeW(root.anchor) not in (2,3,6):
                raise ValueError('STEP11_LOCAL_STATE_REQUIRED')
        if any(p.is_symlink() or p.is_junction() for p in (root, *root.parents)):
            raise ValueError('STEP11_STATE_REPARSE_POINT')
        self.root = root
        self.path = root / 'guardian-state.sqlite3'

    @contextmanager
    def _db(self, *, write=False, initialize=False):
        files = (self.path, Path(str(self.path)+'-wal'), Path(str(self.path)+'-shm'))
        if any(p.is_symlink() or p.is_junction() for p in files):
            raise ValueError('STEP11_JOURNAL_REPARSE_POINT')
        mode = 'rwc' if initialize else 'rw' if write else 'ro'
        db = sqlite3.connect(self.path.as_uri()+'?mode='+mode, uri=True, timeout=5)
        try:
            db.execute('PRAGMA foreign_keys=ON')
            if write:
                db.execute('PRAGMA synchronous=FULL')
                if initialize and db.execute('PRAGMA journal_mode=WAL').fetchone()[0] != 'wal':
                    raise ValueError('STEP11_WAL_REQUIRED')
                db.execute('BEGIN IMMEDIATE')
            else:
                db.execute('PRAGMA query_only=ON')
                db.execute('BEGIN')
            app = db.execute('PRAGMA application_id').fetchone()[0]
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if initialize and (app,version)==(0,0):
                if db.execute("SELECT 1 FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'").fetchone():
                    raise ValueError('STEP11_JOURNAL_ID')
                for sql in SCHEMA:
                    db.execute(sql)
                db.execute(f'PRAGMA application_id={APP_ID}')
                db.execute(f'PRAGMA user_version={VERSION}')
            elif (app,version)!=(APP_ID,VERSION):
                raise ValueError('STEP11_JOURNAL_ID')
            yield db
            if write:
                db.commit()
        finally:
            db.close()

    def initialize(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with self._db(write=True, initialize=True):
            pass

    def heartbeat(self, generation, timestamp, status):
        with self._db(write=True) as db:
            db.execute("""INSERT INTO worker_health VALUES (1, ?, ?, ?)
                          ON CONFLICT(id) DO UPDATE SET generation=excluded.generation,
                          last_heartbeat_timestamp=excluded.last_heartbeat_timestamp,
                          status=excluded.status""", (generation,timestamp,status))

    def pin_tape(self, raw):
        digest = hashlib.sha256(raw).hexdigest()
        with self._db(write=True) as db:
            db.execute('INSERT OR IGNORE INTO input_tapes VALUES (?,?)',(digest,raw))
            if db.execute('SELECT content FROM input_tapes WHERE sha256=?',(digest,)).fetchone()[0] != raw:
                raise ValueError('STEP11_TAPE_CONFLICT')
        return digest

    def tape(self, digest):
        with self._db() as db:
            row = db.execute('SELECT content FROM input_tapes WHERE sha256=?',(digest,)).fetchone()
        if row is None or hashlib.sha256(row[0]).hexdigest()!=digest:
            raise ValueError('STEP11_TAPE_INVALID')
        return row[0]

    def request(self, slot, contract_sha256):
        if type(slot) is not int or slot < 0 or slot % PERIOD or not evidence.sha(contract_sha256):
            raise ValueError('STEP11_SLOT_CONTRACT')
        with self._db(write=True) as db:
            db.execute('INSERT OR IGNORE INTO cycles(slot, contract_sha256) VALUES (?,?)', (slot,contract_sha256))
            row = db.execute('SELECT contract_sha256 FROM cycles WHERE slot=?',(slot,)).fetchone()
            if row[0]!=contract_sha256:
                raise ValueError('STEP11_CONTRACT_CHANGED')

    def next_slot(self):
        with self._db() as db:
            row = db.execute('SELECT slot FROM cycles WHERE completed=0 ORDER BY slot LIMIT 1').fetchone()
            return row[0] if row else None

    @staticmethod
    def _restore(db, slot):
        cycle = db.execute('SELECT contract_sha256, completed FROM cycles WHERE slot=?',(slot,)).fetchone()
        if cycle is None:
            raise ValueError('STEP11_SLOT_UNKNOWN')
        contract, completed = cycle
        records = {}
        previous = contract
        for step, parent, digest, payload_sha, payload in db.execute(
                """SELECT c.step,c.previous_hash,c.evidence_hash,c.payload_sha256,p.payload
                   FROM checkpoints c LEFT JOIN payloads p ON c.payload_sha256=p.sha256
                   WHERE c.slot=? ORDER BY c.step""",(slot,)):
            if payload is None or hashlib.sha256(payload.encode()).hexdigest()!=payload_sha:
                raise ValueError('STEP11_CHECKPOINT_PAYLOAD_INVALID')
            output = json.loads(payload)
            if (step != FIRST+len(records) or step > LAST or parent != previous
                    or digest != evidence.digest([slot,contract,step,parent,output])):
                raise ValueError('STEP11_CHECKPOINT_INVALID')
            records[step] = output
            previous = digest
        if bool(completed) != (LAST in records):
            raise ValueError('STEP11_COMPLETION_MISMATCH')
        return records, previous, contract

    def restore(self, slot):
        with self._db() as db:
            return self._restore(db,slot)

    def save(self, slot, step, output, previous, contract):
        with self._db(write=True) as db:
            records, latest, bound = self._restore(db,slot)
            if bound != contract or latest != previous or step != FIRST+len(records) or step > LAST:
                raise ValueError('STEP11_CHECKPOINT_CONFLICT')
            digest = evidence.digest([slot,contract,step,previous,output])
            payload = evidence.encode(output)
            payload_sha = hashlib.sha256(payload.encode()).hexdigest()
            db.execute('INSERT OR IGNORE INTO payloads VALUES (?,?)',(payload_sha,payload))
            db.execute('INSERT INTO checkpoints VALUES (?,?,?,?,?)',
                       (slot,step,previous,digest,payload_sha))
            if step == LAST:
                db.execute('UPDATE cycles SET completed=1 WHERE slot=?',(slot,))
            return digest

    def dashboard_snapshot(self):
        with self._db() as db:
            health = db.execute(
                'SELECT generation,last_heartbeat_timestamp,status FROM worker_health WHERE id=1').fetchone()
            active = db.execute('SELECT slot FROM cycles WHERE completed=0 ORDER BY slot LIMIT 1').fetchone()
            completed = db.execute('SELECT slot FROM cycles WHERE completed=1 ORDER BY slot DESC LIMIT 1').fetchone()
            def cursor(row):
                if row is None:
                    return None
                records, digest, _ = self._restore(db,row[0])
                return dict(slot=row[0], last_completed_step=max(records, default=None),
                            evidence_hash=digest if records else None, steps=records)
            return dict(worker=dict(zip(('generation','last_heartbeat_timestamp','status'),health)) if health else None,
                        active=cursor(active), completed=cursor(completed))
