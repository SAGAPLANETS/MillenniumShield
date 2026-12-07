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
import json
from pathlib import Path
import sqlite3
from typing import Any

from ..bus import schema as bus
from ..forecast import shadow_forward_ledger as sfl
from ..forecast import slim_step05_flow_v3 as s5v3
from ..forecast import slim_step05_v2 as s5v2

SCHEMA_VERSION = 'MILLENNIUMSHIELD_P3_SLO_AGGREGATOR_V1'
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


def inspect_sealed_capture(capture_dir: Path | str, *, max_gets_cap: int = 12500) -> dict[str, Any]:
    """Read-only inspection of a single sealed sustained capture directory."""
    cap = Path(capture_dir)
    res_path = cap / 'result.json'
    if not res_path.is_file():
        return dict(
            capture_dir=str(cap),
            run_id=cap.name,
            sealed=False,
            reason='RESULT_JSON_MISSING',
        )

    res = json.loads(res_path.read_text(encoding='utf-8'))
    stop_reason = str(res.get('stop_reason') or '')
    elapsed = float(res.get('polling_elapsed_seconds') or 0.0)
    spent = int(res.get('request_slots_consumed') or 0)
    headroom_ratio = max(0.0, 1.0 - (spent / float(max_gets_cap))) if max_gets_cap > 0 else 0.0

    analyses = res.get('step04_analysis') or []
    s4_total = len(analyses)
    s4_ready = sum(1 for a in analyses if isinstance(a, dict) and a.get('gate_status') == 'READY')
    s4_ready_ratio = (s4_ready / s4_total) if s4_total > 0 else 0.0

    stderr_path = cap / 'stderr.log'
    stderr_bytes = stderr_path.stat().st_size if stderr_path.is_file() else 0
    crash_free = stderr_bytes == 0

    sup_path = cap / 'supervisor.jsonl'
    preflight_refreshes = 0
    clock_discontinuity_exit = 'UTC_CLOCK_DISCONTINUITY' in stop_reason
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

    completed_24h = bool(
        res.get('run_scope') == 'sustained'
        and stop_reason == 'DURATION_LIMIT'
        and elapsed >= SLO_TARGETS['min_24h_elapsed_seconds']
        and crash_free
    )

    return dict(
        capture_dir=str(cap),
        run_id=res.get('run_id', cap.name),
        run_scope=res.get('run_scope'),
        sealed=True,
        stop_reason=stop_reason,
        exit_code=exit_code,
        polling_elapsed_seconds=round(elapsed, 3),
        completed_24h=completed_24h,
        request_slots_consumed=spent,
        max_gets_cap=max_gets_cap,
        budget_headroom_ratio=round(headroom_ratio, 6),
        step04_total=s4_total,
        step04_ready=s4_ready,
        step04_ready_ratio=round(s4_ready_ratio, 6),
        preflight_refreshes=preflight_refreshes,
        clock_discontinuity_exit=clock_discontinuity_exit,
        crash_free=crash_free,
        stderr_bytes=stderr_bytes,
    )


def evaluate_7d_slo(
    capture_dirs: list[Path | str],
    *,
    max_gets_cap: int = 12500,
) -> dict[str, Any]:
    """Aggregate multiple sealed sustained captures and evaluate 7-day SLO compliance."""
    inspected = [inspect_sealed_capture(d, max_gets_cap=max_gets_cap) for d in capture_dirs]
    sustained_sealed = [r for r in inspected if r.get('sealed') and r.get('run_scope') == 'sustained']

    completed_24h_runs = sum(1 for r in sustained_sealed if r['completed_24h'])
    total_uptime_hours = sum(r['polling_elapsed_seconds'] for r in sustained_sealed) / 3600.0
    total_s4 = sum(r['step04_total'] for r in sustained_sealed)
    total_s4_ready = sum(r['step04_ready'] for r in sustained_sealed)
    agg_s4_ratio = (total_s4_ready / total_s4) if total_s4 > 0 else 0.0
    min_headroom = min((r['budget_headroom_ratio'] for r in sustained_sealed), default=0.0)
    total_refreshes = sum(r['preflight_refreshes'] for r in sustained_sealed)
    clock_disc_exits = sum(1 for r in sustained_sealed if r['clock_discontinuity_exit'])
    crash_runs = sum(1 for r in sustained_sealed if not r['crash_free'])

    failing_checks: list[str] = []
    if completed_24h_runs < SLO_TARGETS['min_completed_24h_runs']:
        failing_checks.append(f"COMPLETED_24H_RUNS_BELOW_7:{completed_24h_runs}/7")
    if agg_s4_ratio < SLO_TARGETS['min_step04_ready_ratio']:
        failing_checks.append(f"STEP04_READY_RATIO_BELOW_98PCT:{agg_s4_ratio:.4f}")
    if sustained_sealed and min_headroom < SLO_TARGETS['min_budget_headroom_ratio']:
        failing_checks.append(f"BUDGET_HEADROOM_BELOW_25PCT:{min_headroom:.4f}")
    if clock_disc_exits > SLO_TARGETS['max_clock_discontinuity_exits']:
        failing_checks.append(f"CLOCK_DISCONTINUITY_EXITS:{clock_disc_exits}")
    if crash_runs > SLO_TARGETS['max_crash_runs']:
        failing_checks.append(f"CRASH_RUNS_DETECTED:{crash_runs}")

    if not failing_checks:
        slo_status = 'SLO_7D_PASS'
    elif clock_disc_exits > 0 or crash_runs > 0 or (sustained_sealed and min_headroom < SLO_TARGETS['min_budget_headroom_ratio']):
        slo_status = 'SLO_7D_DEGRADED'
    else:
        slo_status = 'SLO_7D_IN_PROGRESS'

    return dict(
        schema=SCHEMA_VERSION,
        slo_status=slo_status,
        slo_targets=SLO_TARGETS,
        summary=dict(
            sealed_sustained_runs=len(sustained_sealed),
            completed_24h_runs=completed_24h_runs,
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
                    )
                    issued_baselines += len(res_b)
                    s5v2.issue_slim_step05_from_bus(
                        ledger, market_bus, inst, ts_iso,
                        horizon_seconds=horizon_sec, bar_interval=bar_interval,
                    )
                    s5v3.issue_flow_v3_from_bus(
                        ledger, market_bus, inst, ts_iso,
                        horizon_seconds=horizon_sec, bar_interval=bar_interval,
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
