"""Isolated synthetic Step04 experiments and sealed WIN01 archive evaluation."""
from datetime import timedelta
from math import exp, pi, sin
from random import Random

from . import step04_adapter as frozen
from ..forecast import path_research as paths
from ..forecast import step05_offline as v2


SCENARIOS = ('UPTREND', 'DOWNTREND', 'RANGE', 'HIGH_VOL', 'INVALID')
SYNTHETIC_AS_OF = '2026-11-26T12:00:30Z'
COUNT = 12000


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


def synthetic_regime(bars, cutoff):
    try:
        visible = paths.visible_series(bars, cutoff)
        reference = paths.reference_snapshot(visible, len(visible)-1, cutoff)
        v2.require(len(visible) >= frozen.WINDOW, 'STEP04_INSUFFICIENT_WINDOW')
        window = visible[-frozen.WINDOW:]
        rows = [dict(event_time=row.close_at, system_received_at=row.received_at,
                     close_at=row.close_at, open=row.open, close=row.close, volume=row.volume)
                for row in window]
        model = frozen._features(rows, '1H', v2.iso(cutoff), frozen.w3.research_config())
    except ValueError as exc:
        return dict(scope='SYNTHETIC', status='BLOCKED', reason=str(exc), as_of=v2.iso(cutoff)), []
    flow = sum(bar.signed_volume for bar in window[-24:]) / sum(bar.volume for bar in window[-24:])
    model['flow'] = dict(source='SYNTHETIC_SIGNED_VOLUME', imbalance=flow)
    return dict(scope='SYNTHETIC', status='READY', as_of=v2.iso(cutoff),
                input_sha256=v2.digest([bar.receipt_sha256 for bar in visible]),
                feature_sha256=v2.digest(model), drift=reference['drift'],
                volatility=reference['volatility'], flow_imbalance=flow, math=model), visible
