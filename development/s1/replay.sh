#!/usr/bin/env bash
# 从仓库根目录运行；仅本机、仅固定演练。需要 Linux /proc、Git、Python 3.12。
set -euo pipefail
s="$PWD/development/s1"
out="$(realpath -m "${1:?请指定尚不存在的证据输出目录}")"
mkdir "$out"
export S1_PACKAGE="$s/fixtures/AEGIS_S1_LOCAL_ONECLICK_20261113.zip"
base=2ff94b77bcaa6f4a740ed9553f7de3aa14863e3e
python -I -B - "$s" "$out" <<'PY'
import gzip,hashlib,json,shutil,sys
from pathlib import Path
s,out=map(Path,sys.argv[1:])
f=s/'fixtures/issue5'
d=out/'demo'
d.mkdir()
pins=json.loads((f/'pins.json').read_bytes())
for name,h in pins.items():
    p=f/name
    parts=sorted(f.glob(name+'.gz.part*'))
    raw=p.read_bytes() if p.exists() else gzip.decompress(
        b''.join(q.read_bytes() for q in parts) if parts else (f/(name+'.gz')).read_bytes())
    assert hashlib.sha256(raw).hexdigest()==h,name
    (d/name).write_bytes(raw)
shutil.copyfile(f/'pins.json',d/'pins.json')
PY
run(){
 local name="$1" rc=0
 shift
 "$@" >"$out/$name.stdout" 2>"$out/$name.stderr" || rc=$?
 echo "$rc" >"$out/$name.exit"
 return "$rc"
}
export S1_EVIDENCE="$out/runtime-http"
run runtime python -I -B "$s/tests/test_runtime_http.py"
b="$out/baseline"
for f in workbench.py evidence_adapter.py tests/test_http.py style.css vendor/w6_status.py; do
 mkdir -p "$(dirname "$b/$f")"
 git show "$base:development/w6/$f" >"$b/$f"
 test "$(git hash-object "$b/$f")" = "$(git rev-parse "$base:development/w6/$f")"
done
export W6_DEMO="$out/demo" W6_HTTP_EVIDENCE="$out/issue5-http"
run issue5 python -I -B "$b/tests/test_http.py"
export W6_HTTP_EVIDENCE="$out/current-http"
run current python -I -B development/w6/tests/test_http.py
python -I -B - "$S1_PACKAGE" "$out" <<'PY'
import sys,hashlib
from pathlib import Path
from zipfile import ZipFile
p=Path(sys.argv[1])
assert hashlib.sha256(p.read_bytes()).hexdigest()=='a82dffe0ba42658685983f90f47082dde32a199caa17555ce01c1d657b8d5316'
with ZipFile(p) as z:z.extractall(Path(sys.argv[2])/'frozen')
PY
(
 cd "$out/frozen/S1_E2E_CANDIDATE"
 run s1-frozen env PYTHONPATH=runtime python -B -m unittest discover -s tests -p test_restart.py
)
