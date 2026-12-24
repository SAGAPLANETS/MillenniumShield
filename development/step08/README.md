# Step08 — deterministic flow-neutral grid equity research (isolated draft)

**Freeze**: base `0217e5d586c07ad29954a21f19940d32800aa58e`. Chat directly implemented this draft under user's instruction; it is **not** an independent Work → Chat review. Old A6 grid/optimization, Step03–05 and schemas are unchanged.

## Purpose

The frozen `development/a6/optimization.py` calculates daily marked `net_equity_change` but selects a candidate by the sum of **paired net profits**. This is a poor objective when one candidate accumulates larger unpaired losses. This new module **does not edit or replace** A6. It compares candidate A6 synthetic ledgers by **total marked PnL less explicitly assumed exit fee and slippage on still-open exposure** (cash flows excluded). It refuses missing execution fees and misaligned order-size steps; all previous execution is read from the A6 ledger engine, not invented from K-line candles.

## Important boundaries

* Only synthetic A6 event ledgers are accepted; no real-account data, external price/fee feeds, or trade execution.
* Snapshot-only equity is **not** a liquidation proof: no maintenance margin, order book, queue depth, slippage observed ex post, overnight funding estimate, hidden commissions, basis or leverage tier calibration.
* `exit_fee_rate` and `exit_slippage_rate` are *declared hypotheses* for a possible immediate full exit, **not exchange fills**; all recorded fees/funding are already in the A6 marked PnL. Estimated exit costs are charged **once** only to the remaining notional.
* `lot_size` and `requested_order_qty` are research inputs, not OKX instrument rules or live quantity. Both and each fill are explicitly checked. Fractional order requests are **rounded down**, never to nearest.
* Comparisons require same symbol, side, as-of time, starting equity and mark; contributions/withdrawals are neutralized, not treated as profit.
* Max sampled notional-to-equity is a *sampled exposure guard*, not a strong liquidation or MAE safety bound. Ranking is among synthetic eligible candidates only, `true_optimum=NOT_IDENTIFIED`.

Local offline run: `python -m unittest -v development.step08.test_equity`. Call `development.step08.equity.compare(raw_json_bytes, sha256_hex)` from an isolated research harness.

**Retained policy**: `PIT_VALID=0`, `REAL_ACCOUNT_VALIDATED=NO`, `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`, `FORMAL_TRADE_PERMISSION=DENY`, `AUTO_TRADE=PROHIBITED`; Step05 real forecasting continues ABSTAIN, Step06 remains NOT_AUTHORIZED. This is only a Step08 offline engineering candidate, and Step09 is not started.
