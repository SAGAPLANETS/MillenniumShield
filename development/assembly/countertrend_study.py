"""Reproducible, offline-only Step04–05 walk-forward study and evidence."""
import argparse
import hashlib
import random
import sqlite3
from collections import Counter, defaultdict
from datetime import timedelta
from math import exp, log, sin, tau
from pathlib import Path
from statistics import fmean, median

from ..forecast import countertrend as ct
from ..forecast import path_research as legacy
from ..forecast import step05_offline as v2
from ..regime import countertrend_inputs as inputs


BEGIN = '2026-11-17T00:00:00Z'
FOLDS = (112, 132)
TEST_DAYS = 12
EMBARGO = timedelta(hours=24)
WORLDS = ('MIXED', 'QUIET_TRENDS', 'IRREGULAR', 'ISOLATED_EPISODES')
COMPARATORS = (*ct.MODELS, *ct.BASELINES)
ALERT_PROBABILITY = .5
APP_ID = 0x43545231
SCHEMA = {
    'vintages': 'CREATE TABLE vintages (id TEXT PRIMARY KEY, payload TEXT NOT NULL) STRICT',
    'scores': 'CREATE TABLE scores (id TEXT PRIMARY KEY REFERENCES vintages(id), payload TEXT NOT NULL) STRICT',
}
for _table in ('vintages', 'scores'):
    for _operation in ('UPDATE', 'DELETE'):
        _name = f'{_table}_{_operation}'
        SCHEMA[_name] = (f"CREATE TRIGGER {_name} BEFORE {_operation} ON {_table} "
                         "BEGIN SELECT RAISE(ABORT,'IMMUTABLE_RESEARCH_EVIDENCE'); END")
    SCHEMA[f'{_table}_conflict'] = (f"CREATE TRIGGER {_table}_conflict BEFORE INSERT ON {_table} "
                                   f"WHEN EXISTS (SELECT 1 FROM {_table} WHERE id=NEW.id AND payload<>NEW.payload) "
                                   "BEGIN SELECT RAISE(ABORT,'IMMUTABLE_EVIDENCE_CONFLICT'); END")


class Evidence:
    """Append-only local SQLite research receipts, with transactional inserts."""

    def __init__(self, target, *, create=True):
        target = Path(target).absolute()
        v2.require(not any(path.is_symlink() for path in (target, *target.parents)), 'RESEARCH_LEDGER_SYMLINK')
        if create:
            with target.open('xb'):
                pass
        self.db = sqlite3.connect(target.as_uri()+'?mode=rw', uri=True)
        try:
            self.db.execute('PRAGMA foreign_keys=ON')
            if create:
                with self.db:
                    for statement in SCHEMA.values():
                        self.db.execute(statement)
                    self.db.execute(f'PRAGMA application_id={APP_ID}')
            identity = self.db.execute('PRAGMA application_id').fetchone()
            objects = dict(self.db.execute('SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL'))
            v2.require(identity == (APP_ID,) and objects == SCHEMA, 'RESEARCH_LEDGER_SCHEMA_MISMATCH')
        except Exception:
            self.db.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def _append(self, table, ident, payload):
        raw = v2.encode(payload)
        with self.db:
            self.db.execute(f'INSERT INTO {table} VALUES (?, ?) ON CONFLICT(id) DO NOTHING', (ident, raw))
            stored = self.db.execute(f'SELECT payload FROM {table} WHERE id=?', (ident,)).fetchone()
            v2.require(stored == (raw,), 'IMMUTABLE_EVIDENCE_CONFLICT')

    def publish(self, vintage):
        self._append('vintages', ct.verify(vintage), vintage)

    def score(self, vintage, series, scored_at):
        return self.score_group([vintage], series, scored_at)[0]

    def score_group(self, vintages, series, scored_at):
        for vintage in vintages:
            pin = ct.verify(vintage)
            row = self.db.execute('SELECT payload FROM vintages WHERE id=?', (pin,)).fetchone()
            v2.require(row == (v2.encode(vintage),), 'VINTAGE_NOT_PUBLISHED')
        results = ct.settle_group(vintages, series, scored_at)
        for result in results:
            self._append('scores', result['vintage_sha256'], result)
        return results


def synthetic(instrument, days=164, *, world='MIXED'):
    """Reproducible quarter-hour OHLCV and separate instrument-specific context."""
    btc = instrument.startswith('BTC-')
    rng = random.Random((620416 if btc else 620417)+100*WORLDS.index(world))
    start = v2.stamp(BEGIN)
    price = 80000. if btc else 2500.
    bars, context = [], []
    pulses = [rng.randrange(5, 75) for _ in range(days)]
    control = random.Random(13701 if btc else 13702)
    isolated = [(control.random() < .42, control.randrange(10, 48), control.randrange(8, 16))
                for _ in range(days)]
    previous_deviation = 0.
    for index in range(days*96):
        opening = start+inputs.QUARTER*index
        closing = opening+inputs.QUARTER
        received = closing+timedelta(seconds=2)
        day = index/96
        regime = int(day//10) % 4
        strength = (-.00023, .00027, -.00026, .00025)[regime]
        cycle = (day+(0.4 if btc else 1.1)) % 3.6
        pulse = -7*strength if 1.1 < cycle < 1.5 else 0.
        macro = sin(day*tau/6.7)
        noise = (.0011 if regime < 2 else .0022)*(1 if btc else 1.25)
        step = strength+pulse+macro*.00016+rng.gauss(0., noise)
        if world == 'QUIET_TRENDS':
            strength = -.00026 if day < 122 else .00026
            noise = .00004
            step = strength+rng.uniform(-noise, noise)
        elif world == 'IRREGULAR':
            # Some days have no price pulse. Remaining start times differ by
            # day/asset and occasionally have overlapping second waves.
            pulse_start = pulses[int(day)]
            width = 5+(int(day)*(11 if btc else 13) % 19)
            position = index % 96
            active = int(day) % 7 not in (0, 3, 6) and (
                pulse_start <= position < pulse_start+width
                or (int(day) % 11 == 0 and pulse_start+width+3 <= position < pulse_start+2*width+3))
            step = strength+(-13*strength if active else 0.)+rng.gauss(0., noise*.8)
        elif world == 'ISOLATED_EPISODES':
            # Independent control with quiet issuance, confirmed episodes and
            # no-event days. Temporary pulses fully unwind the same day.
            strength = -.00032 if day < 118 else .00032
            noise = .00005
            enabled, offset, width = isolated[int(day)]
            age = index % 96-offset
            deviation = 0.
            if enabled and 0 <= age < 2*width:
                direction = 1 if strength < 0 else -1
                deviation = direction*.016*(1-abs(age-width)/width)
            step = strength+deviation-previous_deviation+rng.uniform(-noise, noise)
            previous_deviation = deviation
        close = price*exp(step)
        radius = (abs(rng.gauss(0., 1))+0.1)*noise/2
        volume = 20 + abs(step)*4000 + rng.uniform(0., 10)
        bars.append(inputs.Candle(instrument, v2.iso(opening), v2.iso(closing), v2.iso(received), price,
                                  max(price, close)*exp(radius), min(price, close)*exp(-radius), close, volume))
        if index % 96 == 95:
            values = dict(oi_change=rng.gauss(0., .001)+pulse, funding_rate=strength*.3 + rng.gauss(0., .00002),
                          macro_surprise=macro, signed_flow=step*volume,
                          external_market_return=macro*.006+rng.gauss(0., .001))
            context.extend(inputs.Observation(instrument, key, value, v2.iso(closing), v2.iso(received))
                           for key, value in values.items())
        price = close
    return inputs.Series(instrument, bars), context


def _cohorts(series, peer, observations, world):
    cutoff = v2.iso(max(series.received))
    origins = {}
    for day in range(25, FOLDS[-1]+TEST_DAYS):
        issued = v2.iso(series.start+timedelta(days=day, seconds=5))
        state = inputs.snapshot(series, issued, peer=peer, observations=observations)
        v2.require(state['status'] == 'READY', 'SYNTHETIC_ORIGIN_MISSING')
        state, history = ct.prepare(series, dict(state, synthetic_world=world))
        origins[day] = {name: dict(ct.outcome(series, state, name, cutoff, history), snapshot=state,
                                   reference=state['reference']) for name in v2.HORIZONS}
    return origins


def _fit(train, validation):
    v2.require(len(train) >= ct.MIN_TRAIN and len(validation) >= 4, 'INSUFFICIENT_PURGED_COHORT')
    losses = {}
    for blend in legacy.CONFIG['blend_candidates']:
        loss = legacy._score(train, validation, blend)
        losses[str(blend)] = legacy._loss(loss)
    blend = min(legacy.CONFIG['blend_candidates'], key=lambda value: losses[str(value)])
    sensitivity = {}
    for policy in ct.THRESHOLDS:
        values = [(r['events'][policy[0]]['event'], r['events'][ct.COMMON_POLICY[0]]['event']) for r in validation]
        observed = [(a, b) for a, b in values if type(a) is bool and type(b) is bool]
        sensitivity[policy[0]] = dict(paired=len(observed), disagreements=sum(a != b for a, b in observed),
                                      exclusions=len(values)-len(observed))
    return blend, losses, sensitivity


def _cohort_proof(rows, stop):
    samples = [dict(issued_at=r['snapshot']['issued_at'], input_sha256=r['snapshot']['input_sha256'],
                    target_start=r['target_start'], target_end=r['target_end'],
                    truth_sha256=r['truth_sha256'], received_at=r['available_at']) for r in rows]
    last = max(r['received_at'] for r in samples)
    v2.require(v2.stamp(last) <= stop, 'PURGE_BOUNDARY_VIOLATION')
    return dict(n=len(rows), first_issued_at=samples[0]['issued_at'], cutoff=v2.iso(stop),
                latest_truth_received_at=last, sample_sha256=v2.digest(samples))


def _coverage(quantiles, observed):
    return quantiles['0.1'] <= observed <= quantiles['0.9']


def _mean(values):
    values = list(values)
    return fmean(values) if values else None


def _classification(events):
    tp = sum(p >= ALERT_PROBABILITY and y for p, y in events)
    fp = sum(p >= ALERT_PROBABILITY and not y for p, y in events)
    tn = sum(p < ALERT_PROBABILITY and not y for p, y in events)
    fn = sum(p < ALERT_PROBABILITY and y for p, y in events)
    ratio = lambda numerator, denominator: numerator/denominator if denominator else None
    groups = defaultdict(list)
    for prob, actual in events:
        groups[prob].append(actual)
    cumulative_true = cumulative_size = 0
    average_precision = 0.
    for _, tied in sorted(groups.items(), reverse=True):
        hits = sum(tied)
        cumulative_true += hits
        cumulative_size += len(tied)
        average_precision += hits*cumulative_true/cumulative_size
    bins = []
    for i in range(5):
        group = [(p, y) for p, y in events if min(int(p*5), 4) == i]
        bins.append(dict(lower=i/5, n=len(group), probability=_mean(p for p, _ in group),
                         observed=_mean(y for _, y in group)))
    return dict(n=len(events), positives=tp+fn, negatives=tn+fp, tp=tp, fp=fp, tn=tn, fn=fn,
                brier=_mean((p-y)**2 for p, y in events),
                log_loss=_mean(-log(max(1e-12, p if y else 1-p)) for p, y in events),
                precision=ratio(tp, tp+fp), recall=ratio(tp, tp+fn), false_positive_rate=ratio(fp, fp+tn),
                false_negative_rate=ratio(fn, tp+fn), pr_auc_average_precision=ratio(average_precision, tp+fn),
                calibration=bins)


def _task_pairs(rows, task):
    field = ct.TASKS[task]
    return [(v, s, v['prediction'].get('tasks', {}).get(task, {}).get('probability'))
            for v, s in rows if type(s['event'][field]) is bool]


def _task_metrics(rows, task):
    eligible = _task_pairs(rows, task)
    usable = [(p, s['event'][ct.TASKS[task]]) for _, s, p in eligible if p is not None]
    gaps = Counter(s['event']['onset_state'] for _, s in rows)
    return dict(_classification(usable), eligible_truth=len(eligible), unsupported=len(eligible)-len(usable),
                eligible_negatives=sum(s['event'][ct.TASKS[task]] is False for _, s, _ in eligible),
                ineligible_truth=len(rows)-len(eligible), onset_truth_states=dict(gaps))


def metrics(rows):
    computed = [(a['prediction'], b) for a, b in rows if a['prediction']['status'] == 'RESEARCH_READY']
    tasks = {task: _task_metrics(rows, task) for task in ct.TASKS}
    leads = [b['lead_minutes'] for _, b, p in _task_pairs(rows, 'onset') if b['lead_minutes'] is not None
             and p is not None and p >= ALERT_PROBABILITY]
    observed = {'LONG_MAE': ('low', -1), 'SHORT_MAE': ('high', 1),
                'LONG_MFE': ('high', 1), 'SHORT_MFE': ('low', -1)}
    coverage = {key: {quantile: _mean(max(0., b[field]*sign) <= p['mae_mfe'][key][quantile] for p, b in computed)
                      for quantile in ('0.8', '0.9')} for key, (field, sign) in observed.items()}
    return dict(issued=len(rows), endpoint_scored=len(computed), event_tasks=tasks,
                pre_onset_true_positive_lead_minutes=dict(n=len(leads), median=median(leads) if leads else None),
                direction_brier=_mean(sum((pred-(cls == b['direction']))**2 for cls, pred in p['direction'].items())
                                      for p, b in computed),
                direction_log_loss=_mean(-log(max(1e-12, p['direction'][b['direction']])) for p, b in computed),
                first_touch_brier=_mean(sum((pred-(cls == b['first_touch']))**2 for cls, pred in p['first_touch'].items())
                                        for p, b in computed),
                direction_calibration={cls: _classification([(p['direction'][cls], b['direction'] == cls)
                                                             for p, b in computed])['calibration']
                                       for cls in legacy.CLASSES},
                interval_80_coverage=_mean(_coverage(p['return_quantiles'], b['endpoint']) for p, b in computed),
                mae_mfe_coverage=coverage, return_pinball=_mean(b['return_pinball'] for _, b in computed))


def walk_forward(series, peer, observations, evidence, model_pin, world, rows):
    by_day = _cohorts(series, peer, observations, world)
    examples, folds = {}, []
    for fold in FOLDS:
        start = series.start+timedelta(days=fold)
        validation_start = start-timedelta(days=36)
        for horizon in v2.HORIZONS:
            grid = [row[horizon] for row in by_day.values()]
            train_limit, cal_limit = validation_start-EMBARGO, start-EMBARGO
            train = [r for r in grid if v2.stamp(r['available_at']) <= train_limit]
            cal = [r for r in grid if validation_start <= v2.stamp(r['snapshot']['issued_at'])
                   and v2.stamp(r['available_at']) <= cal_limit]
            blend, blend_loss, sensitivity = _fit(train, cal)
            proof = dict(fold=fold, world=world, horizon=horizon, training=_cohort_proof(train, train_limit),
                         validation=_cohort_proof(cal, cal_limit), embargo_hours=24,
                         blend=blend, blend_validation_loss=blend_loss, threshold_sensitivity_only=sensitivity,
                         event_definition=ct.events.LABEL_ID, alert_probability=ALERT_PROBABILITY)
            folds.append(proof)
            profiles = {model: ct.fit_profile(train, model) for model in COMPARATORS}
            fits = {model: dict(proof, feature_scales=profile[1], profile_sha256=v2.digest(profile))
                    for model, profile in profiles.items()}
            for day in range(fold, fold+TEST_DAYS):
                sample = by_day[day][horizon]
                state = sample['snapshot']
                vintages = []
                for model, profile in profiles.items():
                    prediction = ct.predict(train, state, horizon, model, blend, profile, ct.COMMON_POLICY)
                    vintage = ct.issue(state, horizon, model, ct.COMMON_POLICY, fits[model], prediction, model_pin)
                    evidence.publish(vintage)
                    vintages.append(vintage)
                    if horizon == '24H' and model == 'M2' and prediction['status'] == 'RESEARCH_READY':
                        examples[model] = vintage
                scores = evidence.score_group(vintages, series, sample['available_at'])
                for vintage, score in zip(vintages, scores, strict=True):
                    rows[horizon, vintage['model']].append((vintage, score))
    return folds, examples


def _row_key(vintage):
    state = vintage['snapshot']
    return state['synthetic_world'], state['issued_at']


def _matrix(rows):
    report = {}
    for horizon in v2.HORIZONS:
        report[horizon] = {}
        common = {task: set.intersection(*({_row_key(v) for v, _, p in _task_pairs(rows[horizon, model], task)
                                           if p is not None} for model in COMPARATORS)) for task in ct.TASKS}
        for model in COMPARATORS:
            data = rows[horizon, model]
            report[horizon][model] = dict(
                own=metrics(data),
                common={task: _task_metrics([(v, s) for v, s in data if _row_key(v) in common[task]], task)
                        for task in ct.TASKS},
                regime={sign: metrics([(v, s) for v, s in data if v['snapshot']['anchor'] == sign])
                        for sign in ct.ANCHOR},
                world={world: {task: _task_metrics([(v, s) for v, s in data if _row_key(v)[0] == world], task)
                               for task in ct.TASKS} for world in WORLDS})
    return report


def _negative_audit(rows):
    return {model: [
        dict(world=v['snapshot']['synthetic_world'], issued_at=v['snapshot']['issued_at'], anchor=v['snapshot']['anchor'],
             probability=p, disposition='ABSTAIN' if p is None else 'FP' if p >= ALERT_PROBABILITY else 'TN',
             reason=v['prediction'].get('tasks', {}).get('onset', {}).get('reason') or v['prediction'].get('reason'),
             vintage_sha256=v['vintage_sha256'], score_sha256=s['score_sha256'])
        for v, s, p in _task_pairs(rows['24H', model], 'onset') if s['event']['event'] is False
    ] for model in COMPARATORS}


def run(destination):
    from .countertrend_handoff import projection
    from .adapter import SyntheticScenario
    from ..regime.countertrend_real import qualify

    destination.mkdir()
    model_pin = v2.digest([ct.model_sha256(), hashlib.sha256(Path(__file__).read_bytes()).hexdigest()])
    report = dict(schema='COUNTERTREND_STUDY_V2', source_grade=inputs.GRADE, model_sha256=model_pin,
                  markets={}, compatibility={}, event_definition=ct.events.LABEL_ID,
                  alert_probability=ALERT_PROBABILITY, worlds=WORLDS, real_qualification=qualify(None), **ct.SAFETY)
    all_rows = {symbol: defaultdict(list) for symbol in v2.INSTRUMENTS}
    fits = {symbol: [] for symbol in v2.INSTRUMENTS}
    receipts = {symbol: {} for symbol in v2.INSTRUMENTS}
    with Evidence(destination/'research.sqlite') as evidence:
        for world in WORLDS:
            universe = {symbol: synthetic(symbol, world=world) for symbol in v2.INSTRUMENTS}
            for symbol, (series, context) in universe.items():
                other = next(s for key, (s, _) in universe.items() if key != symbol)
                print(f'SYNTHETIC_START {symbol} {world}', flush=True)
                fold_records, example = walk_forward(series, other, context, evidence, model_pin, world, all_rows[symbol])
                fits[symbol].extend(fold_records)
                receipts[symbol][world] = dict(source_sha256=v2.digest(series.receipts),
                                               context_sha256=v2.digest([vars(row) for row in context]),
                                               initial_time=BEGIN, source_bars=len(series.candles))
                if world == 'IRREGULAR':
                    inventory = SyntheticScenario('SHORT', '1850') if symbol.startswith('ETH-') else None
                    report['compatibility'][symbol] = projection(example['M2'], inventory=inventory,
                                                                  lower_offset=.02, upper_offset=.02)
                print(f'SYNTHETIC_WALK_FORWARD_DONE {symbol} {world}', flush=True)
        for symbol, rows in all_rows.items():
            report['markets'][symbol] = dict(fits=fits[symbol], sources=receipts[symbol], horizons=_matrix(rows),
                                             negative_audit_24h=_negative_audit(rows),
                                             sample_scope='Disjoint support for estimates; daily held-out targets may overlap.')
        report['sqlite_integrity_check'] = evidence.db.execute('PRAGMA integrity_check').fetchone()[0]
        report['vintages'] = evidence.db.execute('SELECT count(*) FROM vintages').fetchone()[0]
        report['scores'] = evidence.db.execute('SELECT count(*) FROM scores').fetchone()[0]
    (destination/'study.json').write_text(v2.encode(report)+'\n', encoding='utf-8')
    print(f"SYNTHETIC_ONLY vintages={report['vintages']} scores={report['scores']} "
          f"sqlite={report['sqlite_integrity_check']} REAL_ABSTAIN WAIT DENY PROHIBITED", flush=True)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    run(parser.parse_args().output)
