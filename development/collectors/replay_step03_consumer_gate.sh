#!/usr/bin/env bash
set -euo pipefail
out="$(realpath -m "${1:?provide a new evidence directory}")"
mkdir "$out"
frozen=90ae29ecb88e368501a3fe7d2d01ebcd9f7c4e88
git diff --exit-code "$frozen" HEAD -- development/bus/schema.py development/collectors/macro_collector.py development/collectors/crypto_collector.py development/collectors/causal_receipts.py development/collectors/supplemental_reader.py development/a6 development/w6 >"$out/frozen.diff"
sha256sum development/bus/schema.py development/collectors/{macro_collector,crypto_collector,causal_receipts,supplemental_reader,step03_consumer_gate,test_step03_consumer_gate}.py >"$out/source.sha256"
git rev-parse HEAD >"$out/implementation.txt"
python3 -VV >"$out/python.txt"
run(){
    local name="$1" rc=0
    shift
    printf '%q ' "$@" >"$out/$name.command"
    "$@" >"$out/$name.stdout" 2>"$out/$name.stderr" || rc=$?
    echo "$rc" >"$out/$name.exit"
    return "$rc"
}
code=0
STEP03_GATE_EVIDENCE="$out" run gate python3 -I -B development/collectors/test_step03_consumer_gate.py || code=1
run inherited bash development/collectors/replay_step03_decimal.sh "$out/inherited-evidence" || code=1
printf '%s\n' 'provider_gets=0; HEAD=0; API=0; SYNTHETIC_FIXTURE; PIT_VALID=0; TRADE_DENY; AUTO_PROHIBITED' >"$out/scope.txt"
(cd "$out" && find . -type f ! -path './SHA256SUMS' -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
exit "$code"
