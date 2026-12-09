"""MCSRE Section 4 (R1 Hardened): External Unverified Hypothesis Registry (H02..H07).

R1 Remediation (P1-01, P2-1, P2-2):
1. Deep recursive immutability (`MappingProxyType` / `tuple`) for `evaluation_window`,
   `confirmation_criteria`, `falsification_criteria`, and `evidence` — in-place mutation
   raises `TypeError` immediately.
2. Independent sealed registry anchor (`SEALED_HYPOTHESIS_ANCHORS`) binding each official
   hypothesis (`H02`..`H07`) to its immutable `criteria_sha256`, `registered_at`,
   `registration_evidence`, and `evaluator_implemented` flag. Callers CANNOT spoof
   tampered criteria by recomputing `criteria_sha256`, backdating, or cross-version swapping.
3. `verify_hypothesis_integrity` is invoked on EVERY `evaluate_hypothesis(...)` call
   prior to any evaluation.
4. `H03`..`H07` explicitly declare `evaluator_implemented = False` and return
   `NOT_EVALUABLE` (`HYPOTHESIS_EVALUATOR_NOT_IMPLEMENTED_YET`) once their windows open,
   never conflating unimplemented evaluators with missing real data.
5. Synthetic fixtures can NEVER set formal `status` to `SUPPORTED` or `REJECTED`; formal
   status remains `NOT_EVALUABLE` while any dry-run preview is isolated in
   `synthetic_dry_run_preview`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from . import MCSRE_SAFETY_GATES
from .data_governance import PITStore, SyntheticPITStore, parse_utc

SCHEMA_VERSION = 'MCSRE_EXTERNAL_HYPOTHESIS_REGISTRY_V3_R2'
SEALED_REGISTRY_VERSION = 'MCSRE_HYPOTHESIS_ANCHOR_V1_20261209'
MIN_REGISTRATION_UTC = '2026-12-09T00:00:00Z'
DEFAULT_REGISTERED_AT_UTC = '2026-12-09T09:00:00Z'
SEALED_HISTORICAL_REGISTRY_PATH = Path(
    r'H:\MillenniumShield_Unified\MS_UNIFIED_P0_20261205\mcsre_audit_20261209\mcsre_hypothesis_registry.json'
)

# Trusted provenance anchor tying the initial registration to the audited Git commit & sealed artifact
SEALED_REGISTRATION_EVIDENCE: Mapping[str, str] = MappingProxyType({
    'anchor_version': SEALED_REGISTRY_VERSION,
    'initial_registration_commit_sha': '3d84b929da4e2626d7eabb08782cef461480800b',
    'audit_base_commit_sha': 'ea1acce5f5ea97d75ab49f9602f31d413fe79355',
    'sealed_registry_json_sha256': 'ddbf86184d3f76c81721cb5e4161f3ae86aa0750e8a96b8308a72e3222e194aa',
    'registered_at_utc': DEFAULT_REGISTERED_AT_UTC,
})

VALID_STATUSES = frozenset((
    'PENDING',
    'SUPPORTED',
    'REJECTED',
    'INSUFFICIENT_EVIDENCE',
    'NOT_EVALUABLE',
))


def _deep_freeze(obj: Any) -> Any:
    """Recursively convert dicts/lists/sets into read-only MappingProxyType/tuple."""
    if isinstance(obj, Mapping):
        return MappingProxyType({str(k): _deep_freeze(v) for k, v in obj.items()})
    if isinstance(obj, (list, tuple)):
        return tuple(_deep_freeze(v) for v in obj)
    if isinstance(obj, (set, frozenset)):
        return tuple(sorted((_deep_freeze(v) for v in obj), key=str))
    return obj


def _deep_thaw(obj: Any) -> Any:
    """Convert frozen MappingProxyType/tuple trees to plain JSON-serializable objects."""
    if isinstance(obj, Mapping):
        return {str(k): _deep_thaw(v) for k, v in obj.items()}
    if isinstance(obj, tuple):
        return [_deep_thaw(v) for v in obj]
    return obj


def _canon_hash(obj: Any) -> str:
    return sha256(
        json.dumps(_deep_thaw(obj), sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')
    ).hexdigest()


# Immutable canonical criteria payloads for H02..H07 (exact same criteria as V1, now anchor-pinned)
_CANONICAL_HYPOTHESIS_SPECS: Mapping[str, Mapping[str, Any]] = _deep_freeze({
    'H02': {
        'title': '2026年下半年黄金暴跌',
        'statement': 'Unverified external claim that Gold experiences a sharp crash during 2026 H2.',
        'evaluation_window': {'start_utc': '2026-07-01T00:00:00Z', 'end_utc': '2026-12-31T23:59:59Z'},
        'confirmation_criteria': {
            'series_id': 'GOLD_NOMINAL_USD',
            'metric': 'peak_to_trough_drawdown_pct',
            'operator': '<=',
            'threshold': -20.0,
            'note': 'Nominal USD gold drawdown >= 20% from 2026-H2 peak to trough within window; retrospective-only due to 2026-12-09 registration.',
        },
        'falsification_criteria': {
            'series_id': 'GOLD_NOMINAL_USD',
            'metric': 'peak_to_trough_drawdown_pct',
            'operator': '>',
            'threshold': -15.0,
            'note': 'Max peak-to-trough drawdown in 2026 H2 remains milder than -15%.',
        },
        'evaluator_implemented': True,
    },
    'H03': {
        'title': '黄金随后进入约十年熊市',
        'statement': 'Unverified external claim that Gold enters an approximately 10-year structural bear market following 2026 H2.',
        'evaluation_window': {'start_utc': '2027-01-01T00:00:00Z', 'end_utc': '2036-12-31T23:59:59Z'},
        'confirmation_criteria': {
            'series_id': 'GOLD_REAL_CPI_ADJ',
            'metric': 'real_price_below_2026_peak_pct_of_months',
            'operator': '>=',
            'threshold': 80.0,
            'and_cumulative_real_return_pct_lte': -25.0,
            'note': 'CPI-adjusted real gold stays below 2026 peak for >=80% of months across 2027-2036 with <= -25% real return at trough/midpoint.',
        },
        'falsification_criteria': {
            'series_id': 'GOLD_REAL_CPI_ADJ',
            'metric': 'sustained_new_real_high_months',
            'operator': '>=',
            'threshold': 6,
            'note': 'CPI-adjusted real gold exceeds 2026 peak by >=10% for >=6 consecutive months before 2033.',
        },
        'evaluator_implemented': False,
    },
    'H04': {
        'title': '2027年发生全球性金融危机',
        'statement': 'Unverified external claim that a global systemic financial crisis occurs in 2027.',
        'evaluation_window': {'start_utc': '2027-01-01T00:00:00Z', 'end_utc': '2027-12-31T23:59:59Z'},
        'confirmation_criteria': {
            'required_indicators': ('HY_OAS_BPS', 'VIX', 'NFCI', 'BANK_STRESS_OR_INTERVENTION'),
            'hy_oas_bps_gte': 750.0,
            'vix_gte': 40.0,
            'nfci_gte': 1.0,
            'min_conditions_met': 3,
            'note': 'At least 3 of 4 systemic stress criteria (HY OAS >=750bp, VIX >=40, NFCI >=+1.0, major systemic bank/NBFI liquidity intervention) triggered concurrently in 2027.',
        },
        'falsification_criteria': {
            'hy_oas_max_lt': 550.0,
            'vix_max_lt': 35.0,
            'nfci_max_lt': 0.5,
            'note': 'No systemic liquidity/credit breakdown occurs throughout 2027 (HY OAS <550bp, VIX <35, NFCI <0.5).',
        },
        'evaluator_implemented': False,
    },
    'H05': {
        'title': 'AI投资泡沫发生出清',
        'statement': 'Unverified external claim that AI capital-market & CapEx investment bubble undergoes a major clearing/de-rating.',
        'evaluation_window': {'start_utc': '2027-01-01T00:00:00Z', 'end_utc': '2028-12-31T23:59:59Z'},
        'confirmation_criteria': {
            'ai_equity_basket_drawdown_pct_lte': -35.0,
            'hyperscaler_capex_yoy_deceleration_pp_lte': -20.0,
            'note': 'AI/Semiconductor index drawdown >=35% from peak AND hyperscaler CapEx YoY growth decelerates by >=20 percentage points (SEC EDGAR 10-Q/10-K).',
        },
        'falsification_criteria': {
            'ai_equity_basket_drawdown_pct_gt': -20.0,
            'hyperscaler_capex_yoy_growth_gte': 10.0,
            'note': 'AI index stays within -20% drawdown while hyperscaler CapEx YoY growth remains >=+10% throughout 2027-2028.',
        },
        'evaluator_implemented': False,
    },
    'H06': {
        'title': '市场在消化AI投资过剩后重新进入增长阶段',
        'statement': 'Unverified external claim that after digesting AI overinvestment, markets & real productivity re-enter a sustained growth expansion.',
        'evaluation_window': {'start_utc': '2028-01-01T00:00:00Z', 'end_utc': '2031-12-31T23:59:59Z'},
        'confirmation_criteria': {
            'prerequisite_hypothesis': 'H05_SUPPORTED',
            'us_productivity_yoy_pct_gte': 2.0,
            'ai_roic_expansion_bps_gte': 150.0,
            'equity_new_high_recovery': True,
            'note': 'Conditional on H05 clearing first: US productivity growth >=2.0% YoY, AI sector ROIC improves >=150bp, and broad equity index reclaims prior highs.',
        },
        'falsification_criteria': {
            'prerequisite_h05_rejected_or_prolonged_stagnation': True,
            'note': 'Either H05 never occurs (makes conditional recovery NOT_EVALUABLE) or real productivity/ROIC fails to expand over 2028-2031.',
        },
        'evaluator_implemented': False,
    },
    'H07': {
        'title': '俄乌战争于2027年结束',
        'statement': 'Unverified external claim that the Russia-Ukraine war formally ends in 2027.',
        'evaluation_window': {'start_utc': '2027-01-01T00:00:00Z', 'end_utc': '2027-12-31T23:59:59Z'},
        'confirmation_criteria': {
            'required_geopolitical_states': ('FORMAL_PEACE_TREATY', 'LONG_TERM_CEASEFIRE'),
            'min_verified_official_sources': 2,
            'sustained_hostility_cessation_days_gte': 90,
            'note': 'Confirmed ONLY by >=2 verified official/institutional sources (e.g. UN/UCDP/ACLED + bilateral official texts) documenting FORMAL_PEACE_TREATY or >=90-day verified LONG_TERM_CEASEFIRE in 2027; negotiations or temporary truces DO NOT confirm.',
        },
        'falsification_criteria': {
            'active_state_based_conflict_persists_at_window_end': True,
            'note': 'Active high-intensity armed conflict persists through 2027-12-31 per UCDP/ACLED.',
        },
        'evaluator_implemented': False,
    },
})

# Independent trusted full-identity anchors (P1-01-R2: binds source, source_verified, pub_time,
# registered_at, oos_eligible, scope, criteria, and exact registration provenance evidence!)
SEALED_HYPOTHESIS_ANCHORS: Mapping[str, Mapping[str, Any]] = _deep_freeze({
    hid: {
        'anchor_version': SEALED_REGISTRY_VERSION,
        'title': spec['title'],
        'statement': spec['statement'],
        'source': 'EXTERNAL_UNVERIFIED_UNKNOWN_AUTHOR',
        'source_verified': False,
        'original_publication_time': None,
        'registered_at': DEFAULT_REGISTERED_AT_UTC,
        'oos_eligible': parse_utc(spec['evaluation_window']['start_utc']) >= parse_utc(DEFAULT_REGISTERED_AT_UTC),
        'evaluation_scope': (
            'PROSPECTIVE_OOS_ELIGIBLE'
            if parse_utc(spec['evaluation_window']['start_utc']) >= parse_utc(DEFAULT_REGISTERED_AT_UTC)
            else 'RETROSPECTIVE_RESEARCH_ONLY_NEVER_OOS_SUCCESS'
        ),
        'criteria_sha256': _canon_hash({
            'evaluation_window': spec['evaluation_window'],
            'confirmation_criteria': spec['confirmation_criteria'],
            'falsification_criteria': spec['falsification_criteria'],
        }),
        'registration_evidence_sha256': _canon_hash(SEALED_REGISTRATION_EVIDENCE),
        'registration_identity_sha256': _canon_hash({
            'hypothesis_id': hid,
            'title': spec['title'],
            'statement': spec['statement'],
            'source': 'EXTERNAL_UNVERIFIED_UNKNOWN_AUTHOR',
            'source_verified': False,
            'original_publication_time': None,
            'registered_at': DEFAULT_REGISTERED_AT_UTC,
            'oos_eligible': parse_utc(spec['evaluation_window']['start_utc']) >= parse_utc(DEFAULT_REGISTERED_AT_UTC),
            'evaluation_scope': (
                'PROSPECTIVE_OOS_ELIGIBLE'
                if parse_utc(spec['evaluation_window']['start_utc']) >= parse_utc(DEFAULT_REGISTERED_AT_UTC)
                else 'RETROSPECTIVE_RESEARCH_ONLY_NEVER_OOS_SUCCESS'
            ),
            'evaluation_window': spec['evaluation_window'],
            'confirmation_criteria': spec['confirmation_criteria'],
            'falsification_criteria': spec['falsification_criteria'],
            'registration_evidence': SEALED_REGISTRATION_EVIDENCE,
            'evaluator_implemented': bool(spec['evaluator_implemented']),
        }),
        'evaluator_implemented': bool(spec['evaluator_implemented']),
    }
    for hid, spec in _CANONICAL_HYPOTHESIS_SPECS.items()
})


@dataclass(frozen=True)
class ExternalHypothesis:
    hypothesis_id: str
    title: str
    statement: str
    source: str
    source_verified: bool
    original_publication_time: str | None
    registered_at: str
    evaluation_window: Mapping[str, str]
    confirmation_criteria: Mapping[str, Any]
    falsification_criteria: Mapping[str, Any]
    evidence: tuple[Mapping[str, Any], ...]
    status: str
    oos_eligible: bool
    evaluation_scope: str
    criteria_sha256: str
    registry_version: str = SEALED_REGISTRY_VERSION
    registration_evidence: Mapping[str, str] = SEALED_REGISTRATION_EVIDENCE
    evaluator_implemented: bool = False

    def __post_init__(self) -> None:
        # Deep-freeze every nested mapping/sequence to make post-construction mutation impossible
        object.__setattr__(self, 'evaluation_window', _deep_freeze(self.evaluation_window))
        object.__setattr__(self, 'confirmation_criteria', _deep_freeze(self.confirmation_criteria))
        object.__setattr__(self, 'falsification_criteria', _deep_freeze(self.falsification_criteria))
        object.__setattr__(self, 'evidence', _deep_freeze(tuple(self.evidence)))
        object.__setattr__(self, 'registration_evidence', _deep_freeze(self.registration_evidence))

        verify_hypothesis_integrity(self, require_sealed_anchor=(self.hypothesis_id in SEALED_HYPOTHESIS_ANCHORS))


def verify_hypothesis_integrity(
    hyp: ExternalHypothesis,
    *,
    require_sealed_anchor: bool = True,
    verify_sealed_disk_file_if_present: bool = True,
) -> dict[str, Any]:
    """Re-verify immutability, full registration identity, exact sealed evidence, and disk archive hash."""
    if hyp.status not in VALID_STATUSES:
        raise ValueError(f'INVALID_HYPOTHESIS_STATUS:{hyp.status}')
    if not isinstance(hyp.evaluation_window, MappingProxyType):
        raise ValueError(f'MUTABLE_EVALUATION_WINDOW_FORBIDDEN:{hyp.hypothesis_id}')
    if not isinstance(hyp.confirmation_criteria, MappingProxyType):
        raise ValueError(f'MUTABLE_CONFIRMATION_CRITERIA_FORBIDDEN:{hyp.hypothesis_id}')
    if not isinstance(hyp.falsification_criteria, MappingProxyType):
        raise ValueError(f'MUTABLE_FALSIFICATION_CRITERIA_FORBIDDEN:{hyp.hypothesis_id}')

    reg_dt = parse_utc(hyp.registered_at)
    min_dt = parse_utc(MIN_REGISTRATION_UTC)
    if reg_dt < min_dt:
        raise ValueError(f'RETROACTIVE_REGISTRATION_FORBIDDEN:{hyp.registered_at}<{MIN_REGISTRATION_UTC}')

    # Exact verification of sealed registration provenance evidence (blocks arbitrary non-empty strings!)
    ev = hyp.registration_evidence
    if not isinstance(ev, Mapping):
        raise ValueError(f'MISSING_TRUSTED_REGISTRATION_EVIDENCE:{hyp.hypothesis_id}')
    if ev.get('anchor_version') != SEALED_REGISTRY_VERSION or hyp.registry_version != SEALED_REGISTRY_VERSION:
        raise ValueError(f'CROSS_VERSION_REGISTRY_MISMATCH:{hyp.hypothesis_id}:{hyp.registry_version}')
    for req_k, pinned_v in SEALED_REGISTRATION_EVIDENCE.items():
        if ev.get(req_k) != pinned_v:
            raise ValueError(f'SEALED_REGISTRATION_EVIDENCE_MISMATCH:{hyp.hypothesis_id}:{req_k}')
    if set(ev.keys()) != set(SEALED_REGISTRATION_EVIDENCE.keys()):
        raise ValueError(f'SEALED_REGISTRATION_EVIDENCE_EXTRA_KEYS:{hyp.hypothesis_id}')

    # Verify actual sealed historical registry file on disk if present (never trusting blind strings!)
    disk_file_checked = False
    if verify_sealed_disk_file_if_present and SEALED_HISTORICAL_REGISTRY_PATH.is_file():
        actual_disk_sha = sha256(SEALED_HISTORICAL_REGISTRY_PATH.read_bytes()).hexdigest()
        if actual_disk_sha != SEALED_REGISTRATION_EVIDENCE['sealed_registry_json_sha256']:
            raise ValueError(f'SEALED_DISK_REGISTRY_FILE_TAMPERED:{actual_disk_sha}')
        disk_file_checked = True

    ev_reg_dt = parse_utc(str(ev.get('registered_at_utc', '')))
    if reg_dt < ev_reg_dt:
        raise ValueError(f'REGISTRATION_BACKDATED_BEFORE_SEALED_EVIDENCE:{hyp.hypothesis_id}')

    start_dt = parse_utc(hyp.evaluation_window['start_utc'])
    end_dt = parse_utc(hyp.evaluation_window['end_utc'])
    if end_dt <= start_dt:
        raise ValueError('INVALID_EVALUATION_WINDOW')
    if start_dt < reg_dt and hyp.oos_eligible:
        raise ValueError(f'RETROSPECTIVE_WINDOW_CANNOT_BE_OOS_ELIGIBLE:{hyp.hypothesis_id}')

    expected_sha = _canon_hash({
        'evaluation_window': hyp.evaluation_window,
        'confirmation_criteria': hyp.confirmation_criteria,
        'falsification_criteria': hyp.falsification_criteria,
    })
    if hyp.criteria_sha256 != expected_sha:
        raise ValueError(f'CRITERIA_INTEGRITY_HASH_MISMATCH:{hyp.hypothesis_id}')

    # Compute full immutable registration identity hash (P1-01-R2 #1)
    actual_identity_sha = _canon_hash({
        'hypothesis_id': hyp.hypothesis_id,
        'title': hyp.title,
        'statement': hyp.statement,
        'source': hyp.source,
        'source_verified': hyp.source_verified,
        'original_publication_time': hyp.original_publication_time,
        'registered_at': hyp.registered_at,
        'oos_eligible': hyp.oos_eligible,
        'evaluation_scope': hyp.evaluation_scope,
        'evaluation_window': hyp.evaluation_window,
        'confirmation_criteria': hyp.confirmation_criteria,
        'falsification_criteria': hyp.falsification_criteria,
        'registration_evidence': hyp.registration_evidence,
        'evaluator_implemented': hyp.evaluator_implemented,
    })

    if require_sealed_anchor:
        if hyp.hypothesis_id not in SEALED_HYPOTHESIS_ANCHORS:
            raise ValueError(f'UNANCHORED_HYPOTHESIS_ID:{hyp.hypothesis_id}')
        anchor = SEALED_HYPOTHESIS_ANCHORS[hyp.hypothesis_id]
        if hyp.criteria_sha256 != anchor['criteria_sha256']:
            raise ValueError(f'SEALED_ANCHOR_CRITERIA_MISMATCH:{hyp.hypothesis_id}')
        if hyp.source != anchor['source'] or hyp.source_verified != anchor['source_verified']:
            raise ValueError(f'SEALED_ANCHOR_SOURCE_METADATA_MISMATCH:{hyp.hypothesis_id}')
        if hyp.original_publication_time != anchor['original_publication_time']:
            raise ValueError(f'SEALED_ANCHOR_PUBLICATION_TIME_MISMATCH:{hyp.hypothesis_id}')
        if parse_utc(hyp.registered_at) != parse_utc(anchor['registered_at']):
            raise ValueError(f'SEALED_ANCHOR_REGISTRATION_TIME_MISMATCH:{hyp.hypothesis_id}')
        if hyp.oos_eligible != anchor['oos_eligible'] or hyp.evaluation_scope != anchor['evaluation_scope']:
            raise ValueError(f'SEALED_ANCHOR_SCOPE_MISMATCH:{hyp.hypothesis_id}')
        if hyp.evaluator_implemented != anchor['evaluator_implemented']:
            raise ValueError(f'SEALED_ANCHOR_EVALUATOR_FLAG_MISMATCH:{hyp.hypothesis_id}')
        if actual_identity_sha != anchor['registration_identity_sha256']:
            raise ValueError(f'SEALED_ANCHOR_FULL_IDENTITY_MISMATCH:{hyp.hypothesis_id}')
        # P1-01-R2 #3: Original immutable registration record MUST keep initial unregistered status/evidence clean
        if hyp.status != 'PENDING' or len(hyp.evidence) != 0:
            raise ValueError(f'ORIGINAL_REGISTRATION_MUTATED_WITH_EVALUATION_STATE:{hyp.hypothesis_id}')

    return dict(
        verified=True,
        hypothesis_id=hyp.hypothesis_id,
        registry_version=hyp.registry_version,
        criteria_sha256=hyp.criteria_sha256,
        registration_identity_sha256=actual_identity_sha,
        sealed_anchor_matched=(hyp.hypothesis_id in SEALED_HYPOTHESIS_ANCHORS),
        sealed_disk_file_verified=disk_file_checked,
    )


def _make_anchored_hypothesis(
    hypothesis_id: str,
    *,
    registered_at: str = DEFAULT_REGISTERED_AT_UTC,
    initial_status: str = 'PENDING',
) -> ExternalHypothesis:
    if hypothesis_id not in _CANONICAL_HYPOTHESIS_SPECS:
        raise ValueError(f'UNKNOWN_ANCHORED_HYPOTHESIS:{hypothesis_id}')
    spec = _CANONICAL_HYPOTHESIS_SPECS[hypothesis_id]
    anchor = SEALED_HYPOTHESIS_ANCHORS[hypothesis_id]
    reg_dt = parse_utc(registered_at)
    start_dt = parse_utc(spec['evaluation_window']['start_utc'])
    oos_eligible = start_dt >= reg_dt
    scope = (
        'PROSPECTIVE_OOS_ELIGIBLE'
        if oos_eligible
        else 'RETROSPECTIVE_RESEARCH_ONLY_NEVER_OOS_SUCCESS'
    )
    return ExternalHypothesis(
        hypothesis_id=hypothesis_id,
        title=spec['title'],
        statement=spec['statement'],
        source='EXTERNAL_UNVERIFIED_UNKNOWN_AUTHOR',
        source_verified=False,
        original_publication_time=None,
        registered_at=registered_at,
        evaluation_window=spec['evaluation_window'],
        confirmation_criteria=spec['confirmation_criteria'],
        falsification_criteria=spec['falsification_criteria'],
        evidence=(),
        status=initial_status,
        oos_eligible=oos_eligible,
        evaluation_scope=scope,
        criteria_sha256=anchor['criteria_sha256'],
        registry_version=SEALED_REGISTRY_VERSION,
        registration_evidence=SEALED_REGISTRATION_EVIDENCE,
        evaluator_implemented=bool(spec['evaluator_implemented']),
    )


def build_default_hypothesis_registry(
    *,
    registered_at: str = DEFAULT_REGISTERED_AT_UTC,
) -> Mapping[str, ExternalHypothesis]:
    """Build the immutable, anchor-verified registry containing H02..H07."""
    return MappingProxyType({
        hid: _make_anchored_hypothesis(hid, registered_at=registered_at)
        for hid in ('H02', 'H03', 'H04', 'H05', 'H06', 'H07')
    })


def evaluate_hypothesis(
    hyp: ExternalHypothesis,
    pit_store: PITStore,
    as_of_utc: str,
    *,
    allow_synthetic_dry_run: bool = False,
    replay_mode: str = 'SYSTEM_RECEIPT_REPLAY',
) -> dict[str, Any]:
    """Deterministically evaluate a registered hypothesis after re-verifying its frozen anchor.

    - Re-checks `verify_hypothesis_integrity` before EVERY evaluation.
    - Explicitly marks unimplemented evaluators (`H03`..`H07`) as `NOT_EVALUABLE`.
    - Strictly prevents `SYNTHETIC_TEST_ONLY` data from setting formal `status` to
      `SUPPORTED` or `REJECTED`.
    """
    integrity = verify_hypothesis_integrity(hyp, require_sealed_anchor=True)
    now_dt = parse_utc(as_of_utc)
    reg_dt = parse_utc(hyp.registered_at)
    start_dt = parse_utc(hyp.evaluation_window['start_utc'])
    end_dt = parse_utc(hyp.evaluation_window['end_utc'])

    # P1-01-R2 #4: NEVER produce formal evaluation conclusions prior to official registration time!
    if now_dt < reg_dt:
        return dict(
            hypothesis_id=hyp.hypothesis_id,
            as_of_utc=as_of_utc,
            status='NOT_EVALUABLE',
            reason='FORMAL_EVALUATION_BEFORE_REGISTRATION_FORBIDDEN',
            evaluator_implemented=hyp.evaluator_implemented,
            oos_eligible=hyp.oos_eligible,
            evaluation_scope=hyp.evaluation_scope,
            criteria_sha256=hyp.criteria_sha256,
            integrity_rechecked=integrity['verified'],
            evidence_observed=[],
        )

    if now_dt < start_dt:
        return dict(
            hypothesis_id=hyp.hypothesis_id,
            as_of_utc=as_of_utc,
            status='PENDING',
            reason='EVALUATION_WINDOW_NOT_YET_STARTED',
            evaluator_implemented=hyp.evaluator_implemented,
            oos_eligible=hyp.oos_eligible,
            evaluation_scope=hyp.evaluation_scope,
            criteria_sha256=hyp.criteria_sha256,
            integrity_rechecked=integrity['verified'],
            evidence_observed=[],
        )

    # P2-1: Explicit unimplemented evaluator status for H03..H07 (never masquerades as missing data)
    if not hyp.evaluator_implemented:
        return dict(
            hypothesis_id=hyp.hypothesis_id,
            as_of_utc=as_of_utc,
            status='NOT_EVALUABLE',
            reason='HYPOTHESIS_EVALUATOR_NOT_IMPLEMENTED_YET',
            evaluator_implemented=False,
            oos_eligible=hyp.oos_eligible,
            evaluation_scope=hyp.evaluation_scope,
            criteria_sha256=hyp.criteria_sha256,
            integrity_rechecked=integrity['verified'],
            evidence_observed=[],
        )

    # P2-2: Detect synthetic store / synthetic data so it can NEVER pollute formal SUPPORTED/REJECTED
    is_synthetic_store = isinstance(pit_store, SyntheticPITStore)
    if is_synthetic_store and not allow_synthetic_dry_run:
        return dict(
            hypothesis_id=hyp.hypothesis_id,
            as_of_utc=as_of_utc,
            status='NOT_EVALUABLE',
            reason='SYNTHETIC_STORE_REJECTED_FOR_FORMAL_HYPOTHESIS_EVALUATION',
            evaluator_implemented=True,
            oos_eligible=hyp.oos_eligible,
            evaluation_scope=hyp.evaluation_scope,
            criteria_sha256=hyp.criteria_sha256,
            integrity_rechecked=integrity['verified'],
            evidence_observed=[],
        )

    if hyp.hypothesis_id == 'H02':
        obs = pit_store.query_as_of(
            'GOLD_NOMINAL_USD',
            as_of_utc,
            replay_mode=replay_mode,
            require_verified_pit=(not is_synthetic_store),
            allow_synthetic=is_synthetic_store,
        )
        in_win = [o for o in obs if start_dt <= parse_utc(o.observation_time) <= end_dt]
        if len(in_win) < 5:
            return dict(
                hypothesis_id=hyp.hypothesis_id,
                as_of_utc=as_of_utc,
                status='INSUFFICIENT_EVIDENCE',
                reason='MISSING_VERIFIED_GOLD_PIT_SERIES',
                evaluator_implemented=True,
                oos_eligible=False,
                evaluation_scope=hyp.evaluation_scope,
                criteria_sha256=hyp.criteria_sha256,
                integrity_rechecked=integrity['verified'],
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

        origins = sorted({o.data_origin for o in in_win})
        has_synthetic = 'SYNTHETIC_TEST_ONLY' in origins
        distinct_days = len({o.observation_time[:10] for o in in_win})
        window_days = max(1, (end_dt - start_dt).days + 1)
        coverage_ratio = round(distinct_days / window_days, 4)
        last_obs_dt = parse_utc(in_win[-1].observation_time)
        tail_gap_days = (end_dt - last_obs_dt).total_seconds() / 86400.0
        full_window_covered = (distinct_days >= 100 and tail_gap_days <= 7.0)

        ev_note = dict(
            series_id='GOLD_NOMINAL_USD',
            observations_in_window=len(in_win),
            distinct_calendar_days=distinct_days,
            window_days=window_days,
            window_coverage_ratio=coverage_ratio,
            full_window_covered=full_window_covered,
            max_peak_to_trough_drawdown_pct=round(max_dd, 4),
            data_origins=origins,
            counted_as_oos_success=False,  # Permanently False for H02!
        )
        if max_dd <= float(hyp.confirmation_criteria['threshold']):
            raw_outcome = 'SUPPORTED'
            raw_reason = 'RETROSPECTIVE_DRAWDOWN_THRESHOLD_MET_NEVER_OOS_WIN'
        elif now_dt >= end_dt and max_dd > float(hyp.falsification_criteria['threshold']):
            # P1-02-R2 #7: NEVER declare REJECTED at window end when large portions of window are missing!
            if full_window_covered:
                raw_outcome = 'REJECTED'
                raw_reason = 'WINDOW_COMPLETED_WITH_FULL_COVERAGE_WITHOUT_CRASH_THRESHOLD'
            else:
                raw_outcome = 'INSUFFICIENT_EVIDENCE'
                raw_reason = 'INCOMPLETE_WINDOW_COVERAGE_CANNOT_REJECT'
        else:
            raw_outcome = 'PENDING'
            raw_reason = 'WINDOW_IN_PROGRESS_CRITERIA_NOT_YET_RESOLVED'

        if has_synthetic:
            # P2-2: Synthetic fixtures NEVER set formal status to SUPPORTED/REJECTED!
            return dict(
                hypothesis_id=hyp.hypothesis_id,
                as_of_utc=as_of_utc,
                status='NOT_EVALUABLE',
                reason='SYNTHETIC_FIXTURE_DRY_RUN_ONLY_FORMAL_STATUS_UNPOLLUTED',
                synthetic_dry_run_preview=dict(outcome=raw_outcome, reason=raw_reason),
                evaluator_implemented=True,
                oos_eligible=False,
                evaluation_scope=hyp.evaluation_scope,
                criteria_sha256=hyp.criteria_sha256,
                integrity_rechecked=integrity['verified'],
                evidence_observed=[ev_note],
            )
        return dict(
            hypothesis_id=hyp.hypothesis_id,
            as_of_utc=as_of_utc,
            status=raw_outcome,
            reason=raw_reason,
            evaluator_implemented=True,
            oos_eligible=False,
            evaluation_scope=hyp.evaluation_scope,
            criteria_sha256=hyp.criteria_sha256,
            integrity_rechecked=integrity['verified'],
            evidence_observed=[ev_note],
        )

    return dict(
        hypothesis_id=hyp.hypothesis_id,
        as_of_utc=as_of_utc,
        status='NOT_EVALUABLE',
        reason='UNHANDLED_HYPOTHESIS_ID',
        evaluator_implemented=hyp.evaluator_implemented,
        oos_eligible=hyp.oos_eligible,
        evaluation_scope=hyp.evaluation_scope,
        criteria_sha256=hyp.criteria_sha256,
        integrity_rechecked=integrity['verified'],
        evidence_observed=[],
    )


def export_hypothesis_registry_report(
    *,
    as_of_utc: str = DEFAULT_REGISTERED_AT_UTC,
    pit_store: PITStore | None = None,
    allow_synthetic_dry_run: bool = False,
) -> dict[str, Any]:
    reg = build_default_hypothesis_registry()
    store = pit_store if pit_store is not None else PITStore()
    evaluations = {
        hid: evaluate_hypothesis(h, store, as_of_utc, allow_synthetic_dry_run=allow_synthetic_dry_run)
        for hid, h in reg.items()
    }
    return dict(
        schema=SCHEMA_VERSION,
        sealed_registry_version=SEALED_REGISTRY_VERSION,
        sealed_registration_evidence=_deep_thaw(SEALED_REGISTRATION_EVIDENCE),
        min_registration_utc=MIN_REGISTRATION_UTC,
        as_of_utc=as_of_utc,
        hypotheses={
            hid: {
                'hypothesis_id': h.hypothesis_id,
                'title': h.title,
                'statement': h.statement,
                'source': h.source,
                'source_verified': h.source_verified,
                'original_publication_time': h.original_publication_time,
                'registered_at': h.registered_at,
                'evaluation_window': _deep_thaw(h.evaluation_window),
                'confirmation_criteria': _deep_thaw(h.confirmation_criteria),
                'falsification_criteria': _deep_thaw(h.falsification_criteria),
                'evidence': _deep_thaw(h.evidence),
                'status': h.status,
                'oos_eligible': h.oos_eligible,
                'evaluation_scope': h.evaluation_scope,
                'criteria_sha256': h.criteria_sha256,
                'registry_version': h.registry_version,
                'registration_evidence': _deep_thaw(h.registration_evidence),
                'evaluator_implemented': h.evaluator_implemented,
            }
            for hid, h in reg.items()
        },
        sealed_anchors=_deep_thaw(SEALED_HYPOTHESIS_ANCHORS),
        evaluations_as_of=evaluations,
        **MCSRE_SAFETY_GATES,
    )
