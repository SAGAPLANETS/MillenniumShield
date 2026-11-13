# MillenniumShield-Updates

Private source-update channel for **《千禧年之盾完整版》**.

## Scope and status (2026-11-13)

- GitHub repository: **Private**; no exchange API keys, GitHub tokens, account records, or trading credentials belong here.
- Baseline installer package: `20261113.1` (separately distributed once; **not** downloadable from this GitHub repository yet).
- First published increment: `20261113.2`, **documentation-only**; it does not alter S1/W8 runtime code.
- Windows S1 ETH Trade/Mark pilot recorded 8/8 HTTP200 valid observations on the user's own PC. This is not continuous-monitoring, alert-delivery or predictive-validity acceptance.
- W8 first live forward forecast: **NOT VERIFIED**.
- GitHub private update on the user's own Windows: **NOT YET END-TO-END VERIFIED**.

## Publish protocol

1. Base release stays immutable; separate persistent `data/` keeps local market evidence and forecast records.
2. Publish changed UTF-8 files under `updates/v<VERSION>/files/<application-relative-path>`.
3. Compute SHA256 from each exact UTF-8 file byte stream and place it in `releases/latest.json`.
4. **Update `releases/latest.json` last**. The local manager validates patch SHA256, base version and per-file release integrity before atomically switching versions. Unknown/binary or path-traversal updates are rejected.
5. No remote auto-execution: the user explicitly launches `UPDATE_AEGIS.cmd` and confirms; private GitHub access stays in the user's local GitHub CLI credential store.

All source changes must undergo normal offline review before a production claim. Repository access does **not** constitute permission to use any specific market provider, and no component is authorized to place trades.
