#!/usr/bin/env bash
set -euo pipefail
out="$(realpath -m "${1:?new output directory required}")"
bash development/a6/replay.sh "$out"
rc=0
python -I -B development/a6/tests/test_validation.py > "$out/validation.stdout" 2>"$out/validation.stderr" || rc=$?
echo "$rc" > "$out/validation.exit"
test "$rc" = 0
python -B - "$out" <<'PY'
import copy,json,sys
from pathlib import Path
sys.path.insert(0,'development/a6')
import grid,validation as v
fixtures=Path('development/a6/fixtures')
cases=json.loads((fixtures/'execution.json').read_bytes())
out={k:v.verify_execution(x['ledger'],x['tape']) for k,x in cases.items()}
doc=copy.deepcopy(cases['LONG']['ledger'])
doc['events']=[x for x in doc['events'] if x['id']!='FC']
raw=grid.encoded(doc);ref=(fixtures/'reference_equity.json').read_bytes()
result={'paths':out,'reference_clean':v.reconcile(out['LONG']['result'],ref),
        'reference_fee_omitted':v.reconcile(grid.calculate(raw,grid.sha(raw)),ref)}
(Path(sys.argv[1])/'reconciliation.json').write_text(json.dumps(result,indent=2)+'\n')
PY
