"""MCSRE Section 4: External Unverified Hypothesis Registry (H02..H07).

Hard Governance Rules:
1. Registers unverified external predictions H02, H03, H04, H05, H06, H07 with
   `source_verified = False` and `original_publication_time = None`.
2. Registration timestamp MUST NOT be backdated before `2026-12-09T00:00:00Z`
   (anti-fabrication guard).
3. Quantitative confirmation & falsification criteria are frozen at registration
   time and sealed with SHA-256 (`criteria_sha256`); post-hoc modification is
   forbidden.
4. Any hypothesis whose evaluation window begins before `registered_at` (e.g.
   H02 covering 2026 H2 registered on 2026-12-09) is permanently tagged
   `oos_eligible = False` (`RETROSPECTIVE_RESEARCH_ONLY_NEVER_OOS_SUCCESS`) so
   elapsed price action can NEVER be credited as an out-of-sample forecast win.
5. Supports strictly the 5 valid statuses:
   `PENDING`, `SUPPORTED`, `REJECTED`, `INSUFFICIENT_EVIDENCE`, `NOT_EVALUABLE`.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from typing import Any

from . import MCSRE_SAFETY_GATES
from .data_governance import PITStore, parse_utc

SCHEMA_VERSION = 'MCSRE_EXTERNAL_HYPOTHESIS_REGISTRY_V1'
MIN_REGISTRATION_UTC = '2026-12-09T00:00:00Z'
DEFAULT_REGISTERED_AT_UTC = '2026-12-09T09:00:00Z'

VALID_STATUSES = frozenset((
    'PENDING',
    'SUPPORTED',
    'REJECTED',
    'INSUFFICIENT_EVIDENCE',
    'NOT_EVALUABLE',
))


def _canon_hash(obj: Any) -> str:
    return sha256(
        json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')
    ).hexdigest()


@dataclass(frozen=True)
class ExternalHypothesis:
    hypothesis_id: str
    title: str
    statement: str
    source: str
    source_verified: bool
    original_publication_time: str | None
    registered_at: str
    evaluation_window: dict[str, str]
    confirmation_criteria: dict[str, Any]
    falsification_criteria: dict[str, Any]
    evidence: tuple[dict[str, Any], ...]
    status: str
    oos_eligible: bool
    evaluation_scope: str
    criteria_sha256: str

    def __post_init__(self) -> None:
        if self.status not in VALID_STATUSES:
            raise ValueError(f'INVALID_HYPOTHESIS_STATUS:{self.status}')
        reg_dt = parse_utc(self.registered_at)
        min_dt = parse_utc(MIN_REGISTRATION_UTC)
        if reg_dt < min_dt:
            raise ValueError(f'RETROACTIVE_REGISTRATION_FORBIDDEN:{self.registered_at}<{MIN_REGISTRATION_UTC}')
        start_dt = parse_utc(self.evaluation_window['start_utc'])
        end_dt = parse_utc(self.evaluation_window['end_utc'])
        if end_dt <= start_dt:
            raise ValueError('INVALID_EVALUATION_WINDOW')
        # Strict anti-retroactive OOS rule: if evaluation started before registration, CANNOT claim OOS!
        if start_dt < reg_dt and self.oos_eligible:
            raise ValueError(f'RETROSPECTIVE_WINDOW_CANNOT_BE_OOS_ELIGIBLE:{self.hypothesis_id}')
        expected_sha = _canon_hash({
            'evaluation_window': self.evaluation_window,
            'confirmation_criteria': self.confirmation_criteria,
            'falsification_criteria': self.falsification_criteria,
        })
        if self.criteria_sha256 != expected_sha:
            raise ValueError(f'CRITERIA_INTEGRITY_HASH_MISMATCH:{self.hypothesis_id}')


def _make_hypothesis(
    *,
    hypothesis_id: str,
    title: str,
    statement: str,
    start_utc: str,
    end_utc: str,
    confirmation_criteria: dict[str, Any],
    falsification_criteria: dict[str, Any],
    registered_at: str = DEFAULT_REGISTERED_AT_UTC,
    initial_status: str = 'PENDING',
) -> ExternalHypothesis:
    window = {'start_utc': start_utc, 'end_utc': end_utc}
    reg_dt = parse_utc(registered_at)
    start_dt = parse_utc(start_utc)
    oos_eligible = start_dt >= reg_dt
    scope = (
        'PROSPECTIVE_OOS_ELIGIBLE'
        if oos_eligible
        else 'RETROSPECTIVE_RESEARCH_ONLY_NEVER_OOS_SUCCESS'
    )
    criteria_sha = _canon_hash({
        'evaluation_window': window,
        'confirmation_criteria': confirmation_criteria,
        'falsification_criteria': falsification_criteria,
    })
    return ExternalHypothesis(
        hypothesis_id=hypothesis_id,
        title=title,
        statement=statement,
        source='EXTERNAL_UNVERIFIED_UNKNOWN_AUTHOR',
        source_verified=False,
        original_publication_time=None,
        registered_at=registered_at,
        evaluation_window=window,
        confirmation_criteria=confirmation_criteria,
        falsification_criteria=falsification_criteria,
        evidence=(),
        status=initial_status,
        oos_eligible=oos_eligible,
        evaluation_scope=scope,
        criteria_sha256=criteria_sha,
    )


def build_default_hypothesis_registry(
    *,
    registered_at: str = DEFAULT_REGISTERED_AT_UTC,
) -> dict[str, ExternalHypothesis]:
    """Build the frozen registry containing H02..H07 with pre-registered quantitative criteria."""
    items = (
        _make_hypothesis(
            hypothesis_id='H02',
            title='2026年下半年黄金暴跌',
            statement='Unverified external claim that Gold experiences a sharp crash during 2026 H2.',
            start_utc='2026-07-01T00:00:00Z',
            end_utc='2026-12-31T23:59:59Z',
            confirmation_criteria=dict(
                series_id='GOLD_NOMINAL_USD',
                metric='peak_to_trough_drawdown_pct',
                operator='<=',
                threshold=-20.0,
                note='Nominal USD gold drawdown >= 20% from 2026-H2 peak to trough within window; retrospective-only due to 2026-12-09 registration.',
            ),
            falsification_criteria=dict(
                series_id='GOLD_NOMINAL_USD',
                metric='peak_to_trough_drawdown_pct',
                operator='>',
                threshold=-15.0,
                note='Max peak-to-trough drawdown in 2026 H2 remains milder than -15%.',
            ),
            registered_at=registered_at,
        ),
        _make_hypothesis(
            hypothesis_id='H03',
            title='黄金随后进入约十年熊市',
            statement='Unverified external claim that Gold enters an approximately 10-year structural bear market following 2026 H2.',
            start_utc='2027-01-01T00:00:00Z',
            end_utc='2036-12-31T23:59:59Z',
            confirmation_criteria=dict(
                series_id='GOLD_REAL_CPI_ADJ',
                metric='real_price_below_2026_peak_pct_of_months',
                operator='>=',
                threshold=80.0,
                and_cumulative_real_return_pct_lte=-25.0,
                note='CPI-adjusted real gold stays below 2026 peak for >=80% of months across 2027-2036 with <= -25% real return at trough/midpoint.',
            ),
            falsification_criteria=dict(
                series_id='GOLD_REAL_CPI_ADJ',
                metric='sustained_new_real_high_months',
                operator='>=',
                threshold=6,
                note='CPI-adjusted real gold exceeds 2026 peak by >=10% for >=6 consecutive months before 2033.',
            ),
            registered_at=registered_at,
        ),
        _make_hypothesis(
            hypothesis_id='H04',
            title='2027年发生全球性金融危机',
            statement='Unverified external claim that a global systemic financial crisis occurs in 2027.',
            start_utc='2027-01-01T00:00:00Z',
            end_utc='2027-12-31T23:59:59Z',
            confirmation_criteria=dict(
                required_indicators=('HY_OAS_BPS', 'VIX', 'NFCI', 'BANK_STRESS_OR_INTERVENTION'),
                hy_oas_bps_gte=750.0,
                vix_gte=40.0,
                nfci_gte=1.0,
                min_conditions_met=3,
                note='At least 3 of 4 systemic stress criteria (HY OAS >=750bp, VIX >=40, NFCI >=+1.0, major systemic bank/NBFI liquidity intervention) triggered concurrently in 2027.',
            ),
            falsification_criteria=dict(
                hy_oas_max_lt=550.0,
                vix_max_lt=35.0,
                nfci_max_lt=0.5,
                note='No systemic liquidity/credit breakdown occurs throughout 2027 (HY OAS <550bp, VIX <35, NFCI <0.5).',
            ),
            registered_at=registered_at,
        ),
        _make_hypothesis(
            hypothesis_id='H05',
            title='AI投资泡沫发生出清',
            statement='Unverified external claim that AI capital-market & CapEx investment bubble undergoes a major clearing/de-rating.',
            start_utc='2027-01-01T00:00:00Z',
            end_utc='2028-12-31T23:59:59Z',
            confirmation_criteria=dict(
                ai_equity_basket_drawdown_pct_lte=-35.0,
                hyperscaler_capex_yoy_deceleration_pp_lte=-20.0,
                note='AI/Semiconductor index drawdown >=35% from peak AND hyperscaler CapEx YoY growth decelerates by >=20 percentage points (SEC EDGAR 10-Q/10-K).',
            ),
            falsification_criteria=dict(
                ai_equity_basket_drawdown_pct_gt=-20.0,
                hyperscaler_capex_yoy_growth_gte=10.0,
                note='AI index stays within -20% drawdown while hyperscaler CapEx YoY growth remains >=+10% throughout 2027-2028.',
            ),
            registered_at=registered_at,
        ),
        _make_hypothesis(
            hypothesis_id='H06',
            title='市场在消化AI投资过剩后重新进入增长阶段',
            statement='Unverified external claim that after digesting AI overinvestment, markets & real productivity re-enter a sustained growth expansion.',
            start_utc='2028-01-01T00:00:00Z',
            end_utc='2031-12-31T23:59:59Z',
            confirmation_criteria=dict(
                prerequisite_hypothesis='H05_SUPPORTED',
                us_productivity_yoy_pct_gte=2.0,
                ai_roic_expansion_bps_gte=150.0,
                equity_new_high_recovery=True,
                note='Conditional on H05 clearing first: US productivity growth >=2.0% YoY, AI sector ROIC improves >=150bp, and broad equity index reclaims prior highs.',
            ),
            falsification_criteria=dict(
                prerequisite_h05_rejected_or_prolonged_stagnation=True,
                note='Either H05 never occurs (makes conditional recovery NOT_EVALUABLE) or real productivity/ROIC fails to expand over 2028-2031.',
            ),
            registered_at=registered_at,
        ),
        _make_hypothesis(
            hypothesis_id='H07',
            title='俄乌战争于2027年结束',
            statement='Unverified external claim that the Russia-Ukraine war formally ends in 2027.',
            start_utc='2027-01-01T00:00:00Z',
            end_utc='2027-12-31T23:59:59Z',
            confirmation_criteria=dict(
                required_geopolitical_states=('FORMAL_PEACE_TREATY', 'LONG_TERM_CEASEFIRE'),
                min_verified_official_sources=2,
                sustained_hostility_cessation_days_gte=90,
                note='Confirmed ONLY by >=2 verified official/institutional sources (e.g. UN/UCDP/ACLED + bilateral official texts) documenting FORMAL_PEACE_TREATY or >=90-day verified LONG_TERM_CEASEFIRE in 2027; negotiations or temporary truces DO NOT confirm.',
            ),
            falsification_criteria=dict(
                active_state_based_conflict_persists_at_window_end=True,
                note='Active high-intensity armed conflict persists through 2027-12-31 per UCDP/ACLED.',
            ),
            registered_at=registered_at,
        ),
    )
    return {h.hypothesis_id: h for h in items}


def evaluate_hypothesis(
    hyp: ExternalHypothesis,
    pit_store: PITStore,
    as_of_utc: str,
    *,
    allow_synthetic: bool = False,
) -> dict[str, Any]:
    """Deterministically evaluate a registered hypothesis strictly using PIT-visible data as of `as_of_utc`.

    Never fabricates evidence and never credits retrospective windows as out-of-sample forecast wins.
    """
    now_dt = parse_utc(as_of_utc)
    start_dt = parse_utc(hyp.evaluation_window['start_utc'])
    end_dt = parse_utc(hyp.evaluation_window['end_utc'])

    if now_dt < start_dt:
        return dict(
            hypothesis_id=hyp.hypothesis_id,
            as_of_utc=as_of_utc,
            status='PENDING',
            reason='EVALUATION_WINDOW_NOT_YET_STARTED',
            oos_eligible=hyp.oos_eligible,
            evaluation_scope=hyp.evaluation_scope,
            criteria_sha256=hyp.criteria_sha256,
            evidence_observed=[],
        )

    # H02 deterministic quantitative evaluation if GOLD_NOMINAL_USD PIT series is supplied
    if hyp.hypothesis_id == 'H02':
        obs = pit_store.query_as_of('GOLD_NOMINAL_USD', as_of_utc, allow_synthetic=allow_synthetic)
        in_win = [o for o in obs if start_dt <= parse_utc(o.observation_time) <= end_dt]
        if len(in_win) < 5:
            return dict(
                hypothesis_id=hyp.hypothesis_id,
                as_of_utc=as_of_utc,
                status='INSUFFICIENT_EVIDENCE',
                reason='MISSING_VERIFIED_GOLD_PIT_SERIES',
                oos_eligible=False,
                evaluation_scope=hyp.evaluation_scope,
                criteria_sha256=hyp.criteria_sha256,
                evidence_observed=[],
            )
        peak = in_win[0].value
        max_dd = 0.0
        for o in in_win:
            if o.value > peak:
                peak = o.value
            dd = (o.value - peak) / peak * 100.0 if peak > 0 else 0.0
            if dd < max_dd:
                max_dd = dd
        ev_note = dict(
            series_id='GOLD_NOMINAL_USD',
            observations_in_window=len(in_win),
            max_peak_to_trough_drawdown_pct=round(max_dd, 4),
            data_origins=sorted({o.data_origin for o in in_win}),
            counted_as_oos_success=False,  # Permanently False for H02!
        )
        if max_dd <= float(hyp.confirmation_criteria['threshold']):
            status = 'SUPPORTED'
            reason = 'RETROSPECTIVE_CRITERION_MET_NOT_OOS_SUCCESS'
        elif now_dt >= end_dt and max_dd > float(hyp.falsification_criteria['threshold']):
            status = 'REJECTED'
            reason = 'WINDOW_CLOSED_FALSIFICATION_CRITERION_MET'
        elif now_dt < end_dt:
            status = 'PENDING'
            reason = 'WINDOW_STILL_OPEN_NEITHER_BOUND_TRIGGERED'
        else:
            status = 'INSUFFICIENT_EVIDENCE'
            reason = 'BETWEEN_CONFIRMATION_AND_FALSIFICATION_GRAY_ZONE'
        return dict(
            hypothesis_id=hyp.hypothesis_id,
            as_of_utc=as_of_utc,
            status=status,
            reason=reason,
            oos_eligible=False,
            evaluation_scope=hyp.evaluation_scope,
            criteria_sha256=hyp.criteria_sha256,
            evidence_observed=[ev_note],
        )

    # All other hypotheses (H03..H07) fail closed when required PIT macro/event feeds are absent
    return dict(
        hypothesis_id=hyp.hypothesis_id,
        as_of_utc=as_of_utc,
        status='PENDING' if now_dt < end_dt else 'INSUFFICIENT_EVIDENCE',
        reason='EXTERNAL_PIT_EVIDENCE_NOT_AVAILABLE_OFFLINE',
        oos_eligible=hyp.oos_eligible,
        evaluation_scope=hyp.evaluation_scope,
        criteria_sha256=hyp.criteria_sha256,
        evidence_observed=[],
    )


def export_hypothesis_registry_report(
    *,
    as_of_utc: str = DEFAULT_REGISTERED_AT_UTC,
    pit_store: PITStore | None = None,
    allow_synthetic: bool = False,
) -> dict[str, Any]:
    reg = build_default_hypothesis_registry()
    store = pit_store if pit_store is not None else PITStore()
    return dict(
        schema=SCHEMA_VERSION,
        registered_at_floor_utc=MIN_REGISTRATION_UTC,
        as_of_utc=as_of_utc,
        hypotheses={k: asdict(v) for k, v in reg.items()},
        evaluations={k: evaluate_hypothesis(v, store, as_of_utc, allow_synthetic=allow_synthetic) for k, v in reg.items()},
        **MCSRE_SAFETY_GATES,
    )
