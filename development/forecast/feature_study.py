"""Causal Step04 feature comparison for the synthetic Step05 path model."""

from functools import lru_cache
from math import exp
from pathlib import Path
from statistics import fmean, pstdev, stdev

from . import path_research as paths, step05_offline as v2
from ..regime import research_inputs


FAMILIES = research_inputs.FEATURE_FAMILIES
BASE = 'DRIFT_VOLATILITY_BASELINE'
POLICY = dict(bandwidths=(0.25, 1.0, 4.0), missing_distance=1.0, max_distance=4.0,
              scale_floor=1e-12, distance='MEAN_OF_EQUAL_WEIGHT_FAMILY_DISTANCES')
METRICS = ('direction_brier', 'first_touch_brier', 'any_touch_brier', 'pinball', 'interval_coverage')


def _values(reference, snapshots):
    observed = snapshots[reference['receipt_sha256']]['families']
    return dict({family: observed[family]['values'] for family in FAMILIES},
                **{BASE: [reference['drift'], reference['volatility']]})


def _fit_profile(training_vectors):
    profile = {}
    for family in (BASE, *FAMILIES):
        columns = []
        width = max(len(row[family]) for row in training_vectors)
        for index in range(width):
            values = [row[family][index] for row in training_vectors if len(row[family]) > index
                      and row[family][index] is not None]
            if len(values) < 2:
                continue
            if family == 'REGIME_CLASSIFICATION_R1_R4':
                if len(set(values)) > 1:
                    columns.append(dict(index=index, kind='CATEGORICAL', observed=len(values)))
            else:
                scale = pstdev(values)
                if scale > POLICY['scale_floor']:
                    columns.append(dict(index=index, kind='SCALED_ABSOLUTE', scale=scale, observed=len(values)))
        if columns:
            profile[family] = columns
    return profile


def _separation(a, b, columns):
    deltas = []
    for column in columns:
        index = column['index']
        x = a[index] if index < len(a) else None
        y = b[index] if index < len(b) else None
        if x is None or y is None:
            delta = POLICY['missing_distance']
        elif column['kind'] == 'CATEGORICAL':
            delta = float(x != y)
        else:
            delta = min(POLICY['max_distance'], abs(x-y)/column['scale'])
        deltas.append(delta)
    return fmean(deltas)


def _matcher(training, snapshots):
    vectors = [_values(row['reference'], snapshots) for row in training]
    profile = _fit_profile(vectors)
    v2.require(bool(profile), 'FEATURE_DISTANCE_UNAVAILABLE')

    @lru_cache(maxsize=None)
    def distances(receipt, drift, volatility):
        now = _values(dict(receipt_sha256=receipt, drift=drift, volatility=volatility), snapshots)
        return {family: tuple(_separation(now[family], row[family], columns) for row in vectors)
                for family, columns in profile.items()}

    def mass(reference, bandwidth, omitted=None):
        vectors_by_family = distances(reference['receipt_sha256'], reference['drift'], reference['volatility'])
        selected = [dist for family, dist in vectors_by_family.items() if family != omitted]
        if not selected:
            return [1 / len(training)] * len(training)
        similarities = [exp(-fmean(values)/bandwidth) for values in zip(*selected)]
        total = sum(similarities)
        return [value/total for value in similarities]

    return mass, profile


def _paired(full, reduced):
    pairs = list(zip(full['rows'], reduced['rows'], strict=True))
    result = {}
    for key in METRICS:
        deltas = [a[key]-b[key] for a,b in pairs]
        result[key] = dict(mean_delta=fmean(deltas), descriptive_sd=stdev(deltas), count=len(deltas))
    return result


def run(ledger, bars, issued, regime, baseline, cohorts):
    """Issue C on the same cohorts and score a leave-one-family-out comparison."""
    current = dict(baseline['B'][0]['reference'], issued_at=v2.iso(issued))
    by_receipt = {bar.receipt_sha256: index for index, bar in enumerate(bars)}
    snapshots = {}

    def register(reference, *, current_model=None):
        pin = reference['receipt_sha256']
        if pin not in snapshots:
            frame = research_inputs.feature_snapshot(
                bars, by_receipt[pin], v2.stamp(reference['issued_at']), model=current_model)
            snapshots[pin] = dict(frame, feature_snapshot_sha256=v2.digest(frame))
        v2.require(snapshots[pin]['as_of'] == reference['issued_at'], 'FEATURE_ISSUANCE_MISMATCH')
        return snapshots[pin]

    now = register(current, current_model=regime['math'])
    model_files = (Path(__file__), Path(paths.__file__), Path(v2.__file__), Path(research_inputs.__file__),
                   Path(research_inputs.frozen.__file__), Path(research_inputs.frozen.w3.__file__))
    model_sha = v2.digest([p.read_bytes().hex() for p in model_files])
    config = dict(policy=POLICY, families=FAMILIES, path_config=paths.CONFIG)
    candidates = []
    results = {}
    for a, b in zip(baseline['A'], baseline['B'], strict=True):
        horizon = b['horizon']
        group = cohorts[horizon]
        train, cal, holdout = (group[k] for k in ('training', 'calibration', 'holdout'))
        pins = {name: [register(row['reference'])['feature_snapshot_sha256'] for row in rows]
                for name, rows in group.items()}
        mass, profile = _matcher(train, snapshots)

        def score(data, bandwidth, omitted=None, *, include_rows=False):
            return paths._score(train, data, 0, weight_at=lambda ref: mass(ref, bandwidth, omitted),
                                include_rows=include_rows)

        calibration = [(width, score(cal, width)) for width in POLICY['bandwidths']]
        width, _ = min(calibration, key=lambda pair: paths._loss(pair[1]))
        full = score(holdout, width, include_rows=True)
        ablation = {}
        for family in FAMILIES:
            reduced = score(holdout, width, family, include_rows=True) if family in profile else full
            available = {name: sum(any(value is not None for value in snapshots[row['reference']['receipt_sha256']]
                                       ['families'][family]['values']) for row in rows)
                         for name, rows in group.items()}
            ablation[family] = dict(
                role='C_DISTANCE' if family in profile else 'DIAGNOSTIC_ONLY',
                current_status=now['families'][family]['status'],
                current_available=any(x is not None for x in now['families'][family]['values']),
                available=available, full_minus_without=_paired(full, reduced),
                score_without={k: v for k, v in reduced.items() if k != 'rows'})

        current_dist = paths.distribution(train, current, 0, mass=mass(current, width), include_support=True)
        features_sha = {key: v2.digest(value) for key, value in pins.items()}
        calibration_sha = v2.digest(dict(training=features_sha['training'], calibration=features_sha['calibration'],
                                         profile=profile, scores=calibration))
        oos = {k: v for k,v in full.items() if k != 'rows'}
        candidate = paths.persist_vintage(
            ledger, issued, regime, b['reference'], horizon, 'C', current_dist, bandwidth=width,
            config_sha256=v2.digest(config), model_sha256=model_sha, cohort_sha256=b['cohort_sha256'],
            calibration_sha256=calibration_sha, calibration_scores=calibration, oos=oos,
            feature_snapshot_sha256=now['feature_snapshot_sha256'], cohort_feature_sha256=features_sha)
        candidates.append(candidate)
        results[horizon] = dict(candidate_vintage_sha256=candidate['vintage_sha256'], cohort_feature_sha256=features_sha,
                                same_cohorts_as_ab=b['cohort_sha256'], bandwidth=width, train_only_profile=profile,
                                oos_scores=dict(A=a['oos'], B=b['oos'], C=oos), ablation=ablation,
                                candidate_holdout_rows=full['rows'])
    return candidates, dict(scope='SYNTHETIC', config=config, model_sha256=model_sha, snapshots=snapshots,
                            current_snapshot_sha256=now['feature_snapshot_sha256'], horizons=results)
