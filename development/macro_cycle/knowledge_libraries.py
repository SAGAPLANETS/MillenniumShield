"""MCSRE Supplemental Directives #1, #2, #3, #6, #7: Unified Research Knowledge Libraries.

Provides five cross-referenced, strictly versioned, non-bloated libraries inside
`development/macro_cycle/`:
1. `THEORY_LIBRARY`: All 10 mandated cycle & instability theories (Kondratiev,
   Perez Technological Revolutions, BIS Financial Cycle, Juglar, Kuznets,
   Kitchin, Benner, US Presidential Election, BTC Halving, Minsky FIH) — each
   strictly tagged `epistemic_level='THEORY'`, `empirically_verified=False`.
2. `MACRO_INDICATOR_LIBRARY`: Canonical indicators mapped to the 13 official
   sources in `DATA_SOURCE_CATALOG` (including `OFR`), with publication lag,
   revision risk, and approved one-sided causal filter contracts.
3. External Hypothesis Library (zero duplication: directly links
   `hypothesis_registry.build_default_hypothesis_registry()` covering H02–H07).
4. `HISTORICAL_CRISIS_CASE_LIBRARY`: 10 structured historical financial crises
   for retrospective lead-time / FPR / FNR / OOS-increment research.
5. `LITERATURE_LIBRARY`: Canonical academic & policy primary references
   (including Hamilton 2018 against two-sided HP filtering and KLR 1998 NSR).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from types import MappingProxyType
from typing import Any

from . import MCSRE_SAFETY_GATES
from .data_governance import (
    APPROVED_CAUSAL_ONE_SIDED_FILTERS,
    DATA_SOURCE_CATALOG,
    EPISTEMIC_LEVELS,
)
from .hypothesis_registry import build_default_hypothesis_registry

LIBRARIES_SCHEMA_VERSION = 'MCSRE_KNOWLEDGE_LIBRARIES_V2_R1'


@dataclass(frozen=True)
class CycleTheorySpec:
    theory_id: str
    name_zh: str
    name_en: str
    proponent_and_year: str
    nominal_horizon_years: tuple[float, float] | None
    scale_tier: str
    core_mechanism: str
    key_phases: tuple[str, ...]
    candidate_indicators: tuple[str, ...]
    falsification_risks: tuple[str, ...]
    epistemic_level: str = 'THEORY'
    empirically_verified: bool = False
    collinearity_warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class MacroIndicatorSpec:
    indicator_id: str
    series_id: str
    name_zh: str
    source_id: str
    domain: str
    update_frequency: str
    typical_pub_lag_days: int
    revision_risk: str
    recommended_causal_filter: str
    linked_theories: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.source_id not in DATA_SOURCE_CATALOG:
            raise ValueError(f'INDICATOR_UNREGISTERED_SOURCE:{self.source_id}')
        if self.recommended_causal_filter not in APPROVED_CAUSAL_ONE_SIDED_FILTERS:
            raise ValueError(f'INDICATOR_UNAPPROVED_FILTER:{self.recommended_causal_filter}')


@dataclass(frozen=True)
class HistoricalCrisisCase:
    crisis_id: str
    name_zh: str
    name_en: str
    onset_date: str
    peak_stress_date: str
    trough_or_resolution_date: str
    crisis_category: str
    geographic_scope: str
    primary_transmission_channels: tuple[str, ...]
    leading_indicators_studied: tuple[str, ...]
    minsky_phase_hypothesis: str
    perez_analogy_note: str
    pit_data_coverage_note: str
    do_not_map_calendar_years_blindly: bool = True


@dataclass(frozen=True)
class LiteratureEntry:
    ref_id: str
    authors: str
    year: int
    title: str
    venue_or_publisher: str
    linked_theories: tuple[str, ...]
    epistemic_role: str
    key_methodological_takeaway: str


# ---------------------------------------------------------------------------
# 1. Unified Economic Cycle & Financial Instability Theory Library (10 theories)
# ---------------------------------------------------------------------------
THEORY_LIBRARY: MappingProxyType[str, CycleTheorySpec] = MappingProxyType({
    'KONDRATIEV': CycleTheorySpec(
        theory_id='KONDRATIEV',
        name_zh='康德拉季耶夫长波（康波）',
        name_en='Kondratiev Long Wave',
        proponent_and_year='Nikolai Kondratiev (1925); Joseph Schumpeter (1939)',
        nominal_horizon_years=(45.0, 60.0),
        scale_tier='SECULAR_LONG_WAVE',
        core_mechanism='General-purpose technology diffusion, long-lived capital depreciation, and price-level / real-rate regime shifts.',
        key_phases=('SPRING_RECOVERY', 'SUMMER_PROSPERITY', 'AUTUMN_PLATEAU', 'WINTER_DEFLATION_OR_DELEVERAGING'),
        candidate_indicators=('US_REAL_YIELD_10Y', 'US_CPI_INDEX', 'GLOBAL_PRODUCTIVITY_GROWTH'),
        falsification_risks=('EFFECTIVE_INDEPENDENT_N_LESS_THAN_4_IN_MODERN_HISTORY', 'POST_HOC_PHASE_DATING_BIAS'),
    ),
    'PEREZ_TECH_REVOLUTION': CycleTheorySpec(
        theory_id='PEREZ_TECH_REVOLUTION',
        name_zh='佩雷斯技术革命与金融资本周期',
        name_en='Carlota Perez Technological Revolutions & Financial Capital',
        proponent_and_year='Carlota Perez (2002)',
        nominal_horizon_years=(40.0, 60.0),
        scale_tier='TECH_PARADIGM_SHIFT',
        core_mechanism='Decoupling of financial capital from production capital during Installation/Frenzy, followed by Turning Point crash and Deployment/Synergy.',
        key_phases=('IRRUPTION', 'FRENZY', 'TURNING_POINT_CRASH', 'SYNERGY', 'MATURITY'),
        candidate_indicators=('AI_HYPERSCALER_CAPEX_YOY_PCT', 'AI_FREE_CASH_FLOW_MARGIN_PCT', 'AI_DEBT_ISSUANCE_YOY_PCT', 'PRIVATE_CREDIT_STRESS_INDEX'),
        falsification_risks=('HISTORICAL_ANALOGY_NON_STATIONARY_TIMING', 'RISK_OF_CONFUSING_CAPEX_BOOM_WITH_CRASH_DATE'),
    ),
    'BIS_FINANCIAL_CYCLE': CycleTheorySpec(
        theory_id='BIS_FINANCIAL_CYCLE',
        name_zh='BIS 金融周期理论',
        name_en='BIS Medium-Term Financial Cycle',
        proponent_and_year='Drehmann, Borio & Tsatsaronis (BIS, 2012); Borio (2014)',
        nominal_horizon_years=(10.0, 20.0),
        scale_tier='MEDIUM_TERM_FINANCIAL',
        core_mechanism='Self-reinforcing interaction between credit creation, property/asset prices, collateral values, and debt-service ratios outlasting business cycles.',
        key_phases=('CREDIT_EXPANSION', 'LATE_BOOM_VULNERABILITY', 'FINANCIAL_PEAK_CRISIS', 'BALANCE_SHEET_REPAIR'),
        candidate_indicators=('BIS_CREDIT_TO_GDP_GAP', 'BIS_DEBT_SERVICE_RATIO', 'HY_OAS_BPS', 'OFR_FINANCIAL_STRESS_INDEX'),
        falsification_risks=('TWO_SIDED_HP_FILTER_ENDPOINT_BIAS_IF_MISUSED', 'PUBLICATION_LAG_3_TO_6_MONTHS'),
    ),
    'JUGLAR': CycleTheorySpec(
        theory_id='JUGLAR',
        name_zh='朱格拉投资与信贷周期',
        name_en='Juglar Fixed-Investment & Credit Cycle',
        proponent_and_year='Clément Juglar (1862)',
        nominal_horizon_years=(7.0, 11.0),
        scale_tier='MEDIUM_BUSINESS_CYCLE',
        core_mechanism='Fixed capital expenditure waves, corporate leverage accumulation, and periodic credit-led contractions.',
        key_phases=('RECOVERY', 'CAPEX_EXPANSION', 'OVERCAPACITY_TIGHTENING', 'LIQUIDATION'),
        candidate_indicators=('CAPEX_ORDERS_YOY', 'IG_OAS_BPS', 'HY_OAS_BPS', 'CORPORATE_DEFAULT_RATE_PCT'),
        falsification_risks=('VARIABLE_PERIOD_LENGTH', 'MONETARY_POLICY_INTERVENTION_ALTERS_AMPLITUDE'),
    ),
    'KUZNETS': CycleTheorySpec(
        theory_id='KUZNETS',
        name_zh='库兹涅茨建筑与人口周期',
        name_en='Kuznets Infrastructural / Construction Swing',
        proponent_and_year='Simon Kuznets (1930)',
        nominal_horizon_years=(15.0, 25.0),
        scale_tier='LONG_DEMOGRAPHIC_INFRASTRUCTURE',
        core_mechanism='Demographic waves, urbanization, housing/infrastructure construction cycles, and long-horizon real-estate leverage.',
        key_phases=('INFRASTRUCTURE_BUILDUP', 'REAL_ESTATE_BOOM', 'OVERBUILDING', 'LONG_ABSORPTION'),
        candidate_indicators=('BIS_CREDIT_TO_GDP_GAP', 'BIS_DEBT_SERVICE_RATIO'),
        falsification_risks=('SMALL_INDEPENDENT_SAMPLE_SIZE', 'OVERLAP_WITH_BIS_FINANCIAL_CYCLE'),
    ),
    'KITCHIN': CycleTheorySpec(
        theory_id='KITCHIN',
        name_zh='基钦库存周期',
        name_en='Kitchin Inventory Cycle',
        proponent_and_year='Joseph Kitchin (1923)',
        nominal_horizon_years=(3.0, 5.0),
        scale_tier='SHORT_BUSINESS_CYCLE',
        core_mechanism='Information and production lags causing alternating passive/active inventory restocking and destocking.',
        key_phases=('PASSIVE_DESTOCKING', 'ACTIVE_RESTOCKING', 'PASSIVE_RESTOCKING', 'ACTIVE_DESTOCKING'),
        candidate_indicators=('OECD_CLI_INDEX', 'INVENTORY_SALES_RATIO'),
        falsification_risks=('JUST_IN_TIME_SUPPLY_CHAINS_ALTER_PERIOD', 'OECD_CLI_VINTAGE_REVISION_RISK'),
    ),
    'BENNER': CycleTheorySpec(
        theory_id='BENNER',
        name_zh='本纳周期（历史经验律假说）',
        name_en='Benner Cycle (19th-Century Empirical Pattern)',
        proponent_and_year='Samuel Benner (1875)',
        nominal_horizon_years=(8.0, 20.0),
        scale_tier='EMPIRICAL_HEURISTIC_UNVERIFIED',
        core_mechanism='19th-century agrarian/pig-iron price recurrence table (8-9-10y panic / 16-18-20y good-times cadence) lacking modern structural micro-foundation.',
        key_phases=('PANIC_YEARS_CANDIDATE', 'GOOD_TIMES_HIGH_PRICES', 'HARD_TIMES_LOW_PRICES'),
        candidate_indicators=('HY_OAS_BPS', 'VIX_INDEX'),
        falsification_risks=('HIGH_DATA_MINING_AND_NUMEROLOGY_RISK', 'NO_MODERN_CAUSAL_MECHANISM_VERIFIED'),
    ),
    'US_PRESIDENTIAL_ELECTION': CycleTheorySpec(
        theory_id='US_PRESIDENTIAL_ELECTION',
        name_zh='美国总统四年选举周期（含 Love 1977）',
        name_en='US 4-Year Presidential & Midterm Election Cycle',
        proponent_and_year='Richard S. Love (1977, Superperformance Stocks); Hirsch / Booth & Booth',
        nominal_horizon_years=(4.0, 4.0),
        scale_tier='POLITICAL_POLICY_CYCLE',
        core_mechanism='Fiscal/regulatory timing, pre-election stimulus incentives, and midterm political uncertainty risk premia.',
        key_phases=('POST_ELECTION_YEAR_1', 'MIDTERM_YEAR_2', 'PRE_ELECTION_YEAR_3', 'ELECTION_YEAR_4'),
        candidate_indicators=('US_PRESIDENTIAL_CYCLE_YEAR', 'FOMC_POLICY_RATE', 'SOVEREIGN_DEBT_GDP_PCT'),
        falsification_risks=('SEVERE_COLLINEARITY_WITH_BTC_HALVING', 'SMALL_MODERN_SAMPLE_OF_ELECTIONS'),
        collinearity_warnings=('COLLINEAR_WITH_BTC_HALVING_4Y',),
    ),
    'BTC_HALVING_SUPPLY': CycleTheorySpec(
        theory_id='BTC_HALVING_SUPPLY',
        name_zh='BTC 减半与供应周期',
        name_en='Bitcoin Halving & Issuance Schedule Cycle',
        proponent_and_year='Satoshi Nakamoto Protocol Issuance Schedule (2009)',
        nominal_horizon_years=(3.8, 4.1),
        scale_tier='CRYPTO_SUPPLY_SCHEDULE',
        core_mechanism='Deterministic 210,000-block issuance halving; marginal flow impact diminishes asymptotically as circulating stock approaches 21M.',
        key_phases=('PRE_HALVING_YEAR', 'POST_HALVING_YEAR_1', 'MID_CYCLE_YEAR_2', 'LATE_CYCLE_YEAR_3'),
        candidate_indicators=('BTC-USDT-SWAP_1D_CLOSE', 'ETH-USDT-SWAP_1D_CLOSE'),
        falsification_risks=('ONLY_4_HALVINGS_IN_HISTORY_N_TOO_SMALL', 'DIMINISHING_FLOW_TO_STOCK_EFFECT', 'CONFOUNDED_BY_GLOBAL_LIQUIDITY_AND_US_ELECTION_CYCLE'),
        collinearity_warnings=('COLLINEAR_WITH_US_PRESIDENTIAL_4Y',),
    ),
    'MINSKY_FIH': CycleTheorySpec(
        theory_id='MINSKY_FIH',
        name_zh='明斯基金融不稳定假说',
        name_en='Hyman Minsky Financial Instability Hypothesis (FIH)',
        proponent_and_year='Hyman P. Minsky (1986, Stabilizing an Unstable Economy; 1992)',
        nominal_horizon_years=None,
        scale_tier='ENDOGENOUS_FRAGILITY_STATE',
        core_mechanism='Prolonged stability induces endogenous shift from Hedge -> Speculative -> Ponzi finance; refinancing shock triggers asset fire-sales (Minsky Moment).',
        key_phases=('HEDGE_FINANCE', 'SPECULATIVE_FINANCE', 'PONZI_FINANCE', 'MINSKY_MOMENT_DELEVERAGING'),
        candidate_indicators=('HY_OAS_BPS', 'OFR_FINANCIAL_STRESS_INDEX', 'PRIVATE_CREDIT_STRESS_INDEX', 'BANK_LIQUIDITY_STRESS_INDEX', 'AI_CIRCULAR_FINANCING_EXPOSURE_SCORE'),
        falsification_risks=('EXACT_TRIGGER_TIMING_UNPREDICTABLE', 'REQUIRES_SHADOW_BANK_AND_NBFI_DATA_OFTEN_LAGGED'),
    ),
})


# ---------------------------------------------------------------------------
# 2. Unified Macro Indicator Library (mapped to 13 official data sources)
# ---------------------------------------------------------------------------
MACRO_INDICATOR_LIBRARY: MappingProxyType[str, MacroIndicatorSpec] = MappingProxyType({
    'HY_OAS': MacroIndicatorSpec(
        indicator_id='HY_OAS', series_id='HY_OAS_BPS', name_zh='美国高收益债信用利差',
        source_id='FRED_ALFRED', domain='CREDIT_STRESS', update_frequency='Daily',
        typical_pub_lag_days=1, revision_risk='LOW',
        recommended_causal_filter='ONE_SIDED_EXPANDING_ZSCORE',
        linked_theories=('BIS_FINANCIAL_CYCLE', 'JUGLAR', 'MINSKY_FIH'),
    ),
    'IG_OAS': MacroIndicatorSpec(
        indicator_id='IG_OAS', series_id='IG_OAS_BPS', name_zh='美国投资级债信用利差',
        source_id='FRED_ALFRED', domain='CREDIT_STRESS', update_frequency='Daily',
        typical_pub_lag_days=1, revision_risk='LOW',
        recommended_causal_filter='ONE_SIDED_EXPANDING_ZSCORE',
        linked_theories=('JUGLAR', 'MINSKY_FIH'),
    ),
    'US10Y_2Y_SPREAD': MacroIndicatorSpec(
        indicator_id='US10Y_2Y_SPREAD', series_id='TREASURY_10Y_2Y_BPS', name_zh='美债10Y-2Y期限利差',
        source_id='FRED_ALFRED', domain='RATES_CURVE', update_frequency='Daily',
        typical_pub_lag_days=0, revision_risk='NONE',
        recommended_causal_filter='ONE_SIDED_TRAILING_MA',
        linked_theories=('JUGLAR', 'KITCHIN', 'MINSKY_FIH'),
    ),
    'US_REAL_YIELD_10Y': MacroIndicatorSpec(
        indicator_id='US_REAL_YIELD_10Y', series_id='US_REAL_YIELD_10Y', name_zh='美国10年期TIPS实际利率',
        source_id='FRED_ALFRED', domain='GOLD_AND_RATES', update_frequency='Daily',
        typical_pub_lag_days=1, revision_risk='LOW',
        recommended_causal_filter='ONE_SIDED_CAUSAL_EMA',
        linked_theories=('KONDRATIEV', 'JUGLAR'),
    ),
    'OFR_FSI': MacroIndicatorSpec(
        indicator_id='OFR_FSI', series_id='OFR_FINANCIAL_STRESS_INDEX', name_zh='OFR金融压力指数',
        source_id='OFR', domain='SYSTEMIC_STRESS', update_frequency='Daily',
        typical_pub_lag_days=2, revision_risk='MEDIUM_PCA_WEIGHT_RECALIBRATION',
        recommended_causal_filter='ONE_SIDED_EXPANDING_ZSCORE',
        linked_theories=('BIS_FINANCIAL_CYCLE', 'MINSKY_FIH'),
    ),
    'BIS_CREDIT_GAP': MacroIndicatorSpec(
        indicator_id='BIS_CREDIT_GAP', series_id='BIS_CREDIT_TO_GDP_GAP', name_zh='BIS信贷/GDP缺口',
        source_id='BIS', domain='FINANCIAL_CYCLE', update_frequency='Quarterly',
        typical_pub_lag_days=150, revision_risk='HIGH_ENDPOINT_AND_RESTATEMENT',
        recommended_causal_filter='ONE_SIDED_HAMILTON_TRAILING_REGRESSION',
        linked_theories=('BIS_FINANCIAL_CYCLE', 'KUZNETS', 'MINSKY_FIH'),
    ),
    'BIS_DSR': MacroIndicatorSpec(
        indicator_id='BIS_DSR', series_id='BIS_DEBT_SERVICE_RATIO', name_zh='BIS私营部门偿债比率(DSR)',
        source_id='BIS', domain='FINANCIAL_CYCLE', update_frequency='Quarterly',
        typical_pub_lag_days=150, revision_risk='HIGH',
        recommended_causal_filter='ONE_SIDED_EXPANDING_ZSCORE',
        linked_theories=('BIS_FINANCIAL_CYCLE', 'MINSKY_FIH'),
    ),
    'OECD_CLI': MacroIndicatorSpec(
        indicator_id='OECD_CLI', series_id='OECD_CLI_INDEX', name_zh='OECD综合领先指标',
        source_id='OECD', domain='INVENTORY_BUSINESS_CYCLE', update_frequency='Monthly',
        typical_pub_lag_days=40, revision_risk='SEVERE_FILTER_REVISIONS',
        recommended_causal_filter='ONE_SIDED_TRAILING_MA',
        linked_theories=('KITCHIN', 'JUGLAR'),
    ),
    'IMF_SOVEREIGN_DEBT': MacroIndicatorSpec(
        indicator_id='IMF_SOVEREIGN_DEBT', series_id='SOVEREIGN_DEBT_STRESS_INDEX', name_zh='主权债务压力指标',
        source_id='IMF', domain='SOVEREIGN_RISK', update_frequency='Semi-Annual',
        typical_pub_lag_days=90, revision_risk='MEDIUM',
        recommended_causal_filter='ONE_SIDED_EXPANDING_ZSCORE',
        linked_theories=('KONDRATIEV', 'US_PRESIDENTIAL_ELECTION'),
    ),
    'FED_BANK_LIQUIDITY': MacroIndicatorSpec(
        indicator_id='FED_BANK_LIQUIDITY', series_id='BANK_LIQUIDITY_STRESS_INDEX', name_zh='美联储银行体系流动性/准备金压力',
        source_id='FEDERAL_RESERVE', domain='BANK_LIQUIDITY', update_frequency='Weekly',
        typical_pub_lag_days=2, revision_risk='LOW',
        recommended_causal_filter='ONE_SIDED_EXPANDING_ZSCORE',
        linked_theories=('MINSKY_FIH', 'BIS_FINANCIAL_CYCLE'),
    ),
    'WGC_GOLD_FLOWS': MacroIndicatorSpec(
        indicator_id='WGC_GOLD_FLOWS', series_id='GOLD_ETF_NET_FLOW_TONNES', name_zh='世界黄金协会黄金ETF净流入',
        source_id='WORLD_GOLD_COUNCIL', domain='GOLD_CYCLE', update_frequency='Monthly',
        typical_pub_lag_days=10, revision_risk='MEDIUM',
        recommended_causal_filter='ONE_SIDED_TRAILING_MA',
        linked_theories=('KONDRATIEV',),
    ),
    'SEC_AI_CAPEX': MacroIndicatorSpec(
        indicator_id='SEC_AI_CAPEX', series_id='AI_HYPERSCALER_CAPEX_YOY_PCT', name_zh='SEC财报AI云厂商资本开支同比',
        source_id='SEC_EDGAR', domain='AI_TECH_CYCLE', update_frequency='Quarterly',
        typical_pub_lag_days=45, revision_risk='LOW_STRICT_FILING_TIMESTAMP',
        recommended_causal_filter='ONE_SIDED_TRAILING_MA',
        linked_theories=('PEREZ_TECH_REVOLUTION', 'JUGLAR', 'MINSKY_FIH'),
    ),
    'EIA_ENERGY_SHOCK': MacroIndicatorSpec(
        indicator_id='EIA_ENERGY_SHOCK', series_id='EIA_CRUDE_POWER_STRESS', name_zh='EIA能源供应与数据中心电力压力',
        source_id='EIA', domain='ENERGY_AND_AI_INFRA', update_frequency='Weekly',
        typical_pub_lag_days=5, revision_risk='LOW',
        recommended_causal_filter='ONE_SIDED_CAUSAL_EMA',
        linked_theories=('PEREZ_TECH_REVOLUTION', 'KONDRATIEV'),
    ),
    'UCDP_CONFLICT_STATUS': MacroIndicatorSpec(
        indicator_id='UCDP_CONFLICT_STATUS', series_id='UCDP_CONFLICT_STATE_CODE', name_zh='UCDP武装冲突与正式和平协议状态',
        source_id='UCDP', domain='GEOPOLITICAL', update_frequency='Monthly/Annual',
        typical_pub_lag_days=30, revision_risk='MEDIUM_CANDIDATE_TO_FINAL',
        recommended_causal_filter='ONE_SIDED_TRAILING_MA',
        linked_theories=('KONDRATIEV',),
    ),
    'OKX_BTC_DAILY': MacroIndicatorSpec(
        indicator_id='OKX_BTC_DAILY', series_id='BTC-USDT-SWAP_1D_CLOSE', name_zh='OKX授权本地封存BTC日线收盘价',
        source_id='OKX_AUTHORIZED_CRYPTO', domain='CRYPTO_MARKET', update_frequency='Daily/1H',
        typical_pub_lag_days=0, revision_risk='NONE_APPEND_ONLY',
        recommended_causal_filter='ONE_SIDED_CAUSAL_EMA',
        linked_theories=('BTC_HALVING_SUPPLY', 'US_PRESIDENTIAL_ELECTION'),
    ),
    # --- R1 Mandated Macro Research Mapping (9 FRED/ALFRED series) ---
    'FRED_PCEPI': MacroIndicatorSpec(
        indicator_id='FRED_PCEPI', series_id='PCEPI', name_zh='美国个人消费支出物价指数(整体PCE)',
        source_id='FRED_ALFRED', domain='INFLATION_MONETARY', update_frequency='Monthly',
        typical_pub_lag_days=30, revision_risk='HIGH_ALFRED_VINTAGE_REQUIRED',
        recommended_causal_filter='ONE_SIDED_TRAILING_MA',
        linked_theories=('KONDRATIEV', 'JUGLAR', 'US_PRESIDENTIAL_ELECTION'),
    ),
    'FRED_PCEPILFE': MacroIndicatorSpec(
        indicator_id='FRED_PCEPILFE', series_id='PCEPILFE', name_zh='美国核心PCE物价指数(剔除食品能源)',
        source_id='FRED_ALFRED', domain='INFLATION_MONETARY', update_frequency='Monthly',
        typical_pub_lag_days=30, revision_risk='HIGH_ALFRED_VINTAGE_REQUIRED',
        recommended_causal_filter='ONE_SIDED_TRAILING_MA',
        linked_theories=('KONDRATIEV', 'JUGLAR', 'US_PRESIDENTIAL_ELECTION'),
    ),
    'FRED_DFF': MacroIndicatorSpec(
        indicator_id='FRED_DFF', series_id='DFF', name_zh='美国有效联邦基金利率(EFFR)',
        source_id='FRED_ALFRED', domain='POLICY_RATES', update_frequency='Daily',
        typical_pub_lag_days=1, revision_risk='NONE',
        recommended_causal_filter='ONE_SIDED_CAUSAL_EMA',
        linked_theories=('JUGLAR', 'BIS_FINANCIAL_CYCLE', 'MINSKY_FIH', 'US_PRESIDENTIAL_ELECTION'),
    ),
    'FRED_TOTBKCR': MacroIndicatorSpec(
        indicator_id='FRED_TOTBKCR', series_id='TOTBKCR', name_zh='美国商业银行总信贷(H.8)',
        source_id='FRED_ALFRED', domain='BANK_CREDIT', update_frequency='Weekly',
        typical_pub_lag_days=9, revision_risk='MEDIUM_WEEKLY_RESTATEMENT',
        recommended_causal_filter='ONE_SIDED_HAMILTON_TRAILING_REGRESSION',
        linked_theories=('BIS_FINANCIAL_CYCLE', 'JUGLAR', 'MINSKY_FIH'),
    ),
    'FRED_BUSLOANS': MacroIndicatorSpec(
        indicator_id='FRED_BUSLOANS', series_id='BUSLOANS', name_zh='美国商业银行工商业贷款(C&I Loans)',
        source_id='FRED_ALFRED', domain='CORPORATE_CREDIT', update_frequency='Weekly',
        typical_pub_lag_days=9, revision_risk='MEDIUM_WEEKLY_RESTATEMENT',
        recommended_causal_filter='ONE_SIDED_HAMILTON_TRAILING_REGRESSION',
        linked_theories=('JUGLAR', 'MINSKY_FIH'),
    ),
    'FRED_DRTSCILM': MacroIndicatorSpec(
        indicator_id='FRED_DRTSCILM', series_id='DRTSCILM', name_zh='美联储SLOOS大中型企业工商业贷款收紧净比例',
        source_id='FRED_ALFRED', domain='CREDIT_STANDARDS', update_frequency='Quarterly',
        typical_pub_lag_days=35, revision_risk='LOW_OFFICIAL_RELEASE_TIMESTAMP',
        recommended_causal_filter='ONE_SIDED_EXPANDING_ZSCORE',
        linked_theories=('JUGLAR', 'BIS_FINANCIAL_CYCLE', 'MINSKY_FIH'),
    ),
    'FRED_ISRATIO': MacroIndicatorSpec(
        indicator_id='FRED_ISRATIO', series_id='ISRATIO', name_zh='美国企业总库销比(Inventories-to-Sales)',
        source_id='FRED_ALFRED', domain='INVENTORY_CYCLE', update_frequency='Monthly',
        typical_pub_lag_days=45, revision_risk='HIGH_ALFRED_VINTAGE_REQUIRED',
        recommended_causal_filter='ONE_SIDED_TRAILING_MA',
        linked_theories=('KITCHIN', 'JUGLAR'),
    ),
    'FRED_T10Y3M': MacroIndicatorSpec(
        indicator_id='FRED_T10Y3M', series_id='T10Y3M', name_zh='美债10Y-3M期限利差',
        source_id='FRED_ALFRED', domain='RATES_CURVE', update_frequency='Daily',
        typical_pub_lag_days=0, revision_risk='NONE',
        recommended_causal_filter='ONE_SIDED_TRAILING_MA',
        linked_theories=('JUGLAR', 'KITCHIN', 'MINSKY_FIH'),
    ),
    'FRED_SAHMREALTIME': MacroIndicatorSpec(
        indicator_id='FRED_SAHMREALTIME', series_id='SAHMREALTIME', name_zh='实时萨姆规则衰退指标(Sahm Rule)',
        source_id='FRED_ALFRED', domain='RECESSION_REALTIME', update_frequency='Monthly',
        typical_pub_lag_days=7, revision_risk='HIGH_UNEMPLOYMENT_REVISIONS_USE_ALFRED',
        recommended_causal_filter='ONE_SIDED_TRAILING_MA',
        linked_theories=('KITCHIN', 'JUGLAR', 'MINSKY_FIH'),
    ),
})


# ---------------------------------------------------------------------------
# R1 Candidate Macro Research Contracts (FOMC Dot Plot, Policy Rate & Macro Surprises)
# ---------------------------------------------------------------------------
CANDIDATE_MACRO_RESEARCH_CONTRACTS: MappingProxyType[str, MappingProxyType[str, Any]] = MappingProxyType({
    'FOMC_DOT_PLOT_VINTAGE_CONTRACT': MappingProxyType({
        'contract_id': 'FOMC_DOT_PLOT_VINTAGE_CONTRACT',
        'status': 'CANDIDATE_OFFLINE_CONTRACT_NO_LIVE_FETCH',
        'source_id': 'FEDERAL_RESERVE',
        'required_fields': (
            'meeting_date_utc', 'sep_release_timestamp_utc', 'vintage_id',
            'median_rate_current_yr_pct', 'median_rate_next_yr_pct',
            'median_rate_plus_2yr_pct', 'median_longer_run_pct',
            'dot_iqr_next_yr_bps', 'delta_vs_prior_sep_next_yr_bps',
            'provenance_receipt_sha256',
        ),
        'pit_rules': (
            'MUST use official 14:00 ET FOMC SEP release timestamp as publication_time/available_at.',
            'MUST preserve prior SEP vintage immutable; NEVER overwrite historical SEP dots with subsequent meetings.',
        ),
        'epistemic_level': 'THEORY',
    }),
    'POLICY_RATE_EXPECTATION_GAP_CONTRACT': MappingProxyType({
        'contract_id': 'POLICY_RATE_EXPECTATION_GAP_CONTRACT',
        'status': 'CANDIDATE_OFFLINE_CONTRACT_NO_LIVE_FETCH',
        'source_id': 'FEDERAL_RESERVE',
        'required_fields': (
            'meeting_date_utc', 'announcement_timestamp_utc',
            'realized_target_midpoint_pct', 'pre_meeting_expected_midpoint_pct',
            'expectation_snapshot_cutoff_utc', 'policy_rate_surprise_bps',
            'sep_path_surprise_next_yr_bps', 'provenance_receipt_sha256',
        ),
        'pit_rules': (
            'expectation_snapshot_cutoff_utc MUST strictly precede announcement_timestamp_utc.',
            'policy_rate_surprise_bps = (realized_target_midpoint_pct - pre_meeting_expected_midpoint_pct) * 100.',
        ),
        'epistemic_level': 'THEORY',
    }),
    'MACRO_RELEASE_SURPRISE_CONTRACT': MappingProxyType({
        'contract_id': 'MACRO_RELEASE_SURPRISE_CONTRACT',
        'status': 'CANDIDATE_OFFLINE_CONTRACT_NO_LIVE_FETCH',
        'source_id': 'FRED_ALFRED',
        'target_series_ids': ('PCEPI', 'PCEPILFE', 'CPI', 'UNRATE', 'SAHMREALTIME', 'ISRATIO'),
        'required_fields': (
            'series_id', 'reference_period_end_utc', 'release_timestamp_utc',
            'first_release_actual_value', 'pre_release_consensus_value',
            'consensus_snapshot_cutoff_utc', 'surprise_raw', 'surprise_causal_zscore',
            'alfred_vintage_date', 'provenance_receipt_sha256',
        ),
        'pit_rules': (
            'MUST compute surprise strictly against first-release vintage (`v1`), NEVER retrospectively revised values.',
            'consensus_snapshot_cutoff_utc MUST strictly precede release_timestamp_utc.',
            'surprise_causal_zscore MUST use ONE_SIDED_EXPANDING_ZSCORE (zero full-sample lookahead).',
        ),
        'epistemic_level': 'THEORY',
    }),
})


# ---------------------------------------------------------------------------
# 3. Historical Financial Crisis Case Library (10 major historical crises)
# ---------------------------------------------------------------------------
HISTORICAL_CRISIS_CASE_LIBRARY: MappingProxyType[str, HistoricalCrisisCase] = MappingProxyType({
    'CRISIS_1929_GREAT_DEPRESSION': HistoricalCrisisCase(
        crisis_id='CRISIS_1929_GREAT_DEPRESSION',
        name_zh='1929年大萧条与银行体系崩溃',
        name_en='1929 Crash & Great Depression',
        onset_date='1929-10-24', peak_stress_date='1933-03-06', trough_or_resolution_date='1933-03-31',
        crisis_category='SYSTEMIC_FINANCIAL_CRISIS', geographic_scope='GLOBAL',
        primary_transmission_channels=('MARGIN_DELEVERAGING', 'BANK_RUNS', 'DEBT_DEFLATION', 'GOLD_STANDARD_TRANSMISSION'),
        leading_indicators_studied=('CREDIT_GROWTH', 'EQUITY_MARGIN_DEBT', 'INDUSTRIAL_PRODUCTION'),
        minsky_phase_hypothesis='PONZI_TO_MINSKY_MOMENT',
        perez_analogy_note='Turning point of Mass Production / Automobile / Electricity installation wave (structural analogy only).',
        pit_data_coverage_note='NO_ALFRED_VINTAGE_ARCHIVE_RETROSPECTIVE_ARCHIVAL_ONLY',
    ),
    'CRISIS_1973_STAGFLATION': HistoricalCrisisCase(
        crisis_id='CRISIS_1973_STAGFLATION',
        name_zh='1973-1974年石油危机与滞胀衰退',
        name_en='1973-1974 Oil Shock & Stagflation',
        onset_date='1973-10-17', peak_stress_date='1974-10-03', trough_or_resolution_date='1975-03-31',
        crisis_category='ECONOMIC_RECESSION', geographic_scope='GLOBAL',
        primary_transmission_channels=('ENERGY_SUPPLY_SHOCK', 'INFLATION_RATE_SPIKE', 'EQUITY_MULTIPLE_COMPRESSION'),
        leading_indicators_studied=('TREASURY_10Y_2Y_BPS', 'US_CPI_INDEX', 'EIA_CRUDE_POWER_STRESS'),
        minsky_phase_hypothesis='SPECULATIVE_FINANCE_REPRICING',
        perez_analogy_note='Maturity phase of Mass Production era prior to microprocessor irruption.',
        pit_data_coverage_note='PARTIAL_FRED_ARCHIVES_LIMITED_REALTIME_VINTAGES',
    ),
    'CRISIS_1987_BLACK_MONDAY': HistoricalCrisisCase(
        crisis_id='CRISIS_1987_BLACK_MONDAY',
        name_zh='1987年黑色星期一流动性冲击',
        name_en='1987 Black Monday',
        onset_date='1987-10-19', peak_stress_date='1987-10-20', trough_or_resolution_date='1987-12-04',
        crisis_category='LIQUIDITY_CRISIS', geographic_scope='GLOBAL_EQUITIES',
        primary_transmission_channels=('PORTFOLIO_INSURANCE_FEEDBACK', 'CLEARING_LIQUIDITY_SQUEEZE', 'RISING_BOND_YIELDS'),
        leading_indicators_studied=('US_REAL_YIELD_10Y', 'VIX_INDEX', 'BANK_LIQUIDITY_STRESS_INDEX'),
        minsky_phase_hypothesis='MARKET_LIQUIDITY_DISLOCATION',
        perez_analogy_note='Mid-installation shock during ICT wave; contained without systemic banking collapse.',
        pit_data_coverage_note='DAILY_MARKET_PRICES_AVAILABLE_LIMITED_VINTAGE_MACRO',
    ),
    'CRISIS_1990_JAPAN_BUBBLE': HistoricalCrisisCase(
        crisis_id='CRISIS_1990_JAPAN_BUBBLE',
        name_zh='1990年日本资产泡沫破裂与资产负债表衰退',
        name_en='1990 Japan Equity & Real Estate Bubble Bust',
        onset_date='1990-01-04', peak_stress_date='1997-11-24', trough_or_resolution_date='2003-04-28',
        crisis_category='SYSTEMIC_FINANCIAL_CRISIS', geographic_scope='REGIONAL_WITH_GLOBAL_SPILLOVER',
        primary_transmission_channels=('CREDIT_TO_GDP_OVERHANG', 'REAL_ESTATE_COLLATERAL_COLLAPSE', 'ZOMBIE_BANK_DELEVERAGING'),
        leading_indicators_studied=('BIS_CREDIT_TO_GDP_GAP', 'BIS_DEBT_SERVICE_RATIO'),
        minsky_phase_hypothesis='PONZI_REAL_ESTATE_FINANCE_UNWIND',
        perez_analogy_note='Classic BIS financial cycle peak demonstrating multi-decade balance-sheet repair.',
        pit_data_coverage_note='BIS_CREDIT_SERIES_SUBJECT_TO_RETROSPECTIVE_FILTER_CAUTION',
    ),
    'CRISIS_1997_ASIAN_FINANCIAL': HistoricalCrisisCase(
        crisis_id='CRISIS_1997_ASIAN_FINANCIAL',
        name_zh='1997年亚洲金融危机',
        name_en='1997-1998 Asian Financial Crisis & LTCM Spillover',
        onset_date='1997-07-02', peak_stress_date='1998-09-23', trough_or_resolution_date='1998-11-30',
        crisis_category='SYSTEMIC_FINANCIAL_CRISIS', geographic_scope='EMERGING_ASIA_TO_GLOBAL_CREDIT',
        primary_transmission_channels=('USD_FX_MISMATCH', 'PEGGED_CURRENCY_BREAK', 'HEDGE_FUND_LEVERAGE_CONTAGION'),
        leading_indicators_studied=('HY_OAS_BPS', 'BIS_CREDIT_TO_GDP_GAP', 'SOVEREIGN_DEBT_STRESS_INDEX'),
        minsky_phase_hypothesis='SPECULATIVE_FX_CARRY_TO_MINSKY_MOMENT',
        perez_analogy_note='Pre-turning-point emerging-market credit shock during late ICT frenzy.',
        pit_data_coverage_note='HY_OAS_AND_IMF_SERIES_AVAILABLE_POST_1996',
    ),
    'CRISIS_2000_DOTCOM_BUST': HistoricalCrisisCase(
        crisis_id='CRISIS_2000_DOTCOM_BUST',
        name_zh='2000-2002年互联网与电信基础设施泡沫出清',
        name_en='2000-2002 Dot-com & Telecom Capex Bust',
        onset_date='2000-03-10', peak_stress_date='2002-10-09', trough_or_resolution_date='2003-03-11',
        crisis_category='ECONOMIC_RECESSION', geographic_scope='US_AND_GLOBAL_TECH',
        primary_transmission_channels=('TELECOM_VENDOR_CIRCULAR_FINANCING', 'CAPEX_OVERCAPACITY', 'HY_TELECOM_DEFAULTS'),
        leading_indicators_studied=('HY_OAS_BPS', 'TREASURY_10Y_2Y_BPS', 'AI_HYPERSCALER_CAPEX_YOY_PCT'),
        minsky_phase_hypothesis='SPECULATIVE_TO_PONZI_VENDOR_FINANCING',
        perez_analogy_note='Canonical Perez Turning Point between ICT Frenzy and Synergy (do NOT map calendar intervals onto AI).',
        pit_data_coverage_note='STRONG_ALFRED_AND_OFR_FSI_COVERAGE_FROM_2000',
    ),
    'CRISIS_2007_GFC': HistoricalCrisisCase(
        crisis_id='CRISIS_2007_GFC',
        name_zh='2007-2009年全球金融危机',
        name_en='2007-2009 Global Financial Crisis',
        onset_date='2007-08-09', peak_stress_date='2008-10-15', trough_or_resolution_date='2009-03-09',
        crisis_category='SYSTEMIC_FINANCIAL_CRISIS', geographic_scope='GLOBAL',
        primary_transmission_channels=('SUBPRIME_MBS_COLLATERAL_RUN', 'INTERBANK_REPO_FREEZE', 'GLOBAL_CROSS_ASSET_CONTAGION'),
        leading_indicators_studied=('BIS_CREDIT_TO_GDP_GAP', 'BIS_DEBT_SERVICE_RATIO', 'HY_OAS_BPS', 'OFR_FINANCIAL_STRESS_INDEX', 'TREASURY_10Y_2Y_BPS'),
        minsky_phase_hypothesis='CANONICAL_PONZI_HOUSING_MINSKY_MOMENT',
        perez_analogy_note='Financial-capital credit boom decoupled from real productivity; gold initially fell in 2008 liquidity scramble before rallying.',
        pit_data_coverage_note='FULL_ALFRED_OFR_BIS_PIT_RESEARCH_BENCHMARK',
    ),
    'CRISIS_2010_EUROZONE_DEBT': HistoricalCrisisCase(
        crisis_id='CRISIS_2010_EUROZONE_DEBT',
        name_zh='2010-2012年欧债主权危机',
        name_en='2010-2012 Eurozone Sovereign-Bank Doom Loop',
        onset_date='2010-04-23', peak_stress_date='2011-11-25', trough_or_resolution_date='2012-07-26',
        crisis_category='SYSTEMIC_FINANCIAL_CRISIS', geographic_scope='EUROPE_WITH_GLOBAL_SPILLOVER',
        primary_transmission_channels=('SOVEREIGN_SPREAD_BLOWOUT', 'SOVEREIGN_BANK_DOOM_LOOP', 'USD_FUNDING_STRESS'),
        leading_indicators_studied=('SOVEREIGN_DEBT_STRESS_INDEX', 'OFR_FINANCIAL_STRESS_INDEX', 'HY_OAS_BPS'),
        minsky_phase_hypothesis='SOVEREIGN_REFINANCING_ROLLOVER_CRISIS',
        perez_analogy_note='Aftershock of GFC sovereign absorption of private bank losses.',
        pit_data_coverage_note='FULL_ALFRED_OFR_IMF_COVERAGE',
    ),
    'CRISIS_2020_COVID_LIQUIDITY': HistoricalCrisisCase(
        crisis_id='CRISIS_2020_COVID_LIQUIDITY',
        name_zh='2020年3月疫情全资产流动性冲击',
        name_en='March 2020 COVID Dash-for-Cash Liquidity Shock',
        onset_date='2020-02-20', peak_stress_date='2020-03-19', trough_or_resolution_date='2020-04-30',
        crisis_category='LIQUIDITY_CRISIS', geographic_scope='GLOBAL',
        primary_transmission_channels=('EXOGENOUS_PANDEMIC_SHOCK', 'TREASURY_BASIS_UNWIND', 'CROSS_ASSET_CORRELATION_TO_1'),
        leading_indicators_studied=('OFR_FINANCIAL_STRESS_INDEX', 'HY_OAS_BPS', 'VIX_INDEX', 'BANK_LIQUIDITY_STRESS_INDEX'),
        minsky_phase_hypothesis='EXOGENOUS_TRIGGER_EXPOSING_NBFI_BASIS_LEVERAGE',
        perez_analogy_note='Exogenous non-cycle shock — key false-negative benchmark proving macro cycle models cannot foresee all shocks.',
        pit_data_coverage_note='FULL_PIT_DAILY_COVERAGE_INCLUDING_CRYPTO',
    ),
    'CRISIS_2022_2023_RATE_CRYPTO_SVB': HistoricalCrisisCase(
        crisis_id='CRISIS_2022_2023_RATE_CRYPTO_SVB',
        name_zh='2022-2023年激进加息、加密去杠杆与区域银行风波(SVB)',
        name_en='2022-2023 Rate Shock, Crypto Deleveraging & SVB Regional Bank Stress',
        onset_date='2022-05-09', peak_stress_date='2023-03-13', trough_or_resolution_date='2023-05-01',
        crisis_category='LIQUIDITY_CRISIS', geographic_scope='US_AND_CRYPTO_GLOBAL',
        primary_transmission_channels=('DURATION_MISMATCH_UNREALIZED_LOSSES', 'UNINSURED_DEPOSIT_RUN', 'CRYPTO_CEFI_CONTAGION'),
        leading_indicators_studied=('US_REAL_YIELD_10Y', 'TREASURY_10Y_2Y_BPS', 'BANK_LIQUIDITY_STRESS_INDEX', 'OFR_FINANCIAL_STRESS_INDEX'),
        minsky_phase_hypothesis='SPECULATIVE_DURATION_AND_CRYPTO_PONZI_UNWIND',
        perez_analogy_note='Duration & shadow-credit stress contained by Fed BTFP liquidity backstop before becoming full systemic collapse.',
        pit_data_coverage_note='FULL_PIT_COVERAGE_INCLUDING_OKX_CRYPTO_ERA',
    ),
})


# ---------------------------------------------------------------------------
# 4. Canonical Research Literature Library
# ---------------------------------------------------------------------------
LITERATURE_LIBRARY: MappingProxyType[str, LiteratureEntry] = MappingProxyType({
    'LIT_KONDRATIEV_1925': LiteratureEntry(
        ref_id='LIT_KONDRATIEV_1925', authors='Nikolai D. Kondratiev', year=1925,
        title='The Major Economic Cycles (Long Waves in Economic Life)',
        venue_or_publisher='Voprosy Konjunktury / Review of Economic Statistics (1935 trans.)',
        linked_theories=('KONDRATIEV',), epistemic_role='THEORY_ORIGIN',
        key_methodological_takeaway='Proposed 45–60y waves; modern econometrics stresses tiny effective N and severe detrending sensitivity.',
    ),
    'LIT_SCHUMPETER_1939': LiteratureEntry(
        ref_id='LIT_SCHUMPETER_1939', authors='Joseph A. Schumpeter', year=1939,
        title='Business Cycles: A Theoretical, Historical, and Statistical Analysis of the Capitalist Process',
        venue_or_publisher='McGraw-Hill',
        linked_theories=('KONDRATIEV', 'JUGLAR', 'KITCHIN'), epistemic_role='MULTI_CYCLE_NESTING_THEORY',
        key_methodological_takeaway='Introduced multi-cycle nesting (Kitchin + Juglar + Kondratiev); phase resonance remains a testable hypothesis, not a law.',
    ),
    'LIT_PEREZ_2002': LiteratureEntry(
        ref_id='LIT_PEREZ_2002', authors='Carlota Perez', year=2002,
        title='Technological Revolutions and Financial Capital: The Dynamics of Bubbles and Golden Ages',
        venue_or_publisher='Edward Elgar Publishing',
        linked_theories=('PEREZ_TECH_REVOLUTION',), epistemic_role='THEORY_ORIGIN',
        key_methodological_takeaway='Separates Installation (Irruption/Frenzy) from Deployment (Synergy/Maturity) via a Turning Point; structural framework, NOT a fixed calendar clock.',
    ),
    'LIT_DREHMANN_BORIO_TSATSARONIS_2012': LiteratureEntry(
        ref_id='LIT_DREHMANN_BORIO_TSATSARONIS_2012', authors='Mathias Drehmann, Claudio Borio & Kostas Tsatsaronis', year=2012,
        title='Characterising the Financial Cycle: Don\'t Lose Sight of the Medium Term!',
        venue_or_publisher='BIS Working Papers No. 380',
        linked_theories=('BIS_FINANCIAL_CYCLE',), epistemic_role='EMPIRICAL_POLICY_FRAMEWORK',
        key_methodological_takeaway='Documents 10–20y credit/property financial cycle; real-time use MUST employ one-sided filtering to avoid endpoint bias.',
    ),
    'LIT_MINSKY_1986': LiteratureEntry(
        ref_id='LIT_MINSKY_1986', authors='Hyman P. Minsky', year=1986,
        title='Stabilizing an Unstable Economy (and 1992 Levy Economics Institute WP 74: The Financial Instability Hypothesis)',
        venue_or_publisher='Yale University Press / Levy Economics Institute',
        linked_theories=('MINSKY_FIH',), epistemic_role='THEORY_ORIGIN',
        key_methodological_takeaway='Hedge -> Speculative -> Ponzi taxonomy models endogenous fragility buildup, without claiming exact crash-date predictability.',
    ),
    'LIT_LOVE_1977': LiteratureEntry(
        ref_id='LIT_LOVE_1977', authors='Richard S. Love', year=1977,
        title='Superperformance Stocks: An Investment Strategy for the Individual Investor Based on the 4-Year Political Cycle',
        venue_or_publisher='Prentice-Hall',
        linked_theories=('US_PRESIDENTIAL_ELECTION',), epistemic_role='CANDIDATE_POLITICAL_CYCLE_HYPOTHESIS',
        key_methodological_takeaway='Historical US 4-year election cycle hypothesis; requires OOS testing and collinearity control against BTC halving & global liquidity.',
    ),
    'LIT_HAMILTON_2018': LiteratureEntry(
        ref_id='LIT_HAMILTON_2018', authors='James D. Hamilton', year=2018,
        title='Why You Should Never Use the Hodrick-Prescott Filter',
        venue_or_publisher='Review of Economics and Statistics, 100(5), 831–843',
        linked_theories=('BIS_FINANCIAL_CYCLE', 'JUGLAR', 'KITCHIN'), epistemic_role='METHODOLOGICAL_ANTI_LEAKAGE_GUARD',
        key_methodological_takeaway='Proves two-sided HP filtering creates spurious cycles and severe end-of-sample future leakage; advocates strictly causal trailing regressions.',
    ),
    'LIT_KLR_1998': LiteratureEntry(
        ref_id='LIT_KLR_1998', authors='Graciela Kaminsky, Saul Lizondo & Carmen M. Reinhart', year=1998,
        title='Leading Indicators of Currency Crises',
        venue_or_publisher='IMF Staff Papers, 45(1), 1–48',
        linked_theories=('BIS_FINANCIAL_CYCLE', 'MINSKY_FIH'), epistemic_role='CRISIS_EVALUATION_METHODOLOGY',
        key_methodological_takeaway='Standardizes crisis early-warning evaluation via lead window, false alarm rate (FPR), miss rate (FNR), and Noise-to-Signal Ratio (NSR).',
    ),
    'LIT_REINHART_ROGOFF_2009': LiteratureEntry(
        ref_id='LIT_REINHART_ROGOFF_2009', authors='Carmen M. Reinhart & Kenneth S. Rogoff', year=2009,
        title='This Time Is Different: Eight Centuries of Financial Folly',
        venue_or_publisher='Princeton University Press',
        linked_theories=('BIS_FINANCIAL_CYCLE', 'MINSKY_FIH', 'KUZNETS'), epistemic_role='HISTORICAL_CRISIS_TAXONOMY',
        key_methodological_takeaway='Distinguishes banking, sovereign, currency, and inflation crises across centuries; warns against small-sample myopia.',
    ),
})


def audit_library_coverage_gaps() -> dict[str, Any]:
    """P2-10: Audit coverage gaps between THEORY_LIBRARY, MACRO_INDICATOR_LIBRARY, and DATA_SOURCE_CATALOG."""
    known_series = {spec.series_id for spec in MACRO_INDICATOR_LIBRARY.values()}
    theory_gaps: dict[str, dict[str, Any]] = {}
    for tid, tspec in THEORY_LIBRARY.items():
        linked_inds = [
            ind.indicator_id for ind in MACRO_INDICATOR_LIBRARY.values() if tid in ind.linked_theories
        ]
        missing_candidates = [c for c in tspec.candidate_indicators if c not in known_series]
        all_sources = sorted({
            MACRO_INDICATOR_LIBRARY[iid].source_id for iid in linked_inds
        })
        authorized_sources = [s for s in all_sources if DATA_SOURCE_CATALOG[s].network_authorized]
        blocked_sources = [s for s in all_sources if not DATA_SOURCE_CATALOG[s].network_authorized]
        theory_gaps[tid] = dict(
            linked_indicator_ids=sorted(linked_inds),
            missing_candidate_series_in_indicator_library=missing_candidates,
            authorized_sources=authorized_sources,
            blocked_external_sources=blocked_sources,
            real_pit_ready=bool(authorized_sources and not blocked_sources and not missing_candidates),
        )
    unlinked_sources = sorted(
        sid for sid in DATA_SOURCE_CATALOG
        if not any(ind.source_id == sid for ind in MACRO_INDICATOR_LIBRARY.values())
    )
    return dict(
        schema='MCSRE_LIBRARY_COVERAGE_GAP_AUDIT_V1',
        theory_coverage=theory_gaps,
        sources_without_indicator_mapping=unlinked_sources,
        blocked_external_source_count=sum(1 for s in DATA_SOURCE_CATALOG.values() if not s.network_authorized),
    )


def export_unified_libraries_report() -> dict[str, Any]:
    """Export all 5 unified knowledge libraries + R1 macro contracts + P2-10 coverage gap audit."""
    hyp_reg = build_default_hypothesis_registry()
    return dict(
        schema=LIBRARIES_SCHEMA_VERSION,
        epistemic_hierarchy=list(EPISTEMIC_LEVELS),
        counts=dict(
            theories=len(THEORY_LIBRARY),
            macro_indicators=len(MACRO_INDICATOR_LIBRARY),
            external_hypotheses=len(hyp_reg),
            historical_crisis_cases=len(HISTORICAL_CRISIS_CASE_LIBRARY),
            literature_references=len(LITERATURE_LIBRARY),
            official_data_sources=len(DATA_SOURCE_CATALOG),
            candidate_macro_contracts=len(CANDIDATE_MACRO_RESEARCH_CONTRACTS),
        ),
        theories={k: asdict(v) for k, v in THEORY_LIBRARY.items()},
        macro_indicators={k: asdict(v) for k, v in MACRO_INDICATOR_LIBRARY.items()},
        candidate_macro_contracts={k: dict(v) for k, v in CANDIDATE_MACRO_RESEARCH_CONTRACTS.items()},
        coverage_gap_audit=audit_library_coverage_gaps(),
        external_hypothesis_ids=sorted(hyp_reg.keys()),
        historical_crisis_cases={k: asdict(v) for k, v in HISTORICAL_CRISIS_CASE_LIBRARY.items()},
        literature={k: asdict(v) for k, v in LITERATURE_LIBRARY.items()},
        **MCSRE_SAFETY_GATES,
    )
