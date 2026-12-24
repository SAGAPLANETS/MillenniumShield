# W8 Gemini cross-review: independent Chat verification
Date: 2026-11-14. Scope: code + offline tests only. **DO NOT RELEASE**. User need not download or execute anything.

## Reproduced, not merely inferred
- Original W8 ONECLICK source restored from `AEGIS_W8_ONECLICK_FIRST_VINTAGE_20261113.zip`. Targeted GitHub overlay `20261113.3` `roles.py` was reconstructed in a separate scratch tree with byte-accurate SHA256 **9dfa4b1d53eced63dbef9b2118f4af980179d313492717942a1b0babfe17474b**. The original ZIP remained untouched.
- Original W8 DATA02 scoped offline unit suite **8/8 PASS** with patched version (Python 3.13, not Windows).
- Independent synthetic millisecond negative control: old feature issued timestamp text (.123Z vs .123000Z) reproduced **DUAL_CLOCK_CONTRACT**; corrected `roles.py` issued a valid synthetic bundle yielding `INSUFFICIENT_EVIDENCE` rather than the mismatch.
- Five further independent scoped assertions PASS: downsteam converts str training keys back to int; anchor/issue/target windows are strictly ordered; two-string clock comparison remains in admission and frozen visible_source although normalize populates both from one receipt; score is candidate-only; original ONECLICK source ZIP does not contain user Windows live capture bodies.
- **Not done:** no real Windows 1H captured bodies or raw response receipts in available original source ZIP; no true live prospective vintage; no natural truth; no real score; no continuous S1.

## Gemini observations: corrected severity and recommended action

1. `admitted_pair()` compares `claim != available_at_claim` as raw string. **Real potential fragile representation**, BUT `W8_DATA_01.normalize()` sets both from the exact same `receipt['response_received_utc']` string. No proof this was responsible for the 2026-11-13 observed issue. The frozen `visible_source()` *also* compares raw strings, so a roles-only change would not complete semantic interoperability. **Work: introduce a targeted negative control for a normalized/unnormalized receipt pair, trace original importer and frozen consumer, avoid touching frozen upstream files, preserve hash identity; fix only with a proven case and measured invariant.**
2. ETH/BTC `event_time` axis string comparison and 1-bar skew: **an intentionally fail-closed check**, not automatically a bug. Silent intersection may hide extra/missing data, change horizon/anchor and falsify admission. **Work: reproduce the skew, choose explicit ABSTAIN or a separately tested common-anchor selection that preserves freshness and source identity; do not auto-intersect now.**
3. Gemini feared `str(j)` training bundle keys would cause KeyError. **Disproved for current downstream:** `aegis_w8_bridge.prediction` explicitly restores `int(j)` and checks training IDs.
4. Gemini claimed `target_lead_hours=1` is necessarily an inconsistent training/serving offset. **The current downstream contract is internally aligned:** `target_for()` uses `anchor+1h`, `target.end=start+h`, and requires `issued<start`. **But real product requirement remains open:** issued just after anchor means an entire immediate hour is not forecast by the so-called "1H" window. Review truthful horizon labels and whether to add an independent imminent-period nowcast, without silently rewriting frozen training targets.
5. Gemini claimed `truth_score` would fail on a **pre-issued anchor**. **That premise does not apply to this forward target:** target.start is strictly later than issued, so scoring rows in `[start,end]` are future. Parent `candidate_score()` separately checks `len(rows)==h+1`, raw capture provenance, natural maturity, receipt clocks, and prevents reuse of forecast-source bodies. Do not remove this safety gate.
6. **Critical grading point missed by Gemini**: `candidate_score()` outputs `forward_score_admitted=False` and `W5B_REAL_SCORE_APPEND=False`. Even a successful 1H posthoc candidate score is **not** a formally validated forward score.
7. W8 1H target from an issued-at-anchor+20s example: anchor `01:00:00Z`; issued `01:00:20Z`; target `02:00:00Z` to `03:00:00Z`. Thus a naturally completed 1H target is NOT just 1h after that issue; later truth must be newly captured with its own receipts.
8. Gemini says OKX interface is "100% available" and the sole blocker is clock representation; this is **not proved by 2/2 sampled GET and one clock failure**. 1H continuous coverage, eligibility, reliable service and remaining failures must be tested.
9. S1 fail-closed response to transient errors is consistent with original short acceptance contract; any continuous retry design must maintain BLIND, stale truthfulness, finite GET budgets, legal/host requirements, and zero trading. `winsound.Beep` is not guaranteed delivery and cannot replace remote phone notification.
10. A6 `HISTORICAL_IMPORT_UNVERIFIED` being reconciliation-only is currently a conservative design, not automatically a defect. New conditional scenario mode needs explicit trust and data-integrity isolation; no synthetic-to-real promotion.
11. Gemini's 50 nonoverlapping windows/20 events is an **unsupported universal threshold**, especially for tail probabilities; future model-validation plan needs an explicit power/calibration analysis, not a magic fixed number.

## Single next Work development objective
Use current W8 ONECLICK + DATA01/DATA02 + BRIDGE original pinned files. Build a **source-preserving, offline reproducible W8 issuance path using real raw 2026-11-13 Windows 1H receipts only if those genuine bytes are accessible**. Otherwise faithfully use synthetic/normalized contract tests and mark `REAL_CAPTURE_NOT_ACCESSIBLE`, not forge real receipts. Include:
- Existing 20261113.3 clock regression in a completely isolated source root, plus explicit millisecond/microsecond receipt and two-asset close-boundary negative controls.
- Verify entire `capture -> normalize -> build -> make_forecast -> W8VintageLedger` contract for **all five horizons**, including horizon meaning of skipped immediate hour and stale/ABSTAIN.
- Score only after natural target end with *new* raw receipt; distinguish `CANDIDATE_POSTHOC_SCORE_NOT_INDEPENDENTLY_ADMITTED` from true W5B admitted real score.
- Preserve strict no auto-trade, no keys, no bypass of external restrictions or platform-managed policy, no user Windows manual work during development.
- Independent Chat must reproduce fixed deterministic tests and source identity before any main/latest.json release. The 20261113.3 official manifest stays unchanged pending PASS.
- S1 resilience may be a separate parallel bounded task after W8 scoped gate, not bundled into unrelated W8 patch. Do not launch a new A7 or W9.

## Actual available evidence state
`OFFLINE_W8_BASE_TESTS=8/8_PASS`, `OFFLINE_INDEPENDENT_PROBES=5/5_PASS`, `OLD_CLOCK_FAIL_REPRODUCED=YES`, `NEW_CLOCK_NEG_CONTROL=PASS`, `LIVE_VINTAGE=NOT_PROVEN`, `FORWARD_TRUE_SCORE=NOT_PROVEN`, `WINDOWS_NATIVE_FOR_THIS_REVIEW=NOT_RUN`.

This review is NOT a Work execution report, release, live data authorization, or a guarantee of market prediction accuracy.
