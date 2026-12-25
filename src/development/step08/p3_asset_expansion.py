"""P3 Asset Expansion Readiness Gate & Multi-Asset Budget Simulator (Q-14).

Enforces strict Verification-Before-Expansion for candidate OKX perpetual swaps
(`SOL-USDT-SWAP`, `XAUT-USDT-SWAP`):
1. Never hardcodes unverified contract specs into Track C. Specs are only
   accepted after validating raw OKX v5 `/api/v5/public/instruments` and
   `/api/v5/public/position-tiers` receipts with SHA-256 provenance.
2. Simulates 24h public GET budgets for 2, 3, or 4 instruments against the
   hard 12,500 GET cap, automatically computing the minimum fast-poll interval
   required to preserve >=25% headroom while honoring fast-track TTLs.
3. Gates expansion strictly behind: (a) 7-day BTC/ETH SLO pass, (b) verified
   OKX public spec + tier receipts, and (c) >=25% 24h budget headroom.

Safety gates remain locked: PIT_VALID=0, FORMAL_TRADE_PERMISSION='DENY',
AUTO_TRADE='PROHIBITED'.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import math
from typing import Any

from ..collectors import rest_budget_sim

SCHEMA_VERSION = 'MILLENNIUMSHIELD_P3_ASSET_EXPANSION_V1'
CANDIDATE_EXPANSION_INSTRUMENTS = ('SOL-USDT-SWAP', 'XAUT-USDT-SWAP')
MAX_FAST_TTL_SECONDS = 120
SAFETY = dict(
    PIT_VALID=0,
    STEP05_REAL_FORECAST='ABSTAIN',
    STEP06_REAL_ROUTE='WAIT',
    FORMAL_TRADE_PERMISSION='DENY',
    AUTO_TRADE='PROHIBITED',
    REAL_ACCOUNT_VALIDATED='NO',
)


def _dec(val: Any, *, positive: bool = False, nonnegative: bool = False) -> Decimal:
    if isinstance(val, bool) or val is None or val == '':
        raise ValueError('DECIMAL_REQUIRED')
    try:
        d = Decimal(str(val))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError('INVALID_DECIMAL') from exc
    if not d.is_finite():
        raise ValueError('NON_FINITE_DECIMAL')
    if positive and d <= 0:
        raise ValueError('POSITIVE_DECIMAL_REQUIRED')
    if nonnegative and d < 0:
        raise ValueError('NON_NEGATIVE_DECIMAL_REQUIRED')
    return d


def _canon_sha256(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    return sha256(raw).hexdigest()


@dataclass(frozen=True)
class VerifiedExpansionSpec:
    instrument: str
    ct_val: str
    ct_val_ccy: str
    lot_sz: str
    tick_sz: str
    min_sz: str
    max_lever: str
    tier_count: int
    tier1_mmr: str
    instruments_receipt_sha256: str
    tiers_receipt_sha256: str
    verified_from_okx_receipts: bool = True


def verify_okx_public_spec_receipt(
    instrument: str,
    instruments_payload: dict[str, Any],
    tiers_payload: dict[str, Any],
) -> VerifiedExpansionSpec:
    """Validate raw OKX v5 public instruments + position-tiers receipts for an expansion candidate."""
    if instrument not in CANDIDATE_EXPANSION_INSTRUMENTS:
        raise ValueError(f'UNSUPPORTED_EXPANSION_CANDIDATE:{instrument}')
    if not isinstance(instruments_payload, dict) or instruments_payload.get('code') != '0':
        raise ValueError('INVALID_INSTRUMENTS_ENVELOPE')
    if not isinstance(tiers_payload, dict) or tiers_payload.get('code') != '0':
        raise ValueError('INVALID_TIERS_ENVELOPE')

    inst_rows = [
        r for r in (instruments_payload.get('data') or [])
        if isinstance(r, dict) and r.get('instId') == instrument
    ]
    if len(inst_rows) != 1:
        raise ValueError(f'INSTRUMENT_NOT_UNIQUELY_FOUND:{instrument}')
    row = inst_rows[0]

    if row.get('instType') != 'SWAP' or row.get('settleCcy') != 'USDT' or row.get('state') != 'live':
        raise ValueError('INVALID_SWAP_STATE_OR_SETTLE_CCY')

    ct_val = _dec(row.get('ctVal'), positive=True)
    lot_sz = _dec(row.get('lotSz'), positive=True)
    tick_sz = _dec(row.get('tickSz'), positive=True)
    min_sz = _dec(row.get('minSz'), positive=True)
    max_lever = _dec(row.get('lever'), positive=True)
    ct_val_ccy = str(row.get('ctValCcy') or '').strip()
    if not ct_val_ccy:
        raise ValueError('MISSING_CT_VAL_CCY')

    tier_rows = [
        t for t in (tiers_payload.get('data') or [])
        if isinstance(t, dict) and (t.get('instId') == instrument or t.get('instFamily') == row.get('instFamily'))
    ]
    if not tier_rows:
        raise ValueError(f'POSITION_TIERS_MISSING:{instrument}')

    parsed_tiers: list[tuple[int, Decimal, Decimal]] = []
    for t in tier_rows:
        tier_no = int(t['tier'])
        mmr = _dec(t.get('mmr'), positive=True)
        max_sz = _dec(t.get('maxSz'), positive=True)
        if not (Decimal('0') < mmr < Decimal('0.5')):
            raise ValueError(f'INVALID_TIER_MMR:{tier_no}')
        parsed_tiers.append((tier_no, max_sz, mmr))
    parsed_tiers.sort(key=lambda x: x[0])

    # Tiers must have non-decreasing MMR and strictly increasing maxSz
    for prev, cur in zip(parsed_tiers, parsed_tiers[1:]):
        if cur[2] < prev[2] or cur[1] <= prev[1]:
            raise ValueError('NON_MONOTONIC_POSITION_TIERS')

    return VerifiedExpansionSpec(
        instrument=instrument,
        ct_val=str(ct_val),
        ct_val_ccy=ct_val_ccy,
        lot_sz=str(lot_sz),
        tick_sz=str(tick_sz),
        min_sz=str(min_sz),
        max_lever=str(max_lever),
        tier_count=len(parsed_tiers),
        tier1_mmr=str(parsed_tiers[0][2]),
        instruments_receipt_sha256=_canon_sha256(instruments_payload),
        tiers_receipt_sha256=_canon_sha256(tiers_payload),
    )


def simulate_multi_asset_24h_budget(
    asset_count: int,
    *,
    fast_interval_seconds: int = 75,
    max_gets: int = 12500,
    min_headroom_ratio: float = 0.25,
) -> dict[str, Any]:
    """Simulate 24h GET consumption for N assets and recommend fast-poll tuning if needed."""
    if type(asset_count) is not int or not (1 <= asset_count <= 8):
        raise ValueError('INVALID_ASSET_COUNT')

    def _run_sim(fast_sec: int) -> dict[str, Any]:
        return rest_budget_sim.simulate_24h_budget(
            assets=asset_count,
            fast_interval_seconds=fast_sec,
            slow_interval_seconds=900,
            high_period_interval_seconds=3600,
            max_gets=max_gets,
            warmup_gets=6 * asset_count,
        )

    cur = _run_sim(fast_interval_seconds)
    passes_default = bool(cur['headroom_ratio'] >= min_headroom_ratio and fast_interval_seconds < MAX_FAST_TTL_SECONDS)

    # Search for smallest feasible fast_interval in [75..110] that keeps >= min_headroom_ratio
    recommended_fast = None
    recommended_sim = None
    for candidate_sec in range(max(45, fast_interval_seconds), MAX_FAST_TTL_SECONDS - 9, 5):
        sim = _run_sim(candidate_sec)
        if sim['headroom_ratio'] >= min_headroom_ratio:
            recommended_fast = candidate_sec
            recommended_sim = sim
            break

    return dict(
        schema=SCHEMA_VERSION,
        asset_count=asset_count,
        max_gets=max_gets,
        min_headroom_ratio=min_headroom_ratio,
        default_simulation=cur,
        passes_at_default_interval=passes_default,
        recommended_fast_interval_seconds=recommended_fast,
        recommended_total_gets=recommended_sim['total_gets'] if recommended_sim else None,
        recommended_headroom_ratio=round(recommended_sim['headroom_ratio'], 6) if recommended_sim else None,
        requires_cap_increase=recommended_fast is None,
        **SAFETY,
    )


def evaluate_expansion_readiness(
    *,
    candidate_instrument: str,
    btc_eth_slo_report: dict[str, Any],
    verified_spec: VerifiedExpansionSpec | None,
    target_total_assets: int = 3,
    fast_interval_seconds: int = 75,
) -> dict[str, Any]:
    """Fail-closed expansion readiness gate for adding SOL-USDT-SWAP or XAUT-USDT-SWAP."""
    if candidate_instrument not in CANDIDATE_EXPANSION_INSTRUMENTS:
        raise ValueError(f'UNSUPPORTED_EXPANSION_CANDIDATE:{candidate_instrument}')

    budget = simulate_multi_asset_24h_budget(target_total_assets, fast_interval_seconds=fast_interval_seconds)
    blocking: list[str] = []

    if btc_eth_slo_report.get('slo_status') != 'SLO_7D_PASS':
        blocking.append(f"BTC_ETH_7D_SLO_NOT_PASSED:{btc_eth_slo_report.get('slo_status')}")
    if verified_spec is None or verified_spec.instrument != candidate_instrument or not verified_spec.verified_from_okx_receipts:
        blocking.append('OKX_PUBLIC_SPEC_RECEIPTS_NOT_VERIFIED')
    if budget['requires_cap_increase']:
        blocking.append('BUDGET_EXCEEDS_12500_CAP_EVEN_AT_MAX_SAFE_TTL')

    ready = len(blocking) == 0
    return dict(
        schema=SCHEMA_VERSION,
        candidate_instrument=candidate_instrument,
        target_total_assets=target_total_assets,
        expansion_decision='READY_FOR_SHADOW_EXPANSION' if ready else 'EXPANSION_BLOCKED',
        blocking_reasons=blocking,
        verified_spec=asdict(verified_spec) if verified_spec is not None else None,
        budget_simulation=budget,
        **SAFETY,
    )
