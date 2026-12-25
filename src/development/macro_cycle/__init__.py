"""Macro Cycle & Systemic Risk Engine (MCSRE) — Offline Candidate Research Module.

Architecture V1 Integration:
- Positioned strictly as an OFFLINE_RESEARCH_ONLY candidate layer between
  Step 03 (`external_sources`: reuses `macro_collector`, `step03_consumer_gate`,
  `step03_advisory_v2`, `step03_public_calendar`) and Step 05 (`forecast`:
  reuses `shadow_forward_ledger`, `path_scoring_v2`, `external_event_quantifier`).
- Zero modifications to frozen core modules or active live REST collectors.
- Zero unauthorized network access, zero live order routing, zero subjective
  uncalibrated composite scores masquerading as verified forecasts.
"""
from __future__ import annotations

from types import MappingProxyType

MCSRE_SCHEMA_VERSION = 'MILLENNIUMSHIELD_MCSRE_V1'

MCSRE_SAFETY_GATES = MappingProxyType(dict(
    RUNTIME_PERMISSION='OFFLINE_RESEARCH_ONLY',
    EXECUTION_AUTHORITY='NONE',
    MODIFIES_LIVE_GRID=False,
    MODIFIES_TRADE_PERMISSION=False,
    EXTERNAL_NETWORK_ACCESS='BLOCKED_REQUIRES_EXPLICIT_AUTH',
    PIT_VALID=0,
    STEP05_REAL_FORECAST='ABSTAIN',
    STEP06_REAL_ROUTE='WAIT',
    FORMAL_TRADE_PERMISSION='DENY',
    AUTO_TRADE='PROHIBITED',
    REAL_ACCOUNT_VALIDATED='NO',
))

ARCHITECTURE_V1_BINDING = MappingProxyType(dict(
    upstream_steps=('01', '02', '03', '04'),
    reused_existing_modules=(
        'development.collectors.macro_collector',
        'development.collectors.step03_consumer_gate',
        'development.collectors.step03_advisory_v2',
        'development.collectors.step03_public_calendar',
        'development.regime.regime_math_v2',
        'development.forecast.path_scoring_v2',
        'development.forecast.shadow_forward_ledger',
        'development.forecast.external_event_quantifier',
        'development.step08.track_c_stress',
    ),
    candidate_downstream_advisory_consumers=(
        'STEP05_RESEARCH_SHADOW_TOURNAMENT',
        'MARKET_WEATHER_ADVISORY_FUTURE',
        'TRACK_C_STRESS_SCENARIO_ADVISORY_FUTURE',
    ),
    live_trade_path_connected=False,
))
