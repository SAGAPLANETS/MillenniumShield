#!/usr/bin/env bash
# Run from repository root with Python 3.12+ on Linux.
set -euo pipefail
d="$PWD/development/a6"
out="$(realpath -m "${1:?new evidence directory required}")"
mkdir "$out"
python -I -B - "$PWD/development/s1/fixtures/issue5" "$out/demo" <<'PY'
from pathlib import Path
import gzip,hashlib,json,sys
src,dst=map(Path,sys.argv[1:]);dst.mkdir()
pins=json.loads((src/'pins.json').read_bytes())
for name,h in pins.items():
    p=src/name; parts=sorted(src.glob(name+'.gz.part*'))
    raw=p.read_bytes() if p.exists() else gzip.decompress(b''.join(x.read_bytes() for x in parts) if parts else (src/(name+'.gz')).read_bytes())
    assert hashlib.sha256(raw).hexdigest()==h,name
    (dst/name).write_bytes(raw)
(dst/'pins.json').write_bytes((src/'pins.json').read_bytes())
PY
run(){
 local n="$1" rc=0
 shift
 "$@" >"$out/$n.stdout" 2>"$out/$n.stderr" || rc=$?
 echo "$rc" >"$out/$n.exit"
 return "$rc"
}
run ledger python -I -B "$d/tests/test_grid.py"
run coexist python -I -B "$d/tests/coexist.py" "$out" "$out/demo"
run inherited env W6_DEMO="$out/demo" W6_HTTP_EVIDENCE="$out/http" python -I -B development/w6/tests/test_http.py
python -B - "$out" <<'PY'
import csv,json,sys
from pathlib import Path
sys.path.insert(0,'development/a6')
import grid
out=Path(sys.argv[1]);scenarios=json.loads(Path('development/a6/fixtures/return.json').read_bytes())
rows=[]
for name,d in scenarios.items():
    b=grid.encoded(d);r=grid.calculate(b,grid.sha(b))
    rows.extend(dict(case=name,**row) for row in r['rows'])
with (out/'steps.csv').open('x',newline='') as f:
    w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
PY
