# Millennium Shield SQLite bus · Step 01b

Python 3.12, SQLite 3.37+ (STRICT tables), application ID 0x4D534255, schema version 1. Default filename `millennium_shield.sqlite` in the current directory. Use a private, fixed local directory; no shared WAL files, no direct cross-host use, and no sharing the database with a collector yet. Linux validates the mount type from mountinfo (overlay assumes local backing); Windows allows a fixed volume, but has not been tested. Unknown filesystem and symlinks are rejected. OS administrator and the owner of the private directory remain trusted; this is not a sandbox or tamper-proof audit log.

```python
from development.bus.schema import Bus, as_of
bus = Bus()  # initialize explicitly; application does not migrate from reads
bus.initialize()
with bus.submit() as tx:  # BEGIN IMMEDIATE, commit on successful exit, rollback on error
    # tx.raw(...) -> raw_id; tx.append(..., raw_id=raw_id, ...)
    pass
with bus.read() as reader:
    rows = as_of(reader, 'market_bars', '2026-09-01T00:00:00Z', closed_only=True)
```

- Raw data stores exact bytes, receipt key, SHA256, source name/type, request JSON, optional HTTP status and receive time. Reusing a key with identical bytes and metadata is idempotent; any conflict is rejected. A same-byte response with a new receipt/time is a separate receipt. Do not put authentication secrets in request metadata. The only sources in v1 are explicit real-unverified, historical-unverified and synthetic. A source label does not confer authority.
- Derived rows use `(record_key, revision)`, require the raw receipt, and preserve original observation versions. Natural keys prevent duplicated revision identities for bars, derivatives, macro, heartbeat and alert scopes. Correction order is contiguous with nondecreasing receive time; ties are ordered by revision. No update/delete through this API; SQLite triggers add defense in depth. As-of reads use receive clocks, not historical PIT certification. Event time is observation, release, or close time as appropriate; unknown first publication is NULL. Future schedule time is separate; macro actuals cannot precede a supplied release schedule. Prices and quantities are bounded decimal strings. Closure is the producer's declared flag, subject to close-time and interval checks; this module cannot authenticate a venue flag.
- Market columns distinguish exchange/instrument/interval/price basis. Derivatives distinguish OI, predicted Funding and settled Funding and retain settlement time where applicable. Macro rows distinguish quote, schedule, expectation and actual; revisions keep the old record. Each track has an explicit TTL plus market and transport health. An expired heartbeat is BLIND even if its last market state was CLOSED. No generic venue calendar or trade model.
- Vintages and their results are separate, append-only identities. Results link to one issuance, use a distinct raw receipt of the same source class and are accepted no earlier than horizon maturity. Callers must attest capture/report clocks themselves: v1 does not award genuine forward or PIT status. Grid runs use immutable IDs; alert revisions cannot claim confirmed delivery.
- WAL supports reader snapshots while a writer is active; it is not lock-free. SQLite admits one write transaction at a time across processes; writes contend up to busy_timeout (default 3 s). Keep transactions short and propagate errors out of the context if the entire batch must roll back. Read interface returns rows from a read-only connection, rejects modifying SQL and ATTACH. PASSIVE checkpoint returns (busy, WAL frames, frames checkpointed); pinned readers can defer its progress. Do not delete WAL/SHM manually or copy an active database file as a snapshot. A crash can leave WAL; reopen from the same local directory to recover.
- Schema migration applies monotonically from user_version, validates per-migration DDL digests and the live SQLite schema hash, and rolls back the transaction on failure. First migration installs v1. Adding v2 requires an immutable v1 and a new migration, with corresponding upgrade tests. Unknown new versions or DDL drift fail closed.

Reproduce from repository root with `bash development/bus/replay.sh /new/evidence-dir`. This adds no collection or trading path; Step 02 remains gated.
