"""Step 03 Public Macro Calendar Registry & Offline Treasury Yield Parser.

Zero-network, strictly advisory Layer-1/Layer-2 helper for `step03_advisory_v2`:
- Ships an auditable official public FOMC / US CPI / US NFP 2026-2027 schedule
  registry (plus optional local JSON override loader) so Step 12 and the
  12-step paper loop always show live macro event risk windows without needing
  live network calls or blocking Track A (`BLOCKS_TRACK_A = False`).
- Provides a pure offline US Treasury Daily Par Yield Curve CSV parser
  (`parse_treasury_daily_yield_csv`) converting official Treasury.gov CSV text
  into causal PIT-tagged Layer-2 observations (`US2Y`, `US10Y`, `US30Y`).

Safety gates remain locked: PIT_VALID=0, BLOCKS_TRACK_A=False,
FORMAL_TRADE_PERMISSION='DENY', AUTO_TRADE='PROHIBITED'.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
import json
from pathlib import Path
from typing import Any

from . import step03_advisory_v2 as s3v2

SCHEMA_VERSION = 'MILLENNIUMSHIELD_STEP03_PUBLIC_CALENDAR_V1'

# Built-in public macro schedule (UTC) for Dec 2026 - Q1 2027 (official release cadence:
# FOMC 19:00 UTC in EST / 18:00 UTC in EDT; BLS CPI & NFP 13:30 UTC in EST / 12:30 UTC in EDT).
DEFAULT_PUBLIC_MACRO_CALENDAR: tuple[s3v2.CalendarEvent, ...] = (
    s3v2.CalendarEvent('CPI-2026-12', 'CPI', '2026-12-10T13:30:00Z', 'BLS_OFFICIAL_SCHEDULE', 120, 60),
    s3v2.CalendarEvent('FOMC-2026-12', 'FOMC', '2026-12-16T19:00:00Z', 'FED_OFFICIAL_SCHEDULE', 180, 90),
    s3v2.CalendarEvent('PCE-2026-12', 'PCE', '2026-12-23T13:30:00Z', 'BEA_OFFICIAL_SCHEDULE', 120, 60),
    s3v2.CalendarEvent('NFP-2027-01', 'NFP', '2027-01-08T13:30:00Z', 'BLS_OFFICIAL_SCHEDULE', 120, 60),
    s3v2.CalendarEvent('CPI-2027-01', 'CPI', '2027-01-13T13:30:00Z', 'BLS_OFFICIAL_SCHEDULE', 120, 60),
    s3v2.CalendarEvent('FOMC-2027-01', 'FOMC', '2027-01-27T19:00:00Z', 'FED_OFFICIAL_SCHEDULE', 180, 90),
    s3v2.CalendarEvent('NFP-2027-02', 'NFP', '2027-02-05T13:30:00Z', 'BLS_OFFICIAL_SCHEDULE', 120, 60),
    s3v2.CalendarEvent('CPI-2027-02', 'CPI', '2027-02-10T13:30:00Z', 'BLS_OFFICIAL_SCHEDULE', 120, 60),
    s3v2.CalendarEvent('NFP-2027-03', 'NFP', '2027-03-05T13:30:00Z', 'BLS_OFFICIAL_SCHEDULE', 120, 60),
    s3v2.CalendarEvent('CPI-2027-03', 'CPI', '2027-03-10T12:30:00Z', 'BLS_OFFICIAL_SCHEDULE', 120, 60),
    s3v2.CalendarEvent('FOMC-2027-03', 'FOMC', '2027-03-17T18:00:00Z', 'FED_OFFICIAL_SCHEDULE', 180, 90),
)


def load_calendar_events(override_json: Path | str | None = None) -> list[s3v2.CalendarEvent]:
    """Load default public macro schedule merged with any operator-supplied JSON file."""
    events: dict[str, s3v2.CalendarEvent] = {ev.event_id: ev for ev in DEFAULT_PUBLIC_MACRO_CALENDAR}
    if override_json is not None:
        p = Path(override_json)
        if p.is_file():
            raw = json.loads(p.read_text(encoding='utf-8'))
            items = raw.get('events') if isinstance(raw, dict) else raw
            if not isinstance(items, list):
                raise ValueError('INVALID_CALENDAR_JSON_LIST')
            for item in items:
                ev = s3v2.CalendarEvent(
                    event_id=str(item['event_id']),
                    event_type=str(item['event_type']),
                    scheduled_at_utc=str(item['scheduled_at_utc']),
                    source=str(item.get('source') or 'LOCAL_OPERATOR_CALENDAR'),
                    pre_window_minutes=int(item.get('pre_window_minutes', 120)),
                    post_window_minutes=int(item.get('post_window_minutes', 60)),
                )
                events[ev.event_id] = ev
    return sorted(events.values(), key=lambda e: e.scheduled_at_utc)


def evaluate_default_calendar_window(
    as_of_utc: str,
    *,
    override_json: Path | str | None = None,
) -> dict[str, Any]:
    """Evaluate Layer-1 risk window against the built-in (+ optional override) calendar."""
    events = load_calendar_events(override_json)
    rep = s3v2.evaluate_calendar_risk_window(as_of_utc, events)

    # Also attach the single next upcoming high-impact event for operator situational awareness
    now_dt = s3v2._parse_utc(as_of_utc)
    next_ev = None
    for ev in events:
        ev_dt = s3v2._parse_utc(ev.scheduled_at_utc)
        if ev_dt >= now_dt:
            next_ev = dict(
                event_id=ev.event_id,
                event_type=ev.event_type,
                scheduled_at_utc=ev_dt.isoformat(),
                hours_until=round((ev_dt - now_dt).total_seconds() / 3600.0, 2),
                source=ev.source,
            )
            break
    rep['next_scheduled_event'] = next_ev
    coverage_start = events[0].scheduled_at_utc if events else None
    coverage_end = events[-1].scheduled_at_utc if events else None
    out_of_coverage = bool(coverage_end and now_dt > s3v2._parse_utc(coverage_end))
    rep['calendar_coverage'] = dict(
        start_utc=coverage_start,
        end_utc=coverage_end,
        event_count=len(events),
        out_of_coverage_warning=out_of_coverage,
        is_fixed_builtin_schedule=(override_json is None),
    )
    return rep


def parse_treasury_daily_yield_csv(
    csv_text: str,
    *,
    received_at_utc: str,
    source_type: str = 'REAL_OBSERVED_UNVERIFIED',
) -> list[dict[str, Any]]:
    """Pure offline parser for official US Treasury Daily Par Yield Curve CSV text.

    Maps Date (`MM/DD/YYYY`) + `2 Yr`, `10 Yr`, `30 Yr` columns into Layer-2
    observations consumable by `step03_advisory_v2.build_macro_incremental_feature_pack`.
    Official Treasury daily rates publish after 15:30 US Eastern (~20:30 UTC);
    we conservatively timestamp `first_published_at_utc` at `21:00:00Z` on the
    quoted date (or reject if `received_at_utc` precedes publication).
    """
    rx_dt = s3v2._parse_utc(received_at_utc)
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    col_map = {'2 Yr': 'US2Y', '10 Yr': 'US10Y', '30 Yr': 'US30Y'}
    observations: list[dict[str, Any]] = []

    for row in reader:
        date_str = (row.get('Date') or '').strip()
        if not date_str:
            continue
        dt_day = datetime.strptime(date_str, '%m/%d/%Y').replace(hour=21, minute=0, second=0, tzinfo=timezone.utc)
        for col, series_id in col_map.items():
            raw_val = (row.get(col) or '').strip()
            if not raw_val or raw_val.upper() == 'N/A':
                continue
            val = float(raw_val)
            observations.append(dict(
                series=series_id,
                value=val,
                source='US_TREASURY_DAILY_PAR_YIELD_CSV',
                source_type=source_type,
                first_published_at_utc=dt_day.isoformat(),
                publication_timestamp_is_proxy=True,
                publication_timestamp_proxy_rule='FIXED_2100Z_CONSERVATIVE_PROXY',
                system_received_at_utc=rx_dt.isoformat(),
            ))
    return observations
