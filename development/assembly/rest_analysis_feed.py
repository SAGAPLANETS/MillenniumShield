"""Publish completed Step04 receipts to the Windows viewer in one transaction."""
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from ..collectors import rest_live_permit as live

WORKSPACE = Path(__file__).resolve().parents[3]
EVIDENCE_ROOT = WORKSPACE/'MS_P1_P0_20261201'
FEED_ROOT = EVIDENCE_ROOT/'feeds'
LIVE_FEED = FEED_ROOT/'live'
RUN_ROOT = EVIDENCE_ROOT/'replayed-captures'
LEGACY_RUN_ROOT = WORKSPACE/'REST_TRIAL_RUNS'
KINDS = ('COLLECTOR', 'SEALED_REPLAY')
TRACKS = {instrument+'|'+period for instrument in ('BTC-USDT-SWAP','ETH-USDT-SWAP')
          for period in ('1H','4H','1D')}


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',',':'), allow_nan=False)


def read(path):
    return json.loads(path.read_bytes())


def scoped_child(path, root):
    need(not any(part.is_symlink() or part.is_junction() for part in (path,root)),
         'REST_FEED_PATH_ALIAS')
    path = path.resolve()
    need(path.parent==root.resolve(), 'REST_FEED_PATH_OUTSIDE_SCOPE')
    return path


def _live_time_gate(ledger):
    gate = ledger.live_gate_status()
    need(gate['ok'], 'LIVE_PUBLICATION_TIME_QUALIFICATION_REQUIRED:' + str(gate['reason']))
    return gate


def read_source(run, report_path, *, require_active_live=True):
    parent = run.resolve().parent
    root = next((choice for choice in (live.RUNS,LEGACY_RUN_ROOT,RUN_ROOT) if parent==choice.resolve()), RUN_ROOT)
    run = scoped_child(run, root)
    report_path = scoped_child(report_path, run/'step04-analysis')
    body = report_path.read_bytes()
    report = json.loads(body)
    permit = read(run/'permit.json')
    analysis = report['step04']
    need(permit['host']=='www.okx.com' and permit['run_id']==report['run_id'],
         'REST_FEED_RUN_IDENTITY_MISMATCH')
    if root==live.RUNS:
        ledger = live.Ledger(run.name)
        need(permit['source']==live.SCOPE and report['run_id']==ledger.id
             and permit.get('run_scope','full')==ledger.run_scope,
             'LIVE_PUBLICATION_TIME_QUALIFICATION_REQUIRED')
        if require_active_live:
            _live_time_gate(ledger)
    need(analysis['PIT_VALID']==0 and analysis['FORMAL_TRADE_PERMISSION']=='DENY'
         and analysis['AUTO_TRADE']=='PROHIBITED', 'REST_FEED_SAFETY_MISMATCH')
    cutoff = datetime.fromisoformat(analysis['asof_time'])
    need(cutoff.tzinfo is not None, 'REST_FEED_ASOF_WITHOUT_TIMEZONE')
    state_id = analysis.get('state_id')
    if analysis['gate_status']=='BLOCKED':
        need(state_id is None and analysis['features'] is None, 'REST_FEED_BLOCKED_UNEXPECTED_FEATURES')
    else:
        need(analysis['gate_status'] in ('READY','DEGRADED') and isinstance(state_id,str)
             and isinstance(analysis['features'],dict) and set(analysis['features'])==TRACKS,
             'REST_FEED_INVALID_STEP04_RESULT')
        sidecar = scoped_child(run/'step04-analysis'/'step04-states.sqlite',run/'step04-analysis')
        with closing(sqlite3.connect(sidecar.as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
            state = db.execute('SELECT payload_json FROM regime_states WHERE state_id=?',(state_id,)).fetchone()
        payload = {key:value for key,value in analysis.items()
                   if key not in ('state_id','capture_bar_receipts_verified')}
        need(state is not None and sha256(state[0].encode('utf-8')).hexdigest()==state_id
             and json.loads(state[0])==payload, 'REST_FEED_STEP04_STATE_HASH_MISMATCH')
    return report, sha256(body).hexdigest()


def connection(feed, *, write=False):
    directory = scoped_child(feed, live.FEEDS if feed.resolve().parent==live.FEEDS.resolve() else FEED_ROOT)
    if write:
        directory.mkdir(parents=True,exist_ok=True)
    path = directory/'step04-feed.sqlite'
    need(not (path.is_symlink() or path.is_junction()), 'REST_FEED_PATH_ALIAS')
    if not write and not path.is_file():
        return None
    mode = 'rwc' if write else 'ro'
    db = sqlite3.connect(path.as_uri()+'?mode='+mode,uri=True,timeout=5)
    if write:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA synchronous=FULL')
    else:
        db.execute('PRAGMA query_only=ON')
    return db


def publish(run, report_path, *, feed=LIVE_FEED, source='COLLECTOR'):
    need(source in KINDS, 'REST_FEED_SOURCE_REQUIRED')
    live_feed = feed.resolve().parent==live.FEEDS.resolve()
    need(live_feed==(source=='COLLECTOR') and (not live_feed or (run.resolve().parent==live.RUNS.resolve()
         and run.name==feed.name)), 'REST_FEED_SOURCE_SCOPE_MISMATCH')
    report, digest = read_source(run, report_path, require_active_live=live_feed)
    analysis = report['step04']
    if source=='COLLECTOR' and analysis['features'] is not None:
        need(analysis.get('capture_bar_receipts_verified',0)>0, 'REST_FEED_VERIFIED_BAR_RECEIPTS_REQUIRED')
    item = dict(run=run.name, report=report_path.name, source=source, sha256=digest,
                legacy_root=run.resolve().parent==LEGACY_RUN_ROOT.resolve(),
                run_id=report['run_id'], asof=analysis['asof_time'], gate=analysis['gate_status'],
                input_sha256=analysis.get('input_bars_sha256'), reason=analysis.get('reason'),
                blocked_track=analysis.get('blocked_track'), trigger=report['trigger'])
    with closing(connection(feed,write=True)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS publications (id INTEGER PRIMARY KEY, item TEXT NOT NULL) STRICT')
        db.execute('BEGIN IMMEDIATE')
        if live_feed:
            # Re-verify live gate immediately prior to commit to eliminate check-then-publish TOCTOU races.
            _live_time_gate(live.Ledger(run.name))
        prior = db.execute('SELECT item FROM publications ORDER BY id DESC LIMIT 1').fetchone()
        if prior:
            earlier = json.loads(prior[0])
            if datetime.fromisoformat(item['asof'])<datetime.fromisoformat(earlier['asof']):
                return False
            identity = ('run_id','source','gate','input_sha256','reason','blocked_track')
            if all(item[key]==earlier[key] for key in identity):
                return False
        db.execute('INSERT INTO publications(item) VALUES(?)',(encoded(item),))
    return True


def latest(feed=LIVE_FEED, *, allow_inactive_historical=False):
    db = connection(feed)
    if db is None:
        return None
    with closing(db):
        row = db.execute('SELECT item FROM publications ORDER BY id DESC LIMIT 1').fetchone()
    if row is None:
        return None
    item = json.loads(row[0])
    need(item['source'] in KINDS, 'REST_FEED_SOURCE_REQUIRED')
    live_feed = feed.resolve().parent==live.FEEDS.resolve()
    need(live_feed==(item['source']=='COLLECTOR') and (not live_feed or item['run']==feed.name),
         'REST_FEED_SOURCE_SCOPE_MISMATCH')
    run = (live.RUNS if live_feed else LEGACY_RUN_ROOT if item.get('legacy_root') else RUN_ROOT)/item['run']
    report, digest = read_source(run,run/'step04-analysis'/item['report'],
                                 require_active_live=(live_feed and not allow_inactive_historical))
    need(digest==item['sha256'] and report['run_id']==item['run_id']
         and report['step04']['asof_time']==item['asof'], 'REST_FEED_PUBLICATION_MISMATCH')
    return item, report['step04']


def latest_historical(feed=LIVE_FEED):
    """Read retained historical publication metadata even if live gate is now closed/expired."""
    return latest(feed, allow_inactive_historical=True)
