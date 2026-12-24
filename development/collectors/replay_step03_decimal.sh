#!/usr/bin/env bash
set -euo pipefail
out="$(realpath -m "${1:?provide a new evidence directory}")"
baseline=3be4964694c35dcca0728067086336b34f51335d
v3=22e680839c12e228ff2a0a875b8d6e0be6f27058
mkdir "$out"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
mkdir -p "$stage/development/"{collectors,bus}
if [ -n "${STEP03_FROZEN_V2:-}" ]; then
  cp "$STEP03_FROZEN_V2" "$stage/development/bus/schema.py"
else
  git show "$baseline:development/bus/schema.py" > "$stage/development/bus/schema.py"
fi
cp development/collectors/{crypto_collector.py,test_crypto_collector.py} "$stage/development/collectors/"
(cd "$stage" && sha256sum -c <<'SUMS'
ac0dcfae9d6e494d2c5a3ea3961191544d738f183d30d7ed37215debfc6c8655  development/bus/schema.py
268d41200849a3654fb1aead1e579fa99b3b0663ff4c2e853660ed85d0014a29  development/collectors/crypto_collector.py
f29239ab1de6c9684f05469de00fcd8658a0f49c5fe320c3ea3d4f098d21968f  development/collectors/test_crypto_collector.py
SUMS
) > "$out/frozen_identity.stdout"
python3 -VV > "$out/environment.txt"
python3 -c 'import platform,sqlite3; print(platform.system());print("SQLite",sqlite3.sqlite_version)' >> "$out/environment.txt"
run(){
    local name="$1" rc=0
    shift
    printf '%q ' "$@" >"$out/$name.command"
    "$@" >"$out/$name.stdout" 2>"$out/$name.stderr" || rc=$?
    echo "$rc" >"$out/$name.exit"
    return "$rc"
}
mkdir -p "$stage/v3/development/"{collectors,bus}
git show "$v3:development/bus/schema.py" > "$stage/v3/development/bus/schema.py"
cp development/collectors/{crypto_collector.py,test_macro_collector.py} "$stage/v3/development/collectors/"
git show "$v3:development/collectors/macro_collector.py" > "$stage/v3/development/collectors/macro_collector.py"
cmp development/collectors/test_macro_collector.py <(git show "$v3:development/collectors/test_macro_collector.py")
code=0
cmp development/bus/schema.py <(git show d77acd6198f5dc49d0b4c293b6e4b72c6e8ba12c:development/bus/schema.py)
STEP03_DECIMAL_EVIDENCE="$out" run decimal python3 -I -B development/collectors/test_step03_decimal.py || code=1
mkdir -p "$stage/decimal-before/development/"{collectors,bus}
cp development/bus/schema.py "$stage/decimal-before/development/bus/"
cp development/collectors/{test_step03_decimal.py,causal_receipts.py,crypto_collector.py,test_macro_collector.py} "$stage/decimal-before/development/collectors/"
git show d77acd6198f5dc49d0b4c293b6e4b72c6e8ba12c:development/collectors/macro_collector.py > "$stage/decimal-before/development/collectors/macro_collector.py"
red=0
run decimal_before python3 -I -B "$stage/decimal-before/development/collectors/test_step03_decimal.py" Tests.test_nfp_actual_parse_ingest_receipts_idempotence_and_asof || red=$?
if [ "$red" != 1 ] || ! grep -q 'NORMALIZATION_TRANSACTION:DECIMAL_STRING_REQUIRED' "$out/decimal_before.stderr"; then
    code=1
fi
STEP03_CAUSAL_EVIDENCE="$out" run causal_bridge python3 -I -B development/collectors/test_step03_causal.py || code=1
STEP03_REMEDIATION_EVIDENCE="$out" run remediation python3 -I -B development/collectors/test_step03_remediation.py || code=1
STEP03_EVIDENCE="$out" run macro_exact_v3 python3 -I -B "$stage/v3/development/collectors/test_macro_collector.py" || code=1
mapfile -t macro_cases < <(sed -n 's/^    def \(test_[a-z0-9_]*\)(self):$/Tests.\1/p' development/collectors/test_macro_collector.py | grep -v '^Tests.test_v2_v3_failed_migration_rolls_back$')
test "${#macro_cases[@]}" = 9
run macro_behavior_v4 python3 -I -B development/collectors/test_macro_collector.py "${macro_cases[@]}" || code=1
STEP02_EVIDENCE="$out" run crypto_exact_v2 python3 -I -B "$stage/development/collectors/test_crypto_collector.py" || code=1
mapfile -t scenarios < <(sed -n 's/^    def \(test_[a-z0-9_]*\)(self):$/Tests.\1/p' development/collectors/test_crypto_collector.py | grep -v '^Tests.test_v1_to_v2_transaction_rollback$')
test "${#scenarios[@]}" = 8
run crypto_behavior_v4 python3 -I -B development/collectors/test_crypto_collector.py "${scenarios[@]}" || code=1
run inherited bash development/bus/replay.sh "$out/inherited-output" || code=1
printf '%s\n' 'REAL_SOURCE=BLOCKED_REAL_SOURCE (no independently approved macro or extended OKX history scope); real GET attempts=0' 'WINDOWS_NATIVE=NOT_RUN' >"$out/real_scope.txt"
(cd "$out" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
exit "$code"
