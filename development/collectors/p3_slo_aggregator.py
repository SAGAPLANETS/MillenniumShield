"""P3 7-Day Rolling SLO Aggregator & Shadow Forward Ledger Auto-Rollup (Q-13).

Reads sealed sustained capture directories strictly read-only to:
1. Evaluate 7-day sustained operational SLO compliance (clean DURATION_LIMIT
   completions, zero crashes, >=98% Step04 READY ratio, >=25% GET headroom,
   zero clock discontinuity exits).
2. Idempotently roll live-window 4H/24H closed bars from each sealed capture
   into a persistent `ShadowForwardLedger` (3 naive baselines + SLIM_STEP05_REGIME_V2)
   and settle any matured vintages strictly out-of-sample.

Safety gates remain locked: PIT_VALID=0, STEP05_REAL_FORECAST='ABSTAIN',
STEP06_REAL_ROUTE='WAIT', FORMAL_TRADE_PERMISSION='DENY', AUTO_TRADE='PROHIBITED'.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Any

from ..bus import schema as bus
from ..forecast import shadow_forward_ledger as sfl
from ..forecast import slim_step05_flow_v3 as s5v3
from ..forecast import slim_step05_v2 as s5v2

SCHEMA_VERSION = 'MILLENNIUMSHIELD_P3_SLO_AGGREGATOR_V1'
# Three independently audited pre-Wave-1 captures sealed before atomic SEALED.json marker was introduced,
# cryptographically pinned to their exact audited SHA256SUMS.txt SHA-256 digests (never name-only!).
LEGACY_PRE_MARKER_AUDITED_SHA256SUMS: dict[str, str] = {
    'd247935dd971430b9a9ba145ce035718': 'e11ca0f2f9fcaacb372bce02e5ab92f0ca8ac9f47c51dfddcf4f15747d6521ef',
    'b96c6f0f800d4025b69f09b0a9c150cc': 'af8351acd2505af458845534badccf095980961ea8ba3ebceb6ea35075e6edfc',
    '58f57f20e8ed4bdaa43bdf417aedb8e1': '54b07b6e3287b29cbc9e46e486a660e16024bd617e3bc61336d088239f027208',
}
SLO_TARGETS = dict(
    min_completed_24h_runs=7,
    min_24h_elapsed_seconds=82800.0,  # >= 23h counts as full 24h window
    min_step04_ready_ratio=0.98,
    min_budget_headroom_ratio=0.25,
    max_clock_discontinuity_exits=0,
    max_crash_runs=0,
)
SAFETY = dict(
    PIT_VALID=0,
    STEP05_REAL_FORECAST='ABSTAIN',
    STEP06_REAL_ROUTE='WAIT',
    FORMAL_TRADE_PERMISSION='DENY',
    AUTO_TRADE='PROHIBITED',
    REAL_ACCOUNT_VALIDATED='NO',
)


def _verify_capture_checksums(cap: Path, *, require_seal_marker: bool = False) -> tuple[bool, bool, str | None]:
    """Return (checksums_present, checksums_ok, error_reason) for SHA256SUMS.txt + atomic seal marker."""
    # Any leftover atomic-commit .tmp artifact indicates an interrupted/half-sealed directory
    for tmp_name in ('result.json.tmp', 'SHA256SUMS.txt.tmp', 'SEALED.json.tmp'):
        if (cap / tmp_name).exists():
            return True, False, f'INTERRUPTED_SEAL_TEMP_FILE:{tmp_name}'
    sums_path = cap / 'SHA256SUMS.txt'
    if not sums_path.is_file():
        return False, False, 'SHA256SUMS_MISSING'
    expected: dict[str, str] = {}
    for line in sums_path.read_text(encoding='utf-8', errors='replace').splitlines():
        line = line.strip()
        if not line or '  ' not in line:
            continue
        digest_hex, rel = line.split('  ', 1)
        expected[rel.strip()] = digest_hex.strip().lower()
    for required_rel in ('result.json', 'step02.sqlite'):
        if required_rel not in expected:
            return True, False, f'SHA256SUMS_MISSING_ENTRY:{required_rel}'
        target = cap / required_rel
        if not target.is_file():
            return True, False, f'SEALED_FILE_MISSING:{required_rel}'
        actual = sha256(target.read_bytes()).hexdigest().lower()
        if actual != expected[required_rel]:
            return True, False, f'SHA256SUMS_MISMATCH:{required_rel}'
    # Any live shadow/paper ledger present in the capture MUST also be verified against SHA256SUMS.txt
    # AND have zero uncheckpointed WAL bytes so sidecar WAL cannot alter Step 06 reads.
    for optional_ledger in ('shadow_forward_live.sqlite', 'step11_paper_journal_live.sqlite'):
        lpath = cap / optional_ledger
        if lpath.is_file():
            wal_path = Path(str(lpath) + '-wal')
            if wal_path.is_file() and wal_path.stat().st_size > 0:
                return True, False, f'NONEMPTY_WAL_FORBIDDEN:{optional_ledger}-wal'
            if optional_ledger not in expected:
                return True, False, f'SHA256SUMS_MISSING_ENTRY:{optional_ledger}'
            actual_l = sha256(lpath.read_bytes()).hexdigest().lower()
            if actual_l != expected[optional_ledger]:
                return True, False, f'SHA256SUMS_MISMATCH:{optional_ledger}'
    # If atomic commit marker SEALED.json is present (or required for non-legacy runs), verify it matches disk hashes
    sums_sha = sha256(sums_path.read_bytes()).hexdigest().lower()
    seal_marker = cap / 'SEALED.json'
    if seal_marker.is_file():
        try:
            sm = json.loads(seal_marker.read_text(encoding='utf-8'))
            res_sha = sha256((cap / 'result.json').read_bytes()).hexdigest().lower()
            if sm.get('sha256sums_sha256') != sums_sha or sm.get('result_json_sha256') != res_sha:
                return True, False, 'SEALED_MARKER_HASH_MISMATCH'
        except (OSError, ValueError):
            return True, False, 'SEALED_MARKER_CORRUPT'
    elif require_seal_marker:
        pinned_legacy_sha = LEGACY_PRE_MARKER_AUDITED_SHA256SUMS.get(cap.name)
        if pinned_legacy_sha is None or sums_sha != pinned_legacy_sha:
            return True, False, 'SEALED_MARKER_MISSING'
    return True, True, None


def _infer_unsealed_timestamp(cap: Path) -> str | None:
    """Derive a best-effort UTC timestamp for an interrupted/unsealed capture so rolling windows age it out."""
    sup_path = cap / 'supervisor.jsonl'
    if sup_path.is_file():
        for line in reversed(sup_path.read_text(encoding='utf-8', errors='replace').splitlines()):
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
                if ev.get('at'):
                    return str(ev['at'])
            except ValueError:
                continue
    permit_path = cap / 'permit.json'
    if permit_path.is_file():
        try:
            pdoc = json.loads(permit_path.read_text(encoding='utf-8'))
            if pdoc.get('valid_from'):
                return str(pdoc['valid_from'])
        except (OSError, ValueError):
            pass
    try:
        return datetime.fromtimestamp(cap.stat().st_mtime, tz=timezone.utc).isoformat()
    except OSError:
        return None


def inspect_sealed_capture(
    capture_dir: Path | str,
    *,
    max_gets_cap: int = 12500,
    require_checksums: bool = False,
    require_seal_marker: bool = False,
) -> dict[str, Any]:
    """Read-only inspection of a single sustained capture directory (completed or failed)."""
    cap = Path(capture_dir)
    res_path = cap / 'result.json'
    sup_path = cap / 'supervisor.jsonl'

    # Check both capture-local stderr.log and runtime background-starts/{run_id}.stderr.log
    run_id_guess = cap.name
    bg_stderr = cap.parent.parent / 'background-starts' / f'{run_id_guess}.stderr.log'
    cap_stderr = cap / 'stderr.log'
    stderr_found = bg_stderr.is_file() or cap_stderr.is_file()
    stderr_bytes = (
        (bg_stderr.stat().st_size if bg_stderr.is_file() else 0)
        + (cap_stderr.stat().st_size if cap_stderr.is_file() else 0)
    )

    preflight_refreshes = 0
    clock_discontinuity_exit = False
    exit_code = None
    if sup_path.is_file():
        for line in sup_path.read_text(encoding='utf-8', errors='replace').splitlines():
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get('event') == 'LIVE_CLOCK_PREFLIGHT_REFRESHED':
                preflight_refreshes += 1
            elif ev.get('event') == 'LIVE_COLLECTOR_EXIT':
                exit_code = ev.get('exit_code')
                if 'UTC_CLOCK_DISCONTINUITY' in str(ev.get('reason') or ''):
                    clock_discontinuity_exit = True

    if not res_path.is_file():
        return dict(
            capture_dir=str(cap),
            run_id=run_id_guess,
            run_scope='sustained',
            captured_as_of=_infer_unsealed_timestamp(cap),
            sealed=False,
            completed_24h=False,
            reason='RESULT_JSON_MISSING',
            exit_code=exit_code,
            clock_discontinuity_exit=clock_discontinuity_exit,
            crash_free=(stderr_bytes == 0 and exit_code in (None, 0)),
            stderr_found=stderr_found,
            stderr_bytes=stderr_bytes,
            preflight_refreshes=preflight_refreshes,
        )

    res = json.loads(res_path.read_text(encoding='utf-8'))
    run_id = str(res.get('run_id') or cap.name)
    stop_reason = str(res.get('stop_reason') or '')
    elapsed = float(res.get('polling_elapsed_seconds') or 0.0)
    spent = int(res.get('request_slots_consumed') or 0)
    effective_cap = int(res.get('max_public_gets') or max_gets_cap)
    headroom_ratio = max(0.0, 1.0 - (spent / float(effective_cap))) if effective_cap > 0 else 0.0

    analyses = res.get('step04_analysis') or []
    s4_total = len(analyses)
    s4_ready = sum(1 for a in analyses if isinstance(a, dict) and a.get('gate_status') == 'READY')
    s4_ready_ratio = (s4_ready / s4_total) if s4_total > 0 else 0.0

    if 'UTC_CLOCK_DISCONTINUITY' in stop_reason:
        clock_discontinuity_exit = True

    cs_present, cs_ok, cs_err = _verify_capture_checksums(cap, require_seal_marker=require_seal_marker)
    checksum_valid = cs_ok if (cs_present or require_checksums) else True
    sqlite_ok = (res.get('sqlite_integrity') in (None, 'ok'))
    exit_ok = exit_code in (None, 0)
    crash_free = bool(stderr_bytes == 0 and exit_ok)
    operator_stopped = (stop_reason == 'OPERATOR_STOP')

    sealed = bool(checksum_valid and sqlite_ok)
    completed_24h = bool(
        sealed
        and res.get('run_scope') == 'sustained'
        and stop_reason == 'DURATION_LIMIT'
        and elapsed >= SLO_TARGETS['min_24h_elapsed_seconds']
        and crash_free
        and not clock_discontinuity_exit
    )

    return dict(
        capture_dir=str(cap),
        run_id=run_id,
        run_scope=res.get('run_scope'),
        captured_as_of=res.get('captured_as_of'),
        sealed=sealed,
        checksums_present=cs_present,
        checksums_ok=cs_ok,
        checksum_error=cs_err if (cs_present or require_checksums) else None,
        stop_reason=stop_reason,
        operator_stopped=operator_stopped,
        exit_code=exit_code,
        polling_elapsed_seconds=round(elapsed, 3),
        completed_24h=completed_24h,
        request_slots_consumed=spent,
        max_gets_cap=effective_cap,
        budget_headroom_ratio=round(headroom_ratio, 6),
        step04_total=s4_total,
        step04_ready=s4_ready,
        step04_ready_ratio=round(s4_ready_ratio, 6),
        preflight_refreshes=preflight_refreshes,
        clock_discontinuity_exit=clock_discontinuity_exit,
        crash_free=crash_free,
        stderr_found=stderr_found,
        stderr_bytes=stderr_bytes,
    )


def evaluate_7d_slo(
    capture_dirs: list[Path | str],
    *,
    max_gets_cap: int = 12500,
    require_checksums: bool = False,
    require_seal_marker: bool = False,
    rolling_days: int | None = None,
    as_of_utc: str | None = None,
) -> dict[str, Any]:
    """Aggregate sustained captures transparently (including failed/incomplete runs) and evaluate 7-day SLO."""
    raw_inspected = [
        inspect_sealed_capture(
            d,
            max_gets_cap=max_gets_cap,
            require_checksums=require_checksums,
            require_seal_marker=require_seal_marker,
        )
        for d in capture_dirs
    ]

    # Apply rolling calendar-day window filter FIRST so out-of-window runs/conflicts cannot poison current window
    window_excluded_ids: list[str] = []
    if rolling_days is not None and rolling_days > 0:
        anchor_dt = datetime.fromisoformat(as_of_utc) if as_of_utc else datetime.now(timezone.utc)
        cutoff_dt = anchor_dt - timedelta(days=int(rolling_days))
        windowed: list[dict[str, Any]] = []
        for rec in raw_inspected:
            ts = rec.get('captured_as_of')
            if ts:
                try:
                    dt = datetime.fromisoformat(ts)
                    if dt < cutoff_dt:
                        window_excluded_ids.append(rec['run_id'])
                        continue
                except ValueError:
                    pass
            windowed.append(rec)
        raw_inspected = windowed

    # Detect duplicate run_id conflicts within the active window (never silently discard a failed copy!)
    seen_ids: dict[str, dict[str, Any]] = {}
    duplicate_run_ids: list[str] = []
    duplicate_conflicts: list[str] = []
    inspected: list[dict[str, Any]] = []
    for rec in raw_inspected:
        rid = str(rec.get('run_id') or '')
        if rid in seen_ids:
            duplicate_run_ids.append(rid)
            prev = seen_ids[rid]
            if prev.get('capture_dir') != rec.get('capture_dir') or prev.get('completed_24h') != rec.get('completed_24h'):
                duplicate_conflicts.append(rid)
            continue
        seen_ids[rid] = rec
        inspected.append(rec)

    sustained_sealed = [r for r in inspected if r.get('sealed') and r.get('run_scope') == 'sustained']
    operator_stopped_runs = [r for r in sustained_sealed if r.get('operator_stopped')]
    evaluated_runs = [r for r in sustained_sealed if not r.get('operator_stopped')]
    unsealed_or_interrupted = [r for r in inspected if not r.get('sealed')]

    completed_24h_runs = sum(1 for r in evaluated_runs if r['completed_24h'])
    total_uptime_hours = sum(r['polling_elapsed_seconds'] for r in evaluated_runs) / 3600.0
    total_s4 = sum(r['step04_total'] for r in evaluated_runs)
    total_s4_ready = sum(r['step04_ready'] for r in evaluated_runs)
    agg_s4_ratio = (total_s4_ready / total_s4) if total_s4 > 0 else 0.0
    min_headroom = min((r['budget_headroom_ratio'] for r in evaluated_runs), default=0.0)
    total_refreshes = sum(r['preflight_refreshes'] for r in evaluated_runs)
    clock_disc_exits = sum(1 for r in evaluated_runs if r['clock_discontinuity_exit'])
    crash_runs = sum(1 for r in evaluated_runs if not r['crash_free']) + sum(
        1 for r in unsealed_or_interrupted if not r.get('crash_free', True)
    )

    failing_checks: list[str] = []
    if completed_24h_runs < SLO_TARGETS['min_completed_24h_runs']:
        failing_checks.append(f"COMPLETED_24H_RUNS_BELOW_7:{completed_24h_runs}/7")
    if agg_s4_ratio < SLO_TARGETS['min_step04_ready_ratio']:
        failing_checks.append(f"STEP04_READY_RATIO_BELOW_98PCT:{agg_s4_ratio:.4f}")
    if evaluated_runs and min_headroom < SLO_TARGETS['min_budget_headroom_ratio']:
        failing_checks.append(f"BUDGET_HEADROOM_BELOW_25PCT:{min_headroom:.4f}")
    if clock_disc_exits > SLO_TARGETS['max_clock_discontinuity_exits']:
        failing_checks.append(f"CLOCK_DISCONTINUITY_EXITS:{clock_disc_exits}")
    if crash_runs > SLO_TARGETS['max_crash_runs']:
        failing_checks.append(f"CRASH_RUNS_DETECTED:{crash_runs}")
    if unsealed_or_interrupted:
        failing_checks.append(f"UNSEALED_OR_INTERRUPTED_RUNS:{len(unsealed_or_interrupted)}")
    if duplicate_conflicts:
        failing_checks.append(f"DUPLICATE_RUN_ID_CONFLICT:{len(duplicate_conflicts)}")

    if not failing_checks:
        slo_status = 'SLO_7D_PASS'
    elif clock_disc_exits > 0 or crash_runs > 0 or duplicate_conflicts or (evaluated_runs and min_headroom < SLO_TARGETS['min_budget_headroom_ratio']):
        slo_status = 'SLO_7D_DEGRADED'
    else:
        slo_status = 'SLO_7D_IN_PROGRESS'

    return dict(
        schema=SCHEMA_VERSION,
        slo_status=slo_status,
        slo_targets=SLO_TARGETS,
        summary=dict(
            total_runs_inspected=len(inspected),
            sealed_sustained_runs=len(evaluated_runs),
            completed_24h_runs=completed_24h_runs,
            unsealed_or_interrupted_runs=len(unsealed_or_interrupted),
            operator_stopped_runs_excluded=len(operator_stopped_runs),
            duplicate_run_ids_ignored=duplicate_run_ids,
            window_excluded_run_ids=window_excluded_ids,
            total_uptime_hours=round(total_uptime_hours, 3),
            aggregate_step04_ready_ratio=round(agg_s4_ratio, 6),
            min_budget_headroom_ratio=round(min_headroom, 6),
            total_preflight_refreshes=total_refreshes,
            clock_discontinuity_exits=clock_disc_exits,
            crash_runs=crash_runs,
        ),
        failing_checks=failing_checks,
        runs=inspected,
        **SAFETY,
    )


def rollup_capture_into_shadow_ledger(
    capture_dir: Path | str,
    ledger_path: Path | str,
    *,
    instruments: tuple[str, ...] = ('BTC-USDT-SWAP', 'ETH-USDT-SWAP'),
    horizons_seconds: tuple[int, ...] = (14400,),
    stride_hours: int = 4,
    bar_interval: str = '1H',
) -> dict[str, Any]:
    """Idempotently issue live-window 4H/24H vintages from a sealed capture and settle matured ones."""
    cap = Path(capture_dir)
    db_path = cap / 'step02.sqlite'
    if not db_path.is_file():
        raise ValueError(f'STEP02_SQLITE_MISSING:{db_path}')

    ledger = sfl.ShadowForwardLedger(ledger_path)
    ledger.initialize()
    market_bus = bus.Bus(db_path)

    # Determine live-window boundaries strictly from bars received AFTER initial warmup
    con = sqlite3.connect(f'file:{db_path.as_posix()}?mode=ro', uri=True)
    cur = con.cursor()
    # Warmup bars share the earliest batch system_received_at; live bars arrive across the run
    row_bounds = cur.execute(
        """SELECT min(system_received_at), max(close_at), max(system_received_at)
           FROM market_bars WHERE interval=? AND price_basis='TRADE' AND closed=1""",
        (bar_interval,),
    ).fetchone()
    con.close()

    if not row_bounds or not row_bounds[0] or not row_bounds[1]:
        raise ValueError('NO_CLOSED_BARS_IN_CAPTURE')

    warmup_rx = datetime.fromisoformat(row_bounds[0])
    max_close = datetime.fromisoformat(row_bounds[1])
    settle_asof = row_bounds[2]

    # First whole-hour boundary strictly after warmup_rx + 5 min
    first_live = (warmup_rx + timedelta(minutes=5)).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)

    issued_baselines = 0
    issued_slim = 0
    skipped = 0
    for horizon_sec in horizons_seconds:
        horizon_td = timedelta(seconds=horizon_sec)
        t_cur = first_live
        while t_cur + horizon_td <= max_close:
            ts_iso = t_cur.isoformat(timespec='microseconds')
            for inst in instruments:
                try:
                    res_b = sfl.issue_baselines_from_bus(
                        ledger, market_bus, inst, ts_iso,
                        horizon_seconds=horizon_sec, bar_interval=bar_interval,
                        issuance_mode='POST_HOC_BACKFILL',
                    )
                    issued_baselines += len(res_b)
                    s5v2.issue_slim_step05_from_bus(
                        ledger, market_bus, inst, ts_iso,
                        horizon_seconds=horizon_sec, bar_interval=bar_interval,
                        issuance_mode='POST_HOC_BACKFILL',
                    )
                    s5v3.issue_flow_v3_from_bus(
                        ledger, market_bus, inst, ts_iso,
                        horizon_seconds=horizon_sec, bar_interval=bar_interval,
                        issuance_mode='POST_HOC_BACKFILL',
                    )
                    issued_slim += 2
                except ValueError:
                    skipped += 1
            t_cur += timedelta(hours=stride_hours)

    settled = sfl.settle_mature_from_bus(ledger, market_bus, settle_asof, bar_interval=bar_interval)
    return dict(
        schema=SCHEMA_VERSION,
        capture_dir=str(cap),
        ledger_path=str(Path(ledger_path)),
        first_live_issue_utc=first_live.isoformat(),
        max_close_utc=max_close.isoformat(),
        issued_baseline_vintages=issued_baselines,
        issued_slim_step05_vintages=issued_slim,
        skipped_windows=skipped,
        newly_settled_vintages=len(settled),
        **SAFETY,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='P3 7-day SLO aggregator & shadow ledger rollup (read-only on captures)')
    parser.add_argument('--capture', action='append', required=True, help='Sealed capture directory (repeatable)')
    parser.add_argument('--ledger', default=None, help='Optional persistent ShadowForwardLedger SQLite path')
    args = parser.parse_args(argv)

    slo = evaluate_7d_slo(args.capture)
    out: dict[str, Any] = dict(slo=slo)
    if args.ledger:
        out['rollups'] = [rollup_capture_into_shadow_ledger(c, args.ledger) for c in args.capture]
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
