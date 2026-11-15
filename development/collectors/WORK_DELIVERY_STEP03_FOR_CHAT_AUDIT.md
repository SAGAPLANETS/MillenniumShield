# Step 03 — Work delivery for Chat independent audit

Authorized [Issue #11](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11), development base 3be4964694c35dcca0728067086336b34f51335d and untouched Step 02 implementation c5a30176ea2d5ea3c9fdc34183e6873f474f0436. New branch dev/act1-step03-macro-collectors. Step 04 not started.

| Layer | Verdict |
|---|---|
| Macro parsers / session / PIT controls / rollback | PASS_OFFLINE: 10 tests, synthetic fixtures |
| Untouched Step 02 | 9/9 on cryptographically checked v2 baseline; 8 behavioral cases also on the new v3 bus. Original 1→2 exact-version assertion is executed only on v2 by design; new test exercises 2→3 rollback/recovery. |
| Step 01b/A6/W6/S1/W8 | Original bus 11/11; A6 ledger/validation/optimization 10/6/5; W6 localhost HTTP 7/7; inherited S1/W8/A6 co-existence replay exited 0. |
| Macro live network | BLOCKED_REAL_SOURCE; this execution domain and prior OKX-only approval do not authorize macro hosts. 0 real market GETs, 0 real records. Public provider docs consulted separately. No inference about provider availability in an approved domain. |
| Windows | NOT_RUN |

Run from repository root: `bash development/collectors/replay_step03.sh NEW_DIRECTORY`. A clean checkout must contain the baseline in Git history. It records stdout, stderr, original exit codes, SHA256SUMS, raw mock responses and SQLite backup, source identity check and inherited HTTP outputs. Mock SQLite integrity_check=ok; foreign_key_check empty. Schema SHA256 9b97ddf37d34c3a18fd32dc5eebe71c5d05cb028a78739c4d3c39b253b9b5558. v1/v2 DDL hashes unchanged (see mock_evidence.json); v3 DDL SHA256 e9b75d0ff6a23931c7ba7bd77071780096b69bf497d76c92dbcf8779c377f841. Step 02 historical real run 43661835045/14140611257 remains separate; it was not rerun or relabeled.

Source contracts: [STEP03_SOURCE_MAP.md](STEP03_SOURCE_MAP.md). A separately approved deployment can schedule `python development/collectors/macro_collector.py run --db DATABASE --feeds APPROVED_FEED_NAMES --cycles N --approval-record APPROVED_ID` (1–100 cycles, poll sweeps ≥15 minutes and BLS actual feeds ≥4 hours each). Single approved process per budget; no process-wide quota substitute or concurrent-poll guarantee. Requests use fixed HTTPS hosts, no redirect following, no proxy, bounded body and timeout, one retry for transport failures, HTTP 429 or 5xx. Review remaining permitted attempts and rollout authority before enabling. `status --db DATABASE` uses read-only SQLite and as-of data. Daily observations and verified actual release vintages are separate notions; data missing source time cannot produce a verified surprise. Use separate test/deployment databases; first-publication timestamps remain NULL for public feed samples unless separately verified and recorded.

Risk items: official live HTML, API and CDN shapes not smoke-tested; DXY/QQQ/SOXX/GOLD/consensus unavailable; FOMC statement handling limited to calendar-linked regular dates/recognized target range text. Only ordinary U.S. equity core sessions for 2026–27 are modeled; other feeds report market UNKNOWN. Keep PIT_VALID=0, REAL_ACCOUNT_VALIDATED=NO, PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE, FORMAL_TRADE_PERMISSION=DENY, AUTO_TRADE=PROHIBITED. Stop for Chat independent audit; no release or draft PR changes.

## Remediation after Chat independent audit

Previous implementation a8a08b7f877176a3e8c990f8cd0b70baa9bfa1e1 and evidence tip 22e680839c12e228ff2a0a875b8d6e0be6f27058 remain immutable. Follow-up is development-only on the same branch, under AUTHORIZED_STEP03_REMEDIATION_ONLY. STEP03_FULL_ACCEPTANCE=HOLD; STEP04=NOT_AUTHORIZED.

| Audit item | Offline result | Live result |
|---|---|---|
| Liquidation summary | Coverage, amounts and ratios validated, OKX subset cannot claim global | UNAVAILABLE / BLOCKED_REAL_SOURCE |
| ETF net flow / stablecoin supply | BTC vs ETH, signed daily flow, 30-day supply delta and append-only revisions validated | UNAVAILABLE / BLOCKED_REAL_SOURCE |
| Step 02 warm-up | 152 closed consecutive bars on both assets and all five intervals; multi-page and 300-row responses, 48 hourly OI, irregular settlement-only history, and gaps covered by tests | BLOCKED_REAL_SOURCE; no current expanded-scope verification |
| Causal receipt bridge | NULL first publication can be used after a reviewed direct receipt; pre-receipt cutoffs and invalid clocks rejected; retrospective import labeled separately; revisions not overwritten | PIT_VALID=0; no new prospective certification |

Changed workflow and new replay script, schema v4 addition, three bounded adapter/query modules and one remediation suite, plus this handoff and source-contract documentation. Frozen Step 02 and original Step 03 module/tests are unchanged. Full replay runs exact historical suites on their archived schema, and behavior suites on v4, plus Step 01b/A6/W6/S1/W8. Reproduce via `bash development/collectors/replay_step03_remediation.sh NEW_DIRECTORY` from a checkout containing the fixed history. The output captures original logs, exit codes, checksums and SQLite backup. Local targeted remediation: 11/11. Audited v1–v3 migration hashes unchanged; v4 DDL SHA256 0429017aeb2c2b62a69bc0d676e55ff0428598b10791e75b70b8a7b27d9266f7, schema SHA256 e17b6d79ccf5360ce61a9f40e48f90a01ae0da85f9bd66f729b46c14cdc4b697. v3 upgrade, failed migration rollback, and reopened v4 with old bytes covered.

[Source scopes and authorization](STEP03_REMEDIATION_SOURCE_CONTRACTS.md) lists candidate domains, endpoints, budgets and permission limitations. Current real GET count: zero; Windows NOT_RUN. Retain all denial states stated above. Evidence-only CI receipt will bind the final implementation SHA; no Step 04 work.

### Fixed-head CI receipt

Implementation SHA `2958a03f52a2fae923bced6879974d1295efda7a`. [Run 43706479244](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43706479244), [Job 132788559815](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43706479244/job/132788559815), [Artifact 14158980273](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43706479244/artifacts/14158980273): success. Downloaded archive SHA256 `9e896b559131c74a29a9278ebc2c45ad7a1b03e4a8e576c48d6d9fc0066ab0a2`; 107 member checks, all 15 original exit codes zero. [Recorded raw job log, tests, hashes and SQLite check](../bus/evidence/step03_remediation/). CI suites: remediation 11/11; frozen Step 02 9/9 and v4 compatibility 8/8; frozen Step 03 10/10 and v4 compatibility 9/9; original bus 11/11; A6 21/21; W6 localhost 7/7; S1/W8/A6 coexist exit=0. The actual v3 mock snapshot from the prior audited artifact was also upgraded on a copy; all 14 preexisting data tables compare equal. v4 SQLite checks passed and the original v3 artifact was not changed. No real GET ran.
