"""Read-only Step10 alerts for the existing OKX REST capture."""

import argparse
from contextlib import closing
import ctypes
from datetime import datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from ..collectors import crypto_collector as crypto
from ..collectors import rest_candidate_tracks as tracks
from ..collectors import rest_live_permit as live


MINUTE = timedelta(minutes=1)
WINDOW = 5 * MINUTE
TTL = 2 * MINUTE
DROP = Decimal('0.01')
AMPLITUDE = Decimal('0.02')
OUT = live.ROOT.parent / 'MS_REST_ALERTS_20261204'
RULES = dict(window_minutes=5, drop_percent='1', amplitude_percent='2', max_age_seconds=120)
SAFETY = dict(AUTHORIZATION='AUTH_EXHAUSTED', NEW_GETS=0, PIT_VALID=0,
              STEP05_REAL_FORECAST='ABSTAIN', STEP06_REAL_ROUTE='WAIT',
              FORMAL_TRADE_PERMISSION='DENY', AUTO_TRADE='PROHIBITED')
READ_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError,
               OverflowError, RecursionError, DecimalException, sqlite3.Error)


def now():
    return datetime.now(timezone.utc)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def read_json(path):
    return json.loads(path.read_bytes(), object_pairs_hook=crypto.unique_pairs)


def require(condition, code):
    if not condition:
        raise ValueError(code)


def readonly(path, *, sealed=False):
    if sealed:
        wal = path.with_name(path.name + '-wal')
        require(not wal.exists() or wal.stat().st_size == 0, 'SEALED_WAL_NOT_CHECKPOINTED')
    options = '&immutable=1' if sealed else ''
    db = sqlite3.connect(path.as_uri() + '?mode=ro' + options, uri=True, timeout=1)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA query_only=ON')
    return db


class Capture:
    def __init__(self, path, *, sealed=False):
        self.path = path
        self.sealed = sealed
        permit = read_json(path / 'permit.json')
        self.run_id = live.identity(permit['run_id'])
        self.start = live.utc(permit['valid_from'])
        self.end = live.utc(permit['expires_at'])
        require(permit['grant_id'] == self.run_id and permit['host'] == live.HOST
                and permit['source'] == live.SCOPE and permit['assets'] == list(live.ASSETS)
                and permit['run_scope'] in tracks.EXPANDED_SCOPES, 'CAPTURE_SCOPE')
        if not sealed:
            grant, grant_hash = live.read_grant(self.run_id)
            require(path.name == self.run_id and all(permit[key] == value for key, value in grant.items()),
                    'CAPTURE_GRANT_MISMATCH')
            with closing(readonly(live.safe_child(path, 'request-budget.sqlite'))) as ledger:
                state = ledger.execute('SELECT sha, collector, closed_reason FROM grant_state WHERE id=1').fetchone()
            require(state is not None and state['sha'] == grant_hash and state['collector'] is not None
                    and state['closed_reason'] is None, 'CAPTURE_NOT_RUNNING')

    def read_track(self, db, asset, kind, cutoff):
        bar = kind == 'BARS'
        table = 'market_bars' if bar else 'market_snapshots'
        prefix = f'OKX|{asset}|{kind}|{"1m" if bar else ""}|'
        oldest = cutoff - (WINDOW + TTL if bar else TTL)
        eligible = db.execute(f"""SELECT id, record_key, revision, raw_id, event_time, system_received_at,
                  instrument FROM {table}
              WHERE record_key >= ? AND record_key <= ? AND system_received_at <= ?
              ORDER BY record_key DESC, revision DESC""",
                              (prefix + crypto.iso(oldest), prefix + crypto.iso(cutoff), crypto.iso(cutoff)))
        seen = set()
        rows = []
        reasons = set()
        for row in eligible:
            if row['record_key'] in seen:
                continue
            if len(seen) == (6 if bar else 1):
                break
            seen.add(row['record_key'])
            try:
                rows.append(self.verify(db, table, row, asset, kind, cutoff))
            except READ_ERRORS as exc:
                reasons.add(str(exc))
        return rows, sorted(reasons)

    def verify(self, db, table, index, asset, kind, cutoff):
        bar = kind == 'BARS'
        row = db.execute(f'SELECT * FROM {table} WHERE id=?', (index['id'],)).fetchone()
        raw = db.execute('SELECT * FROM raw_payloads WHERE id=?', (row['raw_id'],)).fetchone()
        received, event = map(live.utc, (row['system_received_at'], row['event_time']))
        require(raw is not None and raw['source'] == 'OKX' and raw['http_status'] == 200
                and row['source_type'] == raw['source_type'] == crypto.REAL and row['first_published_at'] is None
                and row['system_received_at'] == raw['system_received_at'], 'BUS_SOURCE_MISMATCH')
        require(self.start <= received <= min(self.end, cutoff), 'EVENT_RECEIPT_TIME_UNQUALIFIED')
        has_causal = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='causal_time_records'"
        ).fetchone()
        ct = None
        if has_causal:
            ct = db.execute(
                'SELECT qualification_status, effective_available_at FROM causal_time_records WHERE raw_id=? AND record_key=?',
                (row['raw_id'], index['record_key']),
            ).fetchone()
            if ct is not None:
                require(
                    ct['qualification_status'] == 'QUALIFIED' and ct['effective_available_at'] <= crypto.iso(cutoff),
                    'CAUSAL_TIME_QUARANTINED_OR_NOT_YET_AVAILABLE',
                )
        delta_sec = (received - event).total_seconds()
        if not bar and ct is not None and ct['qualification_status'] == 'QUALIFIED':
            require(-crypto.MAX_FAST_SKEW_SECONDS <= delta_sec <= TTL.total_seconds(), 'EVENT_RECEIPT_TIME_UNQUALIFIED')
        else:
            require(0.0 <= delta_sec <= TTL.total_seconds(), 'EVENT_RECEIPT_TIME_UNQUALIFIED')
        meta = json.loads(raw['request_json'], object_pairs_hook=crypto.unique_pairs)
        target = tracks.minute_target(asset) if bar else f'{crypto.PATH["TRADE"]}?instId={asset}'
        if bar:
            require(meta.get('ingest_role') == 'DIRECT', 'NOT_DIRECT_MINUTE')
        approval = meta['approval_record']
        identity, run_id, slot = approval.split(':')
        require(identity == 'LIVE' and run_id == self.run_id and slot.isascii()
                and slot.isdecimal() and f'{int(slot):03d}' == slot and int(slot) > 0, 'REQUEST_ID_MISMATCH')
        attempt = live.safe_child(self.path / 'requests', slot)
        proof_path = live.safe_child(attempt, 'receipt.json')
        proof_bytes = proof_path.read_bytes()
        proof = json.loads(proof_bytes, object_pairs_hook=crypto.unique_pairs)
        clock = proof['clock_evidence']
        require(meta['kind'] == kind and meta['path'] == target and meta['method'] == 'GET'
                and meta['host'] == live.HOST and meta['bounded_body_complete'] is True and meta['error'] is None
                and proof['run_id'] == self.run_id and proof['approval_record'] == approval
                and proof['request_id'] == f'{self.run_id}/{slot}' and proof['sequence'] == int(slot)
                and proof['target'] == target and proof['host'] == live.HOST and proof['method'] == 'GET'
                and proof['kind'] == kind and proof['instrument'] == asset
                and proof['http_status'] == 200 and proof['send_confirmed'] is True
                and proof['okx_code'] == '0' and proof['transport_error'] is None
                and proof['wire_transport_error'] is None and proof['ingest_role'] == 'DIRECT'
                and proof['http_date'] == meta['http_date']
                and self.start <= live.utc(meta['started_at']) <= live.utc(proof['started_at']) <= received
                and live.utc(proof['request_clock']['utc']) == live.utc(proof['started_at'])
                and live.utc(proof['received_at']) == received == live.utc(proof['observed_clock']['utc'])
                and clock['error'] is None and clock['errors'] == []
                and clock['utc_offset_correction_applied'] is False, 'REQUEST_PROOF_UNQUALIFIED')
        body = raw['body']
        require(0 < len(body) <= crypto.CAP and proof['bytes_received'] == len(body)
                and sha256(body).hexdigest() == proof['raw_sha256'] == raw['sha256']
                and live.safe_child(attempt, 'response.bin').read_bytes() == body, 'RESPONSE_HASH_MISMATCH')
        if bar:
            decoded = tracks.decode_minute(crypto, body, received, asset)
        else:
            skew_limit = crypto.MAX_FAST_SKEW_SECONDS if (ct is not None and ct['qualification_status'] == 'QUALIFIED') else 0.0
            decoded, _ = crypto.decode(body, 'TRADE', asset, None, received, max_fast_skew_seconds=skew_limit)
        matching = [fields for source_table, timestamp, fields in decoded
                    if source_table == table and timestamp == row['event_time']]
        require(len(matching) == 1 and all(row[key] == value for key, value in matching[0].items()),
                'NORMALIZED_FIELDS_MISMATCH')
        require(index['record_key'] == f'OKX|{asset}|{kind}|{"1m" if bar else ""}|{row["event_time"]}',
                'BUS_KEY_MISMATCH')
        return dict(matching[0], event_time=row['event_time'], received_at=row['system_received_at'],
                    raw_id=row['raw_id'], record_id=row['id'], revision=row['revision'], request_id=proof['request_id'],
                    raw_sha256=raw['sha256'], request_receipt_sha256=sha256(proof_bytes).hexdigest())

    def inspect(self, cutoff):
        with closing(readonly(live.safe_child(self.path, 'step02.sqlite'), sealed=self.sealed)) as db:
            db.execute('BEGIN')
            return {asset: observation(*self.read_track(db, asset, 'BARS', cutoff),
                                       *self.read_track(db, asset, 'TRADE', cutoff), cutoff)
                    for asset in live.ASSETS}


def observation(bars, bar_errors, ticker, ticker_errors, cutoff):
    last = live.utc(bars[0]['event_time']) if bars else None
    recent = last is not None and timedelta(0) <= cutoff - last <= TTL
    expected = [crypto.iso(last - n * MINUTE) for n in range(6)] if recent else []
    by_close = {bar['event_time']: bar for bar in bars}
    inputs = [by_close[stamp] for stamp in expected if stamp in by_close]
    complete = len(inputs) == 6 and not bar_errors
    result = dict(candles='FRESH' if recent and not bar_errors else 'BLIND',
                  ticker='FRESH' if ticker and not ticker_errors else 'BLIND',
                  last_close_at=crypto.iso(last) if last else None, verified_bars=len(bars),
                  window='READY' if complete else 'UNAVAILABLE', bar_errors=bar_errors, ticker_errors=ticker_errors,
                  ticker_input=ticker[0] if ticker else None, candle_inputs=list(reversed(inputs)),
                  signals=None, change_percent=None, range_percent=None)
    if complete:
        change = Decimal(inputs[0]['close']) / Decimal(inputs[-1]['close']) - 1
        high = max(Decimal(bar['high']) for bar in inputs[:-1])
        low = min(Decimal(bar['low']) for bar in inputs[:-1])
        amplitude = high / low - 1
        result.update(change_percent=str(change * 100), range_percent=str(amplitude * 100),
                      signals=dict(SHORT_DROP=change <= -DROP, HIGH_VOLATILITY=amplitude >= AMPLITUDE))
    return result


def active_capture(cutoff, requested):
    if requested:
        paths = [live.safe_child(live.RUNS, live.identity(requested))]
    elif live.RUNS.is_dir():
        paths = [path for path in live.RUNS.iterdir() if path.is_dir() and (path / 'permit.json').is_file()]
    else:
        paths = []
    eligible = []
    for path in paths:
        try:
            if (path / 'result.json').exists():
                continue
            permit = read_json(path / 'permit.json')
            if (permit.get('run_scope') in tracks.EXPANDED_SCOPES
                    and live.utc(permit['valid_from']) <= cutoff < live.utc(permit['expires_at'])):
                eligible.append(Capture(live.safe_child(live.RUNS, path.name)))
        except READ_ERRORS as exc:
            if requested:
                return None, str(exc)
    if len(eligible) != 1:
        return None, 'MULTIPLE_ACTIVE_CAPTURES' if eligible else 'NO_ACTIVE_1M_CAPTURE'
    return eligible[0], None


def read_live(cutoff, requested):
    capture, reason = active_capture(cutoff, requested)
    if capture is not None:
        try:
            return capture.run_id, capture.inspect(cutoff)
        except READ_ERRORS as exc:
            reason = str(exc)
    return (capture.run_id if capture else None,
            {asset: observation([], [reason], [], [reason], cutoff) for asset in live.ASSETS})


class Journal:
    """Persist episode transitions and notification attempts outside the capture."""

    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS episodes (
                run_id TEXT, asset TEXT, condition TEXT, active INTEGER, close_at TEXT,
                PRIMARY KEY(run_id, asset, condition));
            CREATE TABLE IF NOT EXISTS alerts (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, payload TEXT NOT NULL,
                delivery TEXT NOT NULL, delivery_at TEXT, delivery_detail TEXT);
        """)

    def record(self, run_id, asset, result, cutoff):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            # Missing data never rearms market rules. Only a new qualified window may do so.
            for condition, active in (result.get('signals') or {}).items():
                self.transition(run_id, asset, condition, active, result['last_close_at'], result, cutoff)

    def record_health(self, run_id, unavailable, cutoff):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            self.transition(run_id, 'BTC/ETH', 'REST_FEED_OUTAGE', bool(unavailable), None,
                            dict(unavailable=unavailable), cutoff)

    def reset_health(self, run_id):
        with self.db:
            self.db.execute("""UPDATE episodes SET active=0 WHERE run_id=?
                AND asset='BTC/ETH' AND condition='REST_FEED_OUTAGE'""", (run_id,))

    def transition(self, run_id, asset, condition, active, close, result, cutoff):
        key = (run_id, asset, condition)
        prior = self.db.execute('SELECT active,close_at FROM episodes WHERE run_id=? AND asset=? AND condition=?',
                                key).fetchone()
        if close and prior and close <= prior['close_at']:
            return
        self.db.execute('INSERT OR REPLACE INTO episodes VALUES (?,?,?,?,?)', (*key, active, close))
        if bool(prior and prior['active']) == active:
            return
        stamp = crypto.iso(cutoff)
        event = dict(run_id=run_id, instrument=asset, condition=condition, active=active,
                     observed_at=stamp, evaluated_close_at=close, rules=RULES, source='OKX_PUBLIC_REST', **SAFETY)
        if not active:
            if close:
                return
            event['kind'] = 'DATA_RECOVERED'
        else:
            event['kind'] = 'MARKET_ALERT' if close else 'DATA_BLIND'
        event['input'] = result
        payload = encoded(event)
        self.db.execute('INSERT OR IGNORE INTO alerts (id,created_at,payload,delivery) VALUES (?,?,?,?)',
                        (sha256(payload.encode('utf-8')).hexdigest(), stamp, payload, 'QUEUED'))

    def delivery(self, event_id, status, detail=None):
        with self.db:
            self.db.execute('UPDATE alerts SET delivery=?, delivery_at=?, delivery_detail=? WHERE id=?',
                            (status, crypto.iso(now()), detail, event_id))


def expected_end(run_id, cutoff):
    try:
        path = live.safe_child(live.RUNS, run_id)
        if live.utc(read_json(path / 'permit.json')['expires_at']) <= cutoff:
            return True
        result = read_json(path / 'result.json')
        return result['stop_reason'] in {'DURATION_LIMIT', 'REQUEST_LIMIT', 'OPERATOR_STOP', 'OPERATOR_STOP_FORCED'}
    except READ_ERRORS:
        return False


class FeedHealth:
    """Only alert on the loss of a track that has provided data in this monitor session."""

    def __init__(self):
        self.run_id = None
        self.had_data = set()
        self.reporting_outage = False

    def poll(self, journal, run_id, results, cutoff):
        if run_id is None:
            if not self.had_data:
                return 'WAITING_FOR_CAPTURE'
            if expected_end(self.run_id, cutoff):
                self.run_id = None
                self.had_data.clear()
                self.reporting_outage = False
                return 'WAITING_FOR_CAPTURE'
        elif run_id != self.run_id:
            self.run_id = run_id
            self.had_data.clear()
            self.reporting_outage = False
            journal.reset_health(run_id)
        status = {(asset, rail): row[rail] for asset, row in results.items() for rail in ('candles', 'ticker')}
        self.had_data.update(key for key, state in status.items() if state == 'FRESH')
        if not self.had_data:
            return 'WAITING_FOR_QUALIFIED_DATA'
        missing = [{'instrument': asset, 'rail': rail, 'reasons': results[asset][
            'bar_errors' if rail == 'candles' else 'ticker_errors']}
            for asset, rail in sorted(self.had_data) if status.get((asset, rail)) != 'FRESH']
        if missing or self.reporting_outage:
            journal.record_health(self.run_id, missing, cutoff)
        self.reporting_outage = bool(missing)
        return 'DATA_OUTAGE' if missing else 'MONITORING'


def message(payload):
    result = payload['input']
    asset = payload['instrument']
    if payload['kind'] == 'MARKET_ALERT':
        title = '5 分钟快速下跌' if payload['condition'] == 'SHORT_DROP' else '5 分钟高低价波动'
        return (f'{asset} · {title}\n净涨跌 {Decimal(result["change_percent"]):+.2f}%'
                f'  高低振幅 {Decimal(result["range_percent"]):.2f}%'
                f'\nK 线闭合 {live.utc(result["last_close_at"]).astimezone():%Y-%m-%d %H:%M:%S %Z}'
                f'\n来源 OKX 实际收到的闭合 1m K 线')
    if payload['kind'] == 'DATA_RECOVERED':
        return f'已中断的行情轨道现已恢复。\n运行 {payload["run_id"]}'
    tracks_text = '\n'.join(f'{item["instrument"]} · ' + ('1m K 线' if item['rail'] == 'candles' else '报价')
                            for item in result['unavailable'])
    check_time = live.utc(payload['observed_at']).astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')
    return f'行情数据中断\n{tracks_text}\n检查时间 {check_time}\n运行 {payload["run_id"]}'


def native_notice(body):
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    show = user32.MessageBoxW
    show.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint)
    show.restype = ctypes.c_int
    return 0 if show(None, body, '千禧年之盾 · Step10 行情告警', 0x40030) == 1 else 1


class Notifications:
    def __init__(self, journal):
        self.journal = journal
        self.child = None
        self.event_id = None
        with journal.db:
            journal.db.execute("""UPDATE alerts SET delivery='DELIVERY_UNKNOWN',
                delivery_detail='PREVIOUS_PROCESS_INTERRUPTED' WHERE delivery='ATTEMPT_STARTED'""")
            journal.db.execute("""UPDATE alerts SET delivery='SUPERSEDED',
                delivery_detail='PREVIOUS_MONITOR_SESSION' WHERE delivery='QUEUED'""")

    def poll(self):
        if self.child is not None:
            code = self.child.poll()
            if code is None and time.monotonic() < self.deadline:
                return
            if code is None:
                self.close('DIALOG_TIMEOUT')
            else:
                self.journal.delivery(self.event_id, 'ACKNOWLEDGED' if code == 0 else 'ERROR', str(code))
                self.child = None
        db = self.journal.db
        with db:
            db.execute("""UPDATE alerts SET delivery='EXPIRED' WHERE delivery='QUEUED' AND created_at<?""",
                       (crypto.iso(now() - TTL),))
        row = db.execute("SELECT id,payload FROM alerts WHERE delivery='QUEUED' ORDER BY created_at,id LIMIT 1").fetchone()
        if row is None:
            return
        self.event_id = row['id']
        self.journal.delivery(self.event_id, 'ATTEMPT_STARTED')
        try:
            self.child = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', '-m', __spec__.name,
                                           '--show-message', message(json.loads(row['payload']))],
                                          creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            self.journal.delivery(self.event_id, 'ERROR', str(exc))
            return
        self.deadline = time.monotonic() + 30

    def close(self, reason):
        if self.child is not None:
            self.child.terminate()
            self.child.wait(timeout=5)
            self.journal.delivery(self.event_id, 'DELIVERY_UNKNOWN', reason)
            self.child = None


def summarize_asset_health(fast_health, *, live_gate_ok=True):
    """Collapse fast-track states into per-asset FRESH/DEGRADED/BLIND health."""
    tracks = (fast_health or {}).get('tracks') or {}
    out = {}
    for asset in live.ASSETS:
        if not live_gate_ok:
            out[asset] = 'BLIND'
            continue
        states = [((tracks.get(f'{asset}|{kind}') or {}).get('state') or 'BLIND') for kind in ('TRADE', 'MARK', 'OI')]
        if all(s == 'FRESH' for s in states):
            out[asset] = 'FRESH'
        elif any(s == 'FRESH' for s in states):
            out[asset] = 'DEGRADED'
        else:
            out[asset] = 'BLIND'
    return out


def read_alert_summary(
    run_id,
    cutoff,
    *,
    journal_path=None,
    live_gate_ok=True,
    fast_health=None,
    max_history=5,
    alert_ttl_seconds=900,
):
    """Read Step10 journal read-only for Step12, strictly separating active vs historical alerts."""
    jpath = Path(journal_path) if journal_path is not None else (OUT / 'live-alerts.sqlite')
    asset_health = summarize_asset_health(fast_health, live_gate_ok=live_gate_ok)
    checked_at = crypto.iso(cutoff)
    base = dict(
        alerts_status='BLOCKED_NO_CURRENT_ALERTS' if not live_gate_ok else 'NO_ALERT_JOURNAL',
        active_alerts=[],
        historical_alerts=[],
        per_asset_health=asset_health,
        alert_source='OKX_PUBLIC_REST',
        checked_at=checked_at,
    )
    if not jpath.is_file() or jpath.is_symlink() or jpath.is_junction():
        return base
    try:
        with closing(sqlite3.connect(jpath.as_uri() + '?mode=ro', uri=True, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA query_only=ON')
            ep_rows = db.execute('SELECT run_id, asset, condition, active FROM episodes').fetchall()
            active_eps = {(r['run_id'], r['asset'], r['condition']): bool(r['active']) for r in ep_rows}
            alert_rows = list(
                db.execute(
                    'SELECT id, created_at, payload, delivery FROM alerts ORDER BY created_at DESC LIMIT ?',
                    (max(20, max_history * 4),),
                ).fetchall()
            )
            # Ensure active episodes for current run are NEVER evicted by global LIMIT
            seen_ids = {r['id'] for r in alert_rows}
            for (ep_run, ep_asset, ep_cond), is_act in active_eps.items():
                if not is_act or ep_run != run_id:
                    continue
                extra = db.execute(
                    """SELECT id, created_at, payload, delivery FROM alerts
                       WHERE json_extract(payload, '$.run_id')=?
                         AND json_extract(payload, '$.instrument')=?
                         AND json_extract(payload, '$.condition')=?
                       ORDER BY created_at DESC LIMIT 2""",
                    (ep_run, ep_asset, ep_cond),
                ).fetchall()
                for er in extra:
                    if er['id'] not in seen_ids:
                        alert_rows.append(er)
                        seen_ids.add(er['id'])
    except (sqlite3.Error, OSError, ValueError):
        return dict(base, alerts_status='JOURNAL_UNREADABLE')

    active_alerts = []
    historical_alerts = []
    seen_active = set()
    for row in alert_rows:
        try:
            payload = json.loads(row['payload'])
        except (ValueError, TypeError):
            continue
        if not isinstance(payload, dict):
            continue
        p_run = payload.get('run_id')
        inst = payload.get('instrument')
        cond = payload.get('condition')
        kind = payload.get('kind')
        obs_str = payload.get('observed_at') or row['created_at']
        try:
            obs_dt = live.utc(obs_str)
            age_s = (cutoff - obs_dt).total_seconds()
        except ValueError:
            continue
        ep_active = active_eps.get((p_run, inst, cond), False)
        is_current = (
            bool(live_gate_ok)
            and p_run == run_id
            and ep_active
            and bool(payload.get('active'))
            and (p_run, inst, cond) not in seen_active
            and age_s >= 0
        )
        item = dict(
            id=row['id'],
            run_id=p_run,
            kind=kind,
            instrument=inst,
            condition=cond,
            observed_at=obs_str,
            evaluated_close_at=payload.get('evaluated_close_at'),
            source=payload.get('source', 'OKX_PUBLIC_REST'),
            delivery=row['delivery'],
            validity='CURRENT_VALID' if is_current else 'HISTORICAL_NOT_CURRENT',
        )
        if is_current:
            seen_active.add((p_run, inst, cond))
            active_alerts.append(item)
        elif len(historical_alerts) < max_history:
            historical_alerts.append(item)

    if not live_gate_ok:
        status = 'HISTORICAL_ONLY' if historical_alerts else 'BLOCKED_NO_CURRENT_ALERTS'
    elif any(a.get('kind') == 'DATA_BLIND' or a.get('condition') == 'REST_FEED_OUTAGE' for a in active_alerts):
        status = 'DATA_OUTAGE'
    elif active_alerts:
        status = 'ALERT_ACTIVE'
    elif historical_alerts:
        status = 'MONITORING'
    else:
        status = 'MONITORING'
    return dict(
        alerts_status=status,
        active_alerts=active_alerts,
        historical_alerts=historical_alerts,
        per_asset_health=asset_health,
        alert_source='OKX_PUBLIC_REST',
        checked_at=checked_at,
    )


def forbid_network(event, _args):
    if event.startswith('socket.'):
        raise PermissionError('STEP10_READ_ONLY_NO_NETWORK')


def watch(requested):
    import msvcrt

    OUT.mkdir(exist_ok=True)
    with (OUT / 'watch.lock').open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise SystemExit('STEP10_MONITOR_ALREADY_RUNNING') from exc
        health = FeedHealth()
        journal = Journal(OUT / 'live-alerts.sqlite')
        notifications = Notifications(journal)
        previous = None
        try:
            while True:
                cutoff = now()
                run_id, results = read_live(cutoff, requested)
                feed_state = health.poll(journal, run_id, results, cutoff)
                if run_id is not None:
                    for asset, result in results.items():
                        journal.record(run_id, asset, result, cutoff)
                summary = {asset: {key: data[key] for key in
                                      ('candles', 'ticker', 'window', 'last_close_at', 'bar_errors', 'ticker_errors')}
                           for asset, data in results.items()}
                state = (run_id, feed_state, summary)
                if state != previous:
                    receipt = encoded(dict(at=crypto.iso(cutoff), run_id=run_id, monitor_state=feed_state,
                                           tracks=summary, **SAFETY))
                    with (OUT / 'live-status.jsonl').open('a', encoding='utf-8') as log:
                        log.write(receipt + '\n')
                    print(receipt, flush=True)
                    previous = state
                notifications.poll()
                time.sleep(5)
        except KeyboardInterrupt:
            return 0
        finally:
            notifications.close('MONITOR_STOPPED')
            journal.db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--watch', action='store_true')
    modes.add_argument('--status', action='store_true')
    modes.add_argument('--replay', type=Path)
    modes.add_argument('--test-notice', action='store_true')
    modes.add_argument('--show-message', help=argparse.SUPPRESS)
    parser.add_argument('--run-id', type=live.identity)
    args = parser.parse_args()
    sys.addaudithook(forbid_network)
    if args.test_notice:
        return native_notice('Windows 告警通道测试。没有真实市场告警。')
    if args.show_message is not None:
        return native_notice(args.show_message)
    if args.status:
        cutoff = now()
        run_id, results = read_live(cutoff, args.run_id)
        print(encoded(dict(at=crypto.iso(cutoff), run_id=run_id, tracks=results, **SAFETY)))
        return 0
    if args.replay is not None:
        capture = Capture(args.replay.resolve(), sealed=True)
        result = read_json(capture.path / 'result.json')
        require(result['run_id'] == capture.run_id, 'ARCHIVE_RUN_ID_MISMATCH')
        cutoff = live.utc(result['captured_as_of'])
        print(encoded(dict(run_id=capture.run_id, mode='SEALED_REPLAY_NO_NOTIFICATION',
                           as_of=crypto.iso(cutoff), rules=RULES, tracks=capture.inspect(cutoff), **SAFETY)))
        return 0
    return watch(args.run_id)


if __name__ == '__main__':
    raise SystemExit(main())
