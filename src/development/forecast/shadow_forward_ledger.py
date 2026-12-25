"""Shadow Forward Ledger (Q-06): Append-only forward forecast issuance & causal auto-settlement.

Records immutable timestamped vintages (starting with naive baselines: Random Walk,
Historical Quantile, and EWMA Volatility) and settles them strictly after natural horizon
maturity using only post-issuance, causally available closed Bus V5 bars.
Maintains PIT_VALID=0, STEP05_REAL_FORECAST='ABSTAIN', STEP06_REAL_ROUTE='WAIT',
FORMAL_TRADE_PERMISSION='DENY', AUTO_TRADE='PROHIBITED'.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import sqlite3
import statistics
from typing import Any

from ..bus import schema as bus


SAFETY = {
    'PIT_VALID': 0,
    'STEP05_REAL_FORECAST': 'ABSTAIN',
    'STEP06_REAL_ROUTE': 'WAIT',
    'FORMAL_TRADE_PERMISSION': 'DENY',
    'AUTO_TRADE': 'PROHIBITED',
}

Z_90 = 1.2815515655446004
ALLOWED_HORIZONS = (14400, 86400)  # 4H, 24H
BAR_SECONDS = {'15m': 900, '1H': 3600, '4H': 14400, '1D': 86400}

_DDL = (
    """CREATE TABLE IF NOT EXISTS shadow_vintages (
        vintage_id TEXT PRIMARY KEY NOT NULL,
        model_id TEXT NOT NULL,
        instrument TEXT NOT NULL,
        horizon_seconds INTEGER NOT NULL CHECK(horizon_seconds > 0),
        issued_at TEXT NOT NULL,
        target_end_at TEXT NOT NULL,
        reference_price REAL NOT NULL CHECK(reference_price > 0),
        p_up REAL NOT NULL CHECK(p_up >= 0.0 AND p_up <= 1.0),
        q10 REAL NOT NULL CHECK(q10 > 0),
        q50 REAL NOT NULL CHECK(q50 >= q10),
        q90 REAL NOT NULL CHECK(q90 >= q50),
        input_bars_sha256 TEXT NOT NULL,
        payload_json TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE IF NOT EXISTS shadow_settlements (
        vintage_id TEXT PRIMARY KEY NOT NULL REFERENCES shadow_vintages(vintage_id),
        settled_at TEXT NOT NULL,
        truth_close_at TEXT NOT NULL,
        truth_received_at TEXT NOT NULL,
        realized_price REAL NOT NULL CHECK(realized_price > 0),
        realized_up INTEGER NOT NULL CHECK(realized_up IN (0, 1)),
        brier_score REAL NOT NULL CHECK(brier_score >= 0.0),
        pinball_q10 REAL NOT NULL CHECK(pinball_q10 >= 0.0),
        pinball_q50 REAL NOT NULL CHECK(pinball_q50 >= 0.0),
        pinball_q90 REAL NOT NULL CHECK(pinball_q90 >= 0.0),
        pinball_mean REAL NOT NULL CHECK(pinball_mean >= 0.0),
        interval_80_covered INTEGER NOT NULL CHECK(interval_80_covered IN (0, 1)),
        truth_bar_sha256 TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE IF NOT EXISTS shadow_vintage_provenance (
        vintage_id TEXT PRIMARY KEY REFERENCES shadow_vintages(vintage_id),
        recorded_at_utc TEXT NOT NULL,
        issuance_mode TEXT NOT NULL,
        reference_bar_close_at TEXT NOT NULL,
        exchange TEXT NOT NULL,
        bar_interval TEXT NOT NULL,
        price_basis TEXT NOT NULL,
        revision_policy TEXT NOT NULL
    ) STRICT""",
    """CREATE TRIGGER IF NOT EXISTS shadow_vintages_no_update BEFORE UPDATE ON shadow_vintages
       BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY'); END""",
    """CREATE TRIGGER IF NOT EXISTS shadow_vintages_no_delete BEFORE DELETE ON shadow_vintages
       BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY'); END""",
    """CREATE TRIGGER IF NOT EXISTS shadow_settlements_no_update BEFORE UPDATE ON shadow_settlements
       BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY'); END""",
    """CREATE TRIGGER IF NOT EXISTS shadow_settlements_no_delete BEFORE DELETE ON shadow_settlements
       BEGIN SELECT RAISE(ABORT, 'APPEND_ONLY'); END""",
)


def _need(ok: bool, code: str) -> None:
    if not ok:
        raise ValueError(code)


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def _finite_pos(val: float, name: str) -> float:
    x = float(val)
    _need(math.isfinite(x) and x > 0.0, f'INVALID_POSITIVE:{name}')
    return x


def pinball_loss(tau: float, realized: float, quantile_pred: float) -> float:
    diff = realized - quantile_pred
    return tau * diff if diff >= 0.0 else (tau - 1.0) * diff


def _empirical_quantile(sorted_vals: list[float], q: float) -> float:
    _need(bool(sorted_vals) and 0.0 <= q <= 1.0, 'INVALID_QUANTILE_INPUT')
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def compute_naive_baselines(closes: list[float], horizon_steps: int) -> dict[str, dict[str, float]]:
    """Compute 3 pure-stdlib naive baselines from strictly past closed bar prices."""
    _need(isinstance(horizon_steps, int) and horizon_steps >= 1, 'INVALID_HORIZON_STEPS')
    _need(len(closes) >= max(30, horizon_steps + 20), 'INSUFFICIENT_HISTORY_FOR_BASELINES')
    prices = [_finite_pos(p, 'close') for p in closes]
    ref = prices[-1]
    log_rets = [math.log(prices[i] / prices[i - 1]) for i in range(1, len(prices))]

    # 1) Random Walk (zero drift, realized std scaled by sqrt(horizon_steps))
    sigma_1 = statistics.stdev(log_rets) if len(log_rets) >= 2 else 0.0
    sigma_h = max(sigma_1 * math.sqrt(horizon_steps), 1e-6)
    rw_q10 = ref * math.exp(-Z_90 * sigma_h)
    rw_q50 = ref
    rw_q90 = ref * math.exp(Z_90 * sigma_h)

    # 2) Historical Empirical H-step Quantiles + empirical up-rate
    h_rets = [math.log(prices[i] / prices[i - horizon_steps]) for i in range(horizon_steps, len(prices))]
    sorted_h = sorted(h_rets)
    hq_p_up = sum(1 for r in h_rets if r > 0.0) / len(h_rets)
    hq_q10 = ref * math.exp(_empirical_quantile(sorted_h, 0.10))
    hq_q50 = ref * math.exp(_empirical_quantile(sorted_h, 0.50))
    hq_q90 = ref * math.exp(_empirical_quantile(sorted_h, 0.90))
    # Enforce monotonicity
    hq_q50 = max(hq_q50, hq_q10)
    hq_q90 = max(hq_q90, hq_q50)

    # 3) RiskMetrics EWMA Volatility (lambda = 0.94, zero drift)
    lam = 0.94
    var_ewma = sigma_1 * sigma_1
    for r in log_rets:
        var_ewma = lam * var_ewma + (1.0 - lam) * (r * r)
    ewma_sigma_h = max(math.sqrt(max(var_ewma, 0.0) * horizon_steps), 1e-6)
    ewma_q10 = ref * math.exp(-Z_90 * ewma_sigma_h)
    ewma_q50 = ref
    ewma_q90 = ref * math.exp(Z_90 * ewma_sigma_h)

    return {
        'BASELINE_RANDOM_WALK_V1': {
            'reference_price': ref,
            'p_up': 0.5,
            'q10': rw_q10,
            'q50': rw_q50,
            'q90': rw_q90,
        },
        'BASELINE_HISTORICAL_QUANTILE_V1': {
            'reference_price': ref,
            'p_up': hq_p_up,
            'q10': hq_q10,
            'q50': hq_q50,
            'q90': hq_q90,
        },
        'BASELINE_EWMA_VOL_V1': {
            'reference_price': ref,
            'p_up': 0.5,
            'q10': ewma_q10,
            'q50': ewma_q50,
            'q90': ewma_q90,
        },
    }


class ShadowForwardLedger:
    """Append-only SQLite WAL ledger for forward forecast issuance and post-maturity settlement."""

    def __init__(self, db_path: Path | str):
        self.path = bus.local_path(db_path)

    def _connect(self, *, readonly: bool = False) -> sqlite3.Connection:
        mode = 'ro' if readonly else 'rwc'
        con = sqlite3.connect(self.path.as_uri() + f'?mode={mode}', uri=True, timeout=5, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute('PRAGMA foreign_keys=ON')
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
                for sql in _DDL:
                    con.execute(sql)
                con.commit()
            except BaseException:
                con.rollback()
                raise

    def issue(
        self,
        *,
        model_id: str,
        instrument: str,
        horizon_seconds: int,
        issued_at: str,
        reference_price: float,
        p_up: float,
        q10: float,
        q50: float,
        q90: float,
        input_bars_sha256: str,
        reference_bar_close_at: str | None = None,
        issuance_mode: str = 'UNSPECIFIED',
        exchange: str = 'OKX',
        bar_interval: str = '1H',
        price_basis: str = 'TRADE',
        revision_policy: str = 'LATEST_VISIBLE_AT_SETTLEMENT',
    ) -> dict:
        _need(isinstance(model_id, str) and bool(model_id.strip()), 'MODEL_ID_REQUIRED')
        _need(isinstance(instrument, str) and bool(instrument.strip()), 'INSTRUMENT_REQUIRED')
        _need(type(horizon_seconds) is int and horizon_seconds in ALLOWED_HORIZONS, 'UNSUPPORTED_HORIZON')
        issued_iso = bus.stamp(issued_at)
        ref_close_iso = bus.stamp(reference_bar_close_at) if reference_bar_close_at is not None else issued_iso
        _need(ref_close_iso <= issued_iso, 'REFERENCE_BAR_AFTER_ISSUANCE')
        target_end_iso = bus.stamp((datetime.fromisoformat(ref_close_iso) + timedelta(seconds=horizon_seconds)).isoformat())
        ref = _finite_pos(reference_price, 'reference_price')
        p = float(p_up)
        _need(math.isfinite(p) and 0.0 <= p <= 1.0, 'INVALID_PROBABILITY')
        v10, v50, v90 = _finite_pos(q10, 'q10'), _finite_pos(q50, 'q50'), _finite_pos(q90, 'q90')
        _need(v10 <= v50 <= v90, 'QUANTILES_NOT_MONOTONIC')
        _need(isinstance(input_bars_sha256, str) and len(input_bars_sha256) == 64, 'INPUT_SHA256_REQUIRED')

        doc = {
            'schema': 'MILLENNIUMSHIELD_SHADOW_VINTAGE_V1',
            'model_id': model_id,
            'instrument': instrument,
            'horizon_seconds': horizon_seconds,
            'issued_at': issued_iso,
            'reference_bar_close_at': ref_close_iso,
            'target_end_at': target_end_iso,
            'reference_price': ref,
            'p_up': p,
            'q10': v10,
            'q50': v50,
            'q90': v90,
            'input_bars_sha256': input_bars_sha256,
            'issuance_mode': issuance_mode,
            'exchange': exchange,
            'bar_interval': bar_interval,
            'price_basis': price_basis,
            'revision_policy': revision_policy,
            **SAFETY,
        }
        payload_json = _canonical(doc)
        vintage_id = sha256(payload_json.encode('utf-8')).hexdigest()
        recorded_now = bus.stamp(datetime.now(timezone.utc).isoformat())
        if issuance_mode == 'LIVE_PRE_REGISTERED':
            _need(recorded_now < target_end_iso, 'LIVE_PRE_REGISTRATION_AFTER_MATURITY_FORBIDDEN')

        with closing(self._connect()) as con:
            con.execute('BEGIN IMMEDIATE')
            try:
                con.execute(
                    """CREATE TABLE IF NOT EXISTS shadow_vintage_provenance (
                        vintage_id TEXT PRIMARY KEY REFERENCES shadow_vintages(vintage_id),
                        recorded_at_utc TEXT NOT NULL,
                        issuance_mode TEXT NOT NULL,
                        reference_bar_close_at TEXT NOT NULL,
                        exchange TEXT NOT NULL,
                        bar_interval TEXT NOT NULL,
                        price_basis TEXT NOT NULL,
                        revision_policy TEXT NOT NULL
                    ) STRICT"""
                )
                existing = con.execute(
                    'SELECT payload_json FROM shadow_vintages WHERE vintage_id=?', (vintage_id,)
                ).fetchone()
                if existing is not None:
                    _need(existing['payload_json'] == payload_json, 'VINTAGE_IDEMPOTENCY_CONFLICT')
                    prov = con.execute(
                        'SELECT recorded_at_utc FROM shadow_vintage_provenance WHERE vintage_id=?',
                        (vintage_id,),
                    ).fetchone()
                    con.commit()
                    return dict(
                        doc,
                        vintage_id=vintage_id,
                        recorded_at_utc=(prov['recorded_at_utc'] if prov else None),
                        inserted=False,
                    )
                con.execute(
                    """INSERT INTO shadow_vintages
                       (vintage_id, model_id, instrument, horizon_seconds, issued_at, target_end_at,
                        reference_price, p_up, q10, q50, q90, input_bars_sha256, payload_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (vintage_id, model_id, instrument, horizon_seconds, issued_iso, target_end_iso,
                     ref, p, v10, v50, v90, input_bars_sha256, payload_json),
                )
                con.execute(
                    """INSERT INTO shadow_vintage_provenance
                       (vintage_id, recorded_at_utc, issuance_mode, reference_bar_close_at,
                        exchange, bar_interval, price_basis, revision_policy)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (vintage_id, recorded_now, issuance_mode, ref_close_iso,
                     exchange, bar_interval, price_basis, revision_policy),
                )
                con.commit()
            except BaseException:
                con.rollback()
                raise
        return dict(doc, vintage_id=vintage_id, recorded_at_utc=recorded_now, inserted=True)

    def settle_vintage(
        self,
        *,
        vintage_id: str,
        settled_at: str,
        truth_close_at: str,
        truth_received_at: str,
        realized_price: float,
        truth_bar_sha256: str,
    ) -> dict:
        settled_iso = bus.stamp(settled_at)
        close_iso = bus.stamp(truth_close_at)
        rx_iso = bus.stamp(truth_received_at)
        realized = _finite_pos(realized_price, 'realized_price')
        _need(isinstance(truth_bar_sha256, str) and len(truth_bar_sha256) == 64, 'TRUTH_SHA256_REQUIRED')

        with closing(self._connect()) as con:
            con.execute('BEGIN IMMEDIATE')
            try:
                v = con.execute('SELECT * FROM shadow_vintages WHERE vintage_id=?', (vintage_id,)).fetchone()
                _need(v is not None, 'VINTAGE_NOT_FOUND')
                existing = con.execute('SELECT * FROM shadow_settlements WHERE vintage_id=?', (vintage_id,)).fetchone()
                if existing is not None:
                    con.commit()
                    return dict(existing, inserted=False)

                _need(settled_iso >= v['target_end_at'], 'VINTAGE_NOT_MATURE')
                _need(close_iso == v['target_end_at'], 'TRUTH_CLOSE_MISMATCH')
                _need(rx_iso > v['issued_at'], 'PRE_ISSUANCE_TRUTH_FORBIDDEN')
                _need(rx_iso >= v['target_end_at'], 'TRUTH_RECEIVED_BEFORE_MATURITY')
                _need(rx_iso <= settled_iso, 'TRUTH_RECEIVED_AFTER_SETTLEMENT')

                realized_up = 1 if realized > v['reference_price'] else 0
                brier = (v['p_up'] - realized_up) ** 2
                pb10 = pinball_loss(0.10, realized, v['q10'])
                pb50 = pinball_loss(0.50, realized, v['q50'])
                pb90 = pinball_loss(0.90, realized, v['q90'])
                pb_mean = (pb10 + pb50 + pb90) / 3.0
                covered = 1 if v['q10'] <= realized <= v['q90'] else 0

                con.execute(
                    """INSERT INTO shadow_settlements
                       (vintage_id, settled_at, truth_close_at, truth_received_at, realized_price,
                        realized_up, brier_score, pinball_q10, pinball_q50, pinball_q90, pinball_mean,
                        interval_80_covered, truth_bar_sha256)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (vintage_id, settled_iso, close_iso, rx_iso, realized,
                     realized_up, brier, pb10, pb50, pb90, pb_mean, covered, truth_bar_sha256),
                )
                row = con.execute('SELECT * FROM shadow_settlements WHERE vintage_id=?', (vintage_id,)).fetchone()
                con.commit()
                return dict(row, inserted=True)
            except BaseException:
                con.rollback()
                raise

    def pending_vintages(self, *, instrument: str | None = None) -> list[dict]:
        with closing(self._connect(readonly=True)) as con:
            sql = """SELECT v.* FROM shadow_vintages v
                     LEFT JOIN shadow_settlements s ON s.vintage_id = v.vintage_id
                     WHERE s.vintage_id IS NULL"""
            params: tuple = ()
            if instrument is not None:
                sql += ' AND v.instrument = ?'
                params = (instrument,)
            sql += ' ORDER BY v.issued_at, v.model_id'
            return [dict(r) for r in con.execute(sql, params).fetchall()]

    def leaderboard(self, *, instrument: str, horizon_seconds: int) -> dict:
        with closing(self._connect(readonly=True)) as con:
            rows = con.execute(
                """SELECT v.model_id, s.brier_score, s.pinball_mean, s.interval_80_covered
                   FROM shadow_vintages v
                   JOIN shadow_settlements s ON s.vintage_id = v.vintage_id
                   WHERE v.instrument = ? AND v.horizon_seconds = ?
                   ORDER BY v.issued_at""",
                (instrument, horizon_seconds),
            ).fetchall()

        by_model: dict[str, list[sqlite3.Row]] = {}
        for r in rows:
            by_model.setdefault(r['model_id'], []).append(r)

        models = {}
        for model_id, items in sorted(by_model.items()):
            n = len(items)
            models[model_id] = {
                'settled_count': n,
                'mean_brier': round(sum(x['brier_score'] for x in items) / n, 6),
                'mean_pinball': round(sum(x['pinball_mean'] for x in items) / n, 6),
                'coverage_80_rate': round(sum(x['interval_80_covered'] for x in items) / n, 6),
            }

        rw = models.get('BASELINE_RANDOM_WALK_V1')
        if rw is not None:
            for model_id, stats in models.items():
                stats['brier_delta_vs_rw'] = round(stats['mean_brier'] - rw['mean_brier'], 6)
                stats['pinball_delta_vs_rw'] = round(stats['mean_pinball'] - rw['mean_pinball'], 6)

        return {
            'schema': 'MILLENNIUMSHIELD_SHADOW_LEADERBOARD_V1',
            'instrument': instrument,
            'horizon_seconds': horizon_seconds,
            'models': models,
            **SAFETY,
        }


def issue_baselines_from_bus(
    ledger: ShadowForwardLedger,
    bus_db: bus.Bus,
    instrument: str,
    issued_at: str,
    *,
    horizon_seconds: int = 14400,
    bar_interval: str = '1H',
    require_causal: bool = False,
    issuance_mode: str = 'UNSPECIFIED',
    reference_bar_close_at: str | None = None,
) -> list[dict]:
    """Issue all 3 naive baseline vintages using only causally visible closed bars at issued_at."""
    _need(bar_interval in BAR_SECONDS, 'UNSUPPORTED_BAR_INTERVAL')
    _need(horizon_seconds % BAR_SECONDS[bar_interval] == 0, 'HORIZON_NOT_MULTIPLE_OF_BAR')
    horizon_steps = horizon_seconds // BAR_SECONDS[bar_interval]
    cutoff_iso = bus.stamp(issued_at)

    with bus_db.read() as rd:
        all_bars = bus.as_of_causal(rd, 'market_bars', cutoff_iso, closed_only=True, require_causal=require_causal)
    scoped = [
        b for b in all_bars
        if b['exchange'] == 'OKX' and b['instrument'] == instrument
        and b['interval'] == bar_interval and b['price_basis'] == 'TRADE'
        and b['close_at'] <= cutoff_iso
    ]
    scoped.sort(key=lambda b: b['close_at'])
    _need(bool(scoped), 'INSUFFICIENT_BARS_FOR_BASELINES')
    if reference_bar_close_at is not None:
        _need(bus.stamp(reference_bar_close_at) == scoped[-1]['close_at'], 'REFERENCE_BAR_CLOSE_MISMATCH')
    closes = [float(b['close']) for b in scoped]
    input_sha = sha256(
        _canonical([(b['record_key'], b['revision'], b['close_at'], b['close']) for b in scoped]).encode('utf-8')
    ).hexdigest()
    baselines = compute_naive_baselines(closes, horizon_steps)
    issued = []
    for model_id, pred in baselines.items():
        issued.append(
            ledger.issue(
                model_id=model_id,
                instrument=instrument,
                horizon_seconds=horizon_seconds,
                issued_at=cutoff_iso,
                reference_bar_close_at=reference_bar_close_at,
                reference_price=pred['reference_price'],
                p_up=pred['p_up'],
                q10=pred['q10'],
                q50=pred['q50'],
                q90=pred['q90'],
                input_bars_sha256=input_sha,
                issuance_mode=issuance_mode,
                exchange='OKX',
                bar_interval=bar_interval,
                price_basis='TRADE',
            )
        )
    return issued


def settle_mature_from_bus(
    ledger: ShadowForwardLedger,
    bus_db: bus.Bus,
    as_of: str,
    *,
    bar_interval: str = '1H',
    require_causal: bool = False,
) -> list[dict]:
    """Automatically settle all naturally mature pending vintages using causally visible Bus V5 truth bars."""
    cutoff_iso = bus.stamp(as_of)
    pending = ledger.pending_vintages()
    if not pending:
        return []

    with bus_db.read() as rd:
        visible_bars = bus.as_of_causal(rd, 'market_bars', cutoff_iso, closed_only=True, require_causal=require_causal)

    by_full_key: dict[tuple[str, str, str, str, str], dict] = {}
    for b in visible_bars:
        key = (b['exchange'], b['instrument'], b['interval'], b['price_basis'], b['close_at'])
        prev = by_full_key.get(key)
        if prev is None or (int(b['revision']), int(b['id'])) > (int(prev['revision']), int(prev['id'])):
            by_full_key[key] = dict(b)

    settled = []
    for v in pending:
        if cutoff_iso < v['target_end_at']:
            continue
        payload = {}
        if v.get('payload_json'):
            try:
                payload = json.loads(v['payload_json'])
            except (TypeError, ValueError):
                payload = {}
        v_exch = payload.get('exchange', 'OKX')
        v_int = payload.get('bar_interval', bar_interval)
        v_basis = payload.get('price_basis', 'TRADE')
        truth = by_full_key.get((v_exch, v['instrument'], v_int, v_basis, v['target_end_at']))
        if truth is None:
            continue
        if truth['system_received_at'] <= v['issued_at']:
            continue
        truth_sha = sha256(
            _canonical((truth['record_key'], truth['revision'], truth['close_at'], truth['close'])).encode('utf-8')
        ).hexdigest()
        settled.append(
            ledger.settle_vintage(
                vintage_id=v['vintage_id'],
                settled_at=cutoff_iso,
                truth_close_at=truth['close_at'],
                truth_received_at=truth['system_received_at'],
                realized_price=float(truth['close']),
                truth_bar_sha256=truth_sha,
            )
        )
    return settled
