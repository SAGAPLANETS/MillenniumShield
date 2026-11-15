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
