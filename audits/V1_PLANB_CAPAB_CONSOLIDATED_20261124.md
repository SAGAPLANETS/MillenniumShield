# V1 Plan B + Capability A/B consolidated code staging (2026-11-24)

This is the **first GitHub integrated-code staging branch** combining:
- V1 business baseline `431aa3c035d3fb491d3f05629c85c1efd5f791d5`
- Safe Capability A/B research code and four negative tests from draft PR #22, commit `fe7226e9455d81a1659b565c31b548ef03c85086`
- Latest Issue #23 Plan B streaming byte-accounting / DNS fail-fast / provenance isolation and V1 API+HTML modules, originally in Google Drive `MillenniumShield_V1_Issue23_StreamCount_Fixed_20261124.zip` SHA256 `3b5c9feaa7d80a71ee56c300e98eb77eeddeb27a33fc3c556c6d8f8609ea1456`.

## Scope
Seven nonfrozen V1 assembly files updated against PR #22. Four A/B research files remain unchanged from the PR #22 staging branch. Frozen collectors, Step04 math, Step05/06 safety gates, Bus schema, account API, and `main` remain untouched.

Manifest records 94 tracked source paths including updated A/B source SHA256, byte sizes, and PR #22 staging identity.

## Independent verification
In the full locally assembled ZIP working tree, after replacing the four A/B files with the **exact Git Blob bytes** of PR #22 and updating only their source-manifest entries:
`python -m unittest -q development.assembly.test_assembly development.regime.test_step04_regime development.regime.test_capital_flow_detector development.forecast.test_external_event_quantifier development.step10.test_ws_connector`
**87/87 PASS**, exit 0 (31 assembly + 24 Step04 + 6 A + 6 B + 20 Step10). Python 3.13/Linux; Windows 10+Python 3.12 native NOT_RUN. Some `ResourceWarning` about unclosed SQLite handles appeared: non-fatal but requires cleanup review.

Seven staged assembly Git Blob hashes were checked against exact tested files. **No new HTTP GET, no real account access, no trading.**

## Operational limitations
- The 6-track OKX Plan B real batch remains `REAL_DATA_NETWORK_BLOCKED` due sandbox DNS gaierror. Historic archive is 99 closed bars per track; Step04 requires 152 per track. Offline synthetic 152/160 tests do not equal real provenance proof.
- This integration is a **draft** and not deployed, not merged to `main`; source manifest & trusted receipts require separate engineering review.
- A/B are optional research-only modules, not real predictive edge or reliable direction. Their `INPUT_CONTRACT...PROVENANCE_UNVERIFIED` and `SELF_REPORTED_CALIBRATION_NOT_INDEPENDENTLY_VERIFIED` labels must not be mistaken for source/OOS validation.
- Maintain `PIT_VALID=0`, `REAL_ACCOUNT_VALIDATED=NO`, `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`, `STEP05_REAL_FORECAST=ABSTAIN`, `REAL_DIRECTION=WAIT`, `FORMAL_TRADE_PERMISSION=DENY`, `AUTO_TRADE=PROHIBITED`.

Next engineering gate: careful code-review of merged stage, fail-closed source authentication and budget counting, approved network diagnostics, then teacher-authorized 6-GET limited fresh OKX batch; never silently proceed to live trading.
