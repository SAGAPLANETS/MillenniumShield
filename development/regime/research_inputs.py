"""Isolated synthetic Step04 experiments and sealed WIN01 archive evaluation."""
from datetime import timedelta
from math import exp, log, pi, sin
from random import Random

from . import step04_adapter as frozen
from ..forecast import path_research as paths
from ..forecast import step05_offline as v2


SCENARIOS = ('UPTREND', 'DOWNTREND', 'RANGE', 'HIGH_VOL', 'INVALID')
SYNTHETIC_AS_OF = '2026-11-26T12:00:30Z'
COUNT = 12000
FEATURE_FAMILIES = ('VWMA', 'CAUSAL_KALMAN', 'DRIFT_TO_NOISE', 'VARIANCE_RATIO',
                    'OU_AND_HALF_LIFE', 'DOWN_SHARE', 'CUSUM', 'REGIME_CLASSIFICATION_R1_R4')


def synthetic_history(scenario, cutoff, *, seed=7105):
    v2.require(scenario in SCENARIOS, 'UNKNOWN_SCENARIO')
    end = cutoff.replace(minute=0, second=0, microsecond=0)
    start = end - COUNT * paths.HOUR
    rng = Random(seed)
    drift = {'UPTREND': 0.00075, 'DOWNTREND': -0.00075}.get(scenario, 0.0)
    previous = 1800 * exp(-drift * COUNT)
    rows = []
    for i in range(COUNT):
        if scenario == 'HIGH_VOL':
            move = 0.025 * sin(2*pi*i/13) + rng.gauss(0, 0.016)
            spread = 0.008
        elif scenario in ('RANGE', 'INVALID'):
            move = 0.006 * (sin(2*pi*(i+1)/36) - sin(2*pi*i/36)) + rng.gauss(0, 0.00016)
            spread = 0.00035
        else:
            move = drift + 0.00012 * sin(2*pi*i/24) + rng.gauss(0, 0.00013)
            spread = 0.00025
        close = previous * exp(move)
        volume = 100 + rng.random() * 40 + abs(move) * 2500
        opening = start + i * paths.HOUR
        closing = opening + paths.HOUR
        rows.append(paths.Bar.seal(
            open_at=v2.iso(opening), close_at=v2.iso(closing),
            received_at=v2.iso(closing + timedelta(seconds=10)),
            open=previous, high=max(previous, close) * (1 + spread),
            low=min(previous, close) * (1 - spread), close=close, volume=volume,
            signed_volume=volume * max(-1.0, min(1.0, move / 0.002)),
        ))
        previous = close
    if scenario == 'INVALID':
        del rows[-3]
    return rows


def _hourly_features(window, cutoff):
    rows = [dict(event_time=row.close_at, system_received_at=row.received_at,
                 close_at=row.close_at, open=row.open, close=row.close, volume=row.volume)
            for row in window]
    return frozen._features(rows, '1H', v2.iso(cutoff), frozen.w3.research_config())


def feature_snapshot(bars, index, cutoff, *, model=None):
    """Recreate the same Step04 window at the historical issuance boundary."""
    window = bars[max(0, index+1-frozen.WINDOW):index+1]
    at = v2.iso(cutoff)
    v2.require(bool(window), 'FEATURE_WINDOW_EMPTY')
    # The caller supplies an already verified, contiguous synthetic tape. Its
    # availability at the later experiment cutoff does not prove past availability.
    v2.require(all(row.clocks()[1] <= row.clocks()[2] <= cutoff for row in window),
               'FEATURE_WINDOW_NOT_VISIBLE')
    base = dict(as_of=at, closed_at=window[-1].close_at,
                latest_received_at=max(row.received_at for row in window),
                reference_receipt_sha256=window[-1].receipt_sha256,
                source_sha256=v2.digest([row.receipt_sha256 for row in window]),
                window_bars=len(window))
    if len(window) < frozen.WINDOW:
        families = {name: dict(status='UNAVAILABLE', values=[], reason='STEP04_INSUFFICIENT_WINDOW')
                    for name in FEATURE_FAMILIES}
        return dict(base, families=families, model_feature_sha256=None)

    model = model if model is not None else _hourly_features(window, cutoff)
    f = model['features']
    volume, semi = (model['down_share'][key] for key in ('volume', 'semivariance'))
    vwma = f['vwma'].get('price')
    families = (
        (f['vwma']['status'], [log(window[-1].close / vwma) if vwma else None], f['vwma'].get('reason')),
        (f['kalman']['status'], [f['kalman'].get('innovation_z')], f['kalman'].get('reason')),
        (f['drift_noise']['status'], [f['drift_noise'].get('ratio')], f['drift_noise'].get('reason')),
        (f['vr']['status'], [f['vr'].get('vr')], f['vr'].get('reason')),
        (f['ou']['status'], [f['ou'].get('half_life_hours')], f['ou'].get('reason')),
        ('DESCRIPTIVE_ONLY' if volume['value'] is not None or semi['value'] is not None else 'UNAVAILABLE',
         [volume['value'], semi['value']], volume['reason'] or semi['reason']),
        ('DESCRIPTIVE_ONLY', [f['cusum']['upper'], f['cusum']['lower']], None),
        (model['classification']['status'], [model['classification']['code']], model['classification']['reason']),
    )
    return dict(base, model_feature_sha256=v2.digest(model),
                families={name: dict(status=status, values=values, reason=reason)
                          for name, (status, values, reason) in zip(FEATURE_FAMILIES, families, strict=True)})


def synthetic_regime(bars, cutoff, *, source_gate=None):
    if source_gate is not None and source_gate['status'] not in ('READY', 'DEGRADED'):
        return dict(scope='SYNTHETIC', status='BLOCKED', reason='STEP03_EVIDENCE_UNAVAILABLE',
                    as_of=v2.iso(cutoff), step03_sha256=v2.digest(source_gate)), []
    try:
        visible = paths.visible_series(bars, cutoff)
        reference = paths.reference_snapshot(visible, len(visible)-1, cutoff)
        v2.require(len(visible) >= frozen.WINDOW, 'STEP04_INSUFFICIENT_WINDOW')
        window = visible[-frozen.WINDOW:]
        model = _hourly_features(window, cutoff)
    except ValueError as exc:
        return dict(scope='SYNTHETIC', status='BLOCKED', reason=str(exc), as_of=v2.iso(cutoff)), []
    flow = sum(bar.signed_volume for bar in window[-24:]) / sum(bar.volume for bar in window[-24:])
    model['flow'] = dict(source='SYNTHETIC_SIGNED_VOLUME', imbalance=flow)
    if source_gate is not None:
        model['step03'] = dict(status=source_gate['status'], sha256=v2.digest(source_gate))
    return dict(scope='SYNTHETIC', status='READY', as_of=v2.iso(cutoff),
                input_sha256=v2.digest([bar.receipt_sha256 for bar in visible]),
                feature_sha256=v2.digest(model), drift=reference['drift'],
                volatility=reference['volatility'], flow_imbalance=flow, math=model), visible
