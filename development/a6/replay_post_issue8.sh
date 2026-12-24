#!/usr/bin/env bash
set -euo pipefail
out="$(realpath -m "${1:?new output directory required}")"
bash development/a6/replay_issue8.sh "$out"
rc=0
python -I -B development/a6/tests/test_optimization.py > "$out/optimization.stdout" 2>"$out/optimization.stderr" || rc=$?
echo "$rc" > "$out/optimization.exit"
test "$rc" = 0
python -B - "$out" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0,'development/a6')
import optimization as o,grid
for label in ('blocked','synthetic'):
    r=o.analyze(Path(f'development/a6/fixtures/optimization_{label}.json').read_bytes())
    (Path(sys.argv[1])/f'optimization_{label}.json').write_bytes(grid.encoded(r)+b'\n')
PY
