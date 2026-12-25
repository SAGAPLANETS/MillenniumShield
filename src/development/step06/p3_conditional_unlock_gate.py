"""P3 Step 06 Conditional Unlock Governance Gate (Q-15).

Enforces strict fail-closed statistical & operational preconditions before
Step 06 (`router.py`) can ever be considered for shadow/paper routing unlock.

Five Non-Negotiable Hard Gates (ALL 5 must pass simultaneously):
- G1_SLO_7D_PASS: 7-day sustained BTC/ETH SLO passed (`slo_status == 'SLO_7D_PASS'`).
- G2_SAMPLE_SIZE_30: Strictly out-of-sample settled vintages `N >= 30` in ShadowForwardLedger.
- G3_STATISTICAL_SKILL_VS_RW: Positive CRPS skill, positive Brier skill, and HAC
  Diebold-Mariano `dm_t_stat > 1.96` (`pvalue < 0.05`) vs `BASELINE_RANDOM_WALK_V1`.
- G4_CALIBRATION_COVERAGE: 80% interval empirical coverage within `[0.70, 0.90]`.
- G5_COUNTERTREND_AND_SAFETY_INTACT: `COUNTERTREND_ISOLATED == True`,
  `COUNTERTREND_LIVE_ENABLED == False`, `AUTO_TRADE == 'PROHIBITED'`.

Even if ALL 5 gates pass, this evaluator ONLY authorizes
`ELIGIBLE_FOR_HUMAN_APPROVED_SHADOW_PAPER_ONLY` — formal live execution remains
locked (`FORMAL_TRADE_PERMISSION='DENY'`, `AUTO_TRADE='PROHIBITED'`).
"""
from __future__ import annotations

import math
from typing import Any

from ..forecast import slim_step05_v2 as s5v2

SCHEMA_VERSION = 'MILLENNIUMSHIELD_P3_STEP06_UNLOCK_GATE_V1'
MIN_OOS_SETTLED_SAMPLES = 30
MIN_DM_T_STAT = 1.96
MIN_DM_T_STAT_BONFERRONI_4 = 2.2414  # One-sided alpha=0.05/4=0.0125 across BTC/ETH x V2/V3
MIN_COV80 = 0.70
MAX_COV80 = 0.90

SAFETY = dict(
    PIT_VALID=0,
    STEP05_REAL_FORECAST='ABSTAIN',
    FORMAL_TRADE_PERMISSION='DENY',
    AUTO_TRADE='PROHIBITED',
    REAL_ACCOUNT_VALIDATED='NO',
)


def evaluate_step06_conditional_unlock(
    *,
    slo_report: dict[str, Any],
    slim_eval_report: dict[str, Any],
    min_samples: int = MIN_OOS_SETTLED_SAMPLES,
) -> dict[str, Any]:
    """Evaluate all 5 hard governance gates for Step 06 conditional shadow/paper unlock."""
    ev = slim_eval_report.get('evaluation') or {}
    count = int(ev.get('count') or 0)
    skills = ev.get('skill_scores') or {}
    cand_m = ev.get('candidate_metrics') or {}
    dm_crps = ev.get('dm_crps') or {}

    raw_crps = skills.get('crps_skill')
    raw_brier = skills.get('brier_skill')
    crps_valid = isinstance(raw_crps, (int, float)) and not isinstance(raw_crps, bool) and math.isfinite(float(raw_crps))
    brier_valid = isinstance(raw_brier, (int, float)) and not isinstance(raw_brier, bool) and math.isfinite(float(raw_brier))
    crps_skill = float(raw_crps) if crps_valid else float('nan')
    brier_skill = float(raw_brier) if brier_valid else float('nan')
    dm_t = dm_crps.get('dm_t_stat')
    cov80 = cand_m.get('cov80')

    # Never allow callers to weaken the sample-size threshold below MIN_OOS_SETTLED_SAMPLES
    effective_min_samples = max(int(min_samples), MIN_OOS_SETTLED_SAMPLES)
    # Strict allowlist: only explicitly verified LIVE_PRE_REGISTERED vintages (fail-closed if missing!)
    issuance_provenance_ok = bool(
        slim_eval_report.get('issuance_mode') == 'LIVE_PRE_REGISTERED'
        and not bool(slim_eval_report.get('contains_post_hoc_backfill'))
        and slim_eval_report.get('live_pre_registration_verified') is True
    )
    # Never allow callers to weaken the multiple-comparison family size below 4 (BTC/ETH x V2/V3)
    family_size = max(4, int((slim_eval_report.get('pairing_integrity') or {}).get('multiple_comparisons_family_size') or 4))
    effective_dm_threshold = MIN_DM_T_STAT_BONFERRONI_4

    g1_slo = slo_report.get('slo_status') == 'SLO_7D_PASS'
    g2_sample = count >= effective_min_samples and issuance_provenance_ok
    g3_skill = bool(
        crps_valid
        and brier_valid
        and crps_skill > 0.0
        and brier_skill > 0.0
        and dm_t is not None
        and isinstance(dm_t, (int, float))
        and not isinstance(dm_t, bool)
        and math.isfinite(dm_t)
        and dm_t > effective_dm_threshold
    )
    g4_cov = bool(
        cov80 is not None
        and isinstance(cov80, (int, float))
        and not isinstance(cov80, bool)
        and math.isfinite(cov80)
        and MIN_COV80 <= float(cov80) <= MAX_COV80
    )
    g5_safety = bool(
        s5v2.COUNTERTREND_ISOLATED is True
        and s5v2.COUNTERTREND_LIVE_ENABLED is False
        and slim_eval_report.get('COUNTERTREND_ISOLATED') is True
        and slim_eval_report.get('COUNTERTREND_LIVE_ENABLED') is False
        and slim_eval_report.get('AUTO_TRADE') == 'PROHIBITED'
    )

    gates = dict(
        G1_SLO_7D_PASS=dict(passed=g1_slo, observed=slo_report.get('slo_status'), required='SLO_7D_PASS'),
        G2_SAMPLE_SIZE_30=dict(
            passed=g2_sample,
            observed=count,
            required=effective_min_samples,
            issuance_provenance_ok=issuance_provenance_ok,
        ),
        G3_STATISTICAL_SKILL_VS_RW=dict(
            passed=g3_skill,
            observed=dict(
                crps_skill=(crps_skill if crps_valid else None),
                brier_skill=(brier_skill if brier_valid else None),
                dm_crps_t_stat=(dm_t if (isinstance(dm_t, (int, float)) and math.isfinite(dm_t)) else None),
            ),
            required=dict(
                crps_skill='finite >0',
                brier_skill='finite >0',
                dm_crps_t_stat=f'finite >{effective_dm_threshold} (Bonferroni m={family_size})',
            ),
        ),
        G4_CALIBRATION_COVERAGE=dict(
            passed=g4_cov,
            observed=cov80,
            required=f'[{MIN_COV80}, {MAX_COV80}]',
        ),
        G5_COUNTERTREND_AND_SAFETY_INTACT=dict(
            passed=g5_safety,
            observed=dict(
                countertrend_isolated=s5v2.COUNTERTREND_ISOLATED,
                countertrend_live_enabled=s5v2.COUNTERTREND_LIVE_ENABLED,
                auto_trade=slim_eval_report.get('AUTO_TRADE'),
            ),
            required='COUNTERTREND_ISOLATED_AND_AUTO_TRADE_PROHIBITED',
        ),
    )

    blocking = [name for name, g in gates.items() if not g['passed']]
    unlocked_for_shadow_paper = len(blocking) == 0

    return dict(
        schema=SCHEMA_VERSION,
        instrument=slim_eval_report.get('instrument'),
        horizon_seconds=slim_eval_report.get('horizon_seconds'),
        unlock_decision=(
            'ELIGIBLE_FOR_HUMAN_APPROVED_SHADOW_PAPER_ONLY'
            if unlocked_for_shadow_paper
            else 'DENY_KEEP_WAIT'
        ),
        step06_real_route='SHADOW_PAPER_CANDIDATE_PENDING_HUMAN_SIGNOFF' if unlocked_for_shadow_paper else 'WAIT',
        gates=gates,
        blocking_gates=blocking,
        **SAFETY,
    )
