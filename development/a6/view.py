"""W6 read-only adapter. Only the pinned research fixture can show figures."""
import hashlib,importlib.util,json,sys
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
    if hashlib.sha256(observations).hexdigest()!='dcc03883f0c3ef3169cb442e2ec1a1b68788bd2034f2e1f369e617be654640ba':raise ValueError('OBSERVATIONS_SHA_MISMATCH')
    # Local modules in a fixed trusted source directory, never obtained from evidence.
    sys.path.insert(0,str(HERE))
    try:
        import optimization
    finally:
        sys.path.pop(0)
    new=(HERE/'fixtures/new_short.json').read_bytes()
    blocked=(HERE/'fixtures/optimization_blocked.json').read_bytes()
    if grid.sha(new)!='7dba03d609e78928338ba4f20db2a28989605b293273133f01eb6f66df24aa13' or grid.sha(blocked)!='f57908a6bcc865c54cc56c6251d1f60b5bebf6a41c591295704c04d25f049916':
        raise ValueError('RESEARCH_FIXTURE_SHA')
    old_doc=json.loads(observations)
    new_doc=json.loads(new)
    new_doc['arithmetic_spacing']=optimization.verify_observations(old_doc,new_doc)
    study=json.loads(grid.encoded(optimization.analyze(blocked)))
    return dict(new_observation=new_doc,optimization=study,observations=old_doc,internal_identity='APPROVED_INTERNAL_IDENTITY',
        exchange_reconciliation='EXCHANGE_RECONCILIATION_UNVERIFIED',status='SCENARIO_ONLY',source='SYNTHETIC_REPLAY',input_sha256=PIN,account='ACCOUNT_NOT_VALIDATED',
        FORMULA_PROFILE=grid.PROFILE,official_equivalence='MISMATCH_NOT_VERIFIED',
        reconciliation='INTERNAL_RECONSTRUCTION_ONLY',actions_reference='EXISTING_A6_PANEL_ONLY',
        residual_scope='INTERNAL_EVENT_LEDGER_ONLY_NOT_EXTERNAL_RECONCILIATION',
        market_path_assurance='SPARSE_MARK_SAMPLES_NOT_EXECUTION_PROOF',
        solvency='UNVERIFIED_NO_MAINTENANCE_MARGIN',cases=result,**grid.SAFETY)
