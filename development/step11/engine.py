"""The Step04–10 worker drives existing modules and journals committed stages."""

from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .journal import FIRST, LAST
from ..assembly import adapter, model_research
from ..assembly.architecture import SAFETY
from ..forecast import feature_study, path_research as paths, step05_offline as v2
from ..regime import research_inputs
from ..step06 import path_router
from ..step07 import path_grid
from ..step08 import path_equity
from ..step09 import path_actions


def blocked(reason):
    return dict(status='BLOCKED', reason=reason, executable=False)


class CycleEngine:
    def __init__(self, journal, scenario, include_features=False):
        adapter.verify_sources()
        v2.require(scenario in research_inputs.SCENARIOS, 'STEP11_SCENARIO_INVALID')
        self.journal = journal
        self.scenario = scenario
        self.cutoff = v2.stamp(research_inputs.SYNTHETIC_AS_OF)
        self.include_features = include_features
        self.contract = v2.digest(dict(version='STEP11_SYNTHETIC_CYCLE_V1', scenario=scenario,
                                       include_features=include_features, cutoff=v2.iso(self.cutoff),
                                       manifest_sha256=adapter.sha(adapter.HERE/'source_manifest.json')))
        self.inventory = adapter.SyntheticScenario('SHORT', '1880')
        self.make = dict(zip(range(FIRST,LAST+1),
                             (self.regime,self.forecasts,self.route,self.grid,self.equity,self.actions,self.sentinel)))

    def run(self, slot, *, on_commit=lambda step: None):
        records, pin, contract = self.journal.restore(slot)
        v2.require(contract==self.contract, 'STEP11_CONTRACT_CHANGED')
        raw = None
        bars = None
        for step in range(FIRST+len(records), LAST+1):
            if step>FIRST and raw is None:
                raw = self.journal.tape(records[4]['input_sha256'])
                bars = [paths.Bar(**json.loads(line)) for line in raw.splitlines()]
            payload = self.make[step](slot, records, raw, bars)
            pin = self.journal.save(slot,step,payload,pin,contract)
            records[step] = payload
            on_commit(step)
        return pin

    def regime(self, *_):
        # Initialization is idempotent if interrupted before the Step04 commit.
        state = self.journal.root/'input-bus'/self.contract
        state.mkdir(parents=True, exist_ok=True)
        bars, gate = model_research._synthetic_bus(
            state,research_inputs.synthetic_history(self.scenario,self.cutoff),self.cutoff)
        raw = ''.join(v2.encode(asdict(bar))+'\n' for bar in bars).encode()
        actual, _ = research_inputs.synthetic_regime(bars,self.cutoff,source_gate=gate)
        return dict(status=actual['status'], regime=actual, step03=gate,
                    input_sha256=self.journal.pin_tape(raw), scope='SYNTHETIC', scenario=self.scenario)

    def forecasts(self, slot, records, raw, bars):
        actual = records[4]['regime']
        if actual['status']!='READY':
            return dict(status='ABSTAIN', reason=actual['reason'], branches={})
        branches, cohorts = paths.issue(None,bars,self.cutoff,actual,actual['input_sha256'])
        study = None
        if self.include_features:
            branches['C'], study = feature_study.run(None,bars,self.cutoff,actual,branches,cohorts)
        return dict(status='READY', branches=branches, feature_study=study)

    def route(self, slot, records, raw, bars):
        source, forecast = records[4],records[5]
        actual = source['regime']
        pins = dict(source_raw=raw,trusted_source_sha256=source['input_sha256'],
                    source_gate=source['step03'],input_run_id=str(slot))
        if forecast['status']!='READY':
            return path_router.route(None,{},actual,self.cutoff,**pins)
        with TemporaryDirectory(prefix='ms-step11-projection-') as tmp:
            with v2.ForecastLedger(Path(tmp)/'projection.sqlite',create=True) as ledger:
                for branch in forecast['branches'].values():
                    for record in branch:
                        projection = record['v2']
                        v2.require(ledger.issue(projection)==projection['vintage_id'],
                                   'STEP11_PROJECTION_REBUILD_MISMATCH')
                return path_router.route(ledger,forecast['branches'],actual,self.cutoff,**pins,
                                         include_feature_candidate=self.include_features,
                                         study_sha256=v2.digest(forecast['feature_study']))

    def grid(self, slot, records, raw, bars):
        policy = path_equity.POLICY
        branches = records[5]['branches']
        out = path_grid.plan(records[6],branches.get('B',[]),policy['fee'],policy['slippage'])
        if candidate := records[6].get('feature_candidate'):
            out['feature_candidate'] = path_grid.plan(candidate,branches['C'],policy['fee'],policy['slippage'])
        return out

    def equity(self, slot, records, raw, bars):
        if 'stress_paths' not in records[7]:
            return blocked('NO_ADMITTED_PRICE_PATHS')
        out = path_equity.evaluate(self.inventory,records[7],records[6])
        candidate = records[7].get('feature_candidate',{})
        if 'stress_paths' in candidate:
            out['feature_candidate'] = path_equity.evaluate(self.inventory,candidate,records[6]['feature_candidate'])
        return out

    def actions(self, slot, records, raw, bars):
        if records[8]['status']!='READY':
            return blocked('NO_ADMITTED_EQUITY_PATHS')
        out = path_actions.compare(self.inventory,records[7],records[8],records[6])
        if candidate := records[8].get('feature_candidate'):
            out['feature_candidate'] = path_actions.compare(self.inventory,records[7]['feature_candidate'],
                                                             candidate,records[6]['feature_candidate'])
        return out

    def sentinel(self, slot, records, raw, bars):
        if records[4]['status']!='READY':
            return dict(blocked('NO_ADMITTED_OBSERVATION'),delivery='NOT_SENT',urgent_alert='DATA_FLOW_BLOCKED')
        out = model_research._sentinel(bars,records[7],records[9],self.cutoff)
        if candidate := records[9].get('feature_candidate'):
            out['feature_candidate'] = model_research._sentinel(
                bars,records[7]['feature_candidate'],candidate,self.cutoff)
        if any(v['maintenance_crossed'] for v in records[8].get('existing_paths',{}).values()):
            out['urgent_alert'] = 'SYNTHETIC_MARGIN_STRESS'
        elif out['alerts']:
            out['urgent_alert'] = 'SYNTHETIC_RISK_ALERT'
        return out


def dashboard(journal):
    item = journal.dashboard_snapshot()
    complete = item['completed']
    steps = complete['steps'] if complete else {}
    market,grid,equity,actions,alerts = (steps.get(k,{}) for k in (4,7,8,9,10))
    return dict(schema='MILLENNIUMSHIELD_STEP12_READ_ONLY_V1', scope='SYNTHETIC', **SAFETY,
                market=dict(regime=market.get('regime'), calendar=market.get('step03',{}).get('sources')),
                grid=dict(lower=grid.get('lower'), upper=grid.get('upper'),
                          actions=actions.get('worst_net_equity'), selected=actions.get('research_action'),
                          feature_candidate=actions.get('feature_candidate',{}).get('research_action')),
                risk=dict(equity_status=equity.get('status'), alert=alerts.get('urgent_alert'),
                          sentinel=alerts, delivery=alerts.get('delivery')),
                audit=dict(worker=item['worker'],
                           active={k:v for k,v in (item['active'] or {}).items() if k!='steps'} or None,
                           completed={k:v for k,v in (complete or {}).items() if k!='steps'} or None))
