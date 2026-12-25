"""MCSRE Section 3 (A-F): Six Research Theory Modules as Falsifiable Candidate Hypotheses.

Every cycle or structural theory implemented here is explicitly marked as an
unverified candidate hypothesis (`hypothesis_only=True`, `verified=False`).
Zero unverified subjective composite scores are fabricated as scientific models.

Covered domains:
- A: Political Economic Cycle (Richard S. Love 1977, US 4-year Presidential &
     Midterm cycle, political uncertainty risk premium, fiscal/monetary transmission).
- B: Multiscale Economic Cycles (Kitchin, Juglar, Kuznets, Kondratiev, Benner,
     BTC halving/supply cycle — explicitly enforcing effective macro sample N).
- C: Gold Cycle (Nominal vs CPI-adjusted Real Gold vs US real yield, DXY,
     central bank purchases, breakeven inflation, geopolitical risk, ETF flows,
     global liquidity).
- D: Systemic Financial Crisis Monitor (10 indicators + clinical 5-regime
     separation: NORMAL / MARKET_CORRECTION / ECONOMIC_RECESSION /
     LIQUIDITY_CRISIS / SYSTEMIC_FINANCIAL_CRISIS).
- E: AI Technology Revolution Cycle (9 valuation-vs-fundamental indicators +
     historical structural analogy checklists without calendar year mapping).
- F: Geopolitical Risk Monitor (strict distinction among NEGOTIATION,
     TEMPORARY_CEASEFIRE, LONG_TERM_CEASEFIRE, FROZEN_CONFLICT,
     FORMAL_PEACE_TREATY; rejects unverified rumors).
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
import statistics
from typing import Any

from . import MCSRE_SAFETY_GATES
from .data_governance import PITStore, parse_utc

# Known historical BTC halving dates (UTC) — factual protocol block milestones only
BTC_HALVING_DATES_UTC: tuple[str, ...] = (
    '2012-11-28T15:24:38Z',
    '2016-07-09T16:46:13Z',
    '2020-05-11T19:23:43Z',
    '2024-04-20T00:09:27Z',
)

# US Presidential election years (every 4 years: 2012, 2016, 2020, 2024, 2028...)
US_PRESIDENTIAL_BASE_YEAR = 2024

VALID_GEOPOLITICAL_STATES = frozenset((
    'ACTIVE_CONFLICT',
    'ESCALATION',
    'NEGOTIATION',
    'TEMPORARY_CEASEFIRE',
    'LONG_TERM_CEASEFIRE',
    'FROZEN_CONFLICT',
    'FORMAL_PEACE_TREATY',
    'NO_ACTIVE_CONFLICT',
))

VALID_GEOPOLITICAL_SOURCES = frozenset((
    'OFFICIAL_TREATY_OR_UN_FILING',
    'UCDP_VERIFIED',
    'ACLED_VERIFIED',
    'OFFICIAL_GOVERNMENT_COMMUNIQUE',
))


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 4:
        return None
    mx = statistics.fmean(xs)
    my = statistics.fmean(ys)
    sxx = math.fsum((x - mx) ** 2 for x in xs)
    syy = math.fsum((y - my) ** 2 for y in ys)
    if sxx <= 1e-18 or syy <= 1e-18:
        return None
    sxy = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return max(-1.0, min(1.0, sxy / math.sqrt(sxx * syy)))


# ---------------------------------------------------------------------------
# A. Political Economic Cycle (Love 1977 + US 4-Year Election Cycle)
# ---------------------------------------------------------------------------

def evaluate_political_economic_cycle(
    as_of_utc: str,
    pit_store: PITStore,
    *,
    allow_synthetic: bool = False,
) -> dict[str, Any]:
    """Evaluate US 4-year presidential/midterm cycle phase & PIT policy uncertainty."""
    dt = parse_utc(as_of_utc)
    # Year 1 = Post-election (e.g., 2025), Year 2 = Midterm (2026), Year 3 = Pre-election (2027), Year 4 = Election (2028)
    offset = (dt.year - US_PRESIDENTIAL_BASE_YEAR) % 4
    cycle_year = 4 if offset == 0 else offset
    cycle_phase_names = {
        1: 'POST_ELECTION_YEAR_1',
        2: 'MIDTERM_YEAR_2',
        3: 'PRE_ELECTION_YEAR_3',
        4: 'ELECTION_YEAR_4',
    }
    # Continuous phase angle in [0, 2*pi) over the 4-year presidential cycle
    day_of_year = dt.timetuple().tm_yday
    years_into_cycle = ((cycle_year - 1) + (day_of_year - 1) / 365.25)
    phase_radians = 2.0 * math.pi * (years_into_cycle / 4.0)

    # Midterm election occurs first Tuesday after Nov 1 in Year 2
    midterm_proximity_days = None
    if cycle_year == 2:
        nov4 = datetime(dt.year, 11, 4, 0, 0, 0, tzinfo=timezone.utc)
        midterm_proximity_days = round((nov4 - dt).total_seconds() / 86400.0, 2)

    epu = pit_store.latest_as_of('US_EPU_INDEX', as_of_utc, allow_synthetic=allow_synthetic)
    fiscal_def = pit_store.latest_as_of('US_FISCAL_DEFICIT_GDP', as_of_utc, allow_synthetic=allow_synthetic)
    fed_rate = pit_store.latest_as_of('FOMC_POLICY_RATE', as_of_utc, allow_synthetic=allow_synthetic)

    missing_series = [
        s for s, obs in (('US_EPU_INDEX', epu), ('US_FISCAL_DEFICIT_GDP', fiscal_def), ('FOMC_POLICY_RATE', fed_rate))
        if obs is None
    ]

    return dict(
        module='A_POLITICAL_ECONOMIC_CYCLE',
        as_of_utc=as_of_utc,
        hypothesis_only=True,
        verified=False,
        literature_reference='Richard S. Love, Superperformance Stocks (1977) — UNVERIFIED_HISTORICAL_HYPOTHESIS',
        presidential_cycle_year=cycle_year,
        presidential_cycle_phase=cycle_phase_names[cycle_year],
        phase_sin=round(math.sin(phase_radians), 6),
        phase_cos=round(math.cos(phase_radians), 6),
        midterm_year_active=(cycle_year == 2),
        midterm_proximity_days=midterm_proximity_days,
        pit_observations=dict(
            political_uncertainty_epu=epu.value if epu else None,
            fiscal_deficit_gdp_pct=fiscal_def.value if fiscal_def else None,
            monetary_policy_rate_pct=fed_rate.value if fed_rate else None,
        ),
        data_status='PARTIAL_OR_UNAVAILABLE' if missing_series else 'PIT_INPUTS_PRESENT',
        missing_series=missing_series,
        collinearity_warning='HIGH_STRUCTURAL_COLLINEARITY_WITH_4Y_BTC_HALVING_CYCLE',
        **MCSRE_SAFETY_GATES,
    )


# ---------------------------------------------------------------------------
# B. Multiscale Economic Cycles (Kitchin, Juglar, Kuznets, Kondratiev, Benner, BTC Halving)
# ---------------------------------------------------------------------------

CANDIDATE_CYCLES_SPEC: tuple[dict[str, Any], ...] = (
    dict(cycle_id='KITCHIN_INVENTORY', nominal_period_years=3.5, domain='Inventory & short-term business cycle', verified=False),
    dict(cycle_id='JUGLAR_INVESTMENT_CREDIT', nominal_period_years=9.0, domain='Fixed-capital investment & credit cycle', verified=False),
    dict(cycle_id='KUZNETS_INFRASTRUCTURE', nominal_period_years=18.0, domain='Demographic & infrastructure/real-estate swing', verified=False),
    dict(cycle_id='KONDRATIEV_LONG_WAVE', nominal_period_years=54.0, domain='Secular technological & price long wave', verified=False),
    dict(cycle_id='BENNER_CANDIDATE', nominal_period_years=11.0, domain='Historical commodity/panic cadence candidate (unverified)', verified=False),
    dict(cycle_id='BTC_HALVING_SUPPLY', nominal_period_years=4.0, domain='Bitcoin programmatic block-subsidy halving cycle', verified=False),
)


def evaluate_multiscale_economic_cycles(
    as_of_utc: str,
    pit_store: PITStore,
    *,
    historical_span_years: float = 14.0,
    allow_synthetic: bool = False,
) -> dict[str, Any]:
    """Report candidate multiscale cycles with strict effective-sample-size honesty."""
    dt = parse_utc(as_of_utc)

    # BTC halving progress (factual days since most recent past halving <= as_of_utc)
    past_halvings = [parse_utc(h) for h in BTC_HALVING_DATES_UTC if parse_utc(h) <= dt]
    if past_halvings:
        last_halving = past_halvings[-1]
        days_since_halving = round((dt - last_halving).total_seconds() / 86400.0, 2)
        btc_phase_rad = 2.0 * math.pi * ((days_since_halving % (4.0 * 365.25)) / (4.0 * 365.25))
    else:
        last_halving = None
        days_since_halving = None
        btc_phase_rad = 0.0

    # PIT macroeconomic cycle proxies (OECD CLI, ISM/inventory, credit-to-GDP gap)
    cli = pit_store.latest_as_of('OECD_CLI', as_of_utc, allow_synthetic=allow_synthetic)
    credit_gap = pit_store.latest_as_of('BIS_CREDIT_TO_GDP_GAP', as_of_utc, allow_synthetic=allow_synthetic)

    cycle_table = []
    for spec in CANDIDATE_CYCLES_SPEC:
        period = float(spec['nominal_period_years'])
        eff_n = round(max(0.0, historical_span_years / period), 2)
        cycle_table.append(dict(
            cycle_id=spec['cycle_id'],
            nominal_period_years=period,
            domain=spec['domain'],
            hypothesis_only=True,
            verified=False,
            effective_independent_cycles_in_history=eff_n,
            statistically_identifiable=(eff_n >= 10.0),
            identifiability_note=(
                'UNDERIDENTIFIED_TOO_FEW_INDEPENDENT_CYCLES'
                if eff_n < 10.0
                else 'CANDIDATE_FOR_ROLLING_OOS_TEST'
            ),
        ))

    return dict(
        module='B_MULTISCALE_ECONOMIC_CYCLES',
        as_of_utc=as_of_utc,
        hypothesis_only=True,
        verified=False,
        high_freq_bars_not_independent_macro_n=True,
        historical_span_years_assumed=historical_span_years,
        btc_halving_context=dict(
            completed_halvings_count=len(past_halvings),
            last_halving_utc=last_halving.isoformat() if last_halving else None,
            days_since_last_halving=days_since_halving,
            phase_sin=round(math.sin(btc_phase_rad), 6),
            phase_cos=round(math.cos(btc_phase_rad), 6),
            independent_halving_cycles_observed=max(0, len(past_halvings) - 1),
        ),
        pit_proxies=dict(
            oecd_cli=cli.value if cli else None,
            bis_credit_to_gdp_gap=credit_gap.value if credit_gap else None,
        ),
        cycles=cycle_table,
        **MCSRE_SAFETY_GATES,
    )


# ---------------------------------------------------------------------------
# C. Gold Cycle (Nominal vs CPI-Adjusted Real Price & 7 Dynamic Drivers)
# ---------------------------------------------------------------------------

GOLD_DRIVER_SERIES: tuple[str, ...] = (
    'US_REAL_YIELD_10Y',       # DFII10
    'DXY_INDEX',               # US Dollar Index
    'CB_GOLD_PURCHASES_TONS',  # Central bank gold demand
    'US_BREAKEVEN_10Y',        # T10YIE inflation expectations
    'GEOPOLITICAL_RISK_GPR',   # Geopolitical risk index
    'GOLD_ETF_FLOWS_TONS',     # WGC ETF flows
    'GLOBAL_LIQUIDITY_M2',     # Global liquidity proxy
)


def evaluate_gold_cycle(
    as_of_utc: str,
    pit_store: PITStore,
    *,
    allow_synthetic: bool = False,
) -> dict[str, Any]:
    """Analyze nominal and CPI-adjusted real gold prices and dynamic correlations with 7 macro drivers."""
    nom_obs = pit_store.query_as_of('GOLD_NOMINAL_USD', as_of_utc, allow_synthetic=allow_synthetic)
    cpi_obs = pit_store.query_as_of('US_CPI_INDEX', as_of_utc, allow_synthetic=allow_synthetic)

    if len(nom_obs) < 6:
        return dict(
            module='C_GOLD_CYCLE',
            as_of_utc=as_of_utc,
            status='INSUFFICIENT_EVIDENCE',
            reason='MISSING_PIT_GOLD_NOMINAL_SERIES',
            nominal_gold=None,
            real_gold_cpi_adjusted=None,
            driver_correlations={d: None for d in GOLD_DRIVER_SERIES},
            missing_drivers=list(GOLD_DRIVER_SERIES),
            **MCSRE_SAFETY_GATES,
        )

    nom_vals = [o.value for o in nom_obs]
    nom_peak = max(nom_vals)
    nom_dd_pct = (nom_vals[-1] - nom_peak) / nom_peak * 100.0 if nom_peak > 0 else 0.0
    nom_rets = [math.log(b / a) for a, b in zip(nom_vals, nom_vals[1:]) if a > 0 and b > 0]

    # CPI-adjusted real gold price (deflated to base CPI = latest available CPI or first CPI)
    real_gold_summary = None
    if len(cpi_obs) >= 2:
        cpi_by_obs = [(parse_utc(c.observation_time), c.value) for c in cpi_obs]
        base_cpi = cpi_by_obs[0][1]
        real_series: list[float] = []
        for g in nom_obs:
            g_dt = parse_utc(g.observation_time)
            # Most recent CPI observation <= g_dt (strictly causal)
            valid_cpi = [v for dt_c, v in cpi_by_obs if dt_c <= g_dt]
            if valid_cpi and valid_cpi[-1] > 0:
                real_series.append(g.value * (base_cpi / valid_cpi[-1]))
        if len(real_series) >= 2:
            r_peak = max(real_series)
            r_dd = (real_series[-1] - r_peak) / r_peak * 100.0 if r_peak > 0 else 0.0
            real_gold_summary = dict(
                observations=len(real_series),
                latest_real_price_base_cpi=round(real_series[-1], 4),
                peak_real_price_base_cpi=round(r_peak, 4),
                drawdown_from_real_peak_pct=round(r_dd, 4),
            )

    # Dynamic correlations between gold log-returns and driver changes (aligned by tail length)
    driver_corrs: dict[str, float | None] = {}
    missing_drivers: list[str] = []
    for drv in GOLD_DRIVER_SERIES:
        d_obs = pit_store.query_as_of(drv, as_of_utc, allow_synthetic=allow_synthetic)
        if len(d_obs) < 6:
            driver_corrs[drv] = None
            missing_drivers.append(drv)
            continue
        d_vals = [o.value for o in d_obs]
        d_chg = [b - a for a, b in zip(d_vals, d_vals[1:])]
        k = min(len(nom_rets), len(d_chg))
        corr = _pearson(nom_rets[-k:], d_chg[-k:])
        driver_corrs[drv] = round(corr, 6) if corr is not None else None

    return dict(
        module='C_GOLD_CYCLE',
        as_of_utc=as_of_utc,
        status='DESCRIPTIVE_RESEARCH_ONLY',
        nominal_gold=dict(
            observations=len(nom_vals),
            latest_price_usd=round(nom_vals[-1], 4),
            peak_price_usd=round(nom_peak, 4),
            drawdown_from_peak_pct=round(nom_dd_pct, 4),
        ),
        real_gold_cpi_adjusted=real_gold_summary,
        driver_correlations=driver_corrs,
        missing_drivers=missing_drivers,
        **MCSRE_SAFETY_GATES,
    )


# ---------------------------------------------------------------------------
# D. Systemic Financial Crisis Monitor (10 Dimensions, Clinical 5-Regime Taxonomy)
# ---------------------------------------------------------------------------

SYSTEMIC_RISK_SERIES: tuple[str, ...] = (
    'HY_OAS_BPS',
    'IG_OAS_BPS',
    'US10Y_2Y_SPREAD_BPS',
    'BANK_RESERVES_CHG_PCT',
    'NFCI',
    'VIX',
    'CORP_DEFAULT_RATE_PCT',
    'PRIVATE_CREDIT_STRESS_BPS',
    'SOVEREIGN_CDS_OR_SPREAD_BPS',
    'CROSS_ASSET_CONTAGION_CORR',
)


def evaluate_systemic_financial_risk(
    as_of_utc: str,
    pit_store: PITStore,
    *,
    allow_synthetic: bool = False,
) -> dict[str, Any]:
    """Clinically distinguish NORMAL, MARKET_CORRECTION, ECONOMIC_RECESSION, LIQUIDITY_CRISIS, SYSTEMIC_FINANCIAL_CRISIS.

    Uses transparent rule-based clinical criteria (NOT an opaque subjective weighted score).
    Fails closed to INSUFFICIENT_EVIDENCE if < 4 core indicators are available in PIT store.
    """
    observed: dict[str, float | None] = {}
    for s in SYSTEMIC_RISK_SERIES:
        rec = pit_store.latest_as_of(s, as_of_utc, allow_synthetic=allow_synthetic)
        observed[s] = rec.value if rec is not None else None

    available_count = sum(1 for v in observed.values() if v is not None)
    if available_count < 4:
        return dict(
            module='D_SYSTEMIC_FINANCIAL_CRISIS',
            as_of_utc=as_of_utc,
            risk_regime='INSUFFICIENT_EVIDENCE',
            reason=f'INSUFFICIENT_PIT_RISK_INDICATORS:{available_count}/10',
            observed_indicators=observed,
            triggered_criteria=[],
            subjective_weighted_score_used=False,
            **MCSRE_SAFETY_GATES,
        )

    hy = observed['HY_OAS_BPS']
    ig = observed['IG_OAS_BPS']
    curve = observed['US10Y_2Y_SPREAD_BPS']
    bank_liq = observed['BANK_RESERVES_CHG_PCT']
    nfci = observed['NFCI']
    vix = observed['VIX']
    default_r = observed['CORP_DEFAULT_RATE_PCT']
    priv_cred = observed['PRIVATE_CREDIT_STRESS_BPS']
    sov_stress = observed['SOVEREIGN_CDS_OR_SPREAD_BPS']
    contagion = observed['CROSS_ASSET_CONTAGION_CORR']

    triggered: list[str] = []
    if hy is not None and hy >= 750.0:
        triggered.append('HY_OAS_CRISIS_GTE_750BP')
    elif hy is not None and hy >= 500.0:
        triggered.append('HY_OAS_STRESS_GTE_500BP')
    if ig is not None and ig >= 220.0:
        triggered.append('IG_OAS_CRISIS_GTE_220BP')
    if curve is not None and curve < 0.0:
        triggered.append('YIELD_CURVE_INVERTED')
    if bank_liq is not None and bank_liq <= -8.0:
        triggered.append('BANK_LIQUIDITY_CONTRACTION')
    if nfci is not None and nfci >= 1.0:
        triggered.append('NFCI_SEVERE_TIGHTENING')
    elif nfci is not None and nfci >= 0.0:
        triggered.append('NFCI_ABOVE_ZERO_TIGHT')
    if vix is not None and vix >= 40.0:
        triggered.append('VIX_CRISIS_GTE_40')
    elif vix is not None and vix >= 25.0:
        triggered.append('VIX_ELEVATED_GTE_25')
    if default_r is not None and default_r >= 5.0:
        triggered.append('CORPORATE_DEFAULTS_ELEVATED')
    if priv_cred is not None and priv_cred >= 850.0:
        triggered.append('PRIVATE_CREDIT_NBFI_STRESS')
    if sov_stress is not None and sov_stress >= 250.0:
        triggered.append('SOVEREIGN_DEBT_PRESSURE')
    if contagion is not None and contagion >= 0.75:
        triggered.append('CROSS_ASSET_CONTAGION_HIGH')

    # Clinical regime classification (strictly separating correction vs recession vs liquidity vs systemic crisis)
    systemic_flags = sum(1 for f in (
        'HY_OAS_CRISIS_GTE_750BP', 'IG_OAS_CRISIS_GTE_220BP', 'NFCI_SEVERE_TIGHTENING',
        'VIX_CRISIS_GTE_40', 'PRIVATE_CREDIT_NBFI_STRESS', 'SOVEREIGN_DEBT_PRESSURE',
        'CROSS_ASSET_CONTAGION_HIGH',
    ) if f in triggered)
    liquidity_flags = sum(1 for f in (
        'BANK_LIQUIDITY_CONTRACTION', 'NFCI_SEVERE_TIGHTENING', 'VIX_CRISIS_GTE_40', 'IG_OAS_CRISIS_GTE_220BP',
    ) if f in triggered)
    recession_flags = sum(1 for f in (
        'YIELD_CURVE_INVERTED', 'HY_OAS_STRESS_GTE_500BP', 'CORPORATE_DEFAULTS_ELEVATED', 'NFCI_ABOVE_ZERO_TIGHT',
    ) if f in triggered)

    if systemic_flags >= 3:
        regime = 'SYSTEMIC_FINANCIAL_CRISIS'
    elif liquidity_flags >= 2:
        regime = 'LIQUIDITY_CRISIS'
    elif recession_flags >= 2:
        regime = 'ECONOMIC_RECESSION'
    elif 'VIX_ELEVATED_GTE_25' in triggered or 'HY_OAS_STRESS_GTE_500BP' in triggered:
        regime = 'MARKET_CORRECTION'
    else:
        regime = 'NORMAL'

    return dict(
        module='D_SYSTEMIC_FINANCIAL_CRISIS',
        as_of_utc=as_of_utc,
        risk_regime=regime,
        available_indicators=available_count,
        total_indicators=len(SYSTEMIC_RISK_SERIES),
        observed_indicators=observed,
        triggered_criteria=triggered,
        subjective_weighted_score_used=False,
        **MCSRE_SAFETY_GATES,
    )


# ---------------------------------------------------------------------------
# E. AI Technology Revolution Cycle (9 Fundamental vs Valuation Indicators)
# ---------------------------------------------------------------------------

AI_CYCLE_SERIES: tuple[str, ...] = (
    'AI_HYPERSCALER_CAPEX_YOY_PCT',
    'AI_FREE_CASH_FLOW_MARGIN_PCT',
    'AI_OPERATING_ROIC_PCT',
    'AI_DEBT_FINANCING_YOY_PCT',
    'DATACENTER_UTILIZATION_PCT',
    'SEMI_INVENTORY_DAYS',
    'US_PRODUCTIVITY_YOY_PCT',
    'AI_PRIVATE_CREDIT_EXPOSURE_BN',
    'AI_CIRCULAR_FINANCING_RATIO',
)

HISTORICAL_TECH_ANALOGIES = (
    dict(case='1840s_1870s_RAILWAY_BOOM', structural_pattern='Front-loaded physical CapEx, leverage build, utilization lag, post-clearing productivity gain'),
    dict(case='1996_2001_TELECOM_FIBER', structural_pattern='Vendor/circular financing, dark-fiber overcapacity, credit default wave before bandwidth monetization'),
    dict(case='1995_2000_DOTCOM_EQUITIES', structural_pattern='Valuation multiple expansion decoupled from FCF & ROIC, followed by multi-year de-rating'),
)


def evaluate_ai_technology_cycle(
    as_of_utc: str,
    pit_store: PITStore,
    *,
    allow_synthetic: bool = False,
) -> dict[str, Any]:
    """Monitor divergence between AI capital-market investment/leverage and realized industrial ROIC/productivity."""
    observed = {
        s: (rec.value if (rec := pit_store.latest_as_of(s, as_of_utc, allow_synthetic=allow_synthetic)) is not None else None)
        for s in AI_CYCLE_SERIES
    }
    avail = sum(1 for v in observed.values() if v is not None)
    if avail < 3:
        return dict(
            module='E_AI_TECHNOLOGY_CYCLE',
            as_of_utc=as_of_utc,
            cycle_state='INSUFFICIENT_EVIDENCE',
            reason=f'INSUFFICIENT_SEC_EDGAR_OR_INDUSTRIAL_PIT_DATA:{avail}/9',
            observed_indicators=observed,
            divergence_flags=[],
            historical_analogies=list(HISTORICAL_TECH_ANALOGIES),
            historical_year_mapping_forbidden=True,
            **MCSRE_SAFETY_GATES,
        )

    flags: list[str] = []
    capex = observed['AI_HYPERSCALER_CAPEX_YOY_PCT']
    fcf = observed['AI_FREE_CASH_FLOW_MARGIN_PCT']
    roic = observed['AI_OPERATING_ROIC_PCT']
    debt = observed['AI_DEBT_FINANCING_YOY_PCT']
    util = observed['DATACENTER_UTILIZATION_PCT']
    prod = observed['US_PRODUCTIVITY_YOY_PCT']
    circ = observed['AI_CIRCULAR_FINANCING_RATIO']

    if capex is not None and capex >= 35.0 and fcf is not None and fcf <= 10.0:
        flags.append('CAPEX_SURGE_COMPRESSING_FCF')
    if debt is not None and debt >= 25.0:
        flags.append('LEVERAGED_AI_DEBT_EXPANSION')
    if util is not None and util < 65.0:
        flags.append('DATACENTER_UNDERUTILIZATION')
    if roic is not None and roic < 10.0:
        flags.append('SUB_HURDLE_AI_ROIC')
    if circ is not None and circ >= 0.20:
        flags.append('CIRCULAR_FINANCING_CONTAGION_RISK')
    if prod is not None and prod >= 2.0 and (roic is None or roic >= 15.0):
        flags.append('REAL_PRODUCTIVITY_MONETIZATION_VISIBLE')

    if len([f for f in flags if f != 'REAL_PRODUCTIVITY_MONETIZATION_VISIBLE']) >= 3:
        state = 'OVERINVESTMENT_AND_FINANCING_DIVERGENCE_WARNING'
    elif 'REAL_PRODUCTIVITY_MONETIZATION_VISIBLE' in flags and len(flags) == 1:
        state = 'FUNDAMENTAL_PRODUCTIVITY_EXPANSION'
    elif flags:
        state = 'MIXED_CAPEX_VS_MONETIZATION_SIGNALS'
    else:
        state = 'NEUTRAL_OR_MONITORING'

    return dict(
        module='E_AI_TECHNOLOGY_CYCLE',
        as_of_utc=as_of_utc,
        cycle_state=state,
        available_indicators=avail,
        total_indicators=len(AI_CYCLE_SERIES),
        observed_indicators=observed,
        divergence_flags=flags,
        historical_analogies=list(HISTORICAL_TECH_ANALOGIES),
        historical_year_mapping_forbidden=True,
        **MCSRE_SAFETY_GATES,
    )


# ---------------------------------------------------------------------------
# F. Geopolitical Risk Monitor (Strict 5-State Peace/Conflict Taxonomy)
# ---------------------------------------------------------------------------

def evaluate_geopolitical_events(
    as_of_utc: str,
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    """Validate and classify geopolitical events, strictly rejecting unverified political rumors."""
    cutoff = parse_utc(as_of_utc)
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for ev in events:
        ev_id = str(ev.get('event_id') or 'UNKNOWN')
        state = str(ev.get('conflict_state') or '')
        src_tier = str(ev.get('source_verification_tier') or '')
        verified = bool(ev.get('verified_official_source', False))

        if state not in VALID_GEOPOLITICAL_STATES:
            rejected.append(dict(event_id=ev_id, reason=f'INVALID_CONFLICT_STATE:{state}'))
            continue
        if not verified or src_tier not in VALID_GEOPOLITICAL_SOURCES:
            rejected.append(dict(event_id=ev_id, reason='UNVERIFIED_POLITICAL_CLAIM_REJECTED'))
            continue
        try:
            pub_dt = parse_utc(str(ev['publication_time']))
            avl_dt = parse_utc(str(ev['available_at']))
        except (KeyError, ValueError) as exc:
            rejected.append(dict(event_id=ev_id, reason=f'INVALID_PIT_TIMESTAMP:{exc}'))
            continue
        if pub_dt > cutoff or avl_dt > cutoff:
            rejected.append(dict(event_id=ev_id, reason='FUTURE_GEOPOLITICAL_EVENT_BLOCKED'))
            continue

        accepted.append(dict(
            event_id=ev_id,
            region=ev.get('region'),
            conflict_state=state,
            category=ev.get('category'),  # WAR / SANCTIONS / ENERGY_SUPPLY / TRADE_CONFLICT
            source_verification_tier=src_tier,
            publication_time=ev['publication_time'],
            available_at=ev['available_at'],
            formal_peace_confirmed=(state == 'FORMAL_PEACE_TREATY'),
        ))

    if not accepted:
        overall = 'INSUFFICIENT_VERIFIED_GEOPOLITICAL_EVIDENCE'
    elif any(e['conflict_state'] in ('ESCALATION', 'ACTIVE_CONFLICT') for e in accepted):
        overall = 'ELEVATED_ACTIVE_CONFLICT_RISK'
    elif any(e['conflict_state'] in ('NEGOTIATION', 'TEMPORARY_CEASEFIRE', 'FROZEN_CONFLICT') for e in accepted):
        overall = 'UNRESOLVED_CEASEFIRE_OR_NEGOTIATION_RISK'
    else:
        overall = 'DEESCALATED_OR_FORMAL_PEACE'

    return dict(
        module='F_GEOPOLITICAL_RISK',
        as_of_utc=as_of_utc,
        overall_state=overall,
        verified_events=accepted,
        rejected_unverified_or_future=rejected,
        distinguishes_negotiation_vs_truce_vs_peace=True,
        unverified_rumors_forbidden=True,
        **MCSRE_SAFETY_GATES,
    )
