"""Offline Step05 event labels, empirical distributions and natural settlement."""
import hashlib
from collections import defaultdict
from math import exp, log, sqrt
from pathlib import Path
from statistics import fmean, pstdev

from . import countertrend_events as events
from . import path_research as legacy
from . import step05_offline as v2
from ..regime import countertrend_inputs as inputs


SAFETY = dict(v2.SAFETY, AUTH_STATE='AUTH_EXHAUSTED', NEW_GETS=0,
              STEP05_REAL_FORECAST='ABSTAIN', STEP06_REAL_ROUTE='WAIT')
COMMON_POLICY = ('PCT', events.LABEL_THRESHOLD, events.LABEL_THRESHOLD)
THRESHOLDS = (('PRICE', 300., 15.), COMMON_POLICY, ('VOL', 1.75, 1.75))
MODELS = ('M0', 'M1', 'M2', 'M3')
BASELINES = ('BASE_RATE', 'TREND_CONTINUATION', 'MEAN_REVERSION', 'NAIVE_ALERT')
TASKS = {'onset': 'event', 'continuation': 'continuation', 'ending': 'ending'}
ANCHOR = {'UP': 1, 'DOWN': -1, 'RANGE': 0}
MIN_EFFECTIVE = 4
MIN_TRAIN = 8
MIN_INDEPENDENT_WINDOWS = 4
MAX_INTERVAL_WIDTH = .85
FEATURES = ('momentum', 'drift_to_noise', 'vwma_deviation', 'kalman_residual', 'variance_ratio',
            'ou_half_life_hours', 'down_share', 'down_semivariance', 'cusum',
            'volatility_ratio', 'volume_ratio')


def _target(snapshot, horizon):
    issue = v2.stamp(snapshot['issued_at'])
    start = v2.stamp(snapshot['reference']['closed_at']) + inputs.QUARTER
    v2.require(issue <= start, 'REFERENCE_TOO_OLD')
    return start, start+v2.HORIZONS[horizon]


def threshold(snapshot, policy):
    kind, btc, eth = policy
    setting = btc if snapshot['instrument'].startswith('BTC-') else eth
    ref = snapshot['reference']
    if kind == 'PRICE':
        return min(.10, setting / ref['price'])
    if kind == 'PCT':
        return setting
    v2.require(kind == 'VOL', 'UNKNOWN_THRESHOLD')
    return min(.08, max(.001, ref['volatility'] * sqrt(4) * setting))


def _history(series, snapshot):
    issue = v2.stamp(snapshot['issued_at'])
    stop = series.boundary(v2.stamp(snapshot['reference']['closed_at']))
    v2.require(0 < stop <= len(series.candles) and series.receipts[stop-1] == snapshot['reference']['receipt_sha256'],
               'EPISODE_REFERENCE_RECEIPT_MISMATCH')
    prefix = series.candles[:stop]
    if stop < 97 or max(series.received[:stop]) > issue:
        return stop, {}, {'phase': 'HISTORY_UNQUALIFIED'}
    source = v2.digest(series.receipts[:stop])
    sign = ANCHOR[snapshot['anchor']]
    trackers = {p[0]: events.backward(prefix, sign, threshold(snapshot, p)) for p in THRESHOLDS}
    proof = events.evidence(trackers[COMMON_POLICY[0]], prefix, source)
    return stop, trackers, proof


def prepare(series, snapshot):
    """Freeze the full visible episode history before model fitting or issuance."""
    stop, trackers, proof = _history(series, snapshot)
    state = dict(snapshot, episode_context=proof, track_input_sha256=snapshot['input_sha256'])
    state['input_sha256'] = v2.digest([snapshot['input_sha256'], proof])
    return state, (stop, trackers, proof)


def outcome(series, snapshot, horizon, scored_at, history=None):
    start, end = _target(snapshot, horizon)
    scored = v2.stamp(scored_at)
    v2.require(scored >= end, 'NOT_NATURALLY_MATURE')
    low, high = series.boundary(start), series.boundary(end)
    v2.require(0 <= low < high <= len(series.candles), 'INCOMPLETE_TRUTH')
    stop, trackers, proof = history if history is not None else _history(series, snapshot)
    v2.require(snapshot.get('episode_context', proof) == proof and stop < low, 'EPISODE_HISTORY_CHANGED')
    available = max(series.received[stop:high])
    v2.require(available <= scored, 'TRUTH_NOT_RECEIVED')
    price = snapshot['reference']['price']
    barrier = legacy.CONFIG['barrier']
    forecast = dict(vintage_id='COUNTERTREND_RESEARCH', instrument=series.instrument, mode=inputs.GRADE,
                    issued_at=snapshot['issued_at'], target_start=v2.iso(start), target_end=v2.iso(end),
                    reference_price=price, up_pct=barrier, down_pct=barrier)
    truth = v2.truth_payload(forecast, [dict(row) for row in series.records[low:high]], v2.iso(available), inputs.GRADE)
    endpoint = truth['endpoint_return']
    epsilon = legacy.CONFIG['flat_return']
    labels = dict(endpoint=endpoint, low=truth['MAE_long_return'], high=truth['MFE_long_return'],
                  first=truth['first_touch'], direction='UP' if endpoint > epsilon else
                  'DOWN' if endpoint < -epsilon else 'RANGE')
    # Use the original absolute thresholds to avoid floating point disagreement.
    labels['up'] = any(b.high >= price*(1+barrier) for b in series.candles[low:high])
    labels['down'] = any(b.low <= price*(1-barrier) for b in series.candles[low:high])
    labels.update(any=labels['up'] or labels['down'], both=labels['up'] and labels['down'])
    labels_by_policy = {policy[0]: events.label(trackers.get(policy[0]), stop, series.candles[stop:low],
                                                series.candles[low:high])
                        for policy in THRESHOLDS}
    gap_sha = v2.digest(series.receipts[stop:low])
    path = None
    if horizon == '24H':
        path = [[b.open/price-1, b.high/price-1, b.low/price-1, b.close/price-1]
                for b in series.candles[low:high]]
    return dict(labels, events=labels_by_policy, target_start=v2.iso(start), target_end=v2.iso(end),
                available_at=v2.iso(available), truth_sha256=truth['truth_bars_sha256'],
                gap_sha256=gap_sha, path=path)


def _quantiles(values, levels=(.1, .5, .9)):
    if not values:
        return {}
    values = sorted(values)
    total = sum(weight for _, weight in values)
    result = {}
    cumulative = 0.
    pending = iter(levels)
    level = next(pending, None)
    for value, weight in values:
        cumulative += weight
        while level is not None and cumulative >= level*total:
            result[str(level)] = value
            level = next(pending, None)
    return result


def _duration(events):
    by_time = defaultdict(lambda: [0., 0.])
    for event, weight in events:
        minutes = 15 * event['duration']
        by_time[minutes][int(event['censored'])] += weight
    at_risk = sum(weight for _, weight in events)
    survival, curve, quantiles = 1., [], {}
    for minute, (ended, censored) in sorted(by_time.items()):
        if at_risk > 1e-12:
            survival *= max(0., 1-ended/at_risk)
            curve.append(dict(minutes=minute, survival=survival, at_risk_weight=at_risk,
                              ended_weight=ended, censored_weight=censored))
            for p in (.1, .5, .9):
                if 1-survival >= p:
                    quantiles.setdefault(str(p), minute)
        at_risk -= ended+censored
    return dict(curve=curve, quantiles_minutes=quantiles,
                censor_count=sum(bool(e['censored']) for e, _ in events),
                event_sample_count=len(events), method='WEIGHTED_KAPLAN_MEIER')


def _resolution(occurrences):
    """Weighted Aalen–Johansen over the first terminal cause."""
    groups = defaultdict(lambda: defaultdict(float))
    for event, weight in occurrences:
        cause, at = event['resolution'], event['resolution_time']
        v2.require(cause in (*events.CAUSES, events.ONGOING) and 0 <= at <= event['duration']
                   and (cause != events.ONGOING or event['censored'] and at == event['duration']),
                   'COMPETING_RISK_EXPOSURE_INVALID')
        groups[at][cause] += weight
    at_risk = sum(w for _, w in occurrences)
    survival, incidence, curve = 1., dict.fromkeys(events.CAUSES, 0.), []
    for time, group in sorted(groups.items()):
        if at_risk > 1e-12:
            for cause in incidence:
                incidence[cause] += survival*group[cause]/at_risk
            termination = sum(group[cause] for cause in incidence)
            survival *= max(0., 1-termination/at_risk)
            curve.append(dict(bars_since_onset=time, at_risk_weight=at_risk,
                              survival=survival, censor_weight=group[events.ONGOING],
                              incidence={cause.lower(): value for cause, value in incidence.items()}))
        at_risk -= sum(group.values())
    return dict(**{cause.lower(): value for cause, value in incidence.items()},
                unresolved=survival, curve=curve, method=events.RESOLUTION_ID) if occurrences else None


def vector(snapshot, model):
    if model == 'M0':
        return {}
    tracks = snapshot['tracks']
    values = {f'{track}:{key}': tracks[track].get(key)
              for track in inputs.CADENCES for key in FEATURES}
    values.update({f'{track}:direction': ANCHOR.get(tracks[track].get('direction')) for track in inputs.CADENCES})
    values['conflict'] = float(snapshot['conflict'])
    values['momentum_spread'] = tracks['4H']['momentum'] - tracks['1D']['momentum']
    if model in ('M2', 'M3'):
        sign = ANCHOR[snapshot['anchor']]
        for track in ('15m', '1H', '4H'):
            state = tracks[track]
            values[f'{track}:opposed_momentum'] = -sign * state['momentum']
            values[f'{track}:recent_adverse_path'] = state['trailing_drawdown' if sign == 1 else 'trailing_rebound']
    if model == 'M3':
        values.update({key: snapshot['context'].get(key, {}).get('value') for key in inputs.CONTEXT})
        values['relative_strength'] = (snapshot['relative_strength'] or {}).get('value')
    return values


def fit_profile(rows, model):
    vectors = [vector(row['snapshot'], model) for row in rows]
    profile = {}
    for key in vectors[0] if vectors else ():
        values = [row[key] for row in vectors if row[key] is not None]
        if len(values) >= 4 and (scale := pstdev(values)) > 1e-12:
            profile[key] = scale
    return vectors, profile


def mass(rows, snapshot, model, blend, profile):
    prior = legacy.weights(rows, snapshot['reference'], blend)
    if model == 'M0' or not profile[1]:
        return prior
    values = vector(snapshot, model)
    vectors, scales = profile
    keys = [key for key in scales if values[key] is not None]
    if not keys:
        return prior
    weights = []
    for baseline, past in zip(prior, vectors, strict=True):
        distance = fmean(1. if past[key] is None else min(5., abs(values[key]-past[key])/scales[key])
                         for key in keys)
        weights.append(baseline * exp(-distance))
    total = sum(weights)
    return [w/total for w in weights]


def _stress_support(rows, weights):
    selected = {}
    for risk, key in (('LOW_EXTENSION', 'low'), ('ENDPOINT', 'endpoint'), ('HIGH_EXTENSION', 'high')):
        ordered = sorted(zip(rows, weights), key=lambda result: result[0][key])
        target = {'LOW_EXTENSION': .1, 'ENDPOINT': .5, 'HIGH_EXTENSION': .9}[risk]
        total = 0.
        for row, weight in ordered:
            total += weight
            if total >= target:
                selected[risk] = dict(relative_ohlc=row['path'], source_truth_sha256=row['truth_sha256'],
                                      matched_sample_issued_at=row['snapshot']['issued_at'])
                break
    return selected


def _effective(weights):
    return sum(weights)**2/sum(w*w for w in weights) if weights else 0.


def _wilson(probability, count):
    z = 1.95996398454
    scale = 1+z*z/count
    center = (probability+z*z/(2*count))/scale
    radius = z*sqrt(probability*(1-probability)/count+z*z/(4*count*count))/scale
    return [max(0., center-radius), min(1., center+radius)]


def _support(candidates):
    """Disjoint truth windows cannot reuse the same known in-flight episode."""
    nonoverlap = []
    known_episodes = set()
    end = None
    for row, event, w in sorted(candidates, key=lambda item: v2.stamp(item[0]['target_end'])):
        start = v2.stamp(row['snapshot']['issued_at'])
        episode = row['snapshot']['episode_context'].get('active_onset_at')
        if (end is None or start >= end) and (episode is None or episode not in known_episodes):
            nonoverlap.append((row, event, w))
            end = v2.stamp(row['target_end'])
            if episode is not None:
                known_episodes.add(episode)
    return nonoverlap


def _estimate(candidates, field, unavailable=None):
    eligible = [(r, e, w) for r, e, w in candidates if type(e[field]) is bool]
    independent = _support(eligible)
    raw_n = _effective([w for _, _, w in eligible])
    effective = _effective([w for _, _, w in independent])
    positive = sum(e[field] for _, e, _ in independent)
    size = len(independent)
    estimate = sum(w*e[field] for _, e, w in independent)/sum(w for _, _, w in independent) if size else None
    interval = _wilson(estimate, effective) if size else None
    reason = (unavailable or ('INSUFFICIENT_INDEPENDENT_WINDOWS' if size < MIN_INDEPENDENT_WINDOWS else
              'SINGLE_CLASS_INDEPENDENT_SUPPORT' if positive in (0, size) else
              'INSUFFICIENT_SIMILARITY_EFFECTIVE_SUPPORT' if effective < MIN_EFFECTIVE-1e-9 else
              'WIDE_PROBABILITY_INTERVAL' if interval[1]-interval[0] > MAX_INTERVAL_WIDTH else None))
    return dict(status='ABSTAIN' if reason else 'RESEARCH_READY', reason=reason,
                probability=estimate if not reason else None, interval_95_diagnostic=interval if not unavailable else None,
                similarity_effective_n=raw_n, independent_window_effective_n=effective,
                eligible_windows=len(eligible), independent_windows=size, independent_positives=positive,
                independent_negatives=size-positive,
                support_basis='DISJOINT_TRUTH_WINDOWS_AND_DISTINCT_KNOWN_EPISODES_NOT_CERTIFIED_INDEPENDENCE')


def _event_candidates(weighted, snapshot, policy):
    return [(row, row['events'][policy[0]], weight) for row, weight in weighted
            if snapshot['anchor'] != 'RANGE' and row['snapshot']['anchor'] == snapshot['anchor']]


def _unavailable(snapshot, task):
    phase = snapshot['episode_context']['phase']
    if phase in ('UNDEFINED_ANCHOR', 'HISTORY_UNQUALIFIED'):
        return 'AMBIGUOUS_DAILY_TREND' if phase == 'UNDEFINED_ANCHOR' else phase
    return None if phase == ('QUIET' if task == 'onset' else 'ACTIVE') else 'ISSUANCE_PHASE_INELIGIBLE'


def base_rate(positives, count):
    return (1+positives)/(2+count)


def baseline(rows, snapshot, model):
    candidates = _event_candidates([(row, 1.) for row in rows], snapshot, COMMON_POLICY)
    tasks = {}
    for task, field in TASKS.items():
        support = _support([(r, e, w) for r, e, w in candidates if type(e[field]) is bool])
        reason = _unavailable(snapshot, task)
        sign = ANCHOR[snapshot['anchor']]
        tracks = snapshot['tracks']
        if reason is None and not support and (model == 'BASE_RATE' or task != 'onset'):
            reason = 'NO_TRAINING_EVENTS'
        if reason:
            probability = None
        elif model == 'BASE_RATE' or task != 'onset':
            probability = base_rate(sum(e[field] for _, e, _ in support), len(support))
        elif model == 'TREND_CONTINUATION':
            probability = .75 if -sign*tracks['1H']['drift_to_noise'] >= .75 else .25
        elif model == 'MEAN_REVERSION':
            probability = .75 if sign*tracks['4H']['vwma_deviation'] >= .005 else .25
        else:
            probability = .75 if snapshot['conflict'] else .25
        tasks[task] = dict(status='ABSTAIN' if reason else 'RESEARCH_READY', reason=reason,
                           probability=probability, independent_windows=len(support))
    return dict(status='RESEARCH_EVENT_BASELINE', tasks=tasks, trend_event=tasks['onset'])


def predict(rows, snapshot, horizon, model, blend, profile, policy):
    issue_at = v2.stamp(snapshot['issued_at'])
    origins = [row['snapshot']['issued_at'] for row in rows]
    v2.require(len(origins) == len(set(origins)) and all(
        row['snapshot']['instrument'] == snapshot['instrument']
        and row['snapshot'].get('synthetic_world') == snapshot.get('synthetic_world')
        and v2.stamp(row['snapshot']['issued_at']) <= v2.stamp(row['target_start'])
        < v2.stamp(row['target_end']) <= v2.stamp(row['available_at']) <= issue_at
        for row in rows), 'TRAINING_COHORT_NOT_CAUSAL_OR_UNIQUE')
    if model in BASELINES:
        return baseline(rows, snapshot, model)
    if len(rows) < MIN_TRAIN:
        return dict(status='ABSTAIN', reason='INSUFFICIENT_MATURE_TRAINING')
    weights = mass(rows, snapshot, model, blend, profile)
    effective = 1/sum(w*w for w in weights)
    if effective < MIN_EFFECTIVE:
        return dict(status='ABSTAIN', reason='INSUFFICIENT_EFFECTIVE_SUPPORT', effective_n=effective)
    weighted = list(zip(rows, weights, strict=True))

    def p(key, expected):
        return min(1., sum(w for row, w in weighted if row[key] == expected))

    candidates = _event_candidates(weighted, snapshot, policy)
    tasks = {task: _estimate(candidates, field, _unavailable(snapshot, task)) for task, field in TASKS.items()}
    onset = tasks['onset']
    episodes = _support([(row, event, w) for row, event, w in candidates if event['event'] is True])
    total = sum(w for _, _, w in episodes)
    occurrences = [(e, w/total) for _, e, w in episodes] if episodes else []
    reversal_reason = ('HORIZON_CANNOT_CONFIRM_96_BARS' if v2.HORIZONS[horizon] < inputs.QUARTER*events.REVERSE
                       else _unavailable(snapshot, 'onset'))
    reversal = _estimate(episodes, 'reversal', reversal_reason)
    risks = {}
    for key, column, sign_scale in (('LONG_MAE', 'low', -1), ('LONG_MFE', 'high', 1),
                                   ('SHORT_MAE', 'high', 1), ('SHORT_MFE', 'low', -1)):
        risks[key] = _quantiles([(max(0., row[column]*sign_scale), w) for row, w in weighted], (.8, .9))
    endpoint = _quantiles([(r['endpoint'], w) for r, w in weighted])
    first = {label: p('first', label) for label in legacy.TOUCH}
    any_touch = {label: p(label, True) for label in ('up', 'down', 'any', 'both')}
    v2.require(abs(sum(first.values())-1) < 1e-10 and abs(any_touch['any']+first['NONE']-1) < 1e-10
               and abs(any_touch['up']+any_touch['down']-any_touch['both']-any_touch['any']) < 1e-10,
               'COUNTERTREND_TOUCH_INCONSISTENT')
    window = {kind.lower(): sum(w for e, w in occurrences if e['resolution'] == kind)
              for kind in (*events.CAUSES, events.ONGOING)}
    resolution = _resolution(occurrences) if occurrences and onset['status'] == 'RESEARCH_READY' else None
    if resolution is not None:
        # Confirmation and censoring have a separate support contract. This
        # descriptive competing-risk curve cannot supply an unsupported zero.
        if reversal['status'] == 'ABSTAIN':
            window['reversal'] = None
            resolution['reversal'] = None
            resolution['unresolved'] = None
            for row in resolution['curve']:
                row['incidence']['reversal'] = None
                row['survival'] = None
    return dict(status='RESEARCH_READY', reason=None, direction={d: p('direction', d) for d in legacy.CLASSES},
                first_touch=first, any_touch=any_touch, return_quantiles=endpoint,
                price_quantiles={q: snapshot['reference']['price']*(1+r) for q, r in endpoint.items()},
                mae_mfe=risks, tasks=tasks, trend_event=dict(onset, reversal=reversal,
                    magnitude_quantiles=_quantiles([(e['magnitude'], w) for e, w in occurrences]) if resolution else {},
                    duration=_duration(occurrences) if resolution else None,
                    resolution_within_window=window if resolution else None, resolution_conditional=resolution),
                effective_n=effective, stress_support=(_stress_support(rows, weights) if horizon == '24H' else None))


def model_sha256():
    files = (__file__, events.__file__, inputs.__file__, legacy.__file__, v2.__file__, inputs.w3.__file__)
    return v2.digest([hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in files])


def issue(snapshot, horizon, model, policy, fitted, prediction, code_sha):
    v2.require(snapshot['status'] == 'READY' and snapshot['source_grade'] == inputs.GRADE
               and model in (*MODELS, *BASELINES) and tuple(policy) == COMMON_POLICY
               and 'episode_context' in snapshot and v2.sha(code_sha), 'RESEARCH_ISSUANCE_NOT_QUALIFIED')
    start, end = _target(snapshot, horizon)
    body = dict(schema='COUNTERTREND_VINTAGE_V2', event_definition=events.LABEL_ID,
                resolution_definition=events.RESOLUTION_ID,
                source_grade=inputs.GRADE, snapshot=snapshot,
                target_start=v2.iso(start), target_end=v2.iso(end), horizon=horizon, model=model,
                model_sha256=code_sha, fit=fitted, threshold_policy=policy,
                event_threshold=threshold(snapshot, policy), prediction=prediction, **SAFETY)
    return dict(body, vintage_sha256=v2.digest(body))


def verify(vintage):
    payload = dict(vintage)
    pin = payload.pop('vintage_sha256', None)
    v2.require(v2.sha(pin) and v2.digest(payload) == pin, 'VINTAGE_DIGEST_MISMATCH')
    v2.require(payload['schema'] == 'COUNTERTREND_VINTAGE_V2' and payload['event_definition'] == events.LABEL_ID
               and payload['source_grade'] == inputs.GRADE and tuple(payload['threshold_policy']) == COMMON_POLICY
               and all(payload[key] == value for key, value in SAFETY.items()), 'RESEARCH_GATE_MISMATCH')
    snapshot = payload['snapshot']
    start, end = _target(snapshot, payload['horizon'])
    v2.require(payload['target_start'] == v2.iso(start) and payload['target_end'] == v2.iso(end)
               and payload['event_threshold'] == threshold(snapshot, payload['threshold_policy'])
               and snapshot['input_sha256'] == v2.digest([snapshot['track_input_sha256'], snapshot['episode_context']]),
               'VINTAGE_TIMELINE_OR_LABEL_MISMATCH')
    return pin


def settle_group(vintages, series, scored_at):
    """Replay truth once for a set of independently issued model variants."""
    first = vintages[0]
    verify(first)
    v2.require(all(v.get('resolution_definition') == events.RESOLUTION_ID for v in vintages),
               'VINTAGE_RESOLUTION_VERSION_REQUIRES_ARCHIVED_SCORER')
    snapshot = first['snapshot']
    v2.require(snapshot['instrument'] == series.instrument, 'TRUTH_INSTRUMENT_MISMATCH')
    data = outcome(series, snapshot, first['horizon'], scored_at)
    for vintage in vintages:
        v2.require(vintage['snapshot'] == snapshot and vintage['horizon'] == first['horizon'],
                   'SETTLEMENT_GROUP_MISMATCH')
    return [_score(vintage, data) for vintage in vintages]


def settle(vintage, series, scored_at):
    return settle_group([vintage], series, scored_at)[0]


def _score(vintage, data):
    pin = verify(vintage)
    snapshot = vintage['snapshot']
    event = data['events'][vintage['threshold_policy'][0]]
    lead = None
    if event['onset_state'] == 'CONFIRMED_IN_TARGET':
        onset = v2.stamp(data['target_start']) + inputs.QUARTER*(event['onset']+1)
        lead = (onset-v2.stamp(snapshot['issued_at'])).total_seconds()/60
    pred = vintage['prediction']
    body = dict(vintage_sha256=pin, available_at=data['available_at'], truth_sha256=data['truth_sha256'],
                source_grade=inputs.GRADE, event=event, endpoint=data['endpoint'], direction=data['direction'],
                first_touch=data['first'], low=data['low'], high=data['high'],
                gap_sha256=data['gap_sha256'],
                gap_seconds=(v2.stamp(data['target_start'])-v2.stamp(snapshot['issued_at'])).total_seconds(),
                pre_onset_subset=type(event['event']) is bool, lead_minutes=lead,
                prediction_status=pred['status'])
    if pred['status'] == 'RESEARCH_READY':
        body['return_pinball'] = v2.pinball_score(pred['return_quantiles'], data['endpoint'])
        body['direction_brier'] = sum((p-(key == data['direction']))**2 for key, p in pred['direction'].items())
        body['first_touch_brier'] = sum((p-(key == data['first']))**2 for key, p in pred['first_touch'].items())
    body['event_scores'] = {}
    for task, field in TASKS.items():
        probability = pred.get('tasks', {}).get(task, {}).get('probability')
        actual = event[field]
        if probability is not None and type(actual) is bool:
            body['event_scores'][task] = dict(brier=(probability-actual)**2,
                                             log_loss=-log(max(1e-12, probability if actual else 1-probability)))
    return dict(body, score_sha256=v2.digest(body))
