"""Causal, synthetic-only empirical path forecasts over the Step05 V2 contract."""
from dataclasses import asdict, dataclass
from datetime import timedelta
from math import exp, log
from pathlib import Path
from statistics import fmean, pstdev

from . import step05_offline as v2


HOUR = timedelta(hours=1)
GRADE = 'SYNTHETIC_TEST_ONLY'
ASSET = 'ETH-USDT-SWAP'
CONFIG = dict(flat_return=0.001, barrier=0.005, levels=(0.1, 0.5, 0.9), blend_candidates=(0.0, 0.5, 1.0),
              lookback=24, min_cohort=5, split=(0.46, 0.73))
CLASSES = ('UP', 'DOWN', 'RANGE')
TOUCH = ('UP', 'DOWN', 'NONE', 'ORDER_UNRESOLVED')


@dataclass(frozen=True)
class Bar:
    open_at: str
    close_at: str
    received_at: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    signed_volume: float
    receipt_sha256: str
    instrument: str = ASSET
    source_grade: str = GRADE

    @classmethod
    def seal(cls, **body):
        body = dict(body, instrument=ASSET, source_grade=GRADE)
        return cls(**body, receipt_sha256=v2.digest(body))

    def clocks(self):
        return tuple(map(v2.stamp, (self.open_at, self.close_at, self.received_at)))

    def verify(self):
        payload = asdict(self)
        pin = payload.pop('receipt_sha256')
        opening, closing, received = self.clocks()
        v2.require(self.instrument == ASSET and self.source_grade == GRADE, 'SYNTHETIC_SOURCE_REQUIRED')
        v2.require(pin == v2.digest(payload), 'BAR_RECEIPT_DIGEST')
        v2.require(opening + HOUR == closing <= received, 'BAR_RECEIPT_CLOCK')
        o, h, lo, c = map(v2.positive, (self.open, self.high, self.low, self.close))
        v2.require(lo <= min(o, c) <= max(o, c) <= h
                   and abs(self.signed_volume) <= v2.positive(self.volume), 'BAR_OHLC_OR_VOLUME')


def visible_series(bars, decision):
    visible = []
    for bar in bars:
        opening, closing, received = bar.clocks()
        if closing <= decision and received <= decision:
            bar.verify()
            if visible:
                v2.require(visible[-1].clocks()[1] == opening, 'VISIBLE_BAR_GAP_OR_OVERLAP')
            visible.append(bar)
    return visible


def reference_snapshot(bars, index, issued):
    """Bind the model's exact TRADE close and each lookback receipt to issuance."""
    width = CONFIG['lookback']
    v2.require(width <= index + 1 <= len(bars), 'REFERENCE_LOOKBACK')
    window = bars[index + 1 - width:index + 1]
    next_hour = issued.replace(minute=0, second=0, microsecond=0)
    v2.require(window[-1].clocks()[1] == next_hour, 'REFERENCE_NOT_LATEST_CLOSED_HOUR')
    previous = None
    for bar in window:
        bar.verify()
        opening, closing, received = bar.clocks()
        v2.require(closing <= received <= issued, 'REFERENCE_RECEIPT_AFTER_ISSUANCE')
        v2.require(previous is None or opening == previous, 'REFERENCE_WINDOW_GAP')
        previous = closing
    returns = [log(right.close / left.close) for left, right in zip(window, window[1:])]
    return dict(price=window[-1].close, closed_at=window[-1].close_at,
                received_at=window[-1].received_at, receipt_sha256=window[-1].receipt_sha256,
                lookback_sha256=v2.digest([bar.receipt_sha256 for bar in window]),
                drift=fmean(returns), volatility=pstdev(returns))


def path_labels(reference, future, start, end, mature, barrier):
    forecast = dict(vintage_id='COHORT_LABEL', instrument=ASSET, mode=GRADE,
                    issued_at=reference['issued_at'], target_start=v2.iso(start), target_end=v2.iso(end),
                    reference_price=reference['price'], up_pct=barrier, down_pct=barrier)
    for bar in future:
        bar.verify()
    truth = v2.truth_payload(forecast, [asdict(bar) for bar in future], v2.iso(mature), GRADE)
    endpoint = truth['endpoint_return']
    up = any(bar.high >= reference['price'] * (1 + barrier) for bar in future)
    down = any(bar.low <= reference['price'] * (1 - barrier) for bar in future)
    return dict(endpoint=endpoint, low=truth['MAE_long_return'], high=truth['MFE_long_return'],
                first=truth['first_touch'], up=up, down=down, any=up or down, both=up and down,
                direction=('UP' if endpoint > CONFIG['flat_return'] else
                           'DOWN' if endpoint < -CONFIG['flat_return'] else 'RANGE'),
                truth_sha256=truth['truth_bars_sha256'],
                receipt_sha256=v2.digest([bar.receipt_sha256 for bar in future]))


def cohorts(bars, hours, barrier):
    """Non-overlapping targets and disjoint chronological fitting/evaluation segments."""
    a, b = (int(len(bars) * ratio) for ratio in CONFIG['split'])
    result = []
    for begin, stop in ((0, a), (a, b), (b, len(bars))):
        cutoff = bars[stop - 1].clocks()[2]
        group = []
        # A 25-hour minimum stride avoids taking only one UTC hour of day.
        for i in range(begin + CONFIG['lookback'] - 1, stop - hours - 1, max(25, hours + 2)):
            issued = bars[i].clocks()[1] + timedelta(seconds=30)
            reference = dict(reference_snapshot(bars, i, issued), issued_at=v2.iso(issued))
            start = bars[i].clocks()[1] + HOUR
            end = start + hours * HOUR
            future = bars[i+2:i+2+hours]
            mature = max(row.clocks()[2] for row in future)
            v2.require(mature <= cutoff, 'TRAINING_TRUTH_AFTER_FIT_CUTOFF')
            group.append(dict(reference=reference, target_start=v2.iso(start), target_end=v2.iso(end),
                              matured_at=v2.iso(mature), **path_labels(reference, future, start, end, mature, barrier)))
        v2.require(len(group) >= CONFIG['min_cohort'], 'INSUFFICIENT_DISJOINT_COHORT')
        result.append(group)
    for earlier, later in zip(result, result[1:]):
        v2.require(v2.stamp(earlier[-1]['matured_at']) < v2.stamp(later[0]['reference']['issued_at']),
                   'COHORT_EMBARGO')
    return result


def weights(samples, reference, blend):
    size = len(samples)
    spread = max(reference['volatility'], 0.0001)
    similarities = [exp(-min(60.0, (abs(s['reference']['drift'] - reference['drift'])
                                   + abs(s['reference']['volatility'] - reference['volatility'])) / spread))
                    for s in samples]
    normalizer = sum(similarities)
    return [(1 - blend) / size + blend * weight / normalizer for weight in similarities]


def _quantiles(samples, mass, key, transform=lambda value: value):
    ordered = sorted((transform(row[key]), weight) for row, weight in zip(samples, mass))
    quantiles = {}
    cumulative = 0.0
    cursor = iter(CONFIG['levels'])
    threshold = next(cursor, None)
    for value, weight in ordered:
        cumulative += weight
        while threshold is not None and cumulative >= threshold:
            quantiles[str(threshold)] = value
            threshold = next(cursor, None)
    return quantiles


def distribution(samples, reference, blend, *, include_support=False):
    mass = weights(samples, reference, blend)
    prob = lambda condition: min(1.0, sum(w for row, w in zip(samples, mass) if condition(row)))
    first = {label: prob(lambda row: row['first'] == label) for label in TOUCH}
    touches = {label: prob(lambda row: row[label]) for label in ('up', 'down', 'any', 'both')}
    directions = {label: prob(lambda row: row['direction'] == label) for label in CLASSES}
    total = sum(first.values())
    v2.require(abs(total - 1) < 1e-10 and abs(touches['any'] - (1 - first['NONE'])) < 1e-10
               and abs(touches['any'] - (touches['up'] + touches['down'] - touches['both'])) < 1e-10
               and first['UP'] <= touches['up'] + 1e-10 and first['DOWN'] <= touches['down'] + 1e-10
               and first['ORDER_UNRESOLVED'] <= touches['both'] + 1e-10, 'TOUCH_PARTITION_INCONSISTENT')
    returns = _quantiles(samples, mass, 'endpoint')
    result = dict(direction=directions, first_touch=first, any_touch=touches, return_quantiles=returns,
                  price_quantiles={k: reference['price'] * (1 + value) for k, value in returns.items()},
                  downside_quantiles=_quantiles(samples, mass, 'low', lambda value: max(0.0, -value)),
                  upside_quantiles=_quantiles(samples, mass, 'high', lambda value: max(0.0, value)))
    if include_support:
        support = {}
        for sample, weight in zip(samples, mass):
            price = reference['price']*(1+sample['endpoint'])
            support[price] = support.get(price, 0.0) + weight
        result['price_distribution'] = [
            dict(price=price, probability=weight) for price,weight in sorted(support.items())
        ]
    return result


def _score(samples, held_out, blend):
    scores, reliability = [], [dict(count=0, predicted_up=0.0, observed_up=0) for _ in range(5)]
    for truth in held_out:
        dist = distribution(samples, truth['reference'], blend)
        p = dist['direction']['UP']
        actual_up = int(truth['direction'] == 'UP')
        bucket = reliability[min(4, int(p * 5))]
        bucket['count'] += 1
        bucket['predicted_up'] += p
        bucket['observed_up'] += actual_up
        scores.append(dict(
            direction_brier=sum((dist['direction'][k] - (truth['direction'] == k)) ** 2 for k in CLASSES),
            first_touch_brier=sum((dist['first_touch'][k] - (truth['first'] == k)) ** 2 for k in TOUCH),
            any_touch_brier=fmean((dist['any_touch'][k] - truth[k]) ** 2 for k in dist['any_touch']),
            pinball=v2.pinball_score(dist['return_quantiles'], truth['endpoint']),
            interval_coverage=float(dist['return_quantiles']['0.1'] <= truth['endpoint']
                                    <= dist['return_quantiles']['0.9']),
        ))
    return dict(count=len(scores), **{key: fmean(v[key] for v in scores) for key in scores[0]},
                reliability=[dict(count=r['count'], mean_predicted_up=r['predicted_up']/r['count'],
                                  observed_up_rate=r['observed_up']/r['count'])
                             for r in reliability if r['count']])


def _loss(report):
    return report['direction_brier'] + report['first_touch_brier'] + report['any_touch_brier']


def issue(ledger, bars, issued, regime, input_sha256):
    """Return both full vintage cohorts; seal their V2 projections in the existing ledger."""
    v2.require(regime['scope'] == 'SYNTHETIC' and regime['status'] == 'READY'
               and regime['input_sha256'] == input_sha256 and regime['as_of'] == v2.iso(issued),
               'STEP04_INPUT_BINDING')
    reference = reference_snapshot(bars, len(bars)-1, issued)
    current = dict(reference, drift=regime['drift'], volatility=regime['volatility'])
    start = v2.stamp(reference['closed_at']) + HOUR
    # Fix the label before all splits. A final observation cannot change the
    # barriers used to evaluate earlier held-out predictions.
    barrier = CONFIG['barrier']
    model_hash = v2.digest([Path(__file__).read_bytes().hex(), Path(v2.__file__).read_bytes().hex()])
    cfg_hash = v2.digest(dict(CONFIG, barrier=barrier))
    by_branch = {'A': [], 'B': []}
    all_samples = {}
    for name, duration in v2.HORIZONS.items():
        train, cal, oos = cohorts(bars, duration // HOUR, barrier)
        all_samples[name] = dict(training=train, calibration=cal, holdout=oos)
        cal_scores = [(x, _score(train, cal, x)) for x in CONFIG['blend_candidates']]
        chosen, _ = min(cal_scores, key=lambda record: _loss(record[1]))
        cohort_sha = {k: v2.digest(rows) for k, rows in all_samples[name].items()}
        cal_hash = v2.digest(dict(calibration=cohort_sha['calibration'], scores=cal_scores))
        for branch, blend in (('A', 0.0), ('B', chosen)):
            dist = distribution(train, current, blend, include_support=True)
            spec = dict(instrument=ASSET, horizon=name, issued_at=v2.iso(issued), target_start=v2.iso(start),
                        target_end=v2.iso(start+duration), reference_price=reference['price'], reference_price_basis='TRADE',
                        model_version='SYNTHETIC_PATH_'+branch, up_pct=barrier, down_pct=barrier,
                        feature_asof=reference['closed_at'], source_received_at=reference['received_at'],
                        source_receipt_sha256=reference['receipt_sha256'], model_sha256=model_hash,
                        feature_sha256=regime['feature_sha256'], config_sha256=cfg_hash,
                        calibration_receipt_sha256=cal_hash, upstream_gate='READY', source_grade=GRADE,
                        calibration_status=GRADE, mode=GRADE, probabilities={'up_first':dist['first_touch']['UP']},
                        return_quantiles=dist['return_quantiles'], mae_quantiles=dist['downside_quantiles'])
            v2_id = ledger.issue(spec)
            payload = dict(scope='SYNTHETIC', branch=branch, horizon=name, v2=ledger.forecast(v2_id),
                           distribution=dist, blend=blend, config_sha256=cfg_hash, model_sha256=model_hash,
                           as_of=v2.iso(issued), input_sha256=input_sha256, regime_sha256=v2.digest(regime),
                           reference=reference, cohort_sha256=cohort_sha, calibration_sha256=cal_hash,
                           calibration_scores=cal_scores, oos=_score(train, oos, blend))
            by_branch[branch].append(dict(payload, vintage_sha256=v2.digest(payload)))
    return by_branch, all_samples
