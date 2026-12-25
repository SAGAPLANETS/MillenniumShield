"""MCSRE Section 6 (R1 Hardened): Controlled Experiment Suite (M0..M8) & Econometric Validation.

R1 Remediation (P1-04 — all 11 requirements):
1. Unknown `effective_macro_cycles_n` MUST evaluate to `INSUFFICIENT_EVIDENCE` (never defaults to pass).
2. `compute_auditable_effective_macro_cycles` derives independent cycle N strictly from the actual
   calendar span of records (`span_years / cycle_period_years`), NEVER from high-frequency bar counts;
   inflated caller claims exceeding the calendar span are hard-rejected.
3. Real-data provenance cannot be spoofed via an arbitrary `data_origin` string: non-synthetic runs
   require a hash-verified `RealDatasetProvenance` binding `dataset_sha256`, registered `source_ids`,
   `store_namespace == 'REAL_DATA_STORE'`, and `replay_mode`.
4. Missing / None / non-finite feature or target values are NEVER silently imputed to `0.0`
   (default `missing_policy='REJECT'` raises `ValueError`; `'STRICT_DROP_AND_AUDIT'` drops with audit).
5. Strict temporal ordering & zero-leakage validation on every record:
   `decision_time_utc`, `feature_available_at_utc <= decision_time_utc`,
   `target_start_utc >= decision_time_utc`, `target_maturity_utc > target_start_utc`.
6. True horizon-aware time-based Purge + Embargo: training row `s` is admitted for test row `t`
   ONLY when `s.target_maturity_utc <= t.decision_time_utc - embargo_delta`, with horizon-matched
   Newey-West HAC lag in `diebold_mariano_test`.
7. Collinearity gate runs BEFORE winner declaration, strictly separating `factor_attribution_verdict`
   (M1/M7 blocked under collinearity) from `joint_predictive_verdict` (M8 joint model).
8. Explicitly labels the intercept control as `M0_SIMPLE_INTERCEPT_CONTROL`
   (`is_active_millenniumshield_baseline=False`) and provides an auditable
   `ActiveBaselineBenchmark` interface for real MillenniumShield Step 05 comparisons.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import json
import math
from pathlib import Path
import sqlite3
import statistics
from typing import Any, Mapping

from ..forecast import path_scoring_v2 as ps2
from . import MCSRE_SAFETY_GATES
from .data_governance import (
    DATA_SOURCE_CATALOG,
    PITStore,
    SyntheticPITStore,
    VALID_DATA_ORIGINS,
    VALID_REPLAY_MODES,
    canonical_sha256,
    is_hex64,
    iso_utc,
    parse_utc,
)

SCHEMA_VERSION = 'MCSRE_M0_M8_EXPERIMENT_SUITE_V4_R3'
MIN_FORMAL_REFERENCE_CYCLE_YEARS = 4.0
MIN_FORMAL_EFFECTIVE_MACRO_CYCLES = 10.0
ALLOWED_ACTIVE_BASELINE_HORIZONS_SECONDS = frozenset((14400, 86400))

REGISTERED_ACTIVE_MS_BASELINES = frozenset((
    'SLIM_STEP05_REGIME_V2',
    'SLIM_STEP05_FLOW_V3',
    'NAIVE_RANDOM_WALK',
    'NAIVE_HIST_QUANTILE',
    'NAIVE_EWMA_VOL',
))

EXPERIMENT_GROUPS: dict[str, tuple[str, ...]] = {
    'M0_SIMPLE_INTERCEPT_CONTROL': (),
    'M1_POLITICAL': ('political_sin', 'political_cos', 'epu_z'),
    'M2_ECONOMIC_CYCLE': ('kitchin_proxy', 'juglar_credit_gap'),
    'M3_MONETARY_LIQUIDITY': ('fed_rate_chg', 'global_liquidity_chg'),
    'M4_GOLD_CROSS_ASSET': ('gold_real_ret', 'dxy_chg', 'real_yield_chg'),
    'M5_AI_CREDIT_RISK': ('ai_capex_divergence', 'hy_oas_chg'),
    'M6_GEOPOLITICAL': ('geopolitical_intensity',),
    'M7_BTC_SUPPLY_CYCLE': ('btc_halving_sin', 'btc_halving_cos'),
    'M8_MULTIFACTOR_JOINT': (
        'political_sin', 'political_cos', 'epu_z',
        'kitchin_proxy', 'juglar_credit_gap',
        'fed_rate_chg', 'global_liquidity_chg',
        'gold_real_ret', 'dxy_chg', 'real_yield_chg',
        'ai_capex_divergence', 'hy_oas_chg',
        'geopolitical_intensity',
        'btc_halving_sin', 'btc_halving_cos',
    ),
}


@dataclass(frozen=True)
class RealDatasetProvenance:
    """Row-level verifiable PIT binding required for any non-synthetic research run (R3 #2).

    Enforces complete row-by-row binding between dataset features/labels/decision_times (or series
    arrays) and actual store-verified PIT observations in a REAL `PITStore`. If the underlying
    certified PIT exports do not exist, formal real-data admission fails closed.
    """
    dataset_sha256: str
    source_ids: tuple[str, ...]
    required_series_ids: tuple[str, ...]
    pit_store: PITStore
    replay_mode: str
    as_of_utc: str
    feature_series_map: Mapping[str, str] | None = None
    target_series_id: str | None = None
    series_key_map: Mapping[str, str] | None = None
    provenance_note: str = ''

    def verify_against(self, dataset: Any) -> None:
        if not is_hex64(self.dataset_sha256):
            raise ValueError('UNVERIFIED_REAL_DATA_PROVENANCE:INVALID_DATASET_SHA256')
        if not isinstance(self.pit_store, PITStore) or isinstance(self.pit_store, SyntheticPITStore):
            raise ValueError('UNVERIFIED_REAL_DATA_PROVENANCE:REAL_PIT_STORE_INSTANCE_REQUIRED')
        if self.pit_store.namespace != 'REAL_DATA_STORE':
            raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:INVALID_STORE_NAMESPACE:{self.pit_store.namespace}')
        if self.replay_mode not in VALID_REPLAY_MODES:
            raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:INVALID_REPLAY_MODE:{self.replay_mode}')
        if not self.source_ids or not self.required_series_ids:
            raise ValueError('UNVERIFIED_REAL_DATA_PROVENANCE:SOURCE_AND_SERIES_IDS_REQUIRED')
        for sid in self.source_ids:
            if sid not in DATA_SOURCE_CATALOG:
                raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:UNKNOWN_SOURCE:{sid}')
        if canonical_sha256(dataset) != self.dataset_sha256:
            raise ValueError('UNVERIFIED_REAL_DATA_PROVENANCE:DATASET_HASH_MISMATCH')

        # 1. Verify every declared required series has store-verified PIT records
        verified_by_series: dict[str, list[Any]] = {}
        for series_id in self.required_series_ids:
            audit = self.pit_store.query_as_of_with_audit(
                series_id,
                self.as_of_utc,
                replay_mode=self.replay_mode,
                require_verified_pit=True,
                exclude_unverified_and_degraded=True,
                allow_synthetic=False,
            )
            if audit['visible_count'] == 0:
                raise ValueError(
                    f'UNVERIFIED_REAL_DATA_PROVENANCE:NO_STORE_VERIFIED_PIT_RECORDS:{series_id}:{self.replay_mode}'
                )
            for obs in audit['observations']:
                if obs.source_id not in self.source_ids:
                    raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:SOURCE_MISMATCH:{obs.source_id}')
            verified_by_series[series_id] = audit['observations']

        # 2. Row-by-row binding for tabular M0..M8 datasets (`list[dict]`)
        if isinstance(dataset, list):
            if not dataset:
                raise ValueError('UNVERIFIED_REAL_DATA_PROVENANCE:EMPTY_DATASET')
            if not self.feature_series_map or not self.target_series_id:
                raise ValueError('UNVERIFIED_REAL_DATA_PROVENANCE:ROW_LEVEL_FEATURE_AND_TARGET_MAPPING_REQUIRED')
            if self.target_series_id not in verified_by_series:
                raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:TARGET_SERIES_UNVERIFIED:{self.target_series_id}')
            required_feats = EXPERIMENT_GROUPS['M8_MULTIFACTOR_JOINT']
            for feat in required_feats:
                mapped_sid = self.feature_series_map.get(feat)
                if not mapped_sid or mapped_sid not in verified_by_series:
                    raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:UNBOUND_OR_UNVERIFIED_FEATURE:{feat}')

            # Pre-index verified target prices by canonical observation_time
            tgt_by_obs = {obs.observation_time: float(obs.value) for obs in verified_by_series[self.target_series_id]}
            for idx, row in enumerate(dataset):
                if not isinstance(row, dict) or 'decision_time_utc' not in row:
                    raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:MALFORMED_ROW:{idx}')
                dec_utc = iso_utc(parse_utc(row['decision_time_utc']))
                fav_utc = iso_utc(parse_utc(row['feature_available_at_utc']))
                tst_utc = iso_utc(parse_utc(row['target_start_utc']))
                tmt_utc = iso_utc(parse_utc(row['target_maturity_utc']))

                for feat in required_feats:
                    sid = self.feature_series_map[feat]
                    vis = self.pit_store.query_as_of(
                        sid, dec_utc, replay_mode=self.replay_mode,
                        require_verified_pit=True, exclude_unverified_and_degraded=True, allow_synthetic=False,
                    )
                    if not vis:
                        raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:ROW_FEATURE_NOT_VISIBLE:row={idx}:feat={feat}')
                    latest = vis[-1]
                    if parse_utc(latest.available_at) > parse_utc(fav_utc):
                        raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:ROW_FEATURE_AVAILABLE_TIME_MISMATCH:row={idx}:feat={feat}')
                    if not math.isclose(float(row[feat]), float(latest.value), rel_tol=0.0, abs_tol=1e-9):
                        raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:ROW_FEATURE_VALUE_MISMATCH:row={idx}:feat={feat}')

                # Exact label binding against certified target series start/maturity observations
                if tst_utc not in tgt_by_obs or tmt_utc not in tgt_by_obs:
                    raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:ROW_TARGET_ENDPOINTS_NOT_CERTIFIED:row={idx}')
                p0, p1 = tgt_by_obs[tst_utc], tgt_by_obs[tmt_utc]
                if p0 <= 0.0:
                    raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:INVALID_TARGET_BASE_PRICE:row={idx}')
                expected_ret = (p1 - p0) / p0
                if not math.isclose(float(row['target_return']), expected_ret, rel_tol=0.0, abs_tol=1e-9):
                    raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:ROW_TARGET_RETURN_MISMATCH:row={idx}')

        # 3. Element-by-element binding for series-dict datasets (cycle nesting / contagion / crisis warning)
        elif isinstance(dataset, dict):
            if not self.series_key_map:
                raise ValueError('UNVERIFIED_REAL_DATA_PROVENANCE:SERIES_KEY_MAP_REQUIRED_FOR_DICT_DATASET')
            for k, seq in dataset.items():
                mapped_sid = self.series_key_map.get(k)
                if not mapped_sid or mapped_sid not in verified_by_series:
                    raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:UNBOUND_SERIES_KEY:{k}')
                cert_vals = [float(o.value) for o in verified_by_series[mapped_sid]]
                if not isinstance(seq, list) or len(seq) != len(cert_vals):
                    raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:SERIES_LENGTH_MISMATCH:{k}')
                for j, (v_given, v_cert) in enumerate(zip(seq, cert_vals)):
                    if not math.isclose(float(v_given), v_cert, rel_tol=0.0, abs_tol=1e-9):
                        raise ValueError(f'UNVERIFIED_REAL_DATA_PROVENANCE:SERIES_VALUE_MISMATCH:{k}:idx={j}')
        else:
            raise ValueError('UNVERIFIED_REAL_DATA_PROVENANCE:UNSUPPORTED_DATASET_CONTAINER')


@dataclass(frozen=True)
class ActiveBaselineBenchmark:
    """Row-by-row auditable binding to a real MillenniumShield Step 05 ShadowForwardLedger (R3 #3)."""
    model_id: str
    model_version: str
    expected_instrument: str
    expected_horizon_seconds: int
    ledger_sqlite_path: str
    predictions_by_decision_utc: dict[str, dict[str, Any]]  # decision_utc -> {'vintage_id', 'y_hat', 'p_up'}
    evidence_sha256: str

    def verify(self) -> dict[str, Any]:
        if self.model_id not in REGISTERED_ACTIVE_MS_BASELINES:
            raise ValueError(f'UNKNOWN_ACTIVE_BASELINE_MODEL:{self.model_id}')
        if not isinstance(self.model_version, str) or not self.model_version.strip():
            raise ValueError('ACTIVE_BASELINE_MODEL_VERSION_REQUIRED')
        if not isinstance(self.expected_instrument, str) or not self.expected_instrument.strip():
            raise ValueError('ACTIVE_BASELINE_INSTRUMENT_REQUIRED')
        if isinstance(self.expected_horizon_seconds, bool) or int(self.expected_horizon_seconds) not in ALLOWED_ACTIVE_BASELINE_HORIZONS_SECONDS:
            raise ValueError(f'ACTIVE_BASELINE_INVALID_HORIZON_SECONDS:{self.expected_horizon_seconds}')
        if not is_hex64(self.evidence_sha256):
            raise ValueError('ACTIVE_BASELINE_INVALID_EVIDENCE_SHA256')
        if not self.predictions_by_decision_utc:
            raise ValueError('ACTIVE_BASELINE_EMPTY_PREDICTIONS')

        for dt_key, pred in self.predictions_by_decision_utc.items():
            parse_utc(dt_key)
            if not isinstance(pred, dict) or not all(k in pred for k in ('vintage_id', 'y_hat', 'p_up')):
                raise ValueError(f'ACTIVE_BASELINE_MALFORMED_PREDICTION:{dt_key}')
            if not isinstance(pred['vintage_id'], str) or not pred['vintage_id'].strip():
                raise ValueError(f'ACTIVE_BASELINE_MISSING_VINTAGE_ID:{dt_key}')
            yh, pu = pred['y_hat'], pred['p_up']
            if isinstance(yh, bool) or not isinstance(yh, (int, float)) or not math.isfinite(float(yh)):
                raise ValueError(f'ACTIVE_BASELINE_NONFINITE_YHAT:{dt_key}')
            if isinstance(pu, bool) or not isinstance(pu, (int, float)) or not math.isfinite(float(pu)):
                raise ValueError(f'ACTIVE_BASELINE_NONFINITE_PROBABILITY:{dt_key}')
            if float(pu) < 0.0 or float(pu) > 1.0:
                raise ValueError(f'INVALID_BASELINE_PROBABILITY_OUT_OF_RANGE:{dt_key}:{pu}')

        if canonical_sha256(self.predictions_by_decision_utc) != self.evidence_sha256:
            raise ValueError('ACTIVE_BASELINE_EVIDENCE_HASH_MISMATCH')

        lp = Path(self.ledger_sqlite_path)
        if not lp.is_file():
            raise ValueError(f'ACTIVE_BASELINE_LEDGER_NOT_FOUND:{lp}')
        con = sqlite3.connect(f'file:{lp.as_posix()}?mode=ro', uri=True)
        con.row_factory = sqlite3.Row
        try:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if 'shadow_vintages' not in tables or 'shadow_settlements' not in tables:
                raise ValueError('ACTIVE_BASELINE_LEDGER_SCHEMA_INVALID')

            # R3 #3: Row-by-row 1-to-1 verification against shadow_vintages JOIN shadow_settlements!
            verified_rows = 0
            for dt_key, pred in self.predictions_by_decision_utc.items():
                vid = str(pred['vintage_id'])
                row = con.execute(
                    """
                    SELECT v.vintage_id, v.model_id, v.instrument, v.horizon_seconds, v.issued_at,
                           v.target_end_at, v.reference_price, v.p_up, v.q50, v.payload_json,
                           s.settled_at, s.truth_close_at, s.realized_price, s.realized_up
                    FROM shadow_vintages AS v
                    JOIN shadow_settlements AS s ON s.vintage_id = v.vintage_id
                    WHERE v.vintage_id = ?
                    """,
                    (vid,),
                ).fetchone()
                if row is None:
                    raise ValueError(f'ACTIVE_BASELINE_ROW_NOT_ISSUED_OR_UNSETTLED:{vid}')
                if str(row['model_id']) != self.model_id:
                    raise ValueError(f"ACTIVE_BASELINE_ROW_MODEL_MISMATCH:{vid}:{row['model_id']}!={self.model_id}")
                if str(row['instrument']) != self.expected_instrument:
                    raise ValueError(f"ACTIVE_BASELINE_ROW_INSTRUMENT_MISMATCH:{vid}:{row['instrument']}!={self.expected_instrument}")
                if int(row['horizon_seconds']) != int(self.expected_horizon_seconds):
                    raise ValueError(f"ACTIVE_BASELINE_ROW_HORIZON_MISMATCH:{vid}:{row['horizon_seconds']}!={self.expected_horizon_seconds}")
                if iso_utc(parse_utc(str(row['issued_at']))) != iso_utc(parse_utc(dt_key)):
                    raise ValueError(f'ACTIVE_BASELINE_ROW_ISSUED_AT_MISMATCH:{vid}')

                # Model version verification from immutable payload_json
                payload = json.loads(str(row['payload_json']))
                p_ver = payload.get('model_version') or payload.get('schema')
                if str(p_ver) != self.model_version:
                    raise ValueError(f'ACTIVE_BASELINE_ROW_VERSION_MISMATCH:{vid}:{p_ver}!={self.model_version}')

                # Exact prediction value & probability match
                if not math.isclose(float(pred['p_up']), float(row['p_up']), rel_tol=0.0, abs_tol=1e-9):
                    raise ValueError(f'ACTIVE_BASELINE_ROW_P_UP_MISMATCH:{vid}')
                ref_px = float(row['reference_price'])
                expected_yhat = (float(row['q50']) - ref_px) / ref_px
                if not math.isclose(float(pred['y_hat']), expected_yhat, rel_tol=0.0, abs_tol=1e-9):
                    raise ValueError(f'ACTIVE_BASELINE_ROW_YHAT_MISMATCH:{vid}')

                # Verify causal settlement integrity
                if parse_utc(str(row['truth_close_at'])) < parse_utc(str(row['target_end_at'])):
                    raise ValueError(f'ACTIVE_BASELINE_ROW_PREMATURE_SETTLEMENT:{vid}')
                if float(row['realized_price']) <= 0.0:
                    raise ValueError(f'ACTIVE_BASELINE_ROW_INVALID_REALIZED_PRICE:{vid}')
                verified_rows += 1
        finally:
            con.close()

        return dict(
            verified=True,
            model_id=self.model_id,
            model_version=self.model_version,
            expected_instrument=self.expected_instrument,
            expected_horizon_seconds=int(self.expected_horizon_seconds),
            row_by_row_verified_count=verified_rows,
        )


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _solve_linear(a: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    mat = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(mat[r][col]))
        if abs(mat[pivot][col]) < 1e-12:
            mat[pivot][col] = 1e-12
        mat[col], mat[pivot] = mat[pivot], mat[col]
        div = mat[col][col]
        for j in range(col, n + 1):
            mat[col][j] /= div
        for r in range(n):
            if r != col:
                factor = mat[r][col]
                if factor != 0.0:
                    for j in range(col, n + 1):
                        mat[r][j] -= factor * mat[col][j]
    return [mat[i][n] for i in range(n)]


def _fit_ridge(X: list[list[float]], y: list[float], ridge_lambda: float = 2.0) -> list[float]:
    p = len(X[0])
    xtx = [[0.0] * p for _ in range(p)]
    xty = [0.0] * p
    for row, target in zip(X, y):
        for i in range(p):
            ri = row[i]
            xty[i] += ri * target
            for j in range(i, p):
                xtx[i][j] += ri * row[j]
    for i in range(p):
        for j in range(i):
            xtx[i][j] = xtx[j][i]
        xtx[i][i] += (ridge_lambda if i > 0 else 1e-9)
    return _solve_linear(xtx, xty)


def _predict_row(beta: list[float], row: list[float]) -> float:
    return math.fsum(b * x for b, x in zip(beta, row))


def _pearson(xs: list[float], ys: list[float]) -> float:
    mx = statistics.fmean(xs)
    my = statistics.fmean(ys)
    sxx = math.fsum((x - mx) ** 2 for x in xs)
    syy = math.fsum((y - my) ** 2 for y in ys)
    if sxx <= 1e-15 or syy <= 1e-15:
        return 0.0
    return max(-1.0, min(1.0, math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(sxx * syy)))


def _require_finite_feature(row: dict[str, Any], key: str, row_idx: int) -> float:
    if key not in row or row[key] is None:
        raise ValueError(f'MISSING_OR_NONFINITE_FEATURE:row={row_idx}:key={key}')
    val = row[key]
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
        raise ValueError(f'MISSING_OR_NONFINITE_FEATURE:row={row_idx}:key={key}')
    return float(val)


def compute_auditable_effective_macro_cycles(
    dataset: list[dict[str, Any]],
    *,
    reference_cycle_years: float = 4.0,
) -> dict[str, Any]:
    """Compute nominal span upper bound AND continuous-coverage estimated effective cycles (P1-04-R2 #3, #4, #5).

    - Renames raw span/period ratio to `nominal_cycle_coverage_upper_bound`.
    - Enforces hard floor `reference_cycle_years >= 4.0` so callers cannot shrink cycle period to inflate N.
    - Separately estimates `estimated_effective_cycles` requiring continuous bucket coverage (>=8 obs per cycle
      bucket AND max intra-bucket gap <= 120 days), so 2 observations 100 years apart yield `0.0` effective cycles!
    """
    if isinstance(reference_cycle_years, bool) or not math.isfinite(float(reference_cycle_years)):
        raise ValueError('REFERENCE_CYCLE_YEARS_MUST_BE_FINITE')
    if float(reference_cycle_years) < MIN_FORMAL_REFERENCE_CYCLE_YEARS:
        raise ValueError(
            f'FORMAL_MACRO_CYCLE_FLOOR_VIOLATION:reference_cycle_years={reference_cycle_years}<{MIN_FORMAL_REFERENCE_CYCLE_YEARS}'
        )
    if len(dataset) < 2:
        return dict(
            computable=False,
            nominal_cycle_coverage_upper_bound=0.0,
            continuously_covered_nominal_cycles=0,
            statistically_independent_effective_cycles=None,
            coverage_is_not_independence_proof=True,
            calendar_span_years=0.0,
            raw_observation_count=len(dataset),
            reference_cycle_years=float(reference_cycle_years),
            basis='INSUFFICIENT_OBSERVATIONS_FOR_TIMESPAN',
        )
    dts = sorted(parse_utc(r['decision_time_utc']) for r in dataset)
    start_dt, end_dt = dts[0], dts[-1]
    span_days = (end_dt - start_dt).total_seconds() / 86400.0
    span_years = max(0.0, span_days / 365.25)
    nominal_upper = span_years / float(reference_cycle_years)

    # Evaluate continuous coverage per cycle bucket of length `reference_cycle_years * 365.25` days
    bucket_days = float(reference_cycle_years) * 365.25
    n_buckets = int(math.floor(span_days / bucket_days)) if bucket_days > 0 else 0
    covered_buckets = 0
    max_gap_overall = max(
        ((dts[i] - dts[i - 1]).total_seconds() / 86400.0 for i in range(1, len(dts))),
        default=0.0,
    )
    for b in range(n_buckets):
        b_start = start_dt + timedelta(days=b * bucket_days)
        b_end = start_dt + timedelta(days=(b + 1) * bucket_days)
        in_b = [d for d in dts if b_start <= d < b_end]
        if len(in_b) < 8:
            continue
        gaps = [(in_b[i] - in_b[i - 1]).total_seconds() / 86400.0 for i in range(1, len(in_b))]
        head_gap = (in_b[0] - b_start).total_seconds() / 86400.0
        tail_gap = (b_end - in_b[-1]).total_seconds() / 86400.0
        if max(gaps + [head_gap, tail_gap]) <= 120.0:
            covered_buckets += 1

    # R3: Strictly separate nominal coverage diagnostics from unproven statistical independence!
    # Continuous coverage establishes a necessary upper bound ONLY — NEVER a proof of independent effective N.
    return dict(
        computable=True,
        nominal_cycle_coverage_upper_bound=round(nominal_upper, 4),
        continuously_covered_nominal_cycles=covered_buckets,
        statistically_independent_effective_cycles=None,
        coverage_is_not_independence_proof=True,
        max_inter_observation_gap_days=round(max_gap_overall, 2),
        calendar_span_years=round(span_years, 4),
        raw_observation_count=len(dataset),
        reference_cycle_years=float(reference_cycle_years),
        start_utc=iso_utc(start_dt),
        end_utc=iso_utc(end_dt),
        basis='NOMINAL_COVERAGE_DIAGNOSTIC_ONLY_STATISTICAL_INDEPENDENCE_UNPROVEN',
    )


def _validate_temporal_and_feature_integrity(
    dataset: list[dict[str, Any]],
    required_features: tuple[str, ...],
    *,
    missing_policy: str = 'REJECT',
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Enforce monotonic decision timestamps, zero feature/target leakage, and zero silent imputation."""
    if missing_policy not in ('REJECT', 'STRICT_DROP_AND_AUDIT'):
        raise ValueError(f'INVALID_MISSING_POLICY:{missing_policy}')
    cleaned: list[dict[str, Any]] = []
    dropped_missing = 0
    prev_dec = None

    for idx, row in enumerate(dataset):
        for tk in ('decision_time_utc', 'feature_available_at_utc', 'target_start_utc', 'target_maturity_utc'):
            if tk not in row or not row[tk]:
                raise ValueError(f'TEMPORAL_CONTRACT_MISSING_FIELD:row={idx}:field={tk}')
        dec_dt = parse_utc(row['decision_time_utc'])
        fav_dt = parse_utc(row['feature_available_at_utc'])
        tst_dt = parse_utc(row['target_start_utc'])
        tmt_dt = parse_utc(row['target_maturity_utc'])

        if prev_dec is not None and dec_dt <= prev_dec:
            raise ValueError(f'TEMPORAL_ORDER_VIOLATION_NON_MONOTONIC:row={idx}')
        if fav_dt > dec_dt:
            raise ValueError(f'TEMPORAL_LEAKAGE_FEATURE_AVAILABLE_AFTER_DECISION:row={idx}')
        if tst_dt < dec_dt:
            raise ValueError(f'TEMPORAL_LEAKAGE_TARGET_STARTS_BEFORE_DECISION:row={idx}')
        if tmt_dt <= tst_dt:
            raise ValueError(f'TEMPORAL_INVALID_TARGET_MATURITY:row={idx}')
        prev_dec = dec_dt

        # Strict missing value check (NO silent 0.0 fill!)
        try:
            _require_finite_feature(row, 'target_return', idx)
            for f in required_features:
                _require_finite_feature(row, f, idx)
        except ValueError:
            if missing_policy == 'REJECT':
                raise
            dropped_missing += 1
            continue
        cleaned.append(row)

    audit = dict(
        input_rows=len(dataset),
        valid_rows=len(cleaned),
        dropped_missing_rows=dropped_missing,
        missing_policy=missing_policy,
        zero_silent_imputation_enforced=True,
    )
    return cleaned, audit


def audit_presidential_vs_btc_halving_collinearity(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Dedicated collinearity audit between 4-year US Presidential cycle and ~4-year BTC Halving cycle."""
    if len(records) < 8:
        return dict(
            status='INSUFFICIENT_SAMPLES',
            n=len(records),
            severe_collinearity_detected=True,
            verdict='UNIDENTIFIABLE_DUE_TO_SMALL_N',
        )
    p_sin = [_require_finite_feature(r, 'political_sin', i) for i, r in enumerate(records)]
    p_cos = [_require_finite_feature(r, 'political_cos', i) for i, r in enumerate(records)]
    b_sin = [_require_finite_feature(r, 'btc_halving_sin', i) for i, r in enumerate(records)]
    b_cos = [_require_finite_feature(r, 'btc_halving_cos', i) for i, r in enumerate(records)]

    X = [[1.0, ps, pc] for ps, pc in zip(p_sin, p_cos)]
    beta = _fit_ridge(X, b_sin, ridge_lambda=1e-6)
    preds = [_predict_row(beta, row) for row in X]
    mean_y = statistics.fmean(b_sin)
    sst = math.fsum((y - mean_y) ** 2 for y in b_sin)
    ssr = math.fsum((y - p) ** 2 for y, p in zip(b_sin, preds))
    r2 = max(0.0, min(0.9999, 1.0 - (ssr / sst))) if sst > 1e-12 else 0.0
    vif = (1.0 / (1.0 - r2)) if r2 < 0.9999 else 10000.0
    corr_sin = _pearson(p_sin, b_sin)
    corr_cos = _pearson(p_cos, b_cos)

    severe = bool(vif >= 5.0 or abs(corr_sin) >= 0.70 or abs(corr_cos) >= 0.70)
    return dict(
        status='COLLINEARITY_AUDITED',
        n=len(records),
        corr_sin=round(corr_sin, 6),
        corr_cos=round(corr_cos, 6),
        phase_projection_r2=round(r2, 6),
        vif=round(vif, 4),
        severe_collinearity_detected=severe,
        verdict=(
            'UNIDENTIFIABLE_COLLINEAR_EFFECT: US_PRESIDENTIAL_4Y_AND_BTC_HALVING_4Y_CONFOUNDED'
            if severe
            else 'SEPARABLE_IN_PROVIDED_SAMPLE'
        ),
    )


def chow_structural_break_test(y: list[float], X: list[list[float]]) -> dict[str, Any]:
    n = len(y)
    k = len(X[0])
    split = n // 2
    if split <= k + 2 or (n - split) <= k + 2:
        return dict(status='INSUFFICIENT_DOF', f_stat=None, break_detected=False)

    def _rss(Xm: list[list[float]], ym: list[float]) -> float:
        b = _fit_ridge(Xm, ym, ridge_lambda=0.5)
        return math.fsum((yi - _predict_row(b, xi)) ** 2 for xi, yi in zip(Xm, ym))

    rss_p = _rss(X, y)
    rss_1 = _rss(X[:split], y[:split])
    rss_2 = _rss(X[split:], y[split:])
    denom = (rss_1 + rss_2) / max(1, n - 2 * k)
    if denom <= 1e-15:
        return dict(status='DEGENERATE_RESIDUALS', f_stat=0.0, break_detected=False)
    f_stat = max(0.0, ((rss_p - (rss_1 + rss_2)) / k) / denom)
    return dict(
        status='COMPUTED',
        split_index=split,
        f_stat=round(f_stat, 6),
        break_detected=bool(f_stat >= 3.0),
    )


def benjamini_hochberg_fdr(pvalues: dict[str, float], alpha: float = 0.05) -> dict[str, dict[str, Any]]:
    m = len(pvalues)
    if m == 0:
        return {}
    ordered = sorted(pvalues.items(), key=lambda kv: kv[1])
    bonf_alpha = alpha / m
    bh_passed_rank = 0
    for rank, (_, p) in enumerate(ordered, start=1):
        if p <= (rank / m) * alpha:
            bh_passed_rank = rank
    out: dict[str, dict[str, Any]] = {}
    for rank, (name, p) in enumerate(ordered, start=1):
        bh_thresh = (rank / m) * alpha
        out[name] = dict(
            raw_pvalue=round(p, 6),
            bonferroni_alpha=round(bonf_alpha, 6),
            bonferroni_pass=bool(p <= bonf_alpha),
            bh_threshold=round(bh_thresh, 6),
            bh_fdr_pass=bool(rank <= bh_passed_rank),
        )
    return out


def compute_ece(probs: list[float], outcomes: list[int], bins: int = 5) -> float:
    n = len(probs)
    if n == 0:
        return 1.0
    ece = 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        idx = [i for i, p in enumerate(probs) if (lo <= p < hi) or (b == bins - 1 and p == 1.0)]
        if not idx:
            continue
        avg_p = statistics.fmean(probs[i] for i in idx)
        avg_y = statistics.fmean(outcomes[i] for i in idx)
        ece += (len(idx) / n) * abs(avg_p - avg_y)
    return round(ece, 6)


def run_m0_m8_controlled_experiments(
    dataset: list[dict[str, Any]],
    *,
    data_origin: str = 'SYNTHETIC_TEST_ONLY',
    real_provenance: RealDatasetProvenance | None = None,
    active_ms_baseline: ActiveBaselineBenchmark | None = None,
    min_train: int = 24,
    embargo_days: float = 0.0,
    horizon_steps_for_hac: int = 1,
    min_oos_for_claim: int = 30,
    effective_macro_cycles_n: float | None = None,
    reference_cycle_years: float = 4.0,
    min_effective_macro_cycles: float = 10.0,
    missing_policy: str = 'REJECT',
    ridge_lambda: float = 4.0,
) -> dict[str, Any]:
    """Run expanding rolling OOS M0..M8 evaluation with strict temporal purge/embargo & anti-spoofing."""
    if data_origin not in VALID_DATA_ORIGINS:
        raise ValueError(f'INVALID_DATA_ORIGIN:{data_origin}')
    # P1-04-R2 #5: Hard floor on formal sample/cycle gates (callers CANNOT lower thresholds!)
    if float(reference_cycle_years) < MIN_FORMAL_REFERENCE_CYCLE_YEARS:
        raise ValueError(
            f'FORMAL_MACRO_CYCLE_FLOOR_VIOLATION:reference_cycle_years={reference_cycle_years}<{MIN_FORMAL_REFERENCE_CYCLE_YEARS}'
        )
    if float(min_effective_macro_cycles) < MIN_FORMAL_EFFECTIVE_MACRO_CYCLES:
        raise ValueError(
            f'FORMAL_MACRO_CYCLE_FLOOR_VIOLATION:min_effective_macro_cycles={min_effective_macro_cycles}<{MIN_FORMAL_EFFECTIVE_MACRO_CYCLES}'
        )
    if int(min_oos_for_claim) < 30:
        raise ValueError(f'FORMAL_OOS_SAMPLE_FLOOR_VIOLATION:min_oos_for_claim={min_oos_for_claim}<30')

    # P1-04-R2 #1, #2: Real data provenance MUST bind an actual verified PITStore!
    if data_origin != 'SYNTHETIC_TEST_ONLY':
        if real_provenance is None:
            raise ValueError('UNVERIFIED_REAL_DATA_PROVENANCE:REAL_PROVENANCE_OBJECT_REQUIRED')
        real_provenance.verify_against(dataset)

    ms_ledger_audit = active_ms_baseline.verify() if active_ms_baseline is not None else None

    all_required_feats = EXPERIMENT_GROUPS['M8_MULTIFACTOR_JOINT']
    cleaned, missing_audit = _validate_temporal_and_feature_integrity(
        dataset, all_required_feats, missing_policy=missing_policy,
    )
    n = len(cleaned)
    cycle_audit = compute_auditable_effective_macro_cycles(cleaned, reference_cycle_years=reference_cycle_years)

    # R3: Claimed independent cycles CANNOT exceed continuously_covered_nominal_cycles, AND
    # coverage alone does NOT prove statistical independence (`statistically_independent_effective_cycles` is None!)
    if effective_macro_cycles_n is not None:
        if isinstance(effective_macro_cycles_n, bool) or not math.isfinite(float(effective_macro_cycles_n)) or float(effective_macro_cycles_n) < 0.0:
            raise ValueError('INVALID_EFFECTIVE_MACRO_CYCLES_N')
        if cycle_audit['computable'] and float(effective_macro_cycles_n) > float(cycle_audit['continuously_covered_nominal_cycles']) + 1e-6:
            raise ValueError(
                f"CLAIMED_MACRO_CYCLES_EXCEEDS_CONTINUOUS_NOMINAL_COVERAGE:claimed={effective_macro_cycles_n}>covered={cycle_audit['continuously_covered_nominal_cycles']}"
            )
        resolved_eff_cycles: float | None = float(effective_macro_cycles_n)
    else:
        resolved_eff_cycles = None

    # Formal sufficiency requires audited statistical independence (never satisfied by coverage count alone!)
    audited_indep_n = cycle_audit.get('statistically_independent_effective_cycles')
    eff_cycles_sufficient = bool(
        resolved_eff_cycles is not None
        and audited_indep_n is not None
        and resolved_eff_cycles >= float(min_effective_macro_cycles)
        and float(audited_indep_n) >= float(min_effective_macro_cycles)
    )

    if n < min_train + 6:
        return dict(
            schema=SCHEMA_VERSION,
            data_origin=data_origin,
            dataset_sha256=canonical_sha256(cleaned),
            status='INSUFFICIENT_EVIDENCE',
            reason=f'INSUFFICIENT_OBSERVATIONS:{n}',
            effective_macro_cycles_n=resolved_eff_cycles,
            effective_macro_cycles_audit=cycle_audit,
            missing_data_audit=missing_audit,
            overall_verdict='INSUFFICIENT_EVIDENCE',
            calibrated_probability_claimed=False,
            **MCSRE_SAFETY_GATES,
        )

    collinearity = audit_presidential_vs_btc_halving_collinearity(cleaned)
    if isinstance(embargo_days, bool) or not math.isfinite(float(embargo_days)) or float(embargo_days) < 0.0:
        raise ValueError('INVALID_EMBARGO_DAYS')
    embargo_delta = timedelta(days=float(embargo_days))

    # Pre-parse timestamps once and derive true overlap-matched HAC lag from actual label intervals & cadence (P1-04-R2 #9)
    dec_dts = [parse_utc(r['decision_time_utc']) for r in cleaned]
    tst_dts = [parse_utc(r['target_start_utc']) for r in cleaned]
    mat_dts = [parse_utc(r['target_maturity_utc']) for r in cleaned]
    observed_step_days = statistics.median(
        (dec_dts[i] - dec_dts[i - 1]).total_seconds() / 86400.0 for i in range(1, n)
    )
    observed_horizon_days = statistics.median(
        (mat_dts[i] - tst_dts[i]).total_seconds() / 86400.0 for i in range(n)
    )
    derived_min_hac_lag = max(1, math.ceil(observed_horizon_days / max(observed_step_days, 1e-6)) - 1)
    hac_lag = max(derived_min_hac_lag, max(1, int(horizon_steps_for_hac) - 1))

    def _run_model(feature_names: tuple[str, ...]) -> dict[str, Any]:
        sq_errors: list[float] = []
        briers: list[float] = []
        probs: list[float] = []
        ups: list[int] = []
        all_X: list[list[float]] = []
        all_y: list[float] = []
        oos_decision_times: list[str] = []
        purged_pairs_total = 0

        for t in range(min_train, n):
            # P1-04 #6, #7: Strict time-based Purge + Embargo:
            # Admit training row s ONLY IF target_maturity_utc(s) <= decision_time_utc(t) - embargo_delta
            cutoff_train = dec_dts[t] - embargo_delta
            train_indices = [s for s in range(0, t) if mat_dts[s] <= cutoff_train]
            purged_pairs_total += (t - len(train_indices))
            if len(train_indices) < min_train:
                continue

            X_tr = [[1.0] + [float(cleaned[s][f]) for f in feature_names] for s in train_indices]
            y_tr = [float(cleaned[s]['target_return']) for s in train_indices]

            beta = _fit_ridge(X_tr, y_tr, ridge_lambda=ridge_lambda)
            x_te = [1.0] + [float(cleaned[t][f]) for f in feature_names]
            y_te = float(cleaned[t]['target_return'])
            y_hat = _predict_row(beta, x_te)

            tr_res = [yi - _predict_row(beta, xi) for xi, yi in zip(X_tr, y_tr)]
            tr_std = max(1e-4, math.sqrt(math.fsum(e * e for e in tr_res) / max(1, len(tr_res) - len(beta))))
            p_up = min(0.95, max(0.05, _norm_cdf(y_hat / tr_std)))
            up = 1 if y_te > 0.0 else 0

            sq_errors.append((y_te - y_hat) ** 2)
            briers.append((p_up - up) ** 2)
            probs.append(p_up)
            ups.append(up)
            all_X.append(x_te)
            all_y.append(y_te)
            oos_decision_times.append(cleaned[t]['decision_time_utc'])

        chow = chow_structural_break_test(all_y, all_X) if len(all_y) >= 10 else dict(status='INSUFFICIENT_DOF', f_stat=None, break_detected=False)
        return dict(
            oos_count=len(sq_errors),
            purged_train_pairs_total=purged_pairs_total,
            mse=round(statistics.fmean(sq_errors), 8) if sq_errors else None,
            brier=round(statistics.fmean(briers), 6) if briers else None,
            ece=compute_ece(probs, ups) if probs else 1.0,
            sq_errors=sq_errors,
            briers=briers,
            oos_decision_times=oos_decision_times,
            structural_break=chow,
        )

    raw_results = {name: _run_model(feats) for name, feats in EXPERIMENT_GROUPS.items()}
    m0 = raw_results['M0_SIMPLE_INTERCEPT_CONTROL']

    if m0['oos_count'] < 6:
        return dict(
            schema=SCHEMA_VERSION,
            data_origin=data_origin,
            dataset_sha256=canonical_sha256(cleaned),
            status='INSUFFICIENT_EVIDENCE',
            reason='INSUFFICIENT_OOS_AFTER_PURGE_EMBARGO',
            effective_macro_cycles_n=resolved_eff_cycles,
            effective_macro_cycles_audit=cycle_audit,
            missing_data_audit=missing_audit,
            overall_verdict='INSUFFICIENT_EVIDENCE',
            calibrated_probability_claimed=False,
            **MCSRE_SAFETY_GATES,
        )

    # Optional active MillenniumShield Step 05 benchmark alignment (P1-04 #10)
    ms_baseline_summary: dict[str, Any]
    if active_ms_baseline is not None:
        ms_sq: list[float] = []
        ms_br: list[float] = []
        for dt_str, row_idx in zip(m0['oos_decision_times'], range(len(m0['oos_decision_times']))):
            pred = active_ms_baseline.predictions_by_decision_utc.get(dt_str)
            if pred is None:
                raise ValueError(f'ACTIVE_BASELINE_MISSING_OOS_PREDICTION:{dt_str}')
            # Find matching cleaned row
            target_row = next(r for r in cleaned if r['decision_time_utc'] == dt_str)
            y_te = float(target_row['target_return'])
            up = 1 if y_te > 0.0 else 0
            ms_sq.append((y_te - float(pred['y_hat'])) ** 2)
            ms_br.append((float(pred['p_up']) - up) ** 2)
        ms_baseline_summary = dict(
            supplied=True,
            model_id=active_ms_baseline.model_id,
            model_version=active_ms_baseline.model_version,
            ledger_verification=ms_ledger_audit,
            evidence_sha256=active_ms_baseline.evidence_sha256,
            oos_count=len(ms_sq),
            mse=round(statistics.fmean(ms_sq), 8),
            brier=round(statistics.fmean(ms_br), 6),
        )
    else:
        ms_baseline_summary = dict(
            supplied=False,
            reason='NO_ACTIVE_MS_STEP05_BASELINE_SUPPLIED_USING_SIMPLE_INTERCEPT_CONTROL_ONLY',
        )

    pvals_mse: dict[str, float] = {}
    ablation: dict[str, dict[str, Any]] = {}
    for name, res in raw_results.items():
        if name == 'M0_SIMPLE_INTERCEPT_CONTROL':
            continue
        dm_mse = ps2.diebold_mariano_test(res['sq_errors'], m0['sq_errors'], max_lag=hac_lag)
        dm_brier = ps2.diebold_mariano_test(res['briers'], m0['briers'], max_lag=hac_lag)
        mse_skill = round(1.0 - (res['mse'] / m0['mse']), 6) if m0['mse'] and m0['mse'] > 1e-12 else 0.0
        brier_skill = round(1.0 - (res['brier'] / m0['brier']), 6) if m0['brier'] and m0['brier'] > 1e-12 else 0.0
        raw_p = float(dm_mse['pvalue_two_sided']) if (dm_mse['dm_t_stat'] is not None and dm_mse['dm_t_stat'] > 0) else 1.0
        pvals_mse[name] = raw_p
        ablation[name] = dict(
            oos_count=res['oos_count'],
            purged_train_pairs_total=res['purged_train_pairs_total'],
            mse=res['mse'],
            brier=res['brier'],
            ece=res['ece'],
            mse_skill_vs_m0=mse_skill,
            brier_skill_vs_m0=brier_skill,
            dm_mse=dm_mse,
            dm_brier=dm_brier,
            hac_lag_used=hac_lag,
            structural_break=res['structural_break'],
        )

    mtc = benjamini_hochberg_fdr(pvals_mse, alpha=0.05)
    winners_factor: list[str] = []
    winners_joint: list[str] = []
    for name, ab in ablation.items():
        corr = mtc[name]
        ab['multiple_testing'] = corr
        is_collinear_factor = (
            name in ('M1_POLITICAL', 'M7_BTC_SUPPLY_CYCLE')
            and bool(collinearity.get('severe_collinearity_detected'))
        )
        # P1-04 #8: Collinearity check runs BEFORE winner declaration; separate joint vs factor attribution!
        if data_origin == 'SYNTHETIC_TEST_ONLY':
            ab['factor_attribution_verdict'] = 'SYNTHETIC_TEST_ONLY_NEVER_REAL_PREDICTIVE_CLAIM'
            ab['joint_predictive_verdict'] = 'SYNTHETIC_TEST_ONLY_NEVER_REAL_PREDICTIVE_CLAIM'
            ab['verdict'] = 'SYNTHETIC_TEST_ONLY_NEVER_REAL_PREDICTIVE_CLAIM'
        elif ab['oos_count'] < min_oos_for_claim or not eff_cycles_sufficient:
            ab['factor_attribution_verdict'] = 'INSUFFICIENT_EVIDENCE'
            ab['joint_predictive_verdict'] = 'INSUFFICIENT_EVIDENCE'
            ab['verdict'] = 'INSUFFICIENT_EVIDENCE'
        elif is_collinear_factor:
            ab['factor_attribution_verdict'] = 'UNIDENTIFIABLE_DUE_TO_COLLINEARITY'
            ab['joint_predictive_verdict'] = 'NOT_APPLICABLE_SINGLE_FACTOR_CONFOUNDED'
            ab['verdict'] = 'UNIDENTIFIABLE_DUE_TO_COLLINEARITY'
        elif ab['mse_skill_vs_m0'] > 0.0 and ab['brier_skill_vs_m0'] > 0.0 and corr['bh_fdr_pass']:
            if name == 'M8_MULTIFACTOR_JOINT':
                ab['joint_predictive_verdict'] = 'CANDIDATE_JOINT_INCREMENTAL_SKILL_RESEARCH_ONLY'
                ab['factor_attribution_verdict'] = (
                    'INDIVIDUAL_POLITICAL_VS_HALVING_ATTRIBUTION_UNIDENTIFIABLE'
                    if collinearity.get('severe_collinearity_detected')
                    else 'JOINT_MODEL_REQUIRES_ABLATION_AUDIT'
                )
                ab['verdict'] = 'CANDIDATE_JOINT_INCREMENTAL_SKILL_RESEARCH_ONLY'
                winners_joint.append(name)
            else:
                ab['factor_attribution_verdict'] = 'CANDIDATE_INCREMENTAL_SKILL_DETECTED_RESEARCH_ONLY'
                ab['joint_predictive_verdict'] = 'SINGLE_FACTOR_ABLATION'
                ab['verdict'] = 'CANDIDATE_INCREMENTAL_SKILL_DETECTED_RESEARCH_ONLY'
                winners_factor.append(name)
        else:
            ab['factor_attribution_verdict'] = 'NO_PREDICTIVE_INCREMENT'
            ab['joint_predictive_verdict'] = 'NO_PREDICTIVE_INCREMENT'
            ab['verdict'] = 'NO_PREDICTIVE_INCREMENT'

    if data_origin == 'SYNTHETIC_TEST_ONLY':
        overall = 'SYNTHETIC_EXPERIMENT_HARNESS_VERIFIED_NO_REAL_EDGE_CLAIMED'
    elif m0['oos_count'] < min_oos_for_claim or not eff_cycles_sufficient:
        overall = 'INSUFFICIENT_EVIDENCE'
    elif winners_factor or winners_joint:
        overall = 'CANDIDATE_INCREMENTAL_SIGNAL_FOR_AUDIT_ONLY'
    else:
        overall = 'NO_PREDICTIVE_INCREMENT_OVER_M0_BASELINE'

    return dict(
        schema=SCHEMA_VERSION,
        data_origin=data_origin,
        dataset_sha256=canonical_sha256(cleaned),
        effective_macro_cycles_n=resolved_eff_cycles,
        effective_macro_cycles_audit=cycle_audit,
        effective_macro_cycles_sufficient=eff_cycles_sufficient,
        high_freq_bars_not_independent_macro_n=True,
        missing_data_audit=missing_audit,
        purge_embargo_config=dict(
            time_based_purge_enforced=True,
            embargo_days=float(embargo_days),
            observed_step_days=round(observed_step_days, 4),
            observed_horizon_days=round(observed_horizon_days, 4),
            derived_min_hac_lag=derived_min_hac_lag,
            hac_lag_used=hac_lag,
        ),
        m0_baseline=dict(
            baseline_role='M0_SIMPLE_INTERCEPT_CONTROL',
            is_active_millenniumshield_baseline=False,
            oos_count=m0['oos_count'],
            purged_train_pairs_total=m0['purged_train_pairs_total'],
            mse=m0['mse'],
            brier=m0['brier'],
            ece=m0['ece'],
            structural_break=m0['structural_break'],
        ),
        active_millenniumshield_baseline=ms_baseline_summary,
        ablation_m1_m8=ablation,
        presidential_vs_btc_halving_collinearity=collinearity,
        calibrated_probability_claimed=False,
        overall_verdict=overall,
        **MCSRE_SAFETY_GATES,
    )
