"""Configuration and receipt contracts for the offline engineering pipeline."""
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType

from ..forecast import step05_offline as forecast
from ..step08 import optimizer


RESEARCH_ANCHOR = 'd7c52e1f8aec9ed9df11082e7655618b9ef19a6a'
SAFETY = MappingProxyType(dict(
    AUTHORIZATION='AUTH_EXHAUSTED', NEW_GETS=0, PIT_VALID=0,
    STEP05_REAL_FORECAST='ABSTAIN', STEP06_REAL_ROUTE='WAIT',
    FORMAL_TRADE_PERMISSION='DENY', AUTO_TRADE='PROHIBITED', WINDOWS_NATIVE='NOT_RUN',
))
SCENARIO_EXIT_COSTS = MappingProxyType(dict(exit_fee_rate='0.0005', exit_slippage_rate='0.001'))


def scenario_mark(value):
    mark = optimizer.dec(value, 'target', positive=True)
    if mark > 100000:
        raise ValueError('TARGET_OUTSIDE_DEMO_LIMIT')
    return str(mark)


@dataclass(frozen=True)
class RunConfig:
    # A fixed cutoff after both bundled Step 10-B replays.
    as_of: str = '2026-11-21T08:03:00Z'
    case: str = 'SHORT'
    target: str = '1880'

    def __post_init__(self):
        object.__setattr__(self, 'as_of', forecast.iso(forecast.stamp(self.as_of)))
        object.__setattr__(self, 'target', scenario_mark(self.target))
        if self.case not in ('SHORT', 'LONG', 'NEUTRAL'):
            raise ValueError('UNKNOWN_SYNTHETIC_CASE')


class Status(StrEnum):
    READY = 'READY'
    DEGRADED = 'DEGRADED'
    BLOCKED = 'BLOCKED'
    ABSTAIN = 'ABSTAIN'
    WAIT = 'WAIT'
    ERROR = 'ERROR'
    NOT_IMPLEMENTED = 'NOT_IMPLEMENTED'


@dataclass(frozen=True)
class Outcome:
    status: Status
    reason: str | None = None
    output: dict = field(default_factory=dict)
    native_status: str | None = None
    executed: bool = True
    inputs: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Step:
    id: str
    name: str
    dependencies: tuple[str, ...]
    modules: tuple[str, ...]
    historical: str | None = None
    synthetic: str | None = None
    synthetic_dependencies: tuple[str, ...] = ()
    requires_historical_inputs: bool = False


# Both lanes use this order. Synthetic fixtures enter at Step 05 on their own clock.
STEPS = (
    Step('01', 'bus', (), ('bus.schema', 'assembly.adapter'), 'bus_contract'),
    Step('02', 'historical_candles', ('01',),
         ('collectors.crypto_collector', 'forecast.step05_phase5_bridge', 'bus.schema'), 'materialize'),
    Step('03', 'external_sources', ('02',),
         ('collectors.step03_consumer_gate', 'collectors.causal_receipts'), 'external_sources',
         requires_historical_inputs=True),
    Step('04', 'regime', ('02', '03'), ('regime.step04_adapter', 'regime.research_inputs',
         'assembly.historical_regime', 'assembly.win01_recovery'), 'regime',
         requires_historical_inputs=True),
    Step('05', 'forecast', ('04',),
         ('forecast.step05_offline', 'forecast.path_research', 'forecast.feature_study',
          'w8.live.review_trust', 'w6.evidence_adapter'),
         'forecast_admission', 'scenario_forecast'),
    Step('06', 'direction', ('05',), ('step06.router', 'step06.path_router'), 'direction', 'scenario_direction', ('05',)),
    Step('07', 'survival', ('06',), ('step07.survival', 'step07.path_grid'),
         'survival', 'scenario_survival', ('05', '06')),
    Step('08', 'net_equity', ('07',), ('step08.optimizer', 'step08.path_equity', 'a6.grid'),
         'account_unavailable', 'scenario_equity', ('07',)),
    Step('09', 'five_actions', ('08',), ('step09.sandbox', 'step09.path_actions'),
         'account_unavailable', 'scenario_actions', ('08',)),
    Step('10', 'sentinel', ('02', '09'),
         ('step10.sentinel', 'step10.ws_connector', 'assembly.market_observation',
          's1.runtime', 'w6.evidence_adapter', 'w6.workbench'),
         'observations', 'scenario_sentinel', ('07', '09')),
    Step('11', 'windows_native_guardian', ('09', '10'), ('step11.worker', 'step11.engine', 'step11.journal')),
    Step('12', 'windows_command_center', ('01', '10', '11'), ()),
)
