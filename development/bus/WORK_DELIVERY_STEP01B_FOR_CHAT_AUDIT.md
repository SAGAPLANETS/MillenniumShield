# Act 1 · Step 01b · Work → Chat independent audit

Base `eb1ba3a31d57d085218f5b44c8bd7b34a8ad799e`; branch `dev/act1-data-bus-and-collectors`. Verified base CI Run 43640789608 success separately. No modified release assets, frozen algorithms, collectors or trading code.

| Scope | Work result |
|---|---|
| New SQLite suite | PASS 11/11, Python 3.12.14 Linux. |
| Inherited A6/W6 | PASS: A6 ledger 10/10, execution validation 6/6, optimization 5/5, localhost HTTP 7/7, coexistence (S1/W8/A6) exit 0. |
| WAL behavior | PASS: two pinned readers retained one snapshot while writer committed; competing writer reached busy timeout; pinned checkpoint 0 of 2 frames, caught up after readers closed. |
| Recovery and schema | PASS: injected migration failure rolled back application/version and DDL; subprocess exited 71 inside open transaction and its write was absent on reopen. integrity_check=ok and foreign_key_check=[]. |
| Native Windows/filesystem | NOT_TESTED; local Linux filesystem used; Windows fixed-volume guard present. |
| Real sources/account/trading | BLOCKED / out of scope. No market requests and no trade. |
| GitHub CI | PASS: exact-head `e7a2dfe36a94b40ff9a4f7df2e79f98042894b72`, [Run 43657057150](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43657057150), Job 132637804148, Artifact 14137972635. Full checkout, Python 3.12, offline replay and integrity gate succeeded. Artifact ZIP verified SHA256 `663f1d0645846dee0bef61f9f934a039b735a0a42a4c44c1a1152e0e62a6ee72`. Draft PR #10 targets the audited development base only and was not merged. This receipt commit changes no runtime or workflow bytes. |

Schema SHA256 `a024925bf5bd0a9f2c2100601355655050676a18ee94032d11288e6c75541394`; v1 DDL migration SHA256 `2265359b9aec344ee6e08b9e89ba7f7f885e362a617248028d02b76e92e67a7d`. Full stdout, stderr, exit codes, HTTP transcripts, test environment and hash manifest are under [evidence](evidence). Initial SQLite run had 3 errors: the result foreign key referenced a non-unique Vintage ID. Original logs retained under evidence/first; repaired via a unique Vintage ID, not unique issue time; restored integrity and valid maturity inserts.

Reproduce with `bash development/bus/replay.sh /new/evidence-dir`; [data contract and interfaces](README.md). Local scratch is not a full Git checkout; relevant Python sources were recovered by fixed GitHub blob, and existing W6/S1 support sources were checked against the fixed blob. Fixtures are checked by their inherited pins. GitHub job performs full checkout on its own runner. Schema v1 keeps historical ingest order, source classes and three distinct clocks; no genuine PIT or trading clearance follows from this test run.

`PIT_VALID=0 / REAL_ACCOUNT_VALIDATED=NO / PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE / FORMAL_TRADE_PERMISSION=DENY / AUTO_TRADE=PROHIBITED`. Work stops at Step 01b; Step 02 and Step 03 remain gated. Formal release stays HOLD.
