#!/usr/bin/env bash
set -euo pipefail
out="$(realpath -m "${1:?provide a new evidence directory}")"
mkdir "$out"
python3 -VV >"$out/environment.txt"
python3 -c 'import sqlite3; print("SQLite",sqlite3.sqlite_version)' >>"$out/environment.txt"
run(){
    local name="$1" rc=0
    shift
    "$@" >"$out/$name.stdout" 2>"$out/$name.stderr" || rc=$?
    echo "$rc" >"$out/$name.exit"
    return "$rc"
}
code=0
run bus python3 -I -B development/bus/test_bus.py || code=1
run regression bash development/a6/replay_post_issue8.sh "$out/regression" || code=1
exit "$code"
