"""Local SQLite WAL bus. No collector, trading or network integration."""
import hashlib
import json
import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from functools import lru_cache

VERSION = 5
MAX_FAST_SKEW_SECONDS = 0.250
APP_ID = 0x4D534255
SOURCES = ('REAL_OBSERVED_UNVERIFIED','RESEARCH_IMPORT_UNVERIFIED','SYNTHETIC_REPLAY')
TIME = ('event_time','first_published_at','system_received_at')
TABLES = {
    'market_bars': dict(exchange='TEXT', instrument='TEXT', interval='TEXT', price_basis='TEXT',
        open_at='TEXT', close_at='TEXT', open='TEXT', high='TEXT', low='TEXT', close='TEXT',
        volume='TEXT', closed='INTEGER'),
    'derivatives': dict(exchange='TEXT', instrument='TEXT', kind='TEXT', value='TEXT', unit='TEXT', settlement_at='TEXT'),
    'external_macro': dict(provider='TEXT', series='TEXT', kind='TEXT', scheduled_at='TEXT',
                          value='TEXT', unit='TEXT'),
    'track_heartbeats': dict(track='TEXT', market_state='TEXT', health='TEXT', last_success_at='TEXT', ttl_seconds='INTEGER'),
    'vintages': dict(vintage_id='TEXT UNIQUE', issued_at='TEXT', horizon_seconds='INTEGER', forecast_json='TEXT'),
    'vintage_results': dict(vintage_id='TEXT UNIQUE REFERENCES vintages(vintage_id)', result_json='TEXT'),
    'grid_runs': dict(run_id='TEXT UNIQUE', instrument='TEXT', side='TEXT', config_json='TEXT'),
    'alerts': dict(alert_id='TEXT', track='TEXT', delivery_status='TEXT', detail_json='TEXT')
}
OPTIONAL = {'volume','settlement_at','scheduled_at','value','unit','last_success_at'}
SCOPE = {
    'market_bars': ('exchange','instrument','interval','price_basis','open_at','close_at'),
    'derivatives': ('exchange','instrument','kind','event_time','settlement_at'),
    'external_macro': ('provider','series','kind','event_time'),
    'track_heartbeats': ('track',),
    'alerts': ('alert_id','track','event_time'),
}
INIT = [
    """CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, ddl_sha256 TEXT NOT NULL) STRICT""",
    """CREATE TABLE raw_payloads(
        id INTEGER PRIMARY KEY, receipt_key TEXT NOT NULL UNIQUE, source_type TEXT NOT NULL,
        source TEXT NOT NULL, request_json TEXT NOT NULL, http_status INTEGER,
        system_received_at TEXT NOT NULL, sha256 TEXT NOT NULL, body BLOB NOT NULL
    ) STRICT""",
]
for name, fields in TABLES.items():
    columns = ', '.join(f'"{k}" {t}' + ('' if k in OPTIONAL else ' NOT NULL') for k,t in fields.items())
    INIT.append(f"""CREATE TABLE {name}(
        id INTEGER PRIMARY KEY, record_key TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1),
        raw_id INTEGER NOT NULL REFERENCES raw_payloads(id), source_type TEXT NOT NULL,
        event_time TEXT NOT NULL, first_published_at TEXT, system_received_at TEXT NOT NULL,
        {columns}, UNIQUE(record_key, revision)
    ) STRICT""")
# Pin natural identities in addition to producer-supplied replay keys.
for name, columns in SCOPE.items():
    args = [f"coalesce({k},'')" if k=='settlement_at' else k for k in columns]
    INIT.append(f"CREATE UNIQUE INDEX {name}_identity_revision ON {name} ({','.join(args)}, revision)")
for name in ('raw_payloads','schema_migrations',*TABLES):
    for op in ('UPDATE','DELETE'):
        INIT.append(f"""CREATE TRIGGER {name}_no_{op.lower()} BEFORE {op} ON {name}
                       BEGIN SELECT RAISE(ABORT,'APPEND_ONLY'); END""")
MIGRATIONS = {1: tuple(INIT)}

# v2 only: snapshot quotes are not OHLC bars, and gap audits are not observations.
EXT = {
    'market_snapshots': dict(exchange='TEXT',instrument='TEXT',price_basis='TEXT',price='TEXT',field_path='TEXT'),
    'collection_scans': dict(exchange='TEXT',instrument='TEXT',interval='TEXT',
                             range_start_at='TEXT',range_end_at='TEXT',missing_bars='INTEGER'),
    'collection_gaps': dict(exchange='TEXT',instrument='TEXT',interval='TEXT',gap_open_at='TEXT',
                            gap_end_at='TEXT',missing_bars='INTEGER'),
}
V2=[]
for name, fields in EXT.items():
    columns=', '.join(f'{k} {typ} NOT NULL' for k,typ in fields.items())
    V2.append(f"""CREATE TABLE {name}(
        id INTEGER PRIMARY KEY, record_key TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1),
        raw_id INTEGER NOT NULL REFERENCES raw_payloads(id), source_type TEXT NOT NULL,
        event_time TEXT NOT NULL, first_published_at TEXT, system_received_at TEXT NOT NULL,
        {columns}, UNIQUE(record_key,revision)
    ) STRICT""")
    for op in ('UPDATE','DELETE'):
        V2.append(f"""CREATE TRIGGER {name}_no_{op.lower()} BEFORE {op} ON {name}
                       BEGIN SELECT RAISE(ABORT,'APPEND_ONLY'); END""")
MIGRATIONS[2]=tuple(V2)
TABLES.update(EXT)
SCOPE.update(market_snapshots=('exchange','instrument','price_basis','event_time'),
             collection_scans=('exchange','instrument','interval'),
             collection_gaps=('exchange','instrument','interval','gap_open_at','gap_end_at','event_time'))


# Step 03: independent macro observation and transport contracts.
V3_FIELDS = {
    'macro_events': dict(provider='TEXT', series='TEXT', period='TEXT', kind='TEXT',
                         scheduled_at='TEXT', value='TEXT', unit='TEXT'),
    'macro_source_checks': dict(provider='TEXT', feed='TEXT', result='TEXT', last_success_at='TEXT'),
}
V3 = []
for name,fields in V3_FIELDS.items():
    cols=', '.join(f'{k} {typ}'+('' if k in OPTIONAL else ' NOT NULL') for k,typ in fields.items())
    V3.append(f"""CREATE TABLE {name}(
        id INTEGER PRIMARY KEY, record_key TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1),
        raw_id INTEGER NOT NULL REFERENCES raw_payloads(id), source_type TEXT NOT NULL,
        event_time TEXT NOT NULL, first_published_at TEXT, system_received_at TEXT NOT NULL,
        {cols}, UNIQUE(record_key,revision)
    ) STRICT""")
    for op in ('UPDATE','DELETE'):
        V3.append(f"""CREATE TRIGGER {name}_no_{op.lower()} BEFORE {op} ON {name}
                       BEGIN SELECT RAISE(ABORT,'APPEND_ONLY'); END""")
V3.append('CREATE INDEX macro_checks_at ON macro_source_checks(record_key,system_received_at,revision)')
V3.append('CREATE INDEX macro_events_at ON macro_events(series,period,system_received_at,revision)')
MIGRATIONS[3]=tuple(V3)
TABLES.update(V3_FIELDS)
SCOPE.update(macro_events=('provider','series','period','kind','unit'),
             macro_source_checks=('provider','feed'))


# Step 03 remediation: additive; V1–V3 DDL remains byte-for-byte frozen.
V4_FIELDS = {
    'supplemental_observations': dict(provider='TEXT', kind='TEXT', subject='TEXT',
        window_start_at='TEXT', window_end_at='TEXT', scope_json='TEXT', metrics_json='TEXT'),
    'history_coverage': dict(exchange='TEXT', instrument='TEXT', series='TEXT',
        window_start_at='TEXT', window_end_at='TEXT', coverage_json='TEXT'),
}
V4 = []
for name, fields in V4_FIELDS.items():
    cols=', '.join(f'{k} {typ} NOT NULL' for k,typ in fields.items())
    V4.append(f"""CREATE TABLE {name}(
        id INTEGER PRIMARY KEY, record_key TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1),
        raw_id INTEGER NOT NULL REFERENCES raw_payloads(id), source_type TEXT NOT NULL,
        event_time TEXT NOT NULL, first_published_at TEXT, system_received_at TEXT NOT NULL,
        {cols}, UNIQUE(record_key,revision)
    ) STRICT""")
    for op in ('UPDATE','DELETE'):
        V4.append(f"""CREATE TRIGGER {name}_no_{op.lower()} BEFORE {op} ON {name}
                       BEGIN SELECT RAISE(ABORT,'APPEND_ONLY'); END""")
MIGRATIONS[4]=tuple(V4)
TABLES.update(V4_FIELDS)
SCOPE.update(supplemental_observations=('provider','kind','subject','window_start_at','window_end_at','scope_json'),
             history_coverage=('exchange','instrument','series','window_start_at','window_end_at'))


# Stage 4 FCR-2 (V5): additive causal-time & quarantine ledger; V1–V4 DDL remains byte-for-byte frozen.
QUALIFICATION_STATUSES = (
    'QUALIFIED',
    'QUARANTINED_CLOCK_JUMP',
    'QUARANTINED_IN_FLIGHT',
    'QUARANTINED_FUTURE_EVENT',
    'QUARANTINED_STALE_EVENT',
    'QUARANTINED_REVOKED',
    'QUARANTINED_REBOOT',
    'UNQUALIFIED',
)
V5 = [
    """CREATE TABLE causal_time_records(
        id INTEGER PRIMARY KEY,
        raw_id INTEGER NOT NULL REFERENCES raw_payloads(id),
        record_key TEXT NOT NULL,
        track TEXT NOT NULL,
        exchange_event_at TEXT NOT NULL,
        local_received_at TEXT NOT NULL,
        persisted_at TEXT NOT NULL,
        clock_epoch INTEGER NOT NULL CHECK(clock_epoch>=1),
        uncertainty_seconds TEXT NOT NULL,
        effective_available_at TEXT NOT NULL,
        qualification_status TEXT NOT NULL,
        quarantine_reason TEXT,
        boot_session_id TEXT NOT NULL,
        UNIQUE(raw_id, record_key)
    ) STRICT""",
    """CREATE TRIGGER causal_time_records_no_update BEFORE UPDATE ON causal_time_records
       BEGIN SELECT RAISE(ABORT,'APPEND_ONLY'); END""",
    """CREATE TRIGGER causal_time_records_no_delete BEFORE DELETE ON causal_time_records
       BEGIN SELECT RAISE(ABORT,'APPEND_ONLY'); END""",
    'CREATE INDEX causal_time_track_avail ON causal_time_records(track, effective_available_at, qualification_status)',
]
MIGRATIONS[5]=tuple(V5)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()

def migration_hash(version):
    return digest('\n'.join(MIGRATIONS[version]).encode())

def stamp(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)',value):
        raise ValueError('TIME_WITH_OFFSET_REQUIRED')
    return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat(timespec='microseconds')

def json_text(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)

def check(ok, code):
    if not ok:
        raise ValueError(code)

def number(v):
    check(isinstance(v,str) and re.fullmatch(r'-?\d{1,24}(?:\.\d{1,18})?',v), 'DECIMAL_STRING_REQUIRED')
    return Decimal(v)

def local_path(path):
    """Fail closed on unknown/network mounts; no caller option to bypass admission."""
    p=Path(path).absolute()
    check(not any(x.is_symlink() or x.is_junction() for x in (p,*p.parents)), 'SYMLINK_PATH')
    p=p.resolve()
    check(p.parent.is_dir(),'LOCAL_PARENT_REQUIRED')
    if sys.platform.startswith('linux'):
        mounts=[]
        for line in Path('/proc/self/mountinfo').read_text().splitlines():
            head, tail=line.split(' - ',1)
            mount=Path(re.sub(r'\\([0-7]{3})',lambda m:chr(int(m[1],8)),head.split()[4]))
            if p.is_relative_to(mount):
                mounts.append((len(mount.parts),tail.split()[0]))
        check(bool(mounts) and max(mounts)[1] in {'ext4','ext3','xfs','btrfs','overlay','tmpfs','zfs','f2fs'},
              'LOCAL_FILESYSTEM_NOT_VERIFIED')
    elif sys.platform=='win32':
        import ctypes
        buf=ctypes.create_unicode_buffer(32768)
        k=ctypes.windll.kernel32
        check(k.GetVolumePathNameW(str(p.parent),buf,len(buf)) and k.GetDriveTypeW(buf.value)==3,
              'LOCAL_FILESYSTEM_NOT_VERIFIED')
    else:
        raise ValueError('LOCAL_FILESYSTEM_NOT_VERIFIED')
    check(all(not (q.is_symlink() or q.is_junction()) for q in (Path(str(p)+'-wal'),Path(str(p)+'-shm'))),'SYMLINK_PATH')
    return p

def configure(c, timeout):
    c.row_factory=sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    c.execute(f'PRAGMA busy_timeout={timeout}')
    return c

def state(c):
    return (c.execute('PRAGMA application_id').fetchone()[0],
            c.execute('PRAGMA user_version').fetchone()[0])

def schema_hash(c):
    rows=c.execute("""SELECT type,name,tbl_name,sql FROM sqlite_schema
                      WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name""")
    return digest(json_text([list(r) for r in rows]).encode())

@lru_cache(maxsize=8)
def expected_schema_hash(target_version=None):
    ver = VERSION if target_version is None else target_version
    check(type(ver) is int and 1 <= ver <= VERSION, 'UNSUPPORTED_SCHEMA')
    c = sqlite3.connect(':memory:')
    try:
        with c:
            for version in range(1, ver + 1):
                for sql in MIGRATIONS[version]:
                    c.execute(sql)
            return schema_hash(c)
    finally:
        c.close()

def verify(c):
    check(state(c)==(APP_ID,VERSION),'UNSUPPORTED_SCHEMA')
    check(c.execute('PRAGMA journal_mode').fetchone()[0]=='wal','WAL_REQUIRED')
    expected=[(i,migration_hash(i)) for i in range(1,VERSION+1)]
    check([tuple(r) for r in c.execute('SELECT * FROM schema_migrations ORDER BY version')]==expected,
          'MIGRATION_HASH_MISMATCH')
    check(schema_hash(c)==expected_schema_hash(),'SCHEMA_DRIFT')

class Bus:
    def __init__(self,path='millennium_shield.sqlite',*,busy_timeout_ms=3000):
        check(type(busy_timeout_ms) is int and 1<=busy_timeout_ms<=60000,'TIMEOUT_RANGE')
        self.path=local_path(path)
        self.timeout=busy_timeout_ms

    def _writer(self):
        local_path(self.path)
        c=sqlite3.connect(self.path,isolation_level=None)
        try:
            configure(c,self.timeout)
            c.execute('PRAGMA synchronous=FULL')
            return c
        except BaseException:
            c.close()
            raise

    def initialize(self):
        c=self._writer()
        try:
            app,version=state(c)
            check(version<=VERSION and (app==APP_ID or (app,version)==(0,0)), 'UNSUPPORTED_SCHEMA')
            if app==0:
                check(not c.execute("SELECT 1 FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' LIMIT 1").fetchone(),
                      'NOT_AN_EMPTY_DATABASE')
            check(c.execute('PRAGMA journal_mode=WAL').fetchone()[0]=='wal','WAL_REQUIRED')
            c.execute('BEGIN IMMEDIATE')
            app,version=state(c)
            check(version<=VERSION and (app==APP_ID or (app,version)==(0,0)), 'UNSUPPORTED_SCHEMA')
            if app==0:
                check(not c.execute("SELECT 1 FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' LIMIT 1").fetchone(),
                      'NOT_AN_EMPTY_DATABASE')
                c.execute(f'PRAGMA application_id={APP_ID}')
            else:
                check([tuple(r) for r in c.execute('SELECT * FROM schema_migrations ORDER BY version')]
                      ==[(i,migration_hash(i)) for i in range(1,version+1)],'MIGRATION_HASH_MISMATCH')
            for i in range(version+1,VERSION+1):
                for sql in MIGRATIONS[i]:
                    c.execute(sql)
                c.execute('INSERT INTO schema_migrations VALUES (?,?)',(i,migration_hash(i)))
                c.execute(f'PRAGMA user_version={i}')
            verify(c)
            c.commit()
        finally:
            c.close()

    @contextmanager
    def submit(self):
        """The OS/SQLite WAL writer lock serializes commits across processes."""
        c=self._writer()
        writer=Writer(c)
        try:
            c.execute('BEGIN IMMEDIATE')
            verify(c)
            yield writer
            c.commit()
        finally:
            writer.active=False
            c.close()  # any uncommitted transaction rolls back

    @contextmanager
    def read(self):
        local_path(self.path)
        c=configure(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,isolation_level=None),self.timeout)
        try:
            c.execute('PRAGMA query_only=ON')
            c.execute('BEGIN')
            verify(c)
            allowed={sqlite3.SQLITE_SELECT,sqlite3.SQLITE_READ,sqlite3.SQLITE_FUNCTION,
                     sqlite3.SQLITE_RECURSIVE}
            read_pragmas={'foreign_keys','busy_timeout','integrity_check','foreign_key_check',
                          'journal_mode','user_version','application_id','query_only'}
            def authorize(op,arg,value,*_):
                if op in allowed or (op==sqlite3.SQLITE_PRAGMA and arg in read_pragmas and value is None):
                    return sqlite3.SQLITE_OK
                return sqlite3.SQLITE_DENY
            c.set_authorizer(authorize)
            yield Reader(c)
        finally:
            c.close()

    def checkpoint(self):
        c=self._writer()
        try:
            verify(c)
            return tuple(c.execute('PRAGMA wal_checkpoint(PASSIVE)').fetchone())
        finally:
            c.close()

class Reader:
    def __init__(self,c):
        self._c=c

    def execute(self,sql,parameters=()):
        return self._c.execute(sql,parameters).fetchall()

class Writer:
    def __init__(self,c):
        self._c=c
        self.active=True

    def _insert(self,table,row,keys):
        check(self.active,'TRANSACTION_CLOSED')
        old=self._c.execute(f'SELECT * FROM {table} WHERE '+ ' AND '.join(f'{k}=?' for k in keys),
                            tuple(row[k] for k in keys)).fetchone()
        if old:
            check(all(old[k]==v for k,v in row.items()),'IDEMPOTENCY_CONFLICT')
            return old['id']
        names=','.join('"'+k+'"' for k in row)
        return self._c.execute(f'INSERT INTO {table} ({names}) VALUES ({",".join("?" for _ in row)})',
                               tuple(row.values())).lastrowid

    def latest(self,table,key):
        check(self.active and table in TABLES,'RECORD_FIELDS')
        return self._c.execute(f'SELECT * FROM {table} WHERE record_key=? ORDER BY revision DESC LIMIT 1',
                               (key,)).fetchone()

    def source_types(self,source):
        check(self.active,'TRANSACTION_CLOSED')
        return tuple(r[0] for r in self._c.execute('SELECT DISTINCT source_type FROM raw_payloads WHERE source=?',(source,)))

    def raw(self,*,receipt_key,source_type,source,request,http_status,system_received_at,sha256,body):
        check(isinstance(body,bytes) and len(body)<=16*1024*1024 and digest(body)==sha256,'RAW_SHA_OR_SIZE')
        check(source_type in SOURCES and isinstance(source,str) and bool(source.strip()),'SOURCE_REQUIRED')
        check(isinstance(receipt_key,str) and bool(receipt_key.strip()) and isinstance(request,dict),'RECEIPT_REQUIRED')
        check(http_status is None or type(http_status) is int and 100<=http_status<=599,'HTTP_STATUS')
        return self._insert('raw_payloads',dict(receipt_key=receipt_key,source_type=source_type,source=source,
            request_json=json_text(request),http_status=http_status,system_received_at=stamp(system_received_at),
            sha256=sha256,body=body),('receipt_key',))

    def append(self,table,*,record_key,revision,raw_id,event_time,first_published_at,system_received_at,allowed_fast_skew_seconds=0.0,**fields):
        check(self.active,'TRANSACTION_CLOSED')
        check(isinstance(allowed_fast_skew_seconds,(int,float)) and not isinstance(allowed_fast_skew_seconds,bool)
              and 0.0<=float(allowed_fast_skew_seconds)<=MAX_FAST_SKEW_SECONDS,'FAST_SKEW_RANGE')
        fast_skew=float(allowed_fast_skew_seconds)
        check(table in TABLES and set(fields)==set(TABLES[table]),'RECORD_FIELDS')
        check(type(revision) is int and revision>=1 and isinstance(record_key,str) and bool(record_key.strip()),'RECORD_KEY')
        raw=self._c.execute('SELECT * FROM raw_payloads WHERE id=?',(raw_id,)).fetchone()
        check(raw is not None,'RAW_REFERENCE')
        received=stamp(system_received_at)
        event=stamp(event_time)
        event_skew=(datetime.fromisoformat(event)-datetime.fromisoformat(received)).total_seconds()
        published=None if first_published_at is None else stamp(first_published_at)
        check(received==raw['system_received_at'] and (published is None or published<=received),'SOURCE_CLOCK')
        for k,v in fields.items():
            if k in OPTIONAL and v is None:continue
            t=TABLES[table][k]
            check((type(v) is int if t=='INTEGER' else isinstance(v,str) and bool(v.strip())), 'FIELD_TYPE')
            if k.endswith('_at'):fields[k]=stamp(v)
            if k.endswith('_json'):fields[k]=json_text(json.loads(v))
        row=dict(record_key=record_key,revision=revision,raw_id=raw_id,source_type=raw['source_type'],
                 event_time=event,first_published_at=published,system_received_at=received,**fields)
        old=self._c.execute(f'SELECT * FROM {table} WHERE record_key=? AND revision=?',(record_key,revision)).fetchone()
        if old:return self._insert(table,row,('record_key','revision'))
        last=self._c.execute(f'SELECT * FROM {table} WHERE record_key=? ORDER BY revision DESC LIMIT 1',(record_key,)).fetchone()
        check(revision==(last['revision']+1 if last else 1),'REVISION_SEQUENCE')
        if last:
            check(received>=last['system_received_at'],'REVISION_CLOCK')
            check(raw['source_type']==last['source_type'] and all(row[k]==last[k] for k in SCOPE.get(table,())),
                  'REVISION_SCOPE')
        if table=='market_bars':
            m=re.fullmatch(r'([1-9][0-9]{0,3})(m|H|D)(utc)?' ,fields['interval'])
            check(m and (not m[3] or fields['interval']=='1Dutc') and fields['price_basis'] in ('TRADE','MARK','INDEX'),'BAR_CONTRACT')
            width=int(m[1])*{'m':60,'H':3600,'D':86400}[m[2]]
            check(datetime.fromisoformat(fields['close_at'])-datetime.fromisoformat(fields['open_at'])==timedelta(seconds=width),'BAR_INTERVAL')
            check(fields['closed'] in (0,1) and fields['open_at']<=event<=fields['close_at']
                and fields['open_at']<fields['close_at'] and event<=received,'BAR_CLOCK')
            check(not fields['closed'] or received>=fields['close_at'] and event==fields['close_at'],'UNCLOSED_HISTORY')
            check(not last or not last['closed'] or fields['closed'],'CLOSED_BAR_DOWNGRADE')
            o,h,l,p=map(number,(fields['open'],fields['high'],fields['low'],fields['close']))
            check(0<l<=min(o,p)<=max(o,p)<=h and (fields['volume'] is None or number(fields['volume'])>=0),'OHLCV')
        elif table=='derivatives':
            skew_ok=(event_skew<=fast_skew) if fields['kind']=='OI' else (event<=received)
            check(fields['kind'] in ('OI','PREDICTED_FUNDING','SETTLED_FUNDING') and fields['value'] is not None
                  and fields['unit'] is not None and skew_ok,'DERIVATIVE_KIND')
            check(fields['kind']!='OI' or number(fields['value'])>=0,'OI_NEGATIVE')
            number(fields['value'])
            s=fields['settlement_at']
            check((s is None if fields['kind']=='OI' else s is not None) and
                  (fields['kind']!='SETTLED_FUNDING' or s==event<=received),'SETTLEMENT_CLOCK')
        elif table=='external_macro':
            check(fields['kind'] in ('QUOTE','SCHEDULE','EXPECTED','ACTUAL'),'MACRO_KIND')
            check(fields['kind']!='SCHEDULE' or (fields['scheduled_at'] is not None and fields['value'] is None),'SCHEDULE_ONLY')
            if fields['kind']!='SCHEDULE':
                number(fields['value'])
                check(fields['unit'] is not None and event<=received and
                      (fields['kind']!='ACTUAL' or fields['scheduled_at'] is None or fields['scheduled_at']<=event),
                      'MACRO_VALUE_CLOCK')
        elif table=='macro_events':
            kind=fields['kind']
            schedule=fields['scheduled_at']
            check(fields['provider']==raw['source'] and schedule and event<=received
                  and kind in ('SCHEDULE','EXPECTED','ACTUAL'),'MACRO_EVENT_CONTRACT')
            if kind=='SCHEDULE':
                check(fields['value'] is None and fields['unit'] is None,'SCHEDULE_ONLY')
            else:
                check(fields['unit'] is not None,'MACRO_MEASURE_UNIT')
                number(fields['value'])
                if kind=='ACTUAL':
                    check(schedule<=event and (published is None or schedule<=published),
                          'ACTUAL_BEFORE_SCHEDULE')
                else:
                    check(event<=received<schedule,'CONSENSUS_AFTER_SCHEDULE')
        elif table=='macro_source_checks':
            check(fields['provider']==raw['source'] and event==received
                  and fields['result'] in ('OK','ERROR','UNAVAILABLE')
                  and (fields['last_success_at'] is None or fields['last_success_at']<=event),
                  'MACRO_SOURCE_CHECK_CONTRACT')
        elif table=='supplemental_observations':
            check(fields['provider']==raw['source'] and fields['kind'] in
                  ('LIQUIDATION_SUMMARY','ETF_NET_FLOW','STABLECOIN_SUPPLY_CHANGE')
                  and fields['window_start_at']<fields['window_end_at']==event<=received
                  and (published is None or event<=published),'SUPPLEMENTAL_CLOCK_OR_SCOPE')
        elif table=='history_coverage':
            check(fields['exchange']==raw['source'] and fields['window_start_at']<fields['window_end_at']
                  <=event==received,'COVERAGE_CLOCK_OR_SCOPE')
        elif table=='track_heartbeats':
            check(fields['market_state'] in ('OPEN','CLOSED','UNKNOWN') and fields['health'] in ('OK','ERROR','UNAVAILABLE')
                  and 1<=fields['ttl_seconds']<=604800 and event<=received
                  and (fields['last_success_at'] is None or
                       (datetime.fromisoformat(fields['last_success_at'])-datetime.fromisoformat(event)).total_seconds()<=fast_skew),'HEARTBEAT_CONTRACT')
            check(not last or event>=last['event_time'] and (last['last_success_at'] is None or
                  fields['last_success_at'] is not None and fields['last_success_at']>=last['last_success_at']),'HEARTBEAT_REGRESSION')
        elif table=='vintages':
            check(not last and fields['vintage_id']==record_key and event==fields['issued_at']==received
                  and (published is None or published==event)
                  and 0<fields['horizon_seconds']<=31536000 and datetime.fromisoformat(event)<=datetime.now(timezone.utc),
                  'IMMUTABLE_VINTAGE_CLOCK')
        elif table=='vintage_results':
            v=self._c.execute('SELECT * FROM vintages WHERE vintage_id=?',(fields['vintage_id'],)).fetchone()
            check(v and not last and record_key==fields['vintage_id'] and
                  v['source_type']==raw['source_type'] and v['raw_id']!=raw_id,'VINTAGE_RESULT_IDENTITY')
            end=datetime.fromisoformat(v['issued_at'])+timedelta(seconds=v['horizon_seconds'])
            check(end<=datetime.fromisoformat(event)<=datetime.fromisoformat(received)<=datetime.now(timezone.utc),
                  'VINTAGE_NOT_MATURE')
        elif table=='grid_runs':
            check(not last and fields['run_id']==record_key and fields['side'] in ('LONG','SHORT','NEUTRAL')
                  and event<=received,'IMMUTABLE_GRID_RUN')
        elif table=='market_snapshots':
            check(fields['price_basis'] in ('TRADE','MARK') and number(fields['price'])>0
                  and event_skew<=fast_skew,'SNAPSHOT_CONTRACT')
        elif table=='collection_scans':
            check(fields['range_start_at']<=fields['range_end_at']<=event<=received
                  and fields['missing_bars']>=0,'SCAN_CONTRACT')
        elif table=='collection_gaps':
            check(fields['gap_open_at']<fields['gap_end_at']<=event<=received and fields['missing_bars']>0,
                  'GAP_CONTRACT')
        elif table=='alerts':
            check(fields['alert_id']==record_key and event<=received and fields['delivery_status'] in
                  ('NOT_SENT','DELIVERY_UNVERIFIED'),'DELIVERY_NOT_VERIFIED')
        return self._insert(table,row,('record_key','revision'))

    def causal_time(
        self,
        *,
        raw_id,
        record_key,
        track,
        exchange_event_at,
        local_received_at,
        persisted_at,
        clock_epoch,
        uncertainty_seconds,
        effective_available_at,
        qualification_status,
        quarantine_reason=None,
        boot_session_id,
        allowed_skew_seconds=0.0,
    ):
        """Record immutable four-clock / epoch / conservative availability / quarantine metadata (V5)."""
        check(self.active, 'TRANSACTION_CLOSED')
        check(isinstance(allowed_skew_seconds, (int, float)) and not isinstance(allowed_skew_seconds, bool)
              and 0.0 <= float(allowed_skew_seconds) <= MAX_FAST_SKEW_SECONDS, 'CAUSAL_SKEW_RANGE')
        skew_cap = float(allowed_skew_seconds)
        check(isinstance(record_key, str) and bool(record_key.strip()), 'RECORD_KEY')
        check(isinstance(track, str) and bool(track.strip()), 'CAUSAL_TRACK_REQUIRED')
        check(isinstance(boot_session_id, str) and bool(boot_session_id.strip()), 'BOOT_SESSION_REQUIRED')
        check(type(clock_epoch) is int and clock_epoch >= 1, 'CLOCK_EPOCH_REQUIRED')
        check(qualification_status in QUALIFICATION_STATUSES, 'QUALIFICATION_STATUS_INVALID')
        raw = self._c.execute('SELECT * FROM raw_payloads WHERE id=?', (raw_id,)).fetchone()
        check(raw is not None, 'RAW_REFERENCE')

        ex_ev = stamp(exchange_event_at)
        loc_rx = stamp(local_received_at)
        pers = stamp(persisted_at)
        eff_avail = stamp(effective_available_at)
        check(loc_rx == raw['system_received_at'], 'CAUSAL_LOCAL_RECEIVED_MUTATION_FORBIDDEN')
        check(pers >= loc_rx, 'CAUSAL_PERSISTED_BEFORE_RECEIVED')

        unc = number(uncertainty_seconds)
        check(unc >= 0, 'CAUSAL_NEGATIVE_UNCERTAINTY')
        unc_micros = int((unc * Decimal(1_000_000)).to_integral_value())
        ev_dt = datetime.fromisoformat(ex_ev)
        rx_dt = datetime.fromisoformat(loc_rx)
        pers_dt = datetime.fromisoformat(pers)
        skew_sec = (ev_dt - rx_dt).total_seconds()
        base_dt = max(ev_dt, rx_dt, pers_dt)
        min_eff_dt = base_dt + timedelta(microseconds=unc_micros)

        if qualification_status == 'QUALIFIED':
            check(quarantine_reason is None, 'QUALIFIED_ROW_CANNOT_HAVE_QUARANTINE_REASON')
            check(skew_sec <= skew_cap, 'FUTURE_EVENT_CANNOT_BE_QUALIFIED')
            check(datetime.fromisoformat(eff_avail) >= min_eff_dt, 'EFFECTIVE_AVAILABLE_BEFORE_CONSERVATIVE_FLOOR')
        else:
            check(isinstance(quarantine_reason, str) and bool(quarantine_reason.strip()), 'QUARANTINE_REASON_REQUIRED')

        row = dict(
            raw_id=raw_id,
            record_key=record_key,
            track=track,
            exchange_event_at=ex_ev,
            local_received_at=loc_rx,
            persisted_at=pers,
            clock_epoch=clock_epoch,
            uncertainty_seconds=uncertainty_seconds,
            effective_available_at=eff_avail,
            qualification_status=qualification_status,
            quarantine_reason=quarantine_reason,
            boot_session_id=boot_session_id,
        )
        return self._insert('causal_time_records', row, ('raw_id', 'record_key'))


def as_of(conn,table,cutoff,*,closed_only=False):
    """Receipt-based visibility, never a certified historical PIT statement."""
    check(table in TABLES and (not closed_only or table=='market_bars'),'QUERY_TABLE')
    at=stamp(cutoff)
    sql=f"""SELECT * FROM {table} AS a WHERE system_received_at<=?
            AND revision=(SELECT MAX(revision) FROM {table}
                          WHERE record_key=a.record_key AND system_received_at<=?)"""
    if closed_only:sql+=' AND closed=1'
    return conn.execute(sql+' ORDER BY record_key',(at,at))


def as_of_causal(conn, table, cutoff, *, decision_uncertainty_seconds=0.0, closed_only=False, require_causal=False):
    """Conservative causal-time visibility enforcing effective_available_at and quarantine exclusion (V5)."""
    check(table in TABLES and (not closed_only or table == 'market_bars'), 'QUERY_TABLE')
    cutoff_dt = datetime.fromisoformat(stamp(cutoff))
    check(isinstance(decision_uncertainty_seconds, (int, float))
          and not isinstance(decision_uncertainty_seconds, bool)
          and decision_uncertainty_seconds >= 0.0, 'DECISION_UNCERTAINTY_INVALID')
    unc_delta = timedelta(microseconds=int(round(float(decision_uncertainty_seconds) * 1_000_000)))
    at = stamp((cutoff_dt - unc_delta).isoformat())
    req_flag = 1 if require_causal else 0
    vis_expr = (
        "(a.system_received_at <= ? AND ("
        "(c.id IS NOT NULL AND c.qualification_status = 'QUALIFIED' AND c.effective_available_at <= ?) "
        "OR (? = 0 AND c.id IS NULL)"
        "))"
    )
    sql = f"""
        SELECT a.*,
               c.exchange_event_at AS causal_exchange_event_at,
               c.local_received_at AS causal_local_received_at,
               c.persisted_at AS causal_persisted_at,
               c.clock_epoch AS causal_clock_epoch,
               c.uncertainty_seconds AS causal_uncertainty_seconds,
               c.effective_available_at AS causal_effective_available_at,
               c.qualification_status AS causal_qualification_status,
               c.quarantine_reason AS causal_quarantine_reason,
               c.boot_session_id AS causal_boot_session_id
        FROM {table} AS a
        LEFT JOIN causal_time_records AS c ON c.raw_id = a.raw_id AND c.record_key = a.record_key
        WHERE {vis_expr}
          AND a.revision = (
              SELECT MAX(a2.revision)
              FROM {table} AS a2
              LEFT JOIN causal_time_records AS c2 ON c2.raw_id = a2.raw_id AND c2.record_key = a2.record_key
              WHERE a2.record_key = a.record_key
                AND a2.system_received_at <= ?
                AND ((c2.id IS NOT NULL AND c2.qualification_status = 'QUALIFIED' AND c2.effective_available_at <= ?)
                     OR (? = 0 AND c2.id IS NULL))
          )
    """
    if closed_only:
        sql += ' AND a.closed = 1'
    return conn.execute(sql + ' ORDER BY a.record_key', (at, at, req_flag, at, at, req_flag))


def quarantined_rows(conn, *, track=None):
    """Return quarantined causal_time_records rows for audit/health/blocking."""
    if track is not None:
        return conn.execute(
            "SELECT * FROM causal_time_records WHERE qualification_status != 'QUALIFIED' AND track=? ORDER BY id",
            (track,),
        )
    return conn.execute("SELECT * FROM causal_time_records WHERE qualification_status != 'QUALIFIED' ORDER BY id")

def freshness(row,now):
    at=stamp(now)
    check(row['system_received_at']<=at,'HEARTBEAT_NOT_VISIBLE')
    age=(datetime.fromisoformat(at)-datetime.fromisoformat(row['system_received_at'])).total_seconds()
    if age>row['ttl_seconds'] or row['health']=='ERROR':return 'BLIND'
    if row['health']=='UNAVAILABLE':return 'UNAVAILABLE'
    if row['market_state']=='CLOSED':return 'CLOSED'
    if row['market_state']=='UNKNOWN':return 'UNKNOWN'
    if row['last_success_at'] is None:return 'BLIND'
    delta=(datetime.fromisoformat(at)-datetime.fromisoformat(row['last_success_at'])).total_seconds()
    check(delta>=-MAX_FAST_SKEW_SECONDS,'HEARTBEAT_FUTURE_SKEW_EXCEEDED')
    return 'FRESH' if delta<=row['ttl_seconds'] else 'STALE'
