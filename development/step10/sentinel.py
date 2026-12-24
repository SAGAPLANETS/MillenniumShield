"""Step10-A: deterministic offline S1 alert evidence engine (NOT a live notifier).

Source/receipt boundaries:
- Accept synthetic BTC/ETH TRADE and MARK observations separately; NEVER access network.
- No trusted real-time market statement, no active trade, no real message delivery.
- 120-second fast-track BLIND on unavailable, delayed, or stale observations.
- Threshold and boundary events are synthetic evidence only, NOT actionable signals.
- A checkpoint is untrusted local state, not proof of transmission/receipt.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from typing import Any

INSTRUMENTS = frozenset({'BTC-USDT-SWAP', 'ETH-USDT-SWAP'})
CHANNELS = frozenset({'TRADE', 'MARK'})
WINDOWS = (15, 30, 60, 120)
THRESHOLD = Decimal('0.02')
FAST_TTL = timedelta(seconds=120)
RETAIN = timedelta(minutes=123)


def _at(value: str) -> datetime:
    if type(value) is not str:
        raise ValueError('UTC_TIMESTAMP_REQUIRED')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ValueError('INVALID_TIMESTAMP') from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError('UTC_TIMESTAMP_REQUIRED')
    return parsed.astimezone(timezone.utc)


def _utc(value: datetime) -> str:
    return value.isoformat(timespec='seconds').replace('+00:00', 'Z')


def _positive_decimal(value: Any) -> Decimal:
    if isinstance(value, (bool, float)):
        raise ValueError('UNSAFE_PRICE_TYPE')
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError('INVALID_PRICE') from exc
    if not number.is_finite() or number <= 0:
        raise ValueError('INVALID_PRICE')
    return number


@dataclass(frozen=True)
class Observation:
    instrument: str
    channel: str
    price: str
    event_at: str
    received_at: str
    source_event_id: str
    source_grade: str = 'SYNTHETIC_REPLAY'


class OfflineSentinel:
    """Fail-closed synthetic event engine; no I/O; checkpoint does not authenticate deliveries."""

    def __init__(self, *, bounds: dict[str, tuple[str, str]] | None = None):
        self.bounds: dict[str, tuple[Decimal, Decimal]] = {}
        for symbol, limit in (bounds or {}).items():
            if symbol not in INSTRUMENTS or not isinstance(limit, (tuple, list)) or len(limit) != 2:
                raise ValueError('INVALID_BOUNDARY_SPEC')
            lower, upper = map(_positive_decimal, limit)
            if lower >= upper:
                raise ValueError('INVALID_BOUNDARY_RANGE')
            self.bounds[symbol] = lower, upper
        self.samples: dict[tuple[str, str], list[dict]] = {}
        self.seen: dict[str, tuple] = {}
        self.active: set[str] = set()
        self.sequence: int = 0
        self.outbox: list[dict] = []

    def _state(self, key: tuple[str, str], now: datetime) -> str:
        data = self.samples.get(key) or []
        if not data:
            return 'BLIND'
        last = data[-1]
        received_age = now - _at(last['received_at'])
        event_age = now - _at(last['event_at'])
        if not (timedelta(0) <= received_age <= FAST_TTL and timedelta(0) <= event_age <= FAST_TTL):
            return 'BLIND'
        return 'SYNTHETIC_FRESH_NOT_LIVE'

    def health(self, *, now: str) -> dict[str, dict[str, str]]:
        at = _at(now)
        return {f'{symbol}:{channel}': {'state': self._state((symbol, channel), at),
                                       'real_source_validated': 'NO'}
                for symbol in sorted(INSTRUMENTS) for channel in sorted(CHANNELS)}

    def _emit(self, *, key: str, event_at: datetime, received_at: datetime, decision_at: datetime,
              source_id: str, detail: dict) -> dict:
        self.sequence += 1
        identity = f'STEP10A|{key}|{self.sequence}|{_utc(event_at)}|{source_id}'
        event_id = hashlib.sha256(identity.encode('utf-8')).hexdigest()
        event = dict(event_id=event_id, condition_key=key, **detail,
                     source_event_at=_utc(event_at), source_received_at=_utc(received_at),
                     detected_at=_utc(decision_at), grade='SYNTHETIC_ONLY_NOT_ACTIONABLE',
                     delivery='DELIVERY_UNVERIFIED', send_at=None, device_received_at=None,
                     trading_permission='DENY')
        self.outbox.append(event)
        return event

    def ingest(self, observation: Observation, *, decision_at: str) -> list[dict]:
        if not isinstance(observation, Observation):
            raise TypeError('OBSERVATION_REQUIRED')
        if observation.instrument not in INSTRUMENTS or observation.channel not in CHANNELS:
            raise ValueError('UNKNOWN_INSTRUMENT_OR_CHANNEL')
        if observation.source_grade != 'SYNTHETIC_REPLAY':
            raise ValueError('REAL_SOURCE_NOT_ADMITTED')
        if type(observation.source_event_id) is not str or not observation.source_event_id.strip():
            raise ValueError('SOURCE_EVENT_ID_REQUIRED')
        price = _positive_decimal(observation.price)
        event_at, received_at, now = map(_at, (observation.event_at, observation.received_at, decision_at))
        if not (event_at <= received_at <= now):
            raise ValueError('PIT_ORDER_VIOLATION')
        key = (observation.instrument, observation.channel)
        unique = f'{key[0]}|{key[1]}|{observation.source_event_id}'
        fingerprint = (str(price), _utc(event_at), _utc(received_at))
        if unique in self.seen:
            if self.seen[unique] != fingerprint:
                raise ValueError('CONFLICTING_SOURCE_EVENT_ID')
            return []
        series = self.samples.setdefault(key, [])
        if series and (event_at <= _at(series[-1]['event_at']) or
                       received_at < _at(series[-1]['received_at'])):
            raise ValueError('OUT_OF_ORDER_SAMPLE')
        row = dict(price=str(price), event_at=_utc(event_at), received_at=_utc(received_at),
                   source_id=observation.source_event_id)
        series.append(row)
        self.seen[unique] = fingerprint
        # Last 123 minutes; keep 2+ minutes beyond longest window for anchor selection.
        cutoff = event_at - RETAIN
        self.samples[key] = [s for s in series if _at(s['event_at']) >= cutoff]
        if self._state(key, now) == 'BLIND':
            return []

        conditions: dict[str, dict] = {}
        bounds = self.bounds.get(observation.instrument)
        if bounds:
            low, high = bounds
            kind = 'BELOW' if price < low else 'ABOVE' if price > high else None
            if kind:
                condition = f'{key[0]}:{key[1]}:BOUNDARY:{kind}'
                conditions[condition] = dict(instrument=key[0], channel=key[1],
                                              kind='BOUNDARY', direction=kind,
                                              price=str(price), lower=str(low), upper=str(high))
        for minutes in WINDOWS:
            anchor_time = event_at - timedelta(minutes=minutes)
            before = [s for s in self.samples[key] if _at(s['event_at']) <= anchor_time]
            if not before:
                continue
            anchor = before[-1]
            if anchor_time - _at(anchor['event_at']) > FAST_TTL:
                continue
            relevant = [s for s in self.samples[key] if _at(s['event_at']) >= _at(anchor['event_at'])]
            # One missing >120s segment means the window has no continuous source evidence.
            if any(_at(b['event_at']) - _at(a['event_at']) > FAST_TTL
                   for a, b in zip(relevant, relevant[1:])):
                continue
            base = _positive_decimal(anchor['price'])
            move = (price - base) / base
            if abs(move) >= THRESHOLD:
                direction = 'UP' if move > 0 else 'DOWN'
                condition = f'{key[0]}:{key[1]}:{minutes}m:{direction}'
                conditions[condition] = dict(instrument=key[0], channel=key[1],
                                              kind='TWO_PERCENT_MOVE', window_minutes=minutes,
                                              direction=direction, move_fraction=str(move),
                                              price=str(price), anchor_at=anchor['event_at'],
                                              anchor_price=str(base))
        prefix = f'{key[0]}:{key[1]}:'
        # Clear recovered or normalized conditions, rearm only on a new crossing.
        self.active.difference_update({s for s in self.active if s.startswith(prefix) and s not in conditions})
        emitted: list[dict] = []
        for condition, detail in sorted(conditions.items()):
            if condition not in self.active:
                self.active.add(condition)
                emitted.append(self._emit(key=condition, event_at=event_at,
                                          received_at=received_at, decision_at=now,
                                          source_id=observation.source_event_id, detail=detail))
        return emitted

    def checkpoint(self) -> dict:
        """Untrusted local replay state; explicitly cannot prove an alert was sent or delivered."""
        return dict(schema='STEP10A_SYNTHETIC_CHECKPOINT_V1',
                    bounds={k: [str(x), str(y)] for k, (x, y) in self.bounds.items()},
                    samples={f'{a}:{b}': list(v) for (a, b), v in self.samples.items()},
                    seen={k: list(v) for k, v in self.seen.items()},
                    active=sorted(self.active), sequence=self.sequence,
                    outbox=[dict(e) for e in self.outbox],
                    external_receipt_validated=False,
                    checkpoint_trust='UNVERIFIED_LOCAL_DATA')

    @classmethod
    def restore(cls, state: dict) -> 'OfflineSentinel':
        if type(state) is not dict or state.get('schema') != 'STEP10A_SYNTHETIC_CHECKPOINT_V1':
            raise ValueError('UNKNOWN_CHECKPOINT_SCHEMA')
        if state.get('external_receipt_validated') is not False or state.get('checkpoint_trust') != 'UNVERIFIED_LOCAL_DATA':
            raise ValueError('UNTRUSTED_RECEIPT_CLAIM')
        instance = cls(bounds=state['bounds'])
        if type(state['sequence']) is not int or state['sequence'] < 0:
            raise ValueError('INVALID_CHECKPOINT_SEQUENCE')
        # Checkpoint is untrusted; validate shape and reject fabricated delivery receipts.
        outbox = state['outbox']
        if not isinstance(outbox, list) or len(outbox) > state['sequence']:
            raise ValueError('INVALID_OUTBOX')
        for item in outbox:
            if (type(item) is not dict or item.get('delivery') != 'DELIVERY_UNVERIFIED'
                    or item.get('send_at') is not None or item.get('device_received_at') is not None
                    or item.get('trading_permission') != 'DENY'):
                raise ValueError('UNTRUSTED_RECEIPT_CLAIM')
        instance.sequence = state['sequence']
        instance.outbox = [dict(e) for e in outbox]
        instance.active = set(state['active'])
        instance.seen = {k: tuple(v) for k, v in state['seen'].items()}
        for packed, rows in state['samples'].items():
            sym, ch = packed.split(':', 1)
            if sym not in INSTRUMENTS or ch not in CHANNELS or not isinstance(rows, list):
                raise ValueError('INVALID_CHECKPOINT_SAMPLES')
            previous_at = None
            for item in rows:
                if type(item) is not dict or _positive_decimal(item['price']) <= 0:
                    raise ValueError('INVALID_CHECKPOINT_SAMPLES')
                timestamp = _at(item['event_at'])
                if previous_at is not None and timestamp <= previous_at:
                    raise ValueError('NONMONOTONIC_CHECKPOINT')
                previous_at = timestamp
                if _at(item['received_at']) < timestamp:
                    raise ValueError('PIT_ORDER_VIOLATION')
            instance.samples[(sym, ch)] = [dict(s) for s in rows]
        return instance


SAFETY = dict(PIT_VALID=0, REAL_ACCOUNT_VALIDATED='NO',
              PREDICTIVE_EDGE='INSUFFICIENT_EVIDENCE',
              FORMAL_TRADE_PERMISSION='DENY', AUTO_TRADE='PROHIBITED',
              REAL_MARKET_SOURCE='NOT_VALIDATED', DELIVERY='DELIVERY_UNVERIFIED')
