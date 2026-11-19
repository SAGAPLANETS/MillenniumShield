# Step08 Work independent audit — P1 fix required before candidate acceptance

Scope: Draft PR #14; fixed CI commit 3afc440a2ad695ad072db53e4d2ad55c574bc110, implementation 99a9557cf18f0354a779594869ce89c0b3746ad6. Work is the independent reviewer of Chat's implementation. Original PR remains draft/unmerged. This branch is isolated from the author branch.

## Original evidence independently checked
Run 44384132252, Job 135083955903, Artifact 14465270371. Actual ZIP downloaded, CRC OK, all SHA256SUMS entries checked, original 17 cases passed on Work Python 3.12.14. Archive SHA256 d4294a19cfe7e64b4220035ac282ed144bf730cb5c663b5d23e2967a5bb805c1. run.txt binds workflow 3afc440... to checkout 99a9557...; logs report Python3.12.16/SQLite3.46.1 and exit0. This original green suite missed the three adversarial cases below.

## Findings and narrow fixes

| ID | Severity | BEFORE reproduced result | AFTER requirement |
| --- | --- | --- | --- |
| P1-01 | P1 | Same instrument/side/final mark but different contract multiplier accepted for ranking. Contract nominal units were absent from comparison identity. | Require equal multiplier and start time. |
| P1-02 | P1 | Candidate-only intermediate Mark=2400 with same final Mark=1800 still accepted as a same-condition comparison. | Require exact same ordered BOT_START/PRICE_MARK timestamp/price observations; do not infer missing intrabar paths. |
| P1-03 | P1 | Candidate B marked equity99.87 passes minimum_final_equity99.85 although exit-adjusted equity99.834 fails it; eligible=True. | Retain marked-equity guard and additionally apply MIN_EXIT_ADJUSTED_EQUITY to declared unwind costs. |

Three new assertions against unmodified engine: failures=3, errors=0, exit1. Five other initial adversarial checks passed. Logs preserved locally as before-red.log; CI reconstructs the fixed old engine and reruns precisely these three tests with expected failure, without patching frozen A6. No assertion is deleted to obtain PASS.

## Independent accounting and optimizer analysis
Frozen A6 formula:
total_pnl = realized_gross + open_unrealized + executed_fees_signed + funding_signed.
completed_grid_profit + unpaired_pnl = total_pnl; scenario_equity = net_external_flows + total_pnl.
net_external_flows includes original principal, strategy investment, margin additions less margin reductions and profit withdrawals. These are not trading profit. LONG/SHORT mirrored FIFO partial closures are independently recalculated: a .02 opening (.01 at1800 and .01 at1820), .01 FIFO close at1810 and final Mark1840 produces signed gross .10 and signed unrealized .20. Fees -.03 and net Funding -.02 lead to LONG .25 / SHORT -.35. Deposit20 and withdrawal5 give equity115+PnL; unwind assumptions charge .0368 once on the .01 remainder. Independent tests cover signed Funding, duplicate/positive fee, cumulative partial-fill overfill, margin addition not increasing order quantity, and explicit frozen order-size mismatch.

Step08 already ranks by total marked PnL minus hypothetical future fee/slippage on remaining notional, not paired profits. Paired-positive but total-negative candidate stays worse after deposit. This ranking distinction is confirmed, not rewritten. lotSz floor and executed-size/order cumulative checks use Decimal plus frozen A6 enforcement. Prior executed fees are not charged again at exit.

## Local verification
Python3.12.14: 38/38 PASS = original Step08 12 + new independent11 + frozen A6 grid10 + A6 optimization5; exit0. Original freeze hashes remain:
- A6 grid.py df782931830afa76739f1f0a9e563744fa2170c241e7d2af323675a89fdfbb69
- A6 optimization.py f265216fe7814f8eb370080c197a2b73f0f7393026320714d669a1317ada27e6

The separate fixed-source isolated CI supplies actual Run, Job and Artifact in the Work handoff. Check both negative reproduction exit1 and final suite exit0. No CI success is inferred from local tests. Source commit is the parent of the CI-only commit.

## Remaining limitations
- All ledgers are synthetic event inputs. No executable grid price-path matcher, queue, actual fee schedule, market data or exchange account is verified. grids is a label, not proof of constructed grid geometry.
- Sparse common marks do not establish worst intrabar exposure or exchange liquidation safety. Funds may enter at different times across candidates; PnL is flow-neutral but exposure/equity eligibility depends on supplied funding. This is conditional capital-path comparison, not equal lifetime capital utilization or capital-adjusted return.
- Fees may be explicitly zero in synthetic assumptions; the module proves presence/sign/link consistency, not actual fee rates. Exit assumptions can vary by candidate; user must compare equal costs to assert same-cost economic advantages.
- Additional margin can improve a denominator without improving trading PnL; no real minimum margin or MMR is admitted. Remaining/unfilled orders and unavailable liquidity need a separately validated execution model.
- No economic edge, calibration, PIT or live safety claims follow from synthetic ranking.

Verdict: original candidate HOLD_P1; patched branch WORK_SELF_TEST_ONLY / CANDIDATE_STEP08_P1_FIX_FOR_CHAT_REVIEW. No P0 found in covered scope; unknown inputs remain unproven. No Step08 full product acceptance. PIT_VALID=0; REAL_ACCOUNT_VALIDATED=NO; PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE; FORMAL_TRADE_PERMISSION=DENY; AUTO_TRADE=PROHIBITED; STEP09=NOT_AUTHORIZED.
