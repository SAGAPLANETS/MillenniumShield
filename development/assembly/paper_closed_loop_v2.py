"""Unified 12-Step Paper-Simulation Closed-Loop Runner (Step 01..Step 12).

Connects all 12 steps end-to-end in strict PAPER_SIMULATION_ONLY mode on any
sealed Step 02 SQLite capture (`step02.sqlite`), strictly read-only on market
data, with zero network calls and zero private API keys:

- Step 01/02: Causal closed bar retrieval via Bus V5 (`bus.as_of_causal`).
- Step 03   : Layer-1 public macro calendar risk window (`step03_advisory_v2`,
              advisory-only, never blocks Track A).
- Step 04   : Orthogonal Regime V2 (`regime_math_v2`: R1..R4 x BULL/BEAR/NEUTRAL).
- Step 05   : Slim 4H/24H forecast (`slim_step05_v2`) + `ShadowForwardLedger`.
- Step 06   : Conditional unlock gate (`p3_conditional_unlock_gate`) -> real
              route stays strictly `WAIT`; paper sandbox derives tagged
              `PAPER_SIMULATION_ONLY` grid intent.
- Step 07   : Conservative survival grid construction anchored to Step 05 bounds
              and Regime V2 volatility.
- Step 08   : Track C real-rules OKX perpetual stress validation (`track_c_stress`).
- Step 09   : 5-action risk controller replay over subsequent real OHLC bars
              with maker/taker fees and funding.
- Step 10   : Read-only sentinel anomaly & shock checks.
- Step 11   : Append-only hash-chained SQLite WAL Paper Execution Journal
              (`BEFORE UPDATE`/`BEFORE DELETE` triggers enforce immutability).
- Step 12   : Unified read-only summary report across all 12 steps.

Hard Safety Invariants (NEVER relaxed):
- PAPER_SIMULATION_ONLY = True
- PIT_VALID = 0
- STEP05_REAL_FORECAST = 'ABSTAIN'
- STEP06_REAL_ROUTE = 'WAIT'
- FORMAL_TRADE_PERMISSION = 'DENY'
- AUTO_TRADE = 'PROHIBITED'
- REAL_ACCOUNT_VALIDATED = 'NO'
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import math
from pathlib import Path
import sqlite3
from typing import Any

from ..bus import schema as bus
from ..collectors import p3_slo_aggregator as slo_agg
from ..collectors import step03_advisory_v2 as s3v2
from ..collectors import step03_public_calendar as s3cal
from ..forecast import shadow_forward_ledger as sfl
from ..forecast import slim_step05_flow_v3 as s5v3
from ..forecast import slim_step05_v2 as s5v2
from ..regime import regime_math_v2 as rm2
from ..step06 import p3_conditional_unlock_gate as unlock
from ..step08 import track_c_stress as track_c

SCHEMA_VERSION = 'MILLENNIUMSHIELD_12STEP_PAPER_LOOP_V2'
SAFETY = dict(
    PAPER_SIMULATION_ONLY=True,
    PIT_VALID=0,
    STEP05_REAL_FORECAST='ABSTAIN',
    STEP06_REAL_ROUTE='WAIT',
    FORMAL_TRADE_PERMISSION='DENY',
    AUTO_TRADE='PROHIBITED',
    REAL_ACCOUNT_VALIDATED='NO',
    COUNTERTREND_ISOLATED=True,
    COUNTERTREND_LIVE_ENABLED=False,
)

_JOURNAL_DDL = (
    """CREATE TABLE IF NOT EXISTS paper_cycles (
        cycle_seq INTEGER PRIMARY KEY AUTOINCREMENT,
        cycle_id TEXT UNIQUE NOT NULL,
        instrument TEXT NOT NULL,
        decision_at TEXT NOT NULL,
        horizon_seconds INTEGER NOT NULL,
        regime_orthogonal TEXT NOT NULL,
        real_step06_route TEXT NOT NULL CHECK(real_step06_route='WAIT'),
        paper_intent TEXT NOT NULL,
        stress_verdict TEXT NOT NULL,
        step09_action TEXT NOT NULL,
        simulated_pnl_usdt REAL NOT NULL,
        simulated_drawdown_pct REAL NOT NULL,
        prev_hash TEXT,
        entry_hash TEXT NOT NULL,
        payload_json TEXT NOT NULL
    ) STRICT""",
    """CREATE TRIGGER IF NOT EXISTS paper_cycles_no_update BEFORE UPDATE ON paper_cycles
       BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY'); END""",
    """CREATE TRIGGER IF NOT EXISTS paper_cycles_no_delete BEFORE DELETE ON paper_cycles
       BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY'); END""",
)


def _canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


class PaperExecutionJournal:
    """Step 11 append-only hash-chained paper execution journal (ZERO real orders)."""

    def __init__(self, db_path: Path | str):
        self.path = bus.local_path(db_path)

    def _connect(self, *, readonly: bool = False) -> sqlite3.Connection:
        mode = 'ro' if readonly else 'rwc'
        con = sqlite3.connect(self.path.as_uri() + f'?mode={mode}', uri=True, timeout=5, isolation_level=None)
        con.row_factory = sqlite3.Row
        if readonly:
            con.execute('PRAGMA query_only=ON')
        else:
            con.execute('PRAGMA journal_mode=WAL')
            con.execute('PRAGMA synchronous=FULL')
        return con

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as con:
            con.execute('BEGIN IMMEDIATE')
            try:
                for sql in _JOURNAL_DDL:
                    con.execute(sql)
                con.commit()
            except BaseException:
                con.rollback()
                raise

    def append_cycle(self, record: dict[str, Any]) -> dict[str, Any]:
        payload_json = _canon(record)
        cycle_id = sha256(
            f"{record['instrument']}|{record['decision_at']}|{record['horizon_seconds']}".encode('utf-8')
        ).hexdigest()
        with closing(self._connect()) as con:
            con.execute('BEGIN IMMEDIATE')
            try:
                existing = con.execute(
                    'SELECT entry_hash, payload_json FROM paper_cycles WHERE cycle_id=?', (cycle_id,)
                ).fetchone()
                if existing is not None:
                    con.rollback()
                    if existing['payload_json'] != payload_json:
                        raise ValueError(f'PAPER_JOURNAL_KEY_CONFLICT:{cycle_id}')
                    return dict(cycle_id=cycle_id, entry_hash=existing['entry_hash'], duplicate=True)
                prev_row = con.execute(
                    'SELECT entry_hash FROM paper_cycles ORDER BY cycle_seq DESC LIMIT 1'
                ).fetchone()
                prev_hash = prev_row['entry_hash'] if prev_row else None
                entry_hash = sha256(f"{prev_hash or 'GENESIS'}|{payload_json}".encode('utf-8')).hexdigest()
                con.execute(
                    """INSERT INTO paper_cycles(
                           cycle_id, instrument, decision_at, horizon_seconds,
                           regime_orthogonal, real_step06_route, paper_intent,
                           stress_verdict, step09_action, simulated_pnl_usdt,
                           simulated_drawdown_pct, prev_hash, entry_hash, payload_json
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        cycle_id,
                        record['instrument'],
                        record['decision_at'],
                        int(record['horizon_seconds']),
                        record['step04']['orthogonal_state'],
                        'WAIT',
                        record['step06']['paper_intent'],
                        record['step08']['overall_verdict'],
                        record['step09']['recommended_action'],
                        float(record['step09']['simulated_pnl_usdt']),
                        float(record['step09']['max_adverse_drawdown_pct']),
                        prev_hash,
                        entry_hash,
                        payload_json,
                    ),
                )
                con.commit()
                return dict(cycle_id=cycle_id, entry_hash=entry_hash, prev_hash=prev_hash, duplicate=False)
            except BaseException:
                con.rollback()
                raise

    def verify_hash_chain(self) -> dict[str, Any]:
        with closing(self._connect(readonly=True)) as con:
            rows = con.execute('SELECT * FROM paper_cycles ORDER BY cycle_seq ASC').fetchall()
        expected_prev = None
        for r in rows:
            if r['prev_hash'] != expected_prev:
                return dict(ok=False, reason='PREV_HASH_BROKEN', cycle_seq=r['cycle_seq'])
            calc = sha256(f"{expected_prev or 'GENESIS'}|{r['payload_json']}".encode('utf-8')).hexdigest()
            if calc != r['entry_hash']:
                return dict(ok=False, reason='ENTRY_HASH_TAMPERED', cycle_seq=r['cycle_seq'])
            try:
                p = json.loads(r['payload_json'])
            except (TypeError, ValueError):
                return dict(ok=False, reason='PAYLOAD_JSON_CORRUPT', cycle_seq=r['cycle_seq'])
            if (
                r['instrument'] != p.get('instrument')
                or r['decision_at'] != p.get('decision_at')
                or int(r['horizon_seconds']) != int(p.get('horizon_seconds', -1))
                or r['regime_orthogonal'] != (p.get('step04') or {}).get('orthogonal_state')
                or r['paper_intent'] != (p.get('step06') or {}).get('paper_intent')
                or r['stress_verdict'] != (p.get('step08') or {}).get('overall_verdict')
                or r['step09_action'] != (p.get('step09') or {}).get('recommended_action')
                or abs(float(r['simulated_pnl_usdt']) - float((p.get('step09') or {}).get('simulated_pnl_usdt', 0.0))) > 1e-6
                or abs(float(r['simulated_drawdown_pct']) - float((p.get('step09') or {}).get('max_adverse_drawdown_pct', 0.0))) > 1e-6
                or r['real_step06_route'] != 'WAIT'
            ):
                return dict(ok=False, reason='SUMMARY_COLUMN_MISMATCH', cycle_seq=r['cycle_seq'])
            expected_prev = r['entry_hash']
        return dict(ok=True, count=len(rows), tip_hash=expected_prev)


def _select_paper_intent(regime: dict[str, Any], calendar_state: str) -> str:
    """Derive conservative PAPER_SIMULATION_ONLY grid intent from Step 04 V2 + Step 03 calendar."""
    code = regime.get('regime_code')
    direction = regime.get('trend_direction')
    if calendar_state == 'LIVE_EVENT_WINDOW':
        return 'PAPER_WAIT_EVENT_WINDOW'
    if code in ('R3', 'R4'):
        return 'PAPER_WAIT_SHOCK_OR_TRANSITION'
    if code == 'R2' and direction == 'BULL':
        return 'LONG_GRID'
    if code == 'R2' and direction == 'BEAR':
        return 'SHORT_GRID'
    return 'NEUTRAL_GRID'


def _build_step07_grid_plan(
    instrument: str,
    side: str,
    ref_price: float,
    forecast: dict[str, Any],
    *,
    wallet_margin_usdt: Decimal = Decimal('5000'),
    leverage: Decimal = Decimal('2'),
    grid_count: int = 10,
) -> track_c.GridPlan:
    """Step 07 conservative survival grid bounded by Step 05 volatility & OKX contract specs."""
    spec = track_c.get_contract_spec(instrument)
    tick = spec.tick_sz
    ref_dec = Decimal(str(ref_price)).quantize(tick)
    # Use at least +/- 8% band (or 2.5 * P90-P10 span) so grid survives normal intraday swings
    f_span = max(0.08, min(0.20, 2.5 * float(forecast['horizon_sigma'])))
    lower = (ref_dec * Decimal(str(1.0 - f_span))).quantize(tick)
    upper = (ref_dec * Decimal(str(1.0 + f_span))).quantize(tick)

    # Size each grid conservatively so full worst-case grid fills stay <= 1.2x wallet margin notional
    max_notional = wallet_margin_usdt * Decimal('1.2')
    per_grid_notional = max_notional / Decimal(grid_count)
    contract_notional = ref_dec * spec.ct_val
    raw_contracts = (per_grid_notional / contract_notional) if contract_notional > 0 else spec.min_sz
    # Round down to integer min_sz lots, at least min_sz
    lots = max(spec.min_sz, (raw_contracts // spec.min_sz) * spec.min_sz)

    return track_c.GridPlan(
        instrument=instrument,
        side=side,
        lower_price=lower,
        upper_price=upper,
        grid_count=grid_count,
        reference_price=ref_dec,
        wallet_margin_usdt=wallet_margin_usdt,
        leverage=leverage,
        contracts_per_grid=lots,
        margin_mode='ISOLATED',
    )


def _simulate_step09_five_action_replay(
    plan: track_c.GridPlan | None,
    stress_report: dict[str, Any] | None,
    future_bars: list[dict[str, Any]],
    *,
    maker_fee_rate: float = 0.0002,
    funding_rate_per_8h: float = 0.0001,
) -> dict[str, Any]:
    """Step 09 deterministic paper replay over realized future OHLC bars with 5-action risk thresholds."""
    if plan is None or stress_report is None:
        return dict(
            status='PAPER_WAIT_NO_POSITION',
            recommended_action='PAUSE',
            fills_triggered=0,
            simulated_pnl_usdt=0.0,
            max_adverse_drawdown_pct=0.0,
            bars_replayed=len(future_bars),
        )

    # If Step 08 Track C stress test flags liquidation in ANY stress scenario -> block immediately!
    if any(bool(s.get('liquidated')) for s in stress_report.get('scenarios', [])):
        return dict(
            status='BLOCKED_BY_STEP08_LIQUIDATION_RISK',
            recommended_action='CIRCUIT_BREAK',
            fills_triggered=0,
            simulated_pnl_usdt=0.0,
            max_adverse_drawdown_pct=0.0,
            bars_replayed=len(future_bars),
        )

    spec = track_c.get_contract_spec(plan.instrument)
    ref = float(plan.reference_price)
    lo = float(plan.lower_price)
    hi = float(plan.upper_price)
    step_px = (hi - lo) / max(1, plan.grid_count)
    wallet = float(plan.wallet_margin_usdt)
    ct_val = float(spec.ct_val)
    qty_per_fill = float(plan.contracts_per_grid) * ct_val

    if not future_bars:
        return dict(
            status='NO_FUTURE_BARS_TO_REPLAY',
            recommended_action='CONTINUE',
            fills_triggered=0,
            simulated_pnl_usdt=0.0,
            max_adverse_drawdown_pct=0.0,
            bars_replayed=0,
        )

    min_low = min(float(b['low']) for b in future_bars)
    max_high = max(float(b['high']) for b in future_bars)
    end_close = float(future_bars[-1]['close'])

    # Conservative grid fill estimate: count grid levels crossed between ref and adverse extreme
    if plan.side == 'LONG_GRID':
        adverse_move = max(0.0, ref - min_low)
        fills = min(plan.grid_count // 2, int(adverse_move / step_px)) if step_px > 0 else 0
        avg_entry = ref - 0.5 * fills * step_px if fills > 0 else ref
        pos_qty = fills * qty_per_fill
        unrealized_worst = pos_qty * (min_low - avg_entry)
        mtm_end = pos_qty * (end_close - avg_entry)
    elif plan.side == 'SHORT_GRID':
        adverse_move = max(0.0, max_high - ref)
        fills = min(plan.grid_count // 2, int(adverse_move / step_px)) if step_px > 0 else 0
        avg_entry = ref + 0.5 * fills * step_px if fills > 0 else ref
        pos_qty = fills * qty_per_fill
        unrealized_worst = pos_qty * (avg_entry - max_high)
        mtm_end = pos_qty * (avg_entry - end_close)
    else:  # NEUTRAL_GRID
        adverse_move = max(abs(ref - min_low), abs(max_high - ref))
        fills = min(plan.grid_count // 2, int(adverse_move / step_px)) if step_px > 0 else 0
        pos_qty = fills * qty_per_fill
        # Mean-reversion capture when price returns toward ref minus half adverse inventory drag
        rebound = max(0.0, adverse_move - abs(end_close - ref))
        unrealized_worst = -0.5 * pos_qty * adverse_move
        mtm_end = 0.5 * pos_qty * rebound - 0.5 * pos_qty * abs(end_close - ref)

    notional = pos_qty * ref
    fees = notional * maker_fee_rate
    funding = notional * funding_rate_per_8h * (len(future_bars) / 8.0)
    net_pnl = mtm_end - fees - funding
    worst_dd_pct = max(0.0, (-unrealized_worst + fees + funding) / wallet * 100.0) if wallet > 0 else 0.0

    # 5-action risk thresholds matching Track C contract
    if worst_dd_pct >= 20.0:
        action = 'CIRCUIT_BREAK'
    elif worst_dd_pct >= 12.0:
        action = 'FLATTEN'
    elif worst_dd_pct >= 6.0:
        action = 'REDUCE'
    elif worst_dd_pct >= 3.0 or min_low < lo or max_high > hi:
        action = 'PAUSE'
    else:
        action = 'CONTINUE'

    return dict(
        status='PAPER_REPLAY_COMPLETE',
        recommended_action=action,
        fills_triggered=fills,
        simulated_pnl_usdt=round(net_pnl, 4),
        fees_and_funding_usdt=round(fees + funding, 4),
        max_adverse_drawdown_pct=round(worst_dd_pct, 4),
        realized_range=dict(low=min_low, high=max_high, close=end_close),
        bars_replayed=len(future_bars),
    )


def run_12step_paper_closed_loop(
    capture_dir: Path | str,
    out_dir: Path | str,
    *,
    instruments: tuple[str, ...] = ('BTC-USDT-SWAP', 'ETH-USDT-SWAP'),
    horizon_seconds: int = 14400,
    stride_hours: int = 4,
    calendar_events: list[s3v2.CalendarEvent] | None = None,
) -> dict[str, Any]:
    """Execute the full 12-step paper closed loop read-only over a sealed capture directory."""
    cap = Path(capture_dir)
    db_path = cap / 'step02.sqlite'
    if not db_path.is_file():
        raise ValueError(f'STEP02_SQLITE_MISSING:{db_path}')

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ledger = sfl.ShadowForwardLedger(out / 'paper_shadow_ledger.sqlite')
    ledger.initialize()
    journal = PaperExecutionJournal(out / 'step11_paper_journal.sqlite')
    journal.initialize()
    market_bus = bus.Bus(db_path)

    slo_rep = slo_agg.evaluate_7d_slo([cap])

    con = sqlite3.connect(f'file:{db_path.as_posix()}?mode=ro', uri=True)
    con.row_factory = sqlite3.Row
    try:
        bounds = con.execute(
            """SELECT min(system_received_at) AS min_rx, max(close_at) AS max_cl, max(system_received_at) AS max_rx
               FROM market_bars WHERE interval='1H' AND price_basis='TRADE' AND closed=1"""
        ).fetchone()
        if not bounds or not bounds['min_rx'] or not bounds['max_cl']:
            raise ValueError('NO_CLOSED_1H_BARS')

        warmup_rx = datetime.fromisoformat(bounds['min_rx'])
        max_close = datetime.fromisoformat(bounds['max_cl'])
        settle_asof = bounds['max_rx']
        first_live = (warmup_rx + timedelta(minutes=5)).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        horizon_td = timedelta(seconds=horizon_seconds)

        cycles: list[dict[str, Any]] = []
        cal_evs = calendar_events if calendar_events is not None else s3cal.load_calendar_events()

        for inst in instruments:
            t_cur = first_live
            while t_cur + horizon_td <= max_close:
                ts_iso = t_cur.isoformat(timespec='microseconds')
                end_iso = (t_cur + horizon_td).isoformat(timespec='microseconds')

                # Step 01/02: Strictly causal closed bars <= ts_iso
                with market_bus.read() as rd:
                    visible = bus.as_of_causal(rd, 'market_bars', ts_iso, closed_only=True, require_causal=False)
                bars_1h = sorted(
                    [b for b in visible if b['exchange'] == 'OKX' and b['instrument'] == inst
                     and b['interval'] == '1H' and b['price_basis'] == 'TRADE' and b['close_at'] <= ts_iso],
                    key=lambda b: b['close_at'],
                )
                closes = [float(b['close']) for b in bars_1h]
                if len(closes) < 40:
                    t_cur += timedelta(hours=stride_hours)
                    continue

                # Step 03: Advisory Layer-1 Calendar Risk Window (never blocks)
                s03 = s3v2.evaluate_calendar_risk_window(ts_iso, cal_evs)

                # Step 04 V2: Orthogonal Regime x Direction
                s04 = rm2.analyze_regime_v2(closes)

                # Step 05 V2 + V3: Slim forecasts + Shadow Forward Ledger (explicitly tagged POST_HOC_BACKFILL)
                sfl.issue_baselines_from_bus(
                    ledger, market_bus, inst, ts_iso, horizon_seconds=horizon_seconds, bar_interval='1H',
                    issuance_mode='POST_HOC_BACKFILL',
                )
                s05_out = s5v2.issue_slim_step05_from_bus(
                    ledger, market_bus, inst, ts_iso, horizon_seconds=horizon_seconds, bar_interval='1H',
                    issuance_mode='POST_HOC_BACKFILL',
                )
                s05_v3_out = s5v3.issue_flow_v3_from_bus(
                    ledger, market_bus, inst, ts_iso, horizon_seconds=horizon_seconds, bar_interval='1H',
                    issuance_mode='POST_HOC_BACKFILL',
                )
                s05_fc = s05_out['forecast']

                # Step 06: Real unlock gate (stays WAIT) + tagged PAPER_SIMULATION_ONLY intent
                s06_eval = s5v2.evaluate_slim_vs_random_walk(ledger, instrument=inst, horizon_seconds=horizon_seconds)
                s06_gate = unlock.evaluate_step06_conditional_unlock(slo_report=slo_rep, slim_eval_report=s06_eval)
                paper_intent = _select_paper_intent(s04, s03['risk_window_state'])

                # Step 07 + Step 08 (Track C real-rules OKX stress validation — FULL risk blocking)
                if paper_intent in ('LONG_GRID', 'SHORT_GRID', 'NEUTRAL_GRID'):
                    plan = _build_step07_grid_plan(inst, paper_intent, closes[-1], s05_fc)
                    stress = track_c.evaluate_grid_stress(plan)
                    st_sum = stress.get('summary') or {}
                    any_liq = bool(st_sum.get('any_liquidated'))
                    any_tier_v = bool(st_sum.get('any_tier_leverage_violation'))
                    any_im_v = bool(st_sum.get('any_initial_margin_violation'))
                    any_exit_now = bool(st_sum.get('any_exit_now')) or any(
                        s.get('recommended_action') == 'EXIT_NOW' for s in stress.get('scenarios', [])
                    )
                    risk_blocked = bool(st_sum.get('risk_blocked') or any_liq or any_tier_v or any_im_v or any_exit_now)
                    s07_summary = dict(
                        status='PAPER_GRID_RISK_BLOCKED' if risk_blocked else 'PAPER_GRID_BUILT',
                        side=plan.side,
                        lower=str(plan.lower_price),
                        upper=str(plan.upper_price),
                        grid_count=plan.grid_count,
                        contracts_per_grid=str(plan.contracts_per_grid),
                        leverage=str(plan.leverage),
                    )
                    s08_summary = dict(
                        overall_verdict='RISK_BLOCKED_TRACK_C' if risk_blocked else 'STRESS_SURVIVED',
                        track_c_verdict=st_sum.get('verdict'),
                        risk_blocked=risk_blocked,
                        liquidated_any=any_liq,
                        tier_leverage_violation_any=any_tier_v,
                        initial_margin_violation_any=any_im_v,
                        exit_now_any=any_exit_now,
                        scenarios=[dict(scenario=s['scenario'], liquidated=s['liquidated'],
                                        initial_margin_exceeds_wallet=s.get('initial_margin_exceeds_wallet', False),
                                        leverage_exceeds_tier=s.get('leverage_exceeds_tier', False),
                                        drawdown_pct=s['drawdown_pct'], recommended_action=s['recommended_action'])
                                   for s in stress['scenarios']],
                    )
                else:
                    plan = None
                    stress = None
                    risk_blocked = False
                    s07_summary = dict(status='PAPER_WAIT_NO_GRID', side=None)
                    s08_summary = dict(
                        overall_verdict='NO_POSITION_SAFE',
                        risk_blocked=False,
                        liquidated_any=False,
                        tier_leverage_violation_any=False,
                        initial_margin_violation_any=False,
                        exit_now_any=False,
                        scenarios=[],
                    )

                # Step 09: Replay realized future 1H bars strictly in (ts_iso, end_iso] with locked unique revisions
                fut_rows = con.execute(
                    """SELECT open_at, close_at, open, high, low, close, revision, id
                       FROM market_bars
                       WHERE exchange='OKX' AND instrument=? AND interval='1H' AND price_basis='TRADE' AND closed=1
                         AND close_at > ? AND close_at <= ?
                         AND system_received_at <= ?
                       ORDER BY close_at ASC, revision DESC, id DESC""",
                    (inst, ts_iso, end_iso, settle_asof),
                ).fetchall()
                dedup_future: dict[str, dict[str, Any]] = {}
                for r in fut_rows:
                    c_at = r['close_at']
                    if c_at not in dedup_future:
                        dedup_future[c_at] = dict(r)
                future_bars = [dedup_future[k] for k in sorted(dedup_future.keys())]
                if risk_blocked:
                    s09 = dict(
                        status='BLOCKED_BY_TRACK_C_RISK_GATE',
                        bars_replayed=len(future_bars),
                        grid_fills_simulated=0,
                        simulated_pnl_usdt=0.0,
                        max_adverse_drawdown_pct=0.0,
                        recommended_action='CIRCUIT_BREAK',
                    )
                else:
                    s09 = _simulate_step09_five_action_replay(plan, stress, future_bars)

                # Step 10: Read-only Sentinel alert check
                alerts: list[str] = []
                if s04['regime_code'] == 'R3':
                    alerts.append('KALMAN_SHOCK_R3')
                if s09['max_adverse_drawdown_pct'] >= 6.0:
                    alerts.append(f"PAPER_DRAWDOWN_ELEVATED:{s09['max_adverse_drawdown_pct']}%")
                s10 = dict(alerts_status='ALERT' if alerts else 'NOMINAL', active_alerts=alerts)

                cycle_record = dict(
                    schema=SCHEMA_VERSION,
                    instrument=inst,
                    decision_at=ts_iso,
                    horizon_seconds=horizon_seconds,
                    step01_02=dict(causal_bars_visible=len(closes), last_close=closes[-1]),
                    step03=dict(risk_window_state=s03['risk_window_state'], blocks_track_a=s03['BLOCKS_TRACK_A']),
                    step04=dict(regime_code=s04['regime_code'], trend_direction=s04['trend_direction'],
                                orthogonal_state=s04['orthogonal_state']),
                    step05=dict(prob_up=s05_fc['prob_up'], p10=s05_fc['p10_price'],
                                p50=s05_fc['p50_price'], p90=s05_fc['p90_price']),
                    step06=dict(real_route=s06_gate['step06_real_route'],
                                real_unlock_decision=s06_gate['unlock_decision'],
                                paper_intent=paper_intent),
                    step07=s07_summary,
                    step08=s08_summary,
                    step09=s09,
                    step10=s10,
                    **SAFETY,
                )

                # Step 11: Append-only hash-chained paper journal
                j_entry = journal.append_cycle(cycle_record)
                cycle_record['step11_journal'] = j_entry
                cycles.append(cycle_record)

                t_cur += timedelta(hours=stride_hours)
    finally:
        con.close()

    # Settle all matured shadow vintages from Step 05
    settled = sfl.settle_mature_from_bus(ledger, market_bus, settle_asof, bar_interval='1H')
    chain_check = journal.verify_hash_chain()

    total_pnl = round(sum(c['step09']['simulated_pnl_usdt'] for c in cycles), 4)
    worst_dd = round(max((c['step09']['max_adverse_drawdown_pct'] for c in cycles), default=0.0), 4)

    # Step 12: Unified read-only summary payload
    report = dict(
        schema=SCHEMA_VERSION,
        capture_dir=str(cap),
        cycles_executed=len(cycles),
        shadow_vintages_settled=len(settled),
        step11_journal_chain=chain_check,
        paper_performance_summary=dict(
            cumulative_simulated_pnl_usdt=total_pnl,
            worst_cycle_drawdown_pct=worst_dd,
            liquidations_in_stress_or_replay=sum(1 for c in cycles if c['step08']['liquidated_any']),
            action_counts={
                act: sum(1 for c in cycles if c['step09']['recommended_action'] == act)
                for act in ('CONTINUE', 'PAUSE', 'REDUCE', 'FLATTEN', 'CIRCUIT_BREAK')
            },
        ),
        cycles=cycles,
        **SAFETY,
    )
    (out / 'paper_closed_loop_report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    return report


def run_live_4h_shadow_and_paper_hook(
    market_bus: bus.Bus,
    run_dir: Path | str,
    as_of_iso: str,
    *,
    trigger: str = 'new-bar-close-1H+4H',
    instruments: tuple[str, ...] = ('BTC-USDT-SWAP', 'ETH-USDT-SWAP'),
    horizons_seconds: tuple[int, ...] = (14400, 86400),
) -> dict[str, Any]:
    """Fail-soft live 4H hook: auto-issues/settles ShadowForwardLedger & appends Step 11 paper journal.

    Called by `rest_trial.py` right after a READY 4H bar-close analysis during sustained runs.
    Uses ZERO network requests, ZERO private keys, and keeps all outputs self-contained inside `run_dir`.
    """
    out = Path(run_dir)
    ledger = sfl.ShadowForwardLedger(out / 'shadow_forward_live.sqlite')
    ledger.initialize()
    journal = PaperExecutionJournal(out / 'step11_paper_journal_live.sqlite')
    journal.initialize()

    cutoff_iso = bus.stamp(as_of_iso)
    with market_bus.read() as rd:
        visible = bus.as_of_causal(rd, 'market_bars', cutoff_iso, closed_only=True, require_causal=False)

    cal_evs = s3cal.load_calendar_events()
    issued_baselines = 0
    issued_slim = 0
    journaled: list[dict[str, Any]] = []

    for inst in instruments:
        bars_1h = sorted(
            [b for b in visible if b['exchange'] == 'OKX' and b['instrument'] == inst
             and b['interval'] == '1H' and b['price_basis'] == 'TRADE' and b['close_at'] <= cutoff_iso],
            key=lambda b: b['close_at'],
        )
        closes = [float(b['close']) for b in bars_1h]
        if len(closes) < 40:
            continue

        # Wave 3 L2-P0-2 fix: keep decision_at = cutoff_iso (actual causal receipt clock) so the
        # freshly arrived closed 1H bar is NEVER dropped; ShadowForwardLedger anchors target_end_at
        # to reference_bar_close_at = bars_1h[-1]['close_at'] + horizon_seconds.
        ref_bar_close = bars_1h[-1]['close_at']
        s03 = s3v2.evaluate_calendar_risk_window(cutoff_iso, cal_evs)
        s04 = rm2.analyze_regime_v2(closes)

        primary_fc = None
        now_wall_iso = bus.stamp(datetime.now(timezone.utc).isoformat())
        for h_sec in horizons_seconds:
            target_end_check = bus.stamp((datetime.fromisoformat(ref_bar_close) + timedelta(seconds=h_sec)).isoformat())
            hook_mode = 'LIVE_PRE_REGISTERED' if now_wall_iso < target_end_check else 'OFFLINE_HOOK_REPLAY'
            try:
                res_b = sfl.issue_baselines_from_bus(
                    ledger, market_bus, inst, cutoff_iso, horizon_seconds=h_sec, bar_interval='1H',
                    issuance_mode=hook_mode, reference_bar_close_at=ref_bar_close,
                )
                issued_baselines += len(res_b)
                out_s5 = s5v2.issue_slim_step05_from_bus(
                    ledger, market_bus, inst, cutoff_iso, horizon_seconds=h_sec, bar_interval='1H',
                    issuance_mode=hook_mode, reference_bar_close_at=ref_bar_close,
                )
                s5v3.issue_flow_v3_from_bus(
                    ledger, market_bus, inst, cutoff_iso, horizon_seconds=h_sec, bar_interval='1H',
                    issuance_mode=hook_mode, reference_bar_close_at=ref_bar_close,
                )
                issued_slim += 2
                if h_sec == 14400:
                    primary_fc = out_s5['forecast']
            except ValueError:
                continue

        if primary_fc is None:
            continue

        paper_intent = _select_paper_intent(s04, s03['risk_window_state'])
        if paper_intent in ('LONG_GRID', 'SHORT_GRID', 'NEUTRAL_GRID'):
            plan = _build_step07_grid_plan(inst, paper_intent, primary_fc['reference_price'], primary_fc)
            stress = track_c.evaluate_grid_stress(plan)
            st_sum = stress.get('summary') or {}
            any_liq = bool(st_sum.get('any_liquidated'))
            any_tier_v = bool(st_sum.get('any_tier_leverage_violation'))
            any_im_v = bool(st_sum.get('any_initial_margin_violation'))
            any_exit_now = bool(st_sum.get('any_exit_now')) or any(
                s.get('recommended_action') == 'EXIT_NOW' for s in stress.get('scenarios', [])
            )
            risk_blocked = bool(st_sum.get('risk_blocked') or any_liq or any_tier_v or any_im_v or any_exit_now)
            s07_summary = dict(
                status='PAPER_GRID_RISK_BLOCKED' if risk_blocked else 'PAPER_GRID_BUILT',
                side=plan.side,
                lower=str(plan.lower_price), upper=str(plan.upper_price),
                grid_count=plan.grid_count, contracts_per_grid=str(plan.contracts_per_grid),
                leverage=str(plan.leverage),
            )
            s08_summary = dict(
                overall_verdict='RISK_BLOCKED_TRACK_C' if risk_blocked else 'STRESS_SURVIVED',
                track_c_verdict=st_sum.get('verdict'),
                risk_blocked=risk_blocked,
                liquidated_any=any_liq,
                tier_leverage_violation_any=any_tier_v,
                initial_margin_violation_any=any_im_v,
                exit_now_any=any_exit_now,
            )
            s09_summary = dict(
                status='BLOCKED_BY_TRACK_C_RISK_GATE' if risk_blocked else 'LIVE_4H_PAPER_SNAPSHOT_RECORDED',
                recommended_action='CIRCUIT_BREAK' if risk_blocked else 'CONTINUE',
                simulated_pnl_usdt=0.0,
                max_adverse_drawdown_pct=0.0,
            )
        else:
            s07_summary = dict(status='PAPER_WAIT_NO_GRID', side=None)
            s08_summary = dict(
                overall_verdict='NO_POSITION_SAFE',
                risk_blocked=False,
                liquidated_any=False,
                tier_leverage_violation_any=False,
                initial_margin_violation_any=False,
                exit_now_any=False,
            )
            s09_summary = dict(
                status='PAPER_WAIT_NO_POSITION',
                recommended_action='PAUSE',
                simulated_pnl_usdt=0.0,
                max_adverse_drawdown_pct=0.0,
            )

        rec = dict(
            schema=SCHEMA_VERSION,
            trigger=trigger,
            instrument=inst,
            decision_at=cutoff_iso,
            reference_bar_close_at=ref_bar_close,
            horizon_seconds=14400,
            step03=dict(risk_window_state=s03['risk_window_state'], blocks_track_a=False),
            step04=dict(regime_code=s04['regime_code'], trend_direction=s04['trend_direction'],
                        orthogonal_state=s04['orthogonal_state']),
            step05=dict(prob_up=primary_fc['prob_up'], p10=primary_fc['p10_price'],
                        p50=primary_fc['p50_price'], p90=primary_fc['p90_price']),
            step06=dict(real_route='WAIT', paper_intent=paper_intent),
            step07=s07_summary,
            step08=s08_summary,
            step09=s09_summary,
            **SAFETY,
        )
        journaled.append(journal.append_cycle(rec))

    settled = sfl.settle_mature_from_bus(ledger, market_bus, cutoff_iso, bar_interval='1H')
    chain_check = journal.verify_hash_chain()
    return dict(
        schema=SCHEMA_VERSION,
        trigger=trigger,
        as_of=cutoff_iso,
        issued_baseline_vintages=issued_baselines,
        issued_slim_step05_vintages=issued_slim,
        newly_settled_vintages=len(settled),
        journal_entries_processed=len(journaled),
        step11_chain_ok=chain_check['ok'],
        step11_chain_count=chain_check.get('count', 0),
        **SAFETY,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Run 12-step PAPER_SIMULATION_ONLY closed loop over a sealed capture')
    parser.add_argument('--capture', required=True, help='Sealed capture directory containing step02.sqlite')
    parser.add_argument('--out', required=True, help='Output directory for paper journal, shadow ledger & report')
    args = parser.parse_args(argv)
    rep = run_12step_paper_closed_loop(args.capture, args.out)
    print(json.dumps({k: v for k, v in rep.items() if k != 'cycles'}, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
