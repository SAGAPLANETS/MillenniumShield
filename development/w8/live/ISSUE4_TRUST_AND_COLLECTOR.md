# Issue #4: independent admission and capture contract

The real `issue` and mature real `score` paths deny all externally supplied reviews in this candidate. There is no installed authority key or enrollment channel. The legacy README describes the previous runner, not an active authorization path. No file, SHA, argument, or environment variable provisions a root. An eventual production enrollment must come from the authorized deployment owner, outside the capture and caller CLI, with independent verification of signer identity, key fingerprint, permitted scope, validity/revocation, and a durable one-use receipt registry. Neither a local approval identifier nor the fixture signer grants access.

The fixed Ed25519 public key is confined to the offline test verifier. Its pre-signed fixture covers the entire review, purpose, scope, nonce, START, manifest, receipts and raw bodies. The fixture private key was generated only to produce the test signature and removed; it was never added to the repository. The nonce check covers reuse in the same supplied test registry. No claim is made about production replay handling: production admission is closed.

The executable contract emits the frozen two-GET plan and exercises the frozen DATA-01 byte-to-record path using the checked-in synthetic input. It never dispatches. An approved external service would have to run the actual collector (the frozen Windows collector is bound to its existing native gate), preserve attempted URL, UTC timestamps, response bytes/SHA, status/headers, TLS peer certificate/verification evidence, consumed scope and signer evidence. The Windows collector alone does not attest certificate identity or independent review; an approved collector service must retain those separately. Use no proxy, redirects, retries or account keys. Never run the legacy Windows owner consent flow to bypass the approval requirement. No GitHub Actions job has been authorized or dispatched in this issue.

From repository root, with the original pinned ONECLICK ZIP:

```bash
W8_ONECLICK_ZIP=/absolute/path/to/AEGIS_W8_ONECLICK_FIRST_VINTAGE_20261113.zip
export W8_ONECLICK_ZIP
python -I -B development/w8/live/collector_contract.py verify-synthetic --archive "$W8_ONECLICK_ZIP" --out /new/contract
python -I -B development/w8/live/run_candidate.py probe --archive "$W8_ONECLICK_ZIP" --out /new/probe
python -I -B development/w8/tests/test_issue4_gates.py
python -I -B development/w8/tests/test_issue3_candidate.py
python -I -B development/w8/tests/benchmark_issue4.py "$W8_ONECLICK_ZIP" /new/benchmark
git show 2a53636a2b23a4fbd48f22210d565e65e1212b50:development/w8/live/run_candidate.py > /tmp/w8-issue3-original.py
python -I -B development/w8/tests/reproduce_issue4_before.py /tmp/w8-issue3-original.py
```

Set `AEGIS_BASE02=/new/benchmark/runtime/W8_ONECLICK` and run that directory's `W8_DATA_02/test_roles.py` with `python -E -B` for the frozen regression. Set `AEGIS_W8_ROOT` to the same root for `development/w8/tests/test_clock_boundaries.py`. The old full-scale benchmark was run with the same benchmark script before changing the runner; the new one uses the same files, chronology and 99 synthetic current rows per asset. No model or training cache change was needed.
