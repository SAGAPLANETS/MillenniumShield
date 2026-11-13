#!/usr/bin/env bash
# Linux/Python 3.12. Run from the repository. Offline; no issuance or scoring authority.
set -euo pipefail
inputs="$(realpath "${1:?Original ZIP directory required}")"
out="$(realpath -m "${2:?New output directory required}")"
mkdir "$out"
w8="$(realpath development/w8)"
python -B - "$inputs" "$out" "$w8" <<'PY'
import hashlib, shutil, sys
from pathlib import Path
from zipfile import ZipFile
inputs,out,w8=map(Path,sys.argv[1:])
pins={
'AEGIS_W8_BRIDGE_01_CANDIDATE.zip':'952ee6dfe89372eeb7cd28332bf509d3c16ea2c8df3bd5882d621b26ea448215',
'AEGIS_W8_DATA_01_INPUT_CANDIDATE.zip':'c7b8880ed8156865233f02199e5a7596f9d11d8661c3dd38679d90b511bf51b4',
'AEGIS_W8_DATA_02_CANDIDATE.zip':'d20140945881ee1c27d6c0a7b80c3a0c39ada49d14b5eb4caeb4da761318a1e1',
'AEGIS_W8_ONECLICK_FIRST_VINTAGE_20261113.zip':'bb600ab33cb394f853b2c584e6b4fc120cd2e45d61a0aad525fc22bdfa4fb5b7',
}
def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()
for name,want in pins.items():
    assert digest(inputs/name)==want, name
with ZipFile(inputs/'AEGIS_W8_ONECLICK_FIRST_VINTAGE_20261113.zip') as z:
    z.extractall(out)
pre=out/'W8_ONECLICK'
before=out/'before_3'
after=out/'candidate'
shutil.copytree(pre,before)
role=Path('W8_DATA_02/roles.py')
with ZipFile(inputs/'AEGIS_W8_DATA_02_CANDIDATE.zip') as z:
    assert (pre/role).read_bytes()==z.read(role.as_posix())
official=Path('updates/v20261113.3/files/apps/w8')/role
assert digest(official)=='9dfa4b1d53eced63dbef9b2118f4af980179d313492717942a1b0babfe17474b'
shutil.copyfile(official,before/role)
shutil.copytree(before,after)
shutil.copyfile(w8/'candidate/roles.py',after/role)
with ZipFile(inputs/'AEGIS_W8_BRIDGE_01_CANDIDATE.zip') as z:
    z.extract('W8_BRIDGE_01_RELEASE/demo/forecast_1H_A_ETH.json',after)
PY
export PYTHONDONTWRITEBYTECODE=1
run() {
  local expected="$1" root="$2" name="$3" script="$4" rc=0
  shift 4
  AEGIS_W8_ROOT="$root" AEGIS_BASE02="$root" python -B "$script" "$@" >"$out/$name.stdout" 2>"$out/$name.stderr" || rc=$?
  echo "$rc" >"$out/$name.exit"
  if [ "$rc" -ne "$expected" ]; then cat "$out/$name.stderr"; return 1; fi
}
run 1 "$out/W8_ONECLICK" pre3.clock "$w8/tests/test_clock_boundaries.py"
run 1 "$out/before_3" before.clock "$w8/tests/test_clock_boundaries.py"
run 0 "$out/candidate" fixed.clock "$w8/tests/test_clock_boundaries.py"
run 0 "$out/before_3" clock.fixed "$w8/tests/test_clock_axis.py"
run 0 "$out/before_3" ledger.fixed "$w8/tests/test_offline_five_horizon_ledger.py"
run 0 "$out/candidate" regression.fixed "$out/candidate/W8_DATA_02/test_roles.py"
run 0 "$out/candidate" data01.rerun "$out/candidate/W8_DATA_01/test_w8_data01.py"
run 0 "$out/candidate" bridge.fixed "$out/candidate/W8_BRIDGE_01_RELEASE/candidate/test_w8_bridge.py"
run 0 "$out/candidate" raw.fixed "$w8/tests/run_raw_receipt_chain.py" "$out/raw_result"
