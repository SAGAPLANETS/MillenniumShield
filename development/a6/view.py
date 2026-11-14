"""W6 read-only adapter. Only the pinned research fixture can show figures."""
import hashlib,importlib.util,json
from pathlib import Path

HERE=Path(__file__).resolve().parent
PIN='d527e128897f780c7fe9c86321dc11bc70f19073620d10ad3b8c7536157252ef'
def load():
    raw=(HERE/'fixtures/return.json').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=PIN:raise ValueError('GRID_FIXTURE_SHA_MISMATCH')
    spec=importlib.util.spec_from_file_location('grid_attribution',HERE/'grid.py')
    grid=importlib.util.module_from_spec(spec);spec.loader.exec_module(grid)
    cases=json.loads(raw)
    result=[]
    for k,d in sorted(cases.items()):
        b=grid.encoded(d)
        r=grid.calculate(b,grid.sha(b))
        fields=('total_pnl','completed_grid_profit','unpaired_pnl','open_position_unrealized_pnl','funding','fees',
                'open_position_qty','weighted_cost','allocated_extra_buffer','scenario_notional_over_equity','net_external_flows',
                'configured_order_qty','scenario_notional','mark','unattributed_residual','mark_at')
        init=next(step for step in r['rows'] if step['event']=='PRICE_MARK')
        result.append(dict(case=k,instrument=r['instrument'],side=r['side'],as_of=r['as_of'],input_sha256=r['input_sha256'],output_sha256=r['output_sha256'],
            before={f:init[f] for f in fields},after={f:r['rows'][-1][f] for f in fields}))
    observations=(HERE/'fixtures/contributions.json').read_bytes()
    if hashlib.sha256(observations).hexdigest()!='a50c918781ef7d3bea0ffcae06c016a95296b20bde7596a142a02ea2cfd4f8db':raise ValueError('OBSERVATIONS_SHA_MISMATCH')
    return dict(observations=json.loads(observations),internal_identity='APPROVED_INTERNAL_IDENTITY',
        exchange_reconciliation='EXCHANGE_RECONCILIATION_UNVERIFIED',status='SCENARIO_ONLY',source='SYNTHETIC_REPLAY',input_sha256=PIN,account='ACCOUNT_NOT_VALIDATED',
        FORMULA_PROFILE=grid.PROFILE,official_equivalence='MISMATCH_NOT_VERIFIED',
        reconciliation='INTERNAL_RECONSTRUCTION_ONLY',actions_reference='EXISTING_A6_PANEL_ONLY',
        residual_scope='INTERNAL_EVENT_LEDGER_ONLY_NOT_EXTERNAL_RECONCILIATION',
        market_path_assurance='SPARSE_MARK_SAMPLES_NOT_EXECUTION_PROOF',
        solvency='UNVERIFIED_NO_MAINTENANCE_MARGIN',cases=result,**grid.SAFETY)
