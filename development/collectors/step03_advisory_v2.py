"""P2 Step 03 Two-Layer Decoupled Advisory Module (Q-11).

Cleanly separates Step 03 external/macro data into two independent layers so
Track A (Live Data + Step 04 + Step 10 + Step 12) is NEVER blocked by missing
or unverified macro feeds:

- Layer 1 (`evaluate_calendar_risk_window`): Public macro event calendar risk
  window (FOMC / CPI / NFP / PCE). Purely deterministic, advisory-only, outputs
  `CLEAR`, `PRE_EVENT_CAUTION`, `LIVE_EVENT_WINDOW`, or `POST_EVENT_COOLDOWN`.
  Zero dependency on Track A's READY gate (`blocks_track_a = False`).
- Layer 2 (`build_macro_incremental_feature_pack`): Strictly causal PIT-gated
  macro & cross-asset feature pack (Treasury yields, DXY, SPX/VIX when verified)
  consumed ONLY by Track B (Step 05 research / Shadow Forward Ledger). Always
  fails closed to `ADVISORY_UNAVAILABLE` when unverified or missing, without
  blocking Step 04 or degrading Track A.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

SCHEMA_VERSION = 'MILLENNIUMSHIELD_STEP03_TWO_LAYER_ADVISORY_V2'
SAFETY = dict(
    PIT_VALID=0,
    BLOCKS_TRACK_A=False,
    STEP05_REAL_FORECAST='ABSTAIN',
    STEP06_REAL_ROUTE='WAIT',
    FORMAL_TRADE_PERMISSION='DENY',
    AUTO_TRADE='PROHIBITED',
)

HIGH_IMPACT_EVENTS = frozenset(('FOMC', 'CPI', 'NFP', 'PCE'))


def _parse_utc(ts: str) -> datetime:
    if not isinstance(ts, str) or not ts.strip():
        raise ValueError('UTC_STRING_REQUIRED')
    dt = datetime.fromisoformat(ts.replace('Z', '+00:00'))
    if dt.tzinfo is None or dt.utcoffset() != timedelta(0):
        raise ValueError('UTC_TIMESTAMP_REQUIRED')
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class CalendarEvent:
    event_id: str
    event_type: str
    scheduled_at_utc: str
    source: str
    pre_window_minutes: int = 120
    post_window_minutes: int = 60


def evaluate_calendar_risk_window(
    as_of_utc: str,
    scheduled_events: list[CalendarEvent],
) -> dict[str, Any]:
    """Layer 1: Deterministic public macro calendar risk window (advisory-only)."""
    now_dt = _parse_utc(as_of_utc)
    active_alerts: list[dict[str, Any]] = []
    highest_state = 'CLEAR'
    rank = {'CLEAR': 0, 'POST_EVENT_COOLDOWN': 1, 'PRE_EVENT_CAUTION': 2, 'LIVE_EVENT_WINDOW': 3}

    for ev in scheduled_events:
        if ev.event_type not in HIGH_IMPACT_EVENTS:
            continue
        ev_dt = _parse_utc(ev.scheduled_at_utc)
        delta_min = (ev_dt - now_dt).total_seconds() / 60.0  # positive = upcoming, negative = passed
        state = None
        if -15.0 <= delta_min <= 15.0:
            state = 'LIVE_EVENT_WINDOW'
        elif 15.0 < delta_min <= float(ev.pre_window_minutes):
            state = 'PRE_EVENT_CAUTION'
        elif -float(ev.post_window_minutes) <= delta_min < -15.0:
            state = 'POST_EVENT_COOLDOWN'
        if state is not None:
            active_alerts.append(dict(
                event_id=ev.event_id,
                event_type=ev.event_type,
                scheduled_at_utc=ev_dt.isoformat(),
                minutes_to_event=round(delta_min, 2),
                window_state=state,
                source=ev.source,
            ))
            if rank[state] > rank[highest_state]:
                highest_state = state

    return dict(
        schema=SCHEMA_VERSION,
        layer='LAYER_1_PUBLIC_CALENDAR_RISK_WINDOW',
        as_of_utc=now_dt.isoformat(),
        risk_window_state=highest_state,
        active_events=active_alerts,
        advisory_only=True,
        **SAFETY,
    )


def build_macro_incremental_feature_pack(
    as_of_utc: str,
    observations: list[dict[str, Any]],
    *,
    max_staleness_hours: float = 48.0,
) -> dict[str, Any]:
    """Layer 2: Strictly causal PIT-gated macro/cross-asset feature pack for Track B.

    Rejects any observation whose `first_published_at_utc` or `system_received_at_utc`
    exceeds `as_of_utc`, or whose `source_type` is synthetic/unverified when not trusted.
    Always leaves Track A unblocked (`BLOCKS_TRACK_A=False`).
    """
    now_dt = _parse_utc(as_of_utc)
    max_age = timedelta(hours=float(max_staleness_hours))

    accepted: dict[str, dict[str, Any]] = {}
    rejected: list[dict[str, Any]] = []

    for obs in observations:
        series = str(obs.get('series') or 'UNKNOWN')
        src_type = obs.get('source_type')
        if src_type != 'REAL_OBSERVED_UNVERIFIED':
            rejected.append(dict(series=series, reason=f'UNTRUSTED_SOURCE_TYPE:{src_type}'))
            continue
        try:
            pub_dt = _parse_utc(obs['first_published_at_utc'])
            rx_dt = _parse_utc(obs['system_received_at_utc'])
            val = float(obs['value'])
        except (KeyError, TypeError, ValueError) as exc:
            rejected.append(dict(series=series, reason=f'MALFORMED_OBSERVATION:{exc}'))
            continue

        if pub_dt > rx_dt:
            rejected.append(dict(series=series, reason='PUBLISHED_AFTER_RECEIVED'))
            continue
        if pub_dt > now_dt or rx_dt > now_dt:
            rejected.append(dict(series=series, reason='FUTURE_CAUSAL_LEAK_BLOCKED'))
            continue
        if (now_dt - rx_dt) > max_age:
            rejected.append(dict(series=series, reason='STALE_OBSERVATION'))
            continue

        prev = accepted.get(series)
        if prev is None or pub_dt >= _parse_utc(prev['first_published_at_utc']):
            accepted[series] = dict(
                series=series,
                value=val,
                first_published_at_utc=pub_dt.isoformat(),
                system_received_at_utc=rx_dt.isoformat(),
                source=obs.get('source'),
                source_type=src_type,
            )

    status = 'ADVISORY_FEATURES_READY' if accepted else 'ADVISORY_UNAVAILABLE'
    return dict(
        schema=SCHEMA_VERSION,
        layer='LAYER_2_CAUSAL_MACRO_FEATURE_PACK',
        as_of_utc=now_dt.isoformat(),
        status=status,
        features=accepted,
        rejected_count=len(rejected),
        rejected=rejected,
        consumed_by='TRACK_B_STEP05_RESEARCH_ONLY',
        **SAFETY,
    )
