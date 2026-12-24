#!/usr/bin/env bash
set -euo pipefail
out="$(realpath -m "${1:?provide a new evidence directory}")"
mkdir "$out"
python3 -VV >"$out/environment.txt"
python3 -c 'import platform,sqlite3; print(platform.system()); print("SQLite",sqlite3.sqlite_version)' >>"$out/environment.txt"
run(){
    local name="$1" rc=0
    shift
    printf '%q ' "$@" >"$out/$name.command"
    "$@" >"$out/$name.stdout" 2>"$out/$name.stderr" || rc=$?
    echo "$rc" >"$out/$name.exit"
    return "$rc"
}
code=0
STEP02_EVIDENCE="$out" run collector python3 -I -B development/collectors/test_crypto_collector.py || code=1
run inherited bash development/bus/replay.sh "$out/inherited-output" || code=1
(cd "$out" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
exit "$code"
