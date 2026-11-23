# V1 Capability A/B safe research staging — 2026-11-24

Base commit: `431aa3c035d3fb491d3f05629c85c1efd5f791d5`.
This branch intentionally contains **only two standalone, non-runtime-wired research components and their tests**.
Do not merge blindly into `main`: `main` is behind the V1 business baseline.

Source: Google Drive `MillenniumShield_V1_Unified_Baseline_PlanB_CapAB_20261124.zip` (research A/B files).
This GitHub snapshot adds three narrowly scoped defensive fixes:
- Stale verified-liquidation input must ABSTAIN (never contribute to computed squeeze risk).
- Pure function contract validation is **not** source authentication or OOS proof; labels must not say COMPLETE_VERIFIED or OOS_VERIFIED for caller-supplied claims.
- Invalid baseline probability (>1) or reversed forecast price bounds must ABSTAIN.
- Adds 4 negative regression tests.

Verification in isolated full V1 working copy with nonfrozen source manifest updated:
**86/86 offline Python tests pass**, including 30 assembly, 24 Step04, 6 A, 6 B, and 20 Step10.
This does **not** certify predictive edge, data provenance or Windows operation.

No live provider requests were made. No private keys, accounts or trading endpoints were touched.
No frozen core algorithms, DB schema, `main`, or live application integration are changed by this staging branch.

Safety remains: PIT_VALID=0; STEP05_REAL_FORECAST=ABSTAIN;
REAL_DIRECTION=WAIT; FORMAL_TRADE_PERMISSION=DENY; AUTO_TRADE=PROHIBITED.

Remaining: separate code-review of upstream integration, secure real-receipt verification and measured OOS evaluation;
Plan B HTTPS/DNS reachability, fresh real six-track data, Step04 real gating, Windows native QA.
