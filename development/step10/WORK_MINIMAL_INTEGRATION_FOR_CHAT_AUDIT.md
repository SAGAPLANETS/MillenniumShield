# Step10-B minimal WSS/Bus candidate — Work delivery

## Scope and pins
Base/source of verified smoke: 06a6e1a4332c28419d2ffde3b06b1f103756246f.
Prior Run44877162049 / Artifact14696457044 independently downloaded; ZIP SHA256 a800b47345f555667b442b11048c19465d56119e791b1526466f46420a6919f9 and CRC checked. Report records4 ACKs,60.001s,52591 data records,52595 application frames. Only four first-frame samples and aggregates were retained, NOT all52591 original messages. Each of the four sample hashes was independently recomputed.

PR20 remains857a2c846e0425a39e0a01630a1dbf1a41cb4711, PR21 remainsdc8f1440d667b385c1285d1a46a57c230da85a61, draft/unmerged. New isolated Work branch only. No modifications to A6, bus v1–v4/schema, Step10-A, original ws_smoke.py or REST collectors. No Gemini1253-line architecture, new HMAC/token/TLS framework or arbitrary frame_reader.

## Minimal implementation
- ws_connector.py: imports fixed smoke URL/SUBS; standard CA/hostname TLS validation through websockets16.0. One connection object owns send/recv. Disables proxy and redirects. Closed connection clears four ACK/data states; every reconnect sends the same four subscriptions.
- New pure WS mapping verifies every batch row before normalized transaction. Full UTF-8 application message bytes + SHA + actual receipt time/session/sequence remain in raw_payloads even if decoding fails. ACK, application pong, server error and market data separated. HTTP status isNULL for per-message WSS records, not fabricated200.
- Trade rows use px/ts/tradeId; Mark rows use markPx/ts. All rows in frame map to market_snapshots with exact TRADE/MARK basis. Same-ms different trades use separate record keys. Trade volume remains in raw payload; Mark volume never invented. No claim of complete exchange Tick history.
- Frozen Bus provides WAL, single-writer transactions, schema verification and read-only views. No JSON hand-carry between production components.
- Four-track health checks exchange time, receive time and monotonic age; >120seconds isBLIND. Four ACKs alone cannot restore health. Duplicate data doesn't refresh freshness. Parse/conflict failure disconnects state. Database old health is never adopted on restart.
- Heartbeats persist independently at <=1Hz while processing; blocked recv wakes within20seconds. Existing enumERROR representsBLIND, with explicit per-stream state in raw local-health payload. Consumers must read current health/TTL and source/session; old OK row alone is not a trust grant.
- Runtime defaults:60seconds, at most3 connections,100000 application frames and64MiB message bytes shared across reconnects; reserves one maximum262144-byte frame before recv. 1second reconnect backoff, no fallback hosts/private endpoints. These are application limits, not physical wire guarantees. Source modes isolated by database.
- CLI creates a NEW isolated database only. Explicit --run-public-wss flag; existing execution-domain permissions still apply. Ending/closing always checkpointsBLIND rather than claiming ongoing health.

## Step10-A read-only interface boundary
Sink.research_observations() supplies instrument,TRADE/MARK,price,event_at,received_at,raw_id,record_key,source_type and all DENY/PIT0 flags; sentinel_admission=NOT_INTEGRATED and observation_only=True.
It does not call or relabel OfflineSentinel.ingest. Frozen Step10-A explicitly rejects REAL sources, and the rejection is regression tested. Alarm delivery/real observation admission needs a separate reviewed patch. This stage is a data input candidate, not Step10 overall completion or a live alarm service.
Sink source_mode is a trusted program execution configuration, not cryptographic provenance. Offline mocks explicitly select SYNTHETIC_REPLAY. Archived real sample tests select RESEARCH_IMPORT_UNVERIFIED; no historical receipt time is backdated into a new live claim. Public arbitrary process compromise is outside the boundary; no local signatures are invented to conceal it.

## Actual verification
Local Python3.12.14 / SQLite3.53.1:41/41 PASS, exit0 =16 new +14 unchanged Step10-A +11 unchanged Bus tests.
Tests exercise actual frozen Bus transactions/reads: identities,raw hashes,partial/conflicting batch rollback,120s equality/expiry,all-four recovery,disconnect/re-ACK,restart,clock rollback,duplicate,invalid/future/stale/NaN input,server error,heartbeat separation,source isolation and Step10-A rejection.
Async tests execute the actual production run() with explicitly synthetic socket doubles:two connections,each resubscribed and received from its own object; global budget exhaustion stops instead of resetting. They are NOT real reconnection evidence.
Four archived official first-frame samples were actually decoded/materialized:4 raw receipts/4 normalized rows, RESEARCH_IMPORT_UNVERIFIED, integrity_check=ok, foreign_key_check=[]; original event and receipt times preserved. Not a new market connection.
No new live market requests were executed in Work or CI for this patch. Existing successful smoke does not automatically validate this new connector. Windows/native continuous runtime, real reconnect, long-duration soak and new live throughput remain NOT_RUN.

## Reproduce
Offline:
python -m unittest -v development.step10.test_ws_connector development.step10.test_sentinel development.bus.test_bus
Only in a permitted runtime, after Chat review:
python -m development.step10.ws_connector --run-public-wss --db <NEW_LOCAL_PATH>/wss.sqlite --seconds 60
Requires Python3.12 / websockets==16.0. No keys or account data.

## Limitations / reviewer attention
- Synchronous per-frame Bus writes may become the throughput bottleneck at the prior smoke's high message rate. No load/latency bound is certified. Library buffering/connection errors or delayed receipt must be treated as gaps/BLIND, not lossless historical proof. Do not deploy continuously without a measured storage/backpressure check.
- Raw rows survive normalization rejection; rejected rows are not silently repaired. The final read-only DTO is latest-observation metadata, not a durable queued alarm contract.
- Replayed sample timestamps and source declarations are evidence of the prior run only, not independent historical PIT or new forward receipt witnesses.
- No external source trust/PIT upgrade follows from message SHA; WS source allowlists for future Step04 features remain separately reviewed.
- No Step10-A real alert trigger, phone send, device delivery, trading recommendation, calibration or predictive claim.

Status: WORK_SELF_TEST_ONLY / STEP10B_MINIMAL_INTEGRATION_CANDIDATE, pending Chat independent audit. New candidate REAL_CONNECTION_ACCEPTANCE=NOT_RUN. PIT_VALID=0, REAL_ACCOUNT_VALIDATED=NO, PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE, FORMAL_TRADE_PERMISSION=DENY, AUTO_TRADE=PROHIBITED.
Fixed business/CI SHAs, actual isolated CI logs and artifact hashes are added after execution. Stop for Chat, do not merge or expand.
