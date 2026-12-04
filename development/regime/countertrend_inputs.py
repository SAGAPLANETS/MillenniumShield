"""Point-in-time Step04 inputs for the isolated counter-trend study."""
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from math import exp, isfinite, log, sqrt
from statistics import fmean, median, pstdev
from types import MappingProxyType

from . import aegis_w3_regime as w3
from .step04_adapter import down_share
from ..forecast import step05_offline as v2


GRADE = 'SYNTHETIC_TEST_ONLY'
QUARTER = timedelta(minutes=15)
CADENCES = {'15m': 1, '1H': 4, '4H': 16, '1D': 96, '7D': 672, '20D': 1920}
CONTEXT = {'oi_change': timedelta(hours=1), 'funding_rate': timedelta(hours=8),
           'macro_surprise': timedelta(days=1), 'signed_flow': timedelta(hours=1),
           'external_market_return': timedelta(days=1)}
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Candle:
    instrument: str
    open_at: str
    close_at: str
    received_at: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    source_grade: str = GRADE

    def record(self):
        payload = asdict(self)
        return dict(payload, receipt_sha256=v2.digest(payload))


@dataclass(frozen=True)
class Observation:
    instrument: str
    name: str
    value: float
    observed_at: str
    received_at: str
    source_grade: str = GRADE


class Series:
    def __init__(self, instrument, candles):
        v2.require(instrument in v2.INSTRUMENTS, 'RESEARCH_INSTRUMENT_REQUIRED')
        self.instrument = instrument
        self.candles = tuple(candles)
        receipts, times, records = [], [], []
        previous = None
        for bar in self.candles:
            start, end, received = map(v2.stamp, (bar.open_at, bar.close_at, bar.received_at))
            v2.require(bar.instrument == instrument and bar.source_grade == GRADE, 'RESEARCH_SOURCE_REQUIRED')
            v2.require((start-EPOCH) % QUARTER == timedelta(0) and start + QUARTER == end <= received,
                       'INVALID_BAR_CLOCK')
            v2.require(previous is None or previous == start, 'BAR_GAP_OR_OVERLAP')
            o, h, lo, c = map(v2.positive, (bar.open, bar.high, bar.low, bar.close))
            v2.require(lo <= min(o, c) <= max(o, c) <= h, 'INVALID_OHLC')
            v2.positive(bar.volume)
            record = bar.record()
            pin = record['receipt_sha256']
            records.append(MappingProxyType(record))
            receipts.append(pin)
            times.append(received)
            previous = end
        self.records, self.receipts, self.received = tuple(records), tuple(receipts), tuple(times)
        self.start = v2.stamp(self.candles[0].open_at) if self.candles else None

    def boundary(self, time):
        return (time - self.start) // QUARTER

    def aggregate(self, stop, width, count, issue):
        begin = stop - width * count
        if begin < 0 or stop > len(self.candles) or max(self.received[begin:stop], default=issue) > issue:
            return []
        result = []
        for i in range(begin, stop, width):
            group = self.candles[i:i+width]
            result.append(dict(open=group[0].open, close=group[-1].close,
                               high=max(b.high for b in group), low=min(b.low for b in group),
                               volume=sum(b.volume for b in group)))
        return result


def _technical(rows, width):
    prices = [row['close'] for row in rows]
    volumes = [row['volume'] for row in rows]
    levels = [log(price) for price in prices]
    changes = [b-a for a, b in zip(levels, levels[1:])]
    drift = fmean(changes[-7:])
    noise = pstdev(changes[-7:])
    # Direction describes a trailing trend at one cadence only.
    strength = drift / max(noise, 0.0001) * sqrt(min(7, len(changes)))
    direction = 'UP' if strength > 0.75 else 'DOWN' if strength < -0.75 else 'RANGE'
    now = dict(direction=direction, momentum=levels[-1]-levels[max(0, len(levels)-8)],
               drift_to_noise=strength, volatility=noise)
    if len(prices) < 24:
        return now
    center = w3.vwma(prices, volumes, 12)['price']
    cfg = w3.research_config()
    mean, p = levels[0], cfg.kalman_initial_p
    residuals, upper, lower = [], 0.0, 0.0
    for level in levels[1:]:
        kalman = w3.kalman_step(level, mean, p, cfg.kalman_q, cfg.kalman_r)
        mean, p = kalman['mean_log'], kalman['p']
        residuals.append(level-mean)
        shock = w3.cusum_step(kalman['innovation_z'], upper, lower, cfg.cusum_k, cfg.cusum_h)
        upper, lower = shock['next_upper'], shock['next_lower']
    ou = w3.ou_fit(residuals, min_pairs=16, dt_hours=width/4,
                   variance_floor=cfg.variance_floor, phi_margin=cfg.phi_margin)
    vr = w3.variance_ratio(levels, cfg.vr_q, cfg.variance_floor)
    down = down_share(rows, 12)
    return dict(now, vwma_deviation=log(prices[-1]/center), kalman_residual=residuals[-1],
                variance_ratio=vr.get('vr'), ou_half_life_hours=ou.get('half_life_hours'),
                ou_status=ou['status'], down_share=down['volume']['value'],
                down_semivariance=down['semivariance']['value'], cusum=shock['upper']-shock['lower'],
                volatility_ratio=noise/max(pstdev(changes[:-7]), 0.0001),
                volume_ratio=volumes[-1]/median(volumes[:-1]),
                trailing_drawdown=1-prices[-1]/max(prices),
                trailing_rebound=prices[-1]/min(prices)-1)


def _observations(series, issue, observations):
    selected = {}
    for row in observations:
        if row.instrument != series.instrument or row.name not in CONTEXT or row.source_grade != GRADE:
            continue
        observed, received = v2.stamp(row.observed_at), v2.stamp(row.received_at)
        v2.require(observed <= received and isfinite(row.value), 'INVALID_CONTEXT_RECEIPT')
        if received > issue or issue-observed > CONTEXT[row.name]:
            continue
        key = (observed, received)
        if row.name not in selected or key > selected[row.name][0]:
            selected[row.name] = (key, asdict(row))
        elif key == selected[row.name][0]:
            v2.require(asdict(row) == selected[row.name][1], 'CONFLICTING_CONTEXT_RECEIPT')
    return {name: dict(value[1], receipt_sha256=v2.digest(value[1])) for name, value in selected.items()}


def snapshot(series, issued_at, *, peer=None, observations=()):
    """Do not substitute older bars for late or absent required bars."""
    issue = v2.stamp(issued_at)
    result = dict(instrument=series.instrument, issued_at=v2.iso(issue), source_grade=GRADE)
    if series.start is None:
        return dict(result, status='ABSTAIN', reason='NO_BARS')
    stop = series.boundary(issue)
    if not 100 <= stop <= len(series.candles) or max(series.received[stop-100:stop]) > issue:
        return dict(result, status='ABSTAIN', reason='REFERENCE_WINDOW_LATE_OR_MISSING')
    clock = (issue-EPOCH) // QUARTER
    tracks, used = {}, {}
    for name, width in CADENCES.items():
        end, count = stop-clock % width, 4 if width >= 672 else 24
        aggregate = series.aggregate(end, width, count, issue)
        tracks[name] = (dict(status='READY', **_technical(aggregate, width)) if aggregate else
                        dict(status='UNAVAILABLE', reason='COVERAGE_OR_RECEIPT'))
        if aggregate:
            used[name] = v2.digest(series.receipts[end-width*count:end])
    hourly = series.aggregate(stop-clock % 4, 4, 24, issue)
    direction = tracks['1D'].get('direction')
    if not hourly or direction is None or any(tracks[name]['status'] != 'READY' for name in ('15m', '1H', '4H')):
        return dict(result, status='ABSTAIN', reason='REQUIRED_TRACK_UNAVAILABLE', tracks=tracks)
    last = series.candles[stop-1]
    returns = [log(b['close']/a['close']) for a, b in zip(hourly, hourly[1:])]
    reference = dict(price=last.close, drift=fmean(returns), volatility=pstdev(returns), closed_at=last.close_at,
                     received_at=last.received_at, receipt_sha256=series.receipts[stop-1])
    context = _observations(series, issue, observations)
    relative = None
    if peer is not None and peer.start is not None and peer.instrument != series.instrument:
        peer_stop = peer.boundary(issue)
        other = peer.aggregate(peer_stop, 4, 7, issue)
        local = series.aggregate(stop, 4, 7, issue)
        if local and other:
            value = log(local[-1]['close']/local[0]['close'])-log(other[-1]['close']/other[0]['close'])
            relative = dict(value=value, instrument=peer.instrument,
                            receipt_sha256=v2.digest(peer.receipts[peer_stop-28:peer_stop]))
    prior = series.candles[stop-17]
    used['recent_4H'] = v2.digest(series.receipts[stop-17:stop])
    return dict(result, status='READY', tracks=tracks, reference=reference,
                recent_4h_return=last.close/prior.close-1,
                anchor=direction, conflict=any({direction, tracks[k]['direction']} == {'UP', 'DOWN'}
                                               for k in ('15m', '1H', '4H')),
                context=context, context_missing=sorted(set(CONTEXT)-context.keys()), relative_strength=relative,
                source_windows=used,
                input_sha256=v2.digest(dict(bars=used, reference=reference['receipt_sha256'],
                                            context=context, relative_strength=relative)))
