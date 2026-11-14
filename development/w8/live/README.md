# W8 Issue #3 · isolated research candidate

> Issue #4: real admission is disabled. See [trust and collector contract](ISSUE4_TRUST_AND_COLLECTOR.md). The Issue #3 issue/score examples below are historical interface references.
Requires Linux and Python 3.12 standard library. Run from the repository root. Supply the original ONECLICK ZIP (not a repacked copy); the entry verifies its entire SHA256 before extracting it into a **new** run directory. It replaces only the extracted role adapter with the independently audited Issue #2 candidate. No installation into, or writes to, the formal updater tree.

```bash
archive=/path/to/AEGIS_W8_ONECLICK_FIRST_VINTAGE_20261113.zip
python3.12 -I -B development/w8/live/run_candidate.py drill --archive "$archive" --out /path/to/new-drill
python3.12 -I -B development/w8/live/run_candidate.py probe --archive "$archive" --out /path/to/new-probe
W8_ONECLICK_ZIP="$archive" python3.12 -I -B development/w8/tests/test_issue3_candidate.py
```

`probe` records this Work environment’s known blocked route and exercises the original Windows observer platform gate without opening a socket. It is **not a general network test**; it returns 2 by design. `drill` writes only `SYNTHETIC_REPLAY` and uses a synthetic ledger clock. A numeric research estimate does not remove `direction=ABSTAIN`.

If an approved, managed collector becomes available, have that execution service capture the two endpoints in the probe report at the latest hour close. Use the frozen DATA-02 collector on a suitable approved Windows executor or an independently approved equivalent; this Linux entry reads captures, it does not send GETs. One attempt per asset, no redirect/retry, body cap 262,144 bytes each. Keep `START.json`, `MANIFEST.json`, `1/response.bin`, `1/receipt.json`, `2/response.bin`, `2/receipt.json` and the original scope/attempt evidence. The authorization and independent capture review must stay outside this runner. No workaround through a browser or proxy.

The collector produces the frozen capture format `OBSERVER_WINDOWS_CAPTURE_V0_2` (interchange schema name, not proof of Windows). The independent reviewer checks original bytes, HTTP/TLS identity, executor, scope and exchange times, then provides an independently bound review digest through the approved channel. Review has `decision=ACCEPT_LOCAL_CAPTURE_FOR_RESEARCH`, `purpose=FORWARD_INPUT` or `FUTURE_TRUTH`, `manifest_sha256`, `start_sha256`, `scope_sha256`, `review_record_id`, `external_approval_record_id`, `executor_identity` matching START’s `machine_claim`, and `reviewed_at` UTC. A digest is integrity, not proof of who approved; deployment requires an independently trusted channel for that digest. Passing names or creating a local JSON file does not grant authority.

```bash
python3.12 -I -B development/w8/live/run_candidate.py issue --archive "$archive" \
  --capture /approved/current-capture --review /approved/current-review.json \
  --review-sha "$independently_verified_digest" --out /path/to/new-issue
```

Run promptly after the latest hour closes. Report is ABSTAIN if either pair does not have 99 contiguous confirmed rows, has a different hour axis, has an expired anchor, or cannot provide a full five-horizon estimate. The staging SQLite file is quarantined on failure; consumers only accept the atomically published `vintages.sqlite`. Windows native, real-source latency, and natural scoring remain separate acceptance gates.

The issuance report binds each target to a `vintage_id` and `target_key`. At maturity, the authorized collection service must obtain a separate, independently admitted future two-asset Trade capture covering the target (including the close at its start and the close at its end); for all five targets one capture can be obtained after +24H if it covers every target. The same two-GET budget per approved run applies; no authorization carries forward automatically.

```bash
python3.12 -I -B development/w8/live/run_candidate.py score --archive "$archive" \
  --ledger /path/to/issued/vintages.sqlite --vintage "$vintage_id" \
  --capture /approved/truth-capture --review /approved/truth-review.json \
  --review-sha "$independently_verified_truth_digest" --out /path/to/new-score
```

Before expiry the scorer returns `NOT_MATURE` before reading truth inputs. Candidate-only scores cannot be appended to the frozen official scoring ledger or treated as real forecast validation.
