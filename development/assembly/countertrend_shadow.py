"""Read-only market evidence adapter and separate shadow research receipts."""
import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from itertools import groupby
from math import isfinite, log
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..forecast import countertrend as ct
from ..forecast import countertrend_events as events
from ..forecast import countertrend_windows as windows
from ..forecast import step05_offline as v2
from ..regime import countertrend_inputs as inputs
from ..regime import countertrend_real as real


PACKET = 'COUNTERTREND_SHADOW_EVIDENCE_V1'
VINTAGE = 'COUNTERTREND_SHADOW_VINTAGE_V1'
FORWARD = 'REAL_PROSPECTIVE_SHADOW'
HISTORICAL = 'HISTORICAL_RESEARCH_ONLY'
MISSING = ('15M_CLOSED_KLINES', '1M_OHLCV', 'OI', 'FUNDING', 'BTC_ETH_RELATIVE_STRENGTH',
           'STEP03_MACRO', 'STEP03_CROSS_MARKET')
AUX_TTL = {'OI': timedelta(hours=1), 'FUNDING': timedelta(hours=8),
           'STEP03_MACRO': timedelta(days=1), 'STEP03_CROSS_MARKET': timedelta(days=1)}
EMBARGO = timedelta(hours=24)


def _blocked(reason, **details):
    return dict(status='BLOCKED', reason=reason, acquisition=None, **details, **ct.SAFETY)


def _packet(path, pin, role):
    data = real._read(path, pin)
    v2.require(data['schema'] == PACKET and data['role'] == role and data['instrument'] in v2.INSTRUMENTS
               and data['acquisition'] in (FORWARD, HISTORICAL), 'SHADOW_PACKET_IDENTITY')
    return data


def _continuity(rows):
    return bool(rows) and all(a['close_at'] == b['open_at'] for a, b in zip(rows, rows[1:]))


def _closed_prefix(data, issued):
    available = v2.stamp(data['as_of'])
    v2.require(available <= issued, 'DECISION_EVIDENCE_AFTER_ACTUAL_ISSUANCE')
    rows = real._series(data['captures'], data['instrument'], available)
    v2.require(_continuity(rows), 'DECISION_15M_GAP')
    last = rows[-1]
    delay = issued-v2.stamp(last['close_at'])
    v2.require(timedelta(0) <= delay < inputs.QUARTER, 'DECISION_15M_STALE')
    if data['acquisition'] == FORWARD:
        v2.require(last['ingest_role'] == 'DIRECT', 'DECISION_LATEST_BAR_IS_BACKFILLED')
    return rows


def _minute_prefix(data, issued):
    bars = real._series(data.get('one_minute_captures', []), data['instrument'], v2.stamp(data['as_of']), '1m')
    v2.require(_continuity(bars) and issued-v2.stamp(bars[-1]['close_at']) <= real.CADENCES['1m'],
               'SHADOW_1M_REFERENCE_MISSING_OR_STALE')
    v2.require(data['acquisition'] != FORWARD or bars[-1]['ingest_role'] == 'DIRECT',
               'SHADOW_1M_REFERENCE_BACKFILLED')
    return bars


def _decision(data, issued, reference_bar='15m'):
    rows = _closed_prefix(data, issued)
    days = []
    for _, group in groupby(rows, key=lambda row: row['open_at'][:10]):
        bars = list(group)
        if len(bars) == 96:
            days.append(dict(open=bars[0]['open'], close=bars[-1]['close'],
                             high=max(b['high'] for b in bars), low=min(b['low'] for b in bars),
                             volume=sum(b['volume'] for b in bars)))
    v2.require(len(days) >= 24 and all(row['volume'] > 0 for row in days[-24:]), 'DECISION_24_COMPLETE_UTC_DAYS_REQUIRED')
    anchor = inputs._technical(days[-24:], 96)['direction']
    bars = tuple(SimpleNamespace(**row) for row in rows)
    tracker = events.backward(bars, ct.ANCHOR[anchor], events.LABEL_THRESHOLD)
    prefix_pin = v2.digest(rows)
    reference = rows[-1]
    minute = None
    if reference_bar == '1m':
        minute = _minute_prefix(data, issued)
        reference = minute[-1]
    return dict(instrument=data['instrument'], issued_at=v2.iso(issued), anchor=anchor, reference=reference,
                reference_bar=reference_bar, reference_series_sha256=v2.digest(minute) if minute else prefix_pin,
                episode_context=events.evidence(tracker, bars, prefix_pin), prefix_sha256=prefix_pin,
                prefix_bars=len(rows)), tracker


def _auxiliary(data, issued):
    """Inventory optional evidence. These fields never enter the frozen baseline."""
    output = {key: {'status': 'MISSING'} for key in MISSING}
    output['15M_CLOSED_KLINES'] = {'status': 'READY'}
    for item in data.get('auxiliary', []):
        key = item.get('kind')
        if key not in AUX_TTL:
            continue
        observed, received = map(v2.stamp, (item['observed_at'], item['received_at']))
        if (observed <= received <= issued and issued-observed <= AUX_TTL[key]
                and item.get('acquisition') == data['acquisition']
                and item.get('provider') and v2.sha(item.get('source_receipt_sha256'))
                and (key.startswith('STEP03_') or item.get('instrument') == data['instrument'])
                and type(item.get('value')) in (float, int) and isfinite(item['value'])):
            if item['observed_at'] > output[key].get('observed_at', ''):
                output[key] = dict(status='PINNED_DESCRIPTOR', **{k: item[k] for k in
                                   ('observed_at', 'received_at', 'provider', 'source_receipt_sha256', 'value')})
    for key, field, bar in (('1M_OHLCV', 'one_minute_captures', '1m'),
                            ('BTC_ETH_RELATIVE_STRENGTH', 'peer_15m_captures', '15m')):
        if not data.get(field):
            continue
        instrument = data['instrument'] if bar == '1m' else next(s for s in v2.INSTRUMENTS if s != data['instrument'])
        try:
            bars = (_minute_prefix(data, issued) if bar == '1m' else
                    real._series(data[field], instrument, v2.stamp(data['as_of']), bar))
            v2.require(_continuity(bars) and issued-v2.stamp(bars[-1]['close_at']) <= real.CADENCES[bar],
                       'OPTIONAL_MARKET_WINDOW_INCOMPLETE')
            pin = v2.digest(bars)
            if bar == '1m':
                output[key] = dict(status='READY', bars=len(bars), source_receipt_sha256=pin)
            else:
                own = _closed_prefix(data, issued)
                v2.require(len(bars) >= 17 and bars[-17]['close_at'] == own[-17]['close_at']
                           and bars[-1]['close_at'] == own[-1]['close_at'], 'RELATIVE_STRENGTH_WINDOW_MISMATCH')
                value = log(own[-1]['close']/own[-17]['close'])-log(bars[-1]['close']/bars[-17]['close'])
                output[key] = dict(status='READY', value=value, instrument=instrument,
                                   source_receipt_sha256=v2.digest([pin, v2.digest(own[-17:])]))
        except (ValueError, KeyError, IndexError, TypeError):
            output[key] = dict(status='UNQUALIFIED')
    return output


def _window(state, horizon, profile, truth_bar):
    plan = windows.plan(state['issued_at'], horizon, profile, truth_bar, state['reference']['close_at'])
    v2.require(plan['reason'] is None, plan['reason'])
    if profile == windows.ALIGNED:
        v2.require(state['episode_context']['phase'] == 'QUIET', 'SHADOW_ONSET_REQUIRES_QUIET_PHASE')
    return plan


def _truth(data, plan, state, tracker, cutoff):
    available = v2.stamp(data['as_of'])
    issued, start, end = (v2.stamp(plan[k]) for k in ('issued_at', 'target_start', 'target_end'))
    v2.require(data['acquisition'] == FORWARD and data['instrument'] == state['instrument'],
               'TRUTH_REQUIRES_FORWARD_OBSERVATION')
    v2.require(end <= available <= cutoff, 'SHADOW_HORIZON_NOT_NATURALLY_MATURE')
    bar = plan['truth_bar']
    width = real.CADENCES[bar]
    prefix_end = v2.stamp(state['reference']['close_at']) if plan['profile'] == windows.ALIGNED else start
    rows = real._series(data['captures'], state['instrument'], available, bar)
    used = [row for row in rows if prefix_end <= v2.stamp(row['open_at']) < end]
    v2.require(_continuity(used) and v2.stamp(used[0]['open_at']) == prefix_end
               and v2.stamp(used[-1]['close_at']) == end, 'SHADOW_TRUTH_WINDOW_GAP')
    v2.require(all(row['ingest_role'] == 'DIRECT'
                   and issued < v2.stamp(row['received_at']) <= v2.stamp(row['close_at'])+width for row in used),
               'SHADOW_TRUTH_BACKFILL_OR_LATE')
    selected = [row for row in used if v2.stamp(row['open_at']) >= start]
    contract = dict(plan, instrument=state['instrument'], vintage_id='SHADOW_TRUTH',
                    reference_price=state['reference']['close'], mode='RESEARCH_ONLY_RETROACTIVE',
                    up_pct=ct.legacy.CONFIG['barrier'], down_pct=ct.legacy.CONFIG['barrier'])
    parts = []
    for offset in range(0, len(selected), 5000):
        group = selected[offset:offset+5000]
        span = dict(contract, target_start=group[0]['open_at'], target_end=group[-1]['close_at'])
        parts.append(v2.truth_payload(span, group, v2.iso(available), real.TRUTH))
    first_touch = next((p['first_touch'] for p in parts if p['first_touch'] != 'NONE'), 'NONE')
    label = None
    if plan['profile'] == windows.ALIGNED:
        v2.require(tracker is not None, 'SHADOW_TRACKER_MISSING')
        label = events.label(tracker, state['prefix_bars'],
                             [SimpleNamespace(**row) for row in used if v2.stamp(row['open_at']) < start],
                             [SimpleNamespace(**row) for row in selected])
    return dict(observed=label['event'] if label is not None else first_touch != 'NONE',
                event=label, available_at=v2.iso(available),
                truth_sha256=v2.digest([part['truth_bars_sha256'] for part in parts]),
                window_receipts_sha256=v2.digest(used), first_touch=first_touch,
                endpoint_return=parts[-1]['endpoint_return'])


def _training(data, state, plan, issued):
    v2.require(data['instrument'] == state['instrument'] and data['acquisition'] == FORWARD
               and (data['horizon'], data['profile'], data['truth_bar']) ==
               (plan['horizon'], plan['profile'], plan['truth_bar']), 'SHADOW_TRAINING_CONTRACT_MISMATCH')
    cutoff = issued-EMBARGO
    candidates, seen = [], set()
    for row in data['examples']:
        previous, actual = row['decision'], row['truth']
        at = v2.stamp(previous['as_of'])
        v2.require(previous['acquisition'] == FORWARD and previous['instrument'] == state['instrument']
                   and at not in seen, 'SHADOW_TRAINING_ISSUE_NOT_QUALIFIED')
        seen.add(at)
        historical, tracker = _decision(previous, at, state['reference_bar'])
        if historical['anchor'] != state['anchor']:
            continue
        previous_plan = _window(historical, plan['horizon'], plan['profile'], plan['truth_bar'])
        measured = _truth(actual, previous_plan, historical, tracker, cutoff)
        if type(measured['observed']) is bool:
            candidates.append((dict(snapshot=historical, target_end=previous_plan['target_end']),
                               measured, 1.))
    selected = ct._support(candidates)
    v2.require(len(selected) >= ct.MIN_INDEPENDENT_WINDOWS, 'SHADOW_MATURE_TRAINING_SUPPORT_INSUFFICIENT')
    return [dict(issued_at=r['snapshot']['issued_at'], target_end=r['target_end'],
                 prefix_sha256=r['snapshot']['prefix_sha256'], outcome=m)
            for r, m, _ in selected]


def _seal(body, key):
    return dict(body, **{key: v2.digest(body)})


def _model_pin():
    return v2.digest([ct.model_sha256(), *[sha256(Path(path).read_bytes()).hexdigest()
                                          for path in (__file__, windows.__file__, real.__file__)]])


def _publish(path, payload):
    """Seal the whole payload before exclusive publication."""
    with TemporaryDirectory(dir=path.parent) as folder:
        pending = Path(folder)/'receipt'
        with pending.open('wb') as stream:
            stream.write((v2.encode(payload)+'\n').encode())
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == 'nt':
            os.rename(pending, path)  # Windows rename refuses an existing destination.
        else:
            os.link(pending, path)


def qualify(path, pin):
    data = _packet(path, pin, 'DECISION')
    at = v2.stamp(data['as_of'])
    state, _ = _decision(data, at)
    return dict(status='SHADOW_INPUT_REVIEW_READY' if data['acquisition'] == FORWARD else HISTORICAL,
                reason='PER_HORIZON_TRAINING_AND_TRUTH_REQUIRED', acquisition=data['acquisition'],
                decision=state, feed_inventory=_auxiliary(data, at), **ct.SAFETY)


def issue(path, pin, training_path, training_pin, horizon, profile, truth_bar, *, now):
    v2.require(now.tzinfo is not None and now.utcoffset() is not None, 'SHADOW_ACTUAL_CLOCK_REQUIRES_TIMEZONE')
    issued = v2.stamp(v2.iso(now))
    data = _packet(path, pin, 'DECISION')
    v2.require(data['acquisition'] == FORWARD, 'HISTORICAL_RESEARCH_CANNOT_ISSUE_FORWARD')
    if profile == windows.IMMEDIATE:
        diagnostic = windows.plan(v2.iso(issued), horizon, profile, truth_bar)
        v2.require(diagnostic['reason'] is None, diagnostic['reason'])
    state, _ = _decision(data, issued, truth_bar if profile == windows.IMMEDIATE else '15m')
    plan = _window(state, horizon, profile, truth_bar)
    train = _packet(training_path, training_pin, 'TRAINING')
    selected = _training(train, state, plan, issued)
    positives = sum(row['outcome']['observed'] for row in selected)
    body = dict(schema=VINTAGE, status='SHADOW_ISSUED', mode=FORWARD, model='V2_BASE_RATE',
                event_definition=events.LABEL_ID if profile == windows.ALIGNED else 'PRICE_ANY_TOUCH_0.5PCT',
                resolution_definition=events.RESOLUTION_ID,
                model_sha256=_model_pin(), decision=state, window=plan,
                decision_authority_sha256=pin, training_authority_sha256=training_pin,
                training_sha256=v2.digest(selected), samples=len(selected), positives=positives,
                probability=ct.base_rate(positives, len(selected)), feed_inventory=_auxiliary(data, issued),
                **ct.SAFETY)
    return _seal(body, 'vintage_sha256')


def score(vintage_path, vintage_file_pin, decision_path, decision_pin, truth_path, truth_pin, *, now):
    v2.require(now.tzinfo is not None and now.utcoffset() is not None, 'SHADOW_ACTUAL_CLOCK_REQUIRES_TIMEZONE')
    raw = real._read(vintage_path, vintage_file_pin)
    ident = raw.pop('vintage_sha256')
    v2.require(v2.digest(raw) == ident and raw['schema'] == VINTAGE and raw['mode'] == FORWARD
               and raw['resolution_definition'] == events.RESOLUTION_ID and raw['model_sha256'] == _model_pin()
               and all(raw[key] == value for key, value in ct.SAFETY.items()), 'SHADOW_VINTAGE_MISMATCH')
    v2.require(raw['decision_authority_sha256'] == decision_pin, 'SHADOW_DECISION_PIN_MISMATCH')
    decision = _packet(decision_path, decision_pin, 'DECISION')
    plan = raw['window']
    state, tracker = _decision(decision, v2.stamp(plan['issued_at']), raw['decision']['reference_bar'])
    v2.require(state == raw['decision'] and _window(state, plan['horizon'], plan['profile'], plan['truth_bar']) == plan,
               'SHADOW_DECISION_REPLAY_MISMATCH')
    truth = _packet(truth_path, truth_pin, 'TRUTH')
    v2.require(truth['vintage_sha256'] == ident, 'SHADOW_TRUTH_VINTAGE_MISMATCH')
    scored_at = v2.iso(now)
    proof = _truth(truth, plan, state, tracker, v2.stamp(scored_at))
    scored = type(proof['observed']) is bool
    return _seal(dict(schema='COUNTERTREND_SHADOW_SCORE_V1', status='SHADOW_SCORED' if scored else 'SHADOW_UNSCORABLE',
                      vintage_sha256=ident, vintage_file_sha256=vintage_file_pin, horizon=plan['horizon'],
                      profile=plan['profile'], truth_authority_sha256=truth_pin, scored_at=scored_at, outcome=proof,
                      brier=(raw['probability']-proof['observed'])**2 if scored else None, **ct.SAFETY), 'score_sha256')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('plan', 'qualify', 'issue', 'score'))
    parser.add_argument('--horizon', choices=v2.HORIZONS, default='1H')
    parser.add_argument('--profile', choices=windows.PROFILES, default=windows.ALIGNED)
    parser.add_argument('--truth-bar', choices=windows.CADENCES, default='15m')
    parser.add_argument('--issued-at', help='Diagnostic planning only. Issuance always uses the actual UTC clock.')
    for key in ('decision', 'training', 'vintage', 'truth'):
        parser.add_argument(f'--{key}', type=Path)
        parser.add_argument(f'--{key}-pin')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    try:
        if args.command == 'plan':
            result = dict(windows.plan(args.issued_at or v2.iso(now), args.horizon, args.profile, args.truth_bar),
                          mode='WINDOW_DIAGNOSTIC', **ct.SAFETY)
        elif args.command == 'qualify':
            result = qualify(args.decision, args.decision_pin) if args.decision_pin else _blocked(
                'INDEPENDENT_PROVENANCE_PIN_REQUIRED', missing=list(MISSING))
        else:
            v2.require(args.issued_at is None and args.output is not None, 'ACTUAL_CLOCK_AND_OUTPUT_REQUIRED')
            if args.command == 'issue':
                result = issue(args.decision, args.decision_pin, args.training, args.training_pin,
                               args.horizon, args.profile, args.truth_bar, now=now)
            else:
                result = score(args.vintage, args.vintage_pin, args.decision, args.decision_pin,
                               args.truth, args.truth_pin, now=now)
            _publish(args.output, result)
    except (KeyError, ValueError, TypeError, IndexError, OSError, AttributeError, OverflowError) as exc:
        result = _blocked(str(exc) if type(exc) is ValueError else 'INVALID_OR_UNAVAILABLE_SHADOW_EVIDENCE')
    print(v2.encode(result))
    return 2 if result['status'] == 'BLOCKED' else 0


if __name__ == '__main__':
    raise SystemExit(main())
