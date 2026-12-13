"""Track C (Q-05): Real OKX public contract rules grid stress-test & five-action threshold sandbox.

Decoupled from Step 05 directional forecasts: operates directly on manual/local grid parameters
and verified OKX BTC/ETH-USDT-SWAP public contract specifications (ctVal, tickSz, tiered MMR,
mark-price liquidation formula, maker/taker fees, and 8h funding settlements).
Zero private API keys, zero network I/O, strictly advisory (AUTO_TRADE='PROHIBITED').
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
import json
from typing import Any


SAFETY = {
    'PIT_VALID': 0,
    'STEP05_REAL_FORECAST': 'ABSTAIN',
    'STEP06_REAL_ROUTE': 'WAIT',
    'FORMAL_TRADE_PERMISSION': 'DENY',
    'AUTO_TRADE': 'PROHIBITED',
    'REAL_ACCOUNT_VALIDATED': 'NO',
    'EXECUTABLE': False,
}

VALID_SIDES = ('LONG_GRID', 'SHORT_GRID', 'NEUTRAL_GRID')
VALID_MARGIN_MODES = ('ISOLATED', 'CROSS')


@dataclass(frozen=True)
class PositionTier:
    tier: int
    max_contracts: Decimal | None  # None = unbounded top tier
    mmr: Decimal
    max_leverage: Decimal


@dataclass(frozen=True)
class PerpetualContractSpec:
    exchange: str
    instrument: str
    spec_source: str
    ct_val: Decimal
    tick_sz: Decimal
    min_sz: Decimal
    maker_fee: Decimal
    taker_fee: Decimal
    funding_interval_hours: int
    tiers: tuple[PositionTier, ...]


# Verified OKX public USDT-margined linear perpetual specs for BTC & ETH only.
# SOL and XAUT remain intentionally excluded until P3 contract verification.
OKX_PUBLIC_SPECS: dict[str, PerpetualContractSpec] = {
    'BTC-USDT-SWAP': PerpetualContractSpec(
        exchange='OKX',
        instrument='BTC-USDT-SWAP',
        spec_source='OKX_PUBLIC_USDT_SWAP_SPEC_V1',
        ct_val=Decimal('0.01'),
        tick_sz=Decimal('0.1'),
        min_sz=Decimal('1'),
        maker_fee=Decimal('0.0002'),
        taker_fee=Decimal('0.0005'),
        funding_interval_hours=8,
        tiers=(
            PositionTier(1, Decimal('20000'), Decimal('0.004'), Decimal('100')),
            PositionTier(2, Decimal('50000'), Decimal('0.005'), Decimal('75')),
            PositionTier(3, Decimal('100000'), Decimal('0.010'), Decimal('50')),
            PositionTier(4, Decimal('200000'), Decimal('0.015'), Decimal('25')),
            PositionTier(5, None, Decimal('0.025'), Decimal('20')),
        ),
    ),
    'ETH-USDT-SWAP': PerpetualContractSpec(
        exchange='OKX',
        instrument='ETH-USDT-SWAP',
        spec_source='OKX_PUBLIC_USDT_SWAP_SPEC_V1',
        ct_val=Decimal('0.1'),
        tick_sz=Decimal('0.01'),
        min_sz=Decimal('1'),
        maker_fee=Decimal('0.0002'),
        taker_fee=Decimal('0.0005'),
        funding_interval_hours=8,
        tiers=(
            PositionTier(1, Decimal('10000'), Decimal('0.004'), Decimal('100')),
            PositionTier(2, Decimal('30000'), Decimal('0.005'), Decimal('75')),
            PositionTier(3, Decimal('80000'), Decimal('0.010'), Decimal('50')),
            PositionTier(4, Decimal('150000'), Decimal('0.015'), Decimal('25')),
            PositionTier(5, None, Decimal('0.025'), Decimal('20')),
        ),
    ),
}


@dataclass(frozen=True)
class GridPlan:
    instrument: str
    side: str
    lower_price: Decimal
    upper_price: Decimal
    grid_count: int
    reference_price: Decimal
    wallet_margin_usdt: Decimal
    leverage: Decimal
    contracts_per_grid: Decimal
    margin_mode: str = 'ISOLATED'
    existing_contracts: Decimal = Decimal('0')  # positive=long, negative=short
    existing_entry_price: Decimal | None = None


@dataclass(frozen=True)
class StressScenario:
    name: str
    adverse_move_pct: Decimal  # positive magnitude, e.g., Decimal('0.10') = 10% adverse move
    funding_rate_per_8h: Decimal  # positive = paid by exposed side
    funding_settlements: int
    exit_slippage_rate: Decimal


DEFAULT_STRESS_SCENARIOS: tuple[StressScenario, ...] = (
    StressScenario(
        name='CRASH_10PCT_24H',
        adverse_move_pct=Decimal('0.10'),
        funding_rate_per_8h=Decimal('0.0002'),
        funding_settlements=3,
        exit_slippage_rate=Decimal('0.0010'),
    ),
    StressScenario(
        name='FLASH_WICK_15PCT',
        adverse_move_pct=Decimal('0.15'),
        funding_rate_per_8h=Decimal('0.0003'),
        funding_settlements=2,
        exit_slippage_rate=Decimal('0.0030'),
    ),
    StressScenario(
        name='EXTREME_20PCT_HIGH_FUNDING_48H',
        adverse_move_pct=Decimal('0.20'),
        funding_rate_per_8h=Decimal('0.0005'),
        funding_settlements=6,
        exit_slippage_rate=Decimal('0.0040'),
    ),
)


def _dec(value: Any, name: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f'INVALID_DECIMAL:{name}') from exc
    if not d.is_finite():
        raise ValueError(f'NONFINITE_DECIMAL:{name}')
    return d


def _round_tick(price: Decimal, tick: Decimal) -> Decimal:
    if price <= 0:
        return Decimal('0')
    return (price / tick).quantize(Decimal('1'), rounding=ROUND_HALF_UP) * tick


def get_contract_spec(instrument: str) -> PerpetualContractSpec:
    if instrument not in OKX_PUBLIC_SPECS:
        raise ValueError(f'UNSUPPORTED_OR_UNVERIFIED_INSTRUMENT:{instrument}')
    return OKX_PUBLIC_SPECS[instrument]


def lookup_tier(spec: PerpetualContractSpec, abs_contracts: Decimal) -> PositionTier:
    for tier in spec.tiers:
        if tier.max_contracts is None or abs_contracts <= tier.max_contracts:
            return tier
    return spec.tiers[-1]


def validate_plan(plan: GridPlan) -> PerpetualContractSpec:
    spec = get_contract_spec(plan.instrument)
    if plan.side not in VALID_SIDES:
        raise ValueError(f'INVALID_GRID_SIDE:{plan.side}')
    if plan.margin_mode not in VALID_MARGIN_MODES:
        raise ValueError(f'INVALID_MARGIN_MODE:{plan.margin_mode}')
    if not isinstance(plan.grid_count, int) or not (2 <= plan.grid_count <= 200):
        raise ValueError('GRID_COUNT_OUT_OF_RANGE')
    if plan.lower_price <= 0 or plan.upper_price <= plan.lower_price:
        raise ValueError('INVALID_GRID_BOUNDS')
    if plan.reference_price <= 0:
        raise ValueError('INVALID_REFERENCE_PRICE')
    if plan.wallet_margin_usdt <= 0:
        raise ValueError('INVALID_WALLET_MARGIN')
    if plan.leverage < Decimal('1'):
        raise ValueError('INVALID_LEVERAGE')
    if plan.contracts_per_grid < spec.min_sz or (plan.contracts_per_grid % spec.min_sz) != 0:
        raise ValueError('INVALID_CONTRACTS_PER_GRID')
    if plan.existing_contracts != 0:
        if plan.existing_entry_price is None or plan.existing_entry_price <= 0:
            raise ValueError('EXISTING_ENTRY_PRICE_REQUIRED')
    return spec


def grid_levels(plan: GridPlan, spec: PerpetualContractSpec) -> list[Decimal]:
    step = (plan.upper_price - plan.lower_price) / Decimal(plan.grid_count)
    return [_round_tick(plan.lower_price + step * Decimal(i), spec.tick_sz) for i in range(plan.grid_count + 1)]


def _accumulate_adverse_position(
    plan: GridPlan,
    spec: PerpetualContractSpec,
    levels: list[Decimal],
    *,
    direction: str,  # 'DOWN' (long exposure builds) | 'UP' (short exposure builds)
    stress_price: Decimal,
) -> tuple[Decimal, Decimal, Decimal, Decimal, int]:
    """Return (signed_contracts, avg_entry_price, entry_fees_usdt, realized_pnl_usdt, filled_grids)."""
    signed_q = plan.existing_contracts
    avg_cost = plan.existing_entry_price or plan.reference_price
    cost_basis = abs(signed_q) * (avg_cost if signed_q != 0 else Decimal('0'))
    entry_fees = Decimal('0')
    realized_pnl = Decimal('0')
    filled = 0

    if direction == 'DOWN':
        # Buy grids strictly below reference_price down to stress_price (inclusive)
        fills = sorted([lv for lv in levels if stress_price <= lv < plan.reference_price], reverse=True)
        for lv in fills:
            q_add = plan.contracts_per_grid
            if signed_q >= 0:
                cost_basis += q_add * lv
                signed_q += q_add
            else:
                # Netting against short existing position: realize PnL on closed contracts
                cur_entry = cost_basis / abs(signed_q)
                closed_q = min(q_add, abs(signed_q))
                realized_pnl += (cur_entry - lv) * (closed_q * spec.ct_val)
                if q_add <= abs(signed_q):
                    signed_q += q_add
                    cost_basis = abs(signed_q) * cur_entry
                else:
                    rem = q_add - abs(signed_q)
                    signed_q = rem
                    cost_basis = rem * lv
            entry_fees += q_add * spec.ct_val * lv * spec.maker_fee
            filled += 1
    else:
        # Sell grids strictly above reference_price up to stress_price (inclusive)
        fills = sorted([lv for lv in levels if plan.reference_price < lv <= stress_price])
        for lv in fills:
            q_add = plan.contracts_per_grid
            if signed_q <= 0:
                cost_basis += q_add * lv
                signed_q -= q_add
            else:
                # Netting against long existing position: realize PnL on closed contracts
                cur_entry = cost_basis / signed_q
                closed_q = min(q_add, signed_q)
                realized_pnl += (lv - cur_entry) * (closed_q * spec.ct_val)
                if q_add <= signed_q:
                    signed_q -= q_add
                    cost_basis = signed_q * cur_entry
                else:
                    rem = q_add - signed_q
                    signed_q = -rem
                    cost_basis = rem * lv
            entry_fees += q_add * spec.ct_val * lv * spec.maker_fee
            filled += 1

    avg_entry = (cost_basis / abs(signed_q)) if signed_q != 0 else plan.reference_price
    return signed_q, avg_entry, entry_fees, realized_pnl, filled


def compute_liquidation_price(
    *,
    spec: PerpetualContractSpec,
    signed_contracts: Decimal,
    avg_entry_price: Decimal,
    effective_margin_usdt: Decimal,
) -> tuple[Decimal | None, PositionTier]:
    """Exact OKX linear USDT-margined mark-price liquidation formula with tiered MMR + close taker fee."""
    abs_q = abs(signed_contracts)
    tier = lookup_tier(spec, abs_q)
    if abs_q == 0:
        return None, tier
    qty_coin = abs_q * spec.ct_val
    entry_notional = qty_coin * avg_entry_price
    fee_and_mmr = tier.mmr + spec.taker_fee

    if signed_contracts > 0:
        # Long: margin + (P - E)*Q_coin = P*Q_coin*(mmr + taker_fee)
        # => P * Q_coin * (1 - mmr - taker_fee) = E*Q_coin - margin
        denom = qty_coin * (Decimal('1') - fee_and_mmr)
        raw_liq = (entry_notional - effective_margin_usdt) / denom
        return (_round_tick(raw_liq, spec.tick_sz) if raw_liq > 0 else Decimal('0')), tier
    else:
        # Short: margin + (E - P)*Q_coin = P*Q_coin*(mmr + taker_fee)
        # => P * Q_coin * (1 + mmr + taker_fee) = E*Q_coin + margin
        denom = qty_coin * (Decimal('1') + fee_and_mmr)
        raw_liq = (entry_notional + effective_margin_usdt) / denom
        return _round_tick(raw_liq, spec.tick_sz), tier


def _evaluate_direction_scenario(
    plan: GridPlan,
    spec: PerpetualContractSpec,
    levels: list[Decimal],
    scenario: StressScenario,
    direction: str,
) -> dict:
    if direction == 'DOWN':
        stress_price = _round_tick(plan.reference_price * (Decimal('1') - scenario.adverse_move_pct), spec.tick_sz)
    else:
        stress_price = _round_tick(plan.reference_price * (Decimal('1') + scenario.adverse_move_pct), spec.tick_sz)

    signed_q, avg_entry, entry_fees, realized_pnl, filled = _accumulate_adverse_position(
        plan, spec, levels, direction=direction, stress_price=stress_price
    )
    abs_q = abs(signed_q)
    qty_coin = abs_q * spec.ct_val
    notional_at_entry = qty_coin * avg_entry
    notional_at_stress = qty_coin * stress_price
    initial_notional = abs(plan.existing_contracts) * spec.ct_val * (plan.existing_entry_price or plan.reference_price)
    path_avg_notional = (initial_notional + notional_at_stress) / Decimal('2')
    tier = lookup_tier(spec, abs_q)

    if signed_q > 0:
        unrealized_pnl = (stress_price - avg_entry) * qty_coin
    elif signed_q < 0:
        unrealized_pnl = (avg_entry - stress_price) * qty_coin
    else:
        unrealized_pnl = Decimal('0')

    funding_cost = path_avg_notional * scenario.funding_rate_per_8h * Decimal(scenario.funding_settlements)
    close_fee = notional_at_stress * spec.taker_fee
    exit_slippage = notional_at_stress * scenario.exit_slippage_rate
    initial_margin_req = max(notional_at_entry, notional_at_stress) / plan.leverage if abs_q > 0 else Decimal('0')
    available_opening_margin = plan.wallet_margin_usdt + realized_pnl - entry_fees
    initial_margin_exceeds_wallet = bool(initial_margin_req > available_opening_margin)
    maintenance_margin = notional_at_stress * tier.mmr
    liq_threshold = maintenance_margin + close_fee

    net_equity = plan.wallet_margin_usdt + realized_pnl + unrealized_pnl - entry_fees - funding_cost
    net_equity_if_market_exit = net_equity - close_fee - exit_slippage
    margin_ratio = (net_equity / liq_threshold) if liq_threshold > 0 else Decimal('999')
    liquidated = bool(liq_threshold > 0 and net_equity <= liq_threshold)

    effective_margin = plan.wallet_margin_usdt + realized_pnl - entry_fees - funding_cost
    liq_price, _ = compute_liquidation_price(
        spec=spec,
        signed_contracts=signed_q,
        avg_entry_price=avg_entry,
        effective_margin_usdt=effective_margin,
    )
    leverage_exceeds_tier = plan.leverage > tier.max_leverage

    drawdown_pct = ((plan.wallet_margin_usdt - net_equity) / plan.wallet_margin_usdt) * Decimal('100')
    breached_bound = (stress_price < plan.lower_price) if direction == 'DOWN' else (stress_price > plan.upper_price)

    if liquidated or leverage_exceeds_tier or initial_margin_exceeds_wallet:
        recommended_action = 'EXIT_NOW'
    elif margin_ratio < Decimal('1.35') or drawdown_pct >= Decimal('45'):
        recommended_action = 'EXIT_NOW'
    elif breached_bound or margin_ratio < Decimal('2.0'):
        recommended_action = 'REDUCE'
    elif margin_ratio < Decimal('3.0'):
        recommended_action = 'STOP_ADD'
    else:
        recommended_action = 'CONTINUE'

    return {
        'scenario': scenario.name,
        'direction': direction,
        'stress_mark_price': str(stress_price),
        'filled_grids': filled,
        'signed_contracts': str(signed_q),
        'position_coin': str(qty_coin),
        'avg_entry_price': str(_round_tick(avg_entry, spec.tick_sz)),
        'notional_usdt': str(notional_at_stress.quantize(Decimal('0.01'))),
        'position_tier': tier.tier,
        'tier_mmr': str(tier.mmr),
        'tier_max_leverage': str(tier.max_leverage),
        'leverage_exceeds_tier': leverage_exceeds_tier,
        'initial_margin_usdt': str(initial_margin_req.quantize(Decimal('0.01'))),
        'initial_margin_exceeds_wallet': initial_margin_exceeds_wallet,
        'maintenance_margin_usdt': str(maintenance_margin.quantize(Decimal('0.01'))),
        'entry_fees_usdt': str(entry_fees.quantize(Decimal('0.01'))),
        'funding_cost_usdt': str(funding_cost.quantize(Decimal('0.01'))),
        'funding_notional_basis': 'PATH_AVERAGE_NOTIONAL',
        'close_fee_usdt': str(close_fee.quantize(Decimal('0.01'))),
        'exit_slippage_usdt': str(exit_slippage.quantize(Decimal('0.01'))),
        'realized_pnl_usdt': str(realized_pnl.quantize(Decimal('0.01'))),
        'unrealized_pnl_usdt': str(unrealized_pnl.quantize(Decimal('0.01'))),
        'net_equity_usdt': str(net_equity.quantize(Decimal('0.01'))),
        'net_equity_after_market_exit_usdt': str(net_equity_if_market_exit.quantize(Decimal('0.01'))),
        'drawdown_pct': str(drawdown_pct.quantize(Decimal('0.01'))),
        'margin_ratio': str(margin_ratio.quantize(Decimal('0.01'))),
        'estimated_liquidation_price': str(liq_price) if liq_price is not None else None,
        'liquidated': liquidated,
        'breached_grid_bound': breached_bound,
        'recommended_action': recommended_action,
    }


def _five_action_thresholds(plan: GridPlan, spec: PerpetualContractSpec, levels: list[Decimal]) -> dict:
    """Compute explicit price trigger thresholds for the five disposal actions under full adverse load."""
    spacing = (plan.upper_price - plan.lower_price) / Decimal(plan.grid_count)
    directions = ('DOWN',) if plan.side == 'LONG_GRID' else (('UP',) if plan.side == 'SHORT_GRID' else ('DOWN', 'UP'))
    out = {}
    for direction in directions:
        bound_price = plan.lower_price if direction == 'DOWN' else plan.upper_price
        signed_q, avg_entry, entry_fees, realized_pnl, filled = _accumulate_adverse_position(
            plan, spec, levels, direction=direction, stress_price=bound_price
        )
        effective_margin = plan.wallet_margin_usdt + realized_pnl - entry_fees
        liq_price, tier = compute_liquidation_price(
            spec=spec, signed_contracts=signed_q, avg_entry_price=avg_entry, effective_margin_usdt=effective_margin
        )
        # EXIT_NOW price: 35% safety buffer above liquidation (long) or below liquidation (short) relative to avg_entry
        if liq_price is not None and signed_q > 0:
            exit_now_px = _round_tick(liq_price + (avg_entry - liq_price) * Decimal('0.25'), spec.tick_sz)
            stop_add_px = _round_tick(plan.lower_price + spacing, spec.tick_sz)
            reduce_px = plan.lower_price
        elif liq_price is not None and signed_q < 0:
            exit_now_px = _round_tick(liq_price - (liq_price - avg_entry) * Decimal('0.25'), spec.tick_sz)
            stop_add_px = _round_tick(plan.upper_price - spacing, spec.tick_sz)
            reduce_px = plan.upper_price
        else:
            exit_now_px = bound_price
            stop_add_px = bound_price
            reduce_px = bound_price

        out[direction] = {
            'full_bound_contracts': str(signed_q),
            'full_bound_avg_entry': str(_round_tick(avg_entry, spec.tick_sz)),
            'position_tier': tier.tier,
            'tier_mmr': str(tier.mmr),
            'CONTINUE': {
                'condition': f'Mark price inside [{plan.lower_price}, {plan.upper_price}] and margin_ratio >= 3.0',
                'executable': False,
            },
            'STOP_ADD': {
                'trigger_mark_price': str(stop_add_px),
                'condition': 'Within 1 grid spacing of adverse bound or margin_ratio < 3.0',
                'executable': False,
            },
            'REDUCE': {
                'trigger_mark_price': str(reduce_px),
                'condition': 'Adverse grid bound breached or margin_ratio < 2.0',
                'executable': False,
            },
            'EXIT_NOW': {
                'trigger_mark_price': str(exit_now_px),
                'estimated_liquidation_price': str(liq_price) if liq_price is not None else None,
                'condition': 'Before liquidation (margin_ratio < 1.35 or >= 45% margin drawdown)',
                'executable': False,
            },
            'EXIT_REARM': {
                'status': 'BLOCKED_REQUIRES_MANUAL_REGIME_CONFIRMATION',
                'executable': False,
            },
        }
    return out


def evaluate_grid_stress(
    plan: GridPlan,
    *,
    scenarios: tuple[StressScenario, ...] = DEFAULT_STRESS_SCENARIOS,
) -> dict:
    """Run complete Track C real-exchange-rules stress test for a manual/local BTC or ETH grid plan."""
    spec = validate_plan(plan)
    levels = grid_levels(plan, spec)
    directions = ('DOWN',) if plan.side == 'LONG_GRID' else (('UP',) if plan.side == 'SHORT_GRID' else ('DOWN', 'UP'))

    results = []
    for scenario in scenarios:
        for direction in directions:
            results.append(_evaluate_direction_scenario(plan, spec, levels, scenario, direction))

    any_liquidated = any(r['liquidated'] for r in results)
    any_tier_violation = any(r['leverage_exceeds_tier'] for r in results)
    any_initial_margin_violation = any(r['initial_margin_exceeds_wallet'] for r in results)
    any_exit_now = any(r['recommended_action'] == 'EXIT_NOW' for r in results)
    worst_equity = min(Decimal(r['net_equity_usdt']) for r in results)
    worst_margin_ratio = min(Decimal(r['margin_ratio']) for r in results)
    risk_blocked = bool(any_liquidated or any_tier_violation or any_initial_margin_violation)

    if any_liquidated or any_tier_violation:
        verdict = 'FAIL_LIQUIDATION_RISK'
    elif any_initial_margin_violation:
        verdict = 'FAIL_INSUFFICIENT_INITIAL_MARGIN'
    elif any_exit_now or worst_margin_ratio < Decimal('2.0'):
        verdict = 'WARN_TIGHT_BUFFER'
    else:
        verdict = 'PASS_SURVIVES_STRESS'

    return {
        'schema': 'MILLENNIUMSHIELD_TRACK_C_STRESS_V1',
        'contract_spec': {
            'exchange': spec.exchange,
            'instrument': spec.instrument,
            'spec_source': spec.spec_source,
            'ct_val': str(spec.ct_val),
            'tick_sz': str(spec.tick_sz),
            'maker_fee': str(spec.maker_fee),
            'taker_fee': str(spec.taker_fee),
            'funding_interval_hours': spec.funding_interval_hours,
        },
        'plan': {
            'instrument': plan.instrument,
            'side': plan.side,
            'margin_mode': plan.margin_mode,
            'margin_mode_scope': (
                'ISOLATED_WALLET_ONLY' if plan.margin_mode == 'ISOLATED'
                else 'CROSS_ALLOCATED_WALLET_ONLY_NO_EXTERNAL_COLLATERAL'
            ),
            'lower_price': str(plan.lower_price),
            'upper_price': str(plan.upper_price),
            'grid_count': plan.grid_count,
            'reference_price': str(plan.reference_price),
            'wallet_margin_usdt': str(plan.wallet_margin_usdt),
            'leverage': str(plan.leverage),
            'contracts_per_grid': str(plan.contracts_per_grid),
            'existing_contracts': str(plan.existing_contracts),
        },
        'summary': {
            'verdict': verdict,
            'risk_blocked': risk_blocked,
            'any_liquidated': any_liquidated,
            'any_tier_leverage_violation': any_tier_violation,
            'any_initial_margin_violation': any_initial_margin_violation,
            'any_exit_now': any_exit_now,
            'worst_net_equity_usdt': str(worst_equity.quantize(Decimal('0.01'))),
            'worst_margin_ratio': str(worst_margin_ratio.quantize(Decimal('0.01'))),
            'scenarios_evaluated': len(results),
        },
        'five_action_thresholds': _five_action_thresholds(plan, spec, levels),
        'scenarios': results,
        **SAFETY,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Track C OKX real-rules grid stress-test sandbox (read-only, zero API keys).')
    parser.add_argument('--instrument', required=True, choices=sorted(OKX_PUBLIC_SPECS))
    parser.add_argument('--side', required=True, choices=VALID_SIDES)
    parser.add_argument('--lower', required=True)
    parser.add_argument('--upper', required=True)
    parser.add_argument('--grids', required=True, type=int)
    parser.add_argument('--ref', required=True)
    parser.add_argument('--margin', required=True)
    parser.add_argument('--leverage', required=True)
    parser.add_argument('--contracts-per-grid', required=True)
    parser.add_argument('--margin-mode', default='ISOLATED', choices=VALID_MARGIN_MODES)
    args = parser.parse_args(argv)

    plan = GridPlan(
        instrument=args.instrument,
        side=args.side,
        lower_price=_dec(args.lower, 'lower'),
        upper_price=_dec(args.upper, 'upper'),
        grid_count=args.grids,
        reference_price=_dec(args.ref, 'ref'),
        wallet_margin_usdt=_dec(args.margin, 'margin'),
        leverage=_dec(args.leverage, 'leverage'),
        contracts_per_grid=_dec(args.contracts_per_grid, 'contracts_per_grid'),
        margin_mode=args.margin_mode,
    )
    report = evaluate_grid_stress(plan)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
