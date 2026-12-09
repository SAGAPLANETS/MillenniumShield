"""MCSRE Section 5: Official Data Source Catalog & Strict Point-in-Time (PIT) Governance.

Implements:
1. Formal catalog of all 12 mandated data sources (FRED/ALFRED, IMF, BIS, OECD,
   Federal Reserve, World Gold Council, SEC EDGAR, EIA, GDELT, ACLED, UCDP,
   and authorized local OKX crypto captures) with access, license, cadence,
   historical coverage, revision mechanism, and network authorization status.
2. Strict `PITObservation` schema recording `observation_time`,
   `publication_time`, `available_at`, `vintage`, `ingested_at`, `source_id`,
   `quality_status`, and `data_origin` (`REAL_OBSERVED_LOCAL_SEALED` vs
   `SYNTHETIC_TEST_ONLY`).
3. Anti-leakage `PITStore` that blocks future observations, post-asof revised
   vintages, unreleased filings, and any unauthorized external network fetches.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import math
import re
from types import MappingProxyType
from typing import Any, Mapping

from . import MCSRE_SAFETY_GATES

SCHEMA_VERSION = 'MCSRE_DATA_GOVERNANCE_V2_R1'
_HEX64_RE = re.compile(r'^[0-9a-f]{64}$')

VALID_REPLAY_MODES = frozenset((
    'MARKET_INFORMATION_REPLAY',
    'SYSTEM_RECEIPT_REPLAY',
))

VALID_QUALITY_STATUSES = frozenset((
    'VERIFIED_PIT_VINTAGE',
    'CAUSAL_QUALIFIED_LIVE_RECEIPT',
    'PROVISIONAL_UNREVISED',
    'REVISED_VINTAGE',
    'WARMUP_BACKFILL_UNVERIFIED_CAUSAL',
    'ASSUMED_SESSION_CLOSE_UNVERIFIED_PIT',
    'SYNTHETIC_TEST_FIXTURE',
    'DEGRADED_OR_PARTIAL',
    'CONFLICTED_VALUE_QUARANTINED',
))

EXCLUDED_FROM_FORMAL_RESEARCH_QUALITIES = frozenset((
    'ASSUMED_SESSION_CLOSE_UNVERIFIED_PIT',
    'WARMUP_BACKFILL_UNVERIFIED_CAUSAL',
    'SYNTHETIC_TEST_FIXTURE',
    'DEGRADED_OR_PARTIAL',
    'CONFLICTED_VALUE_QUARANTINED',
))

VALID_DATA_ORIGINS = frozenset((
    'REAL_OBSERVED_LOCAL_SEALED',
    'REAL_IMPORTED_OFFLINE_ARCHIVE',
    'SYNTHETIC_TEST_ONLY',
))


def _freeze_val(obj: Any) -> Any:
    if isinstance(obj, Mapping):
        return MappingProxyType({str(k): _freeze_val(v) for k, v in obj.items()})
    if isinstance(obj, (list, tuple)):
        return tuple(_freeze_val(v) for v in obj)
    if isinstance(obj, (set, frozenset)):
        return tuple(sorted((_freeze_val(v) for v in obj), key=str))
    return obj


def _thaw_val(obj: Any) -> Any:
    if isinstance(obj, Mapping):
        return {str(k): _thaw_val(v) for k, v in obj.items()}
    if isinstance(obj, tuple):
        return [_thaw_val(v) for v in obj]
    return obj


def canonical_sha256(obj: Any) -> str:
    return sha256(
        json.dumps(_thaw_val(obj), sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')
    ).hexdigest()


def is_hex64(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX64_RE.match(value))


def parse_utc(ts: str) -> datetime:
    if not isinstance(ts, str) or not ts.strip():
        raise ValueError('UTC_TIMESTAMP_STRING_REQUIRED')
    dt = datetime.fromisoformat(ts.replace('Z', '+00:00'))
    if dt.tzinfo is None or dt.utcoffset() != timedelta(0):
        raise ValueError('UTC_TIMEZONE_REQUIRED')
    return dt.astimezone(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


@dataclass(frozen=True)
class DataSourceSpec:
    source_id: str
    provider: str
    domain_coverage: tuple[str, ...]
    access_method: str
    license_and_terms: str
    update_frequency: str
    historical_coverage: str
    revision_mechanism: str
    pit_support_grade: str
    network_authorized: bool
    network_block_reason: str | None
    reuses_existing_module: str | None = None


DATA_SOURCE_CATALOG: MappingProxyType[str, DataSourceSpec] = MappingProxyType({
    'FRED_ALFRED': DataSourceSpec(
        source_id='FRED_ALFRED',
        provider='Federal Reserve Bank of St. Louis (FRED / ALFRED)',
        domain_coverage=(
            'HY_OAS', 'IG_OAS', 'US10Y_2Y_SPREAD', 'T10Y3M', 'DFII10_REAL_YIELD',
            'T10YIE_BREAKEVEN', 'NFCI', 'WALCL_LIQUIDITY', 'CPI', 'PCEPI', 'PCEPILFE',
            'DFF', 'TOTBKCR', 'BUSLOANS', 'DRTSCILM', 'ISRATIO', 'SAHMREALTIME',
            'UNRATE', 'DXY_PROXY',
        ),
        access_method='Official REST API (requires API key) + CSV endpoints; ALFRED provides vintage realtime_start/realtime_end',
        license_and_terms='Mixed series copyrights; public US gov series open, ICE BofA / S&P series restricted for commercial redistribution',
        update_frequency='Daily / Weekly / Monthly / Quarterly depending on series',
        historical_coverage='1950s–present (ALFRED vintage archives mainly 1990s/2000s–present)',
        revision_mechanism='Explicit vintage dates in ALFRED (`realtime_start` / `realtime_end`); GDP/CPI/PCE/NFP frequently revised',
        pit_support_grade='TRUE_VINTAGE_VIA_ALFRED_WHEN_AUTHORIZED',
        network_authorized=False,
        network_block_reason='EXTERNAL_MACRO_NETWORK_NOT_AUTHORIZED_IN_CURRENT_STAGE',
        reuses_existing_module='development.collectors.macro_collector',
    ),
    'IMF': DataSourceSpec(
        source_id='IMF',
        provider='International Monetary Fund (IFS / WEO / COFER / Global Debt)',
        domain_coverage=('SOVEREIGN_DEBT_GDP', 'CENTRAL_BANK_GOLD_RESERVES', 'GLOBAL_GROWTH', 'FISCAL_BALANCE'),
        access_method='IMF SDMX / JSON REST API (public read-only)',
        license_and_terms='IMF Open Data terms with attribution required',
        update_frequency='Monthly (IFS) / Semi-annual (WEO) / Quarterly (COFER)',
        historical_coverage='1950s/1980s–present depending on country/series',
        revision_mechanism='WEO published as discrete semi-annual vintages; IFS subject to retrospective country revisions',
        pit_support_grade='DISCRETE_RELEASE_VINTAGE_ONLY',
        network_authorized=False,
        network_block_reason='EXTERNAL_MACRO_NETWORK_NOT_AUTHORIZED_IN_CURRENT_STAGE',
    ),
    'BIS': DataSourceSpec(
        source_id='BIS',
        provider='Bank for International Settlements (Credit-to-GDP / DSR / GLI / NBFI)',
        domain_coverage=('CREDIT_TO_GDP_GAP', 'DEBT_SERVICE_RATIO', 'GLOBAL_LIQUIDITY_INDICATORS', 'NBFI_CROSS_BORDER_CREDIT'),
        access_method='BIS SDMX REST API & bulk CSV downloads (public read-only)',
        license_and_terms='BIS public statistical data terms with attribution',
        update_frequency='Quarterly (typically 3–6 months publication lag)',
        historical_coverage='1960s/1970s–present for major economies',
        revision_mechanism='Quarterly restatements; no full vintage replay API -> must capture local receipt timestamps',
        pit_support_grade='LOCAL_RECEIPT_SNAPSHOT_REQUIRED',
        network_authorized=False,
        network_block_reason='EXTERNAL_MACRO_NETWORK_NOT_AUTHORIZED_IN_CURRENT_STAGE',
    ),
    'OECD': DataSourceSpec(
        source_id='OECD',
        provider='Organisation for Economic Co-operation and Development (CLI / MEI)',
        domain_coverage=('COMPOSITE_LEADING_INDICATOR', 'INVENTORY_CYCLE_PROXIES', 'CAPEX_INVESTMENT', 'PRODUCTIVITY'),
        access_method='OECD SDMX-JSON REST API (public read-only)',
        license_and_terms='OECD Terms and Conditions (attribution required)',
        update_frequency='Monthly / Quarterly',
        historical_coverage='1960s–present',
        revision_mechanism='CLI detrending filter revises historical values every release (endpoint revision risk -> MUST store vintage!)',
        pit_support_grade='SEVERE_REVISION_RISK_VINTAGE_MANDATORY',
        network_authorized=False,
        network_block_reason='EXTERNAL_MACRO_NETWORK_NOT_AUTHORIZED_IN_CURRENT_STAGE',
    ),
    'OFR': DataSourceSpec(
        source_id='OFR',
        provider='U.S. Office of Financial Research (OFR FSI / STFM / Bank Systemic Risk / Hedge Fund Monitor)',
        domain_coverage=('OFR_FINANCIAL_STRESS_INDEX', 'SHORT_TERM_FUNDING_REPO', 'BANK_SYSTEMIC_RISK', 'HEDGE_FUND_LEVERAGE', 'NBFI_VULNERABILITY'),
        access_method='OFR public REST API & CSV downloads (https://data.financialresearch.gov, read-only)',
        license_and_terms='U.S. Treasury / Federal Government public statistical data (attribution recommended)',
        update_frequency='Daily (OFR FSI, Repo STFM) / Quarterly (Bank Systemic Risk, Hedge Fund Monitor)',
        historical_coverage='2000–present (OFR FSI daily); 2013–present (Bank Systemic Risk / Hedge Fund Monitor)',
        revision_mechanism='FSI PCA weights recalibrate across history if re-estimated on expanding/full sample -> MUST archive daily PIT snapshots!',
        pit_support_grade='LOCAL_DAILY_SNAPSHOT_REQUIRED_FOR_FSI_WEIGHTS',
        network_authorized=False,
        network_block_reason='EXTERNAL_MACRO_NETWORK_NOT_AUTHORIZED_IN_CURRENT_STAGE',
    ),
    'FEDERAL_RESERVE': DataSourceSpec(
        source_id='FEDERAL_RESERVE',
        provider='Board of Governors of the Federal Reserve System (H.4.1 / H.8 / SLOOS / FOMC)',
        domain_coverage=('FOMC_POLICY_RATE', 'BANK_RESERVES_H41', 'BANK_CREDIT_H8', 'SLOOS_LENDING_STANDARDS', 'FOMC_CALENDAR'),
        access_method='Federal Reserve DDP / XML / official HTML release pages',
        license_and_terms='US Federal Government public domain',
        update_frequency='Weekly (H.4.1/H.8), 8x/year (FOMC), Quarterly (SLOOS)',
        historical_coverage='1970s/2002–present depending on release',
        revision_mechanism='Weekly releases revise prior weeks; official release timestamps archived on press pages',
        pit_support_grade='OFFICIAL_RELEASE_TIMESTAMP_AVAILABLE',
        network_authorized=False,
        network_block_reason='EXTERNAL_MACRO_NETWORK_NOT_AUTHORIZED_IN_CURRENT_STAGE',
        reuses_existing_module='development.collectors.macro_collector',
    ),
    'WORLD_GOLD_COUNCIL': DataSourceSpec(
        source_id='WORLD_GOLD_COUNCIL',
        provider='World Gold Council (Gold Demand Trends / ETF Flows / Central Bank Stats)',
        domain_coverage=('GOLD_ETF_FLOWS', 'CENTRAL_BANK_GOLD_DEMAND', 'PHYSICAL_GOLD_SUPPLY_DEMAND'),
        access_method='Portal registration / downloadable spreadsheets (no free unauthenticated open PIT API)',
        license_and_terms='Proprietary WGC terms; registration required, commercial redistribution restricted',
        update_frequency='Monthly (ETF flows) / Quarterly (Gold Demand Trends)',
        historical_coverage='2000s/2010–present',
        revision_mechanism='Quarterly restatements of supply/demand estimates',
        pit_support_grade='MANUAL_LICENSED_ARCHIVE_REQUIRED',
        network_authorized=False,
        network_block_reason='NO_OPEN_PUBLIC_API_AND_NETWORK_NOT_AUTHORIZED',
    ),
    'SEC_EDGAR': DataSourceSpec(
        source_id='SEC_EDGAR',
        provider='U.S. Securities and Exchange Commission (EDGAR 10-K / 10-Q / XBRL CompanyFacts)',
        domain_coverage=('AI_HYPERSCALER_CAPEX', 'AI_FREE_CASH_FLOW', 'AI_OPERATING_INCOME_ROIC', 'DEBT_FINANCING', 'RELATED_PARTY_DISCLOSURES'),
        access_method='Official data.sec.gov JSON/XBRL API (requires compliant User-Agent header, <=10 req/s)',
        license_and_terms='US Federal Government public filings',
        update_frequency='Quarterly (10-Q) / Annual (10-K) / Event-driven (8-K)',
        historical_coverage='2009–present in structured XBRL; 1994–present in raw filings',
        revision_mechanism='Every XBRL fact carries exact `filed` acceptance timestamp (strict PIT: NEVER use period `end` date as `available_at`!)',
        pit_support_grade='STRICT_FILING_TIMESTAMP_PIT',
        network_authorized=False,
        network_block_reason='EXTERNAL_MACRO_NETWORK_NOT_AUTHORIZED_IN_CURRENT_STAGE',
    ),
    'EIA': DataSourceSpec(
        source_id='EIA',
        provider='U.S. Energy Information Administration (Petroleum / Natural Gas / Power)',
        domain_coverage=('WTI_BRENT_CRUDE', 'ENERGY_INVENTORIES', 'DATA_CENTER_POWER_DEMAND'),
        access_method='EIA Open Data API v2 (free API key required)',
        license_and_terms='US Federal Government public domain',
        update_frequency='Daily / Weekly / Monthly',
        historical_coverage='1980s–present',
        revision_mechanism='Weekly estimates revised in subsequent monthly petroleum supply reports',
        pit_support_grade='RELEASE_SCHEDULE_TIMESTAMPED',
        network_authorized=False,
        network_block_reason='EXTERNAL_MACRO_NETWORK_NOT_AUTHORIZED_IN_CURRENT_STAGE',
        reuses_existing_module='development.collectors.macro_collector',
    ),
    'GDELT': DataSourceSpec(
        source_id='GDELT',
        provider='Global Database of Events, Language, and Tone (GDELT 2.0)',
        domain_coverage=('GLOBAL_NEWS_CONFLICT_INTENSITY', 'SANCTIONS_TRADE_TONE', 'GEOPOLITICAL_EVENT_STREAMS'),
        access_method='Public 15-minute CSV/BigQuery dumps (unauthenticated bulk)',
        license_and_terms='Open for research/non-commercial with attribution; noisy automated NLP extraction',
        update_frequency='Every 15 minutes',
        historical_coverage='1979–present (GDELT 2.0 from 2015–present)',
        revision_mechanism='Append-only 15-min slices; HIGH FALSE-POSITIVE NOISE -> cannot certify ceasefire/peace alone!',
        pit_support_grade='REALTIME_APPEND_ONLY_HIGH_NOISE',
        network_authorized=False,
        network_block_reason='EXTERNAL_MACRO_NETWORK_NOT_AUTHORIZED_IN_CURRENT_STAGE',
    ),
    'ACLED': DataSourceSpec(
        source_id='ACLED',
        provider='Armed Conflict Location & Event Data Project (ACLED)',
        domain_coverage=('ARMED_CONFLICT_EVENTS', 'CEASEFIRE_VIOLATIONS', 'BATTLE_FATALITIES'),
        access_method='ACLED API (requires registered account + API key)',
        license_and_terms='Restricted license (non-commercial/academic vs paid commercial tier)',
        update_frequency='Weekly (typically 1-week publication lag)',
        historical_coverage='1997–present (varies by region; Ukraine 2018–present)',
        revision_mechanism='Retrospective verification updates as conflict reports are audited',
        pit_support_grade='HUMAN_CURATED_WITH_LAGGED_REVISIONS',
        network_authorized=False,
        network_block_reason='API_KEY_AND_LICENSE_AND_NETWORK_NOT_AUTHORIZED',
    ),
    'UCDP': DataSourceSpec(
        source_id='UCDP',
        provider='Uppsala Conflict Data Program (UCDP GED / Peace Agreements)',
        domain_coverage=('STATE_BASED_CONFLICT', 'FORMAL_PEACE_AGREEMENTS', 'CONFLICT_TERMINATION'),
        access_method='UCDP public REST API & annual datasets',
        license_and_terms='Academic/open citation license (CC-BY style with attribution)',
        update_frequency='Monthly candidate events + Annual finalized release',
        historical_coverage='1946–present (GED 1989–present)',
        revision_mechanism='Candidate monthly releases reconciled into annual finalized dataset',
        pit_support_grade='CANDIDATE_VS_FINALIZED_VINTAGE_DISTINCTION',
        network_authorized=False,
        network_block_reason='EXTERNAL_MACRO_NETWORK_NOT_AUTHORIZED_IN_CURRENT_STAGE',
    ),
    'OKX_AUTHORIZED_CRYPTO': DataSourceSpec(
        source_id='OKX_AUTHORIZED_CRYPTO',
        provider='OKX Public REST v5 (Authorized Local Sealed Bus V5 Captures Only)',
        domain_coverage=('BTC_USDT_SWAP', 'ETH_USDT_SWAP', 'OPEN_INTEREST', 'FUNDING_RATE', 'HALVING_CONTEXT'),
        access_method='Read-only local SQLite Bus V5 captures produced by authorized `START_UNIFIED_SUSTAINED.ps1` runs',
        license_and_terms='OKX public market data under local bounded grant (<=12,500 GET/24h)',
        update_frequency='Real-time fast track (75s) + 1H/4H/1D closed bars',
        historical_coverage='Local sealed captures + bounded 152-bar historical warmup',
        revision_mechanism='Append-only revisions with Bus V5 `causal_time_records` and `effective_available_at`',
        pit_support_grade='CAUSAL_LOCAL_RECEIPT_BOUNDED_SKEW',
        network_authorized=True,  # ONLY via existing authorized collector & read-only local SQLite!
        network_block_reason=None,
        reuses_existing_module='development.collectors.rest_trial',
    ),
})


@dataclass(frozen=True)
class PITObservation:
    """Strictly governed Point-in-Time observation record (R1 P1-02 hardened)."""
    series_id: str
    value: float
    observation_time: str
    publication_time: str
    available_at: str
    vintage: str
    ingested_at: str
    source_id: str
    quality_status: str
    data_origin: str
    unit: str = ''
    notes: str = ''
    provenance_receipt_sha256: str | None = None
    release_archive_ref: str | None = None

    def __post_init__(self) -> None:
        if not self.series_id or not isinstance(self.series_id, str):
            raise ValueError('SERIES_ID_REQUIRED')
        if isinstance(self.value, bool) or not math.isfinite(float(self.value)):
            raise ValueError('FINITE_NUMERIC_VALUE_REQUIRED')
        if self.source_id not in DATA_SOURCE_CATALOG:
            raise ValueError(f'UNREGISTERED_DATA_SOURCE:{self.source_id}')
        if self.quality_status not in VALID_QUALITY_STATUSES:
            raise ValueError(f'INVALID_QUALITY_STATUS:{self.quality_status}')
        if self.data_origin not in VALID_DATA_ORIGINS:
            raise ValueError(f'INVALID_DATA_ORIGIN:{self.data_origin}')
        if not self.vintage or not isinstance(self.vintage, str) or not self.vintage.strip():
            raise ValueError('VINTAGE_ID_REQUIRED')

        # Canonical UTC timestamp normalization (blocks same-instant string-format duplicates/bypasses!)
        obs_dt = parse_utc(self.observation_time)
        pub_dt = parse_utc(self.publication_time)
        avl_dt = parse_utc(self.available_at)
        ing_dt = parse_utc(self.ingested_at)
        object.__setattr__(self, 'observation_time', iso_utc(obs_dt))
        object.__setattr__(self, 'publication_time', iso_utc(pub_dt))
        object.__setattr__(self, 'available_at', iso_utc(avl_dt))
        object.__setattr__(self, 'ingested_at', iso_utc(ing_dt))

        # Fundamental causal PIT ordering invariants:
        if pub_dt < obs_dt:
            raise ValueError('PIT_VIOLATION_PUBLISHED_BEFORE_OBSERVATION')
        if avl_dt < pub_dt:
            raise ValueError('PIT_VIOLATION_AVAILABLE_BEFORE_PUBLICATION')
        if ing_dt < pub_dt:
            raise ValueError('PIT_VIOLATION_INGESTED_BEFORE_PUBLICATION')

        # P1-02 #4: Self-filled timestamps/vintage strings CANNOT self-certify VERIFIED_PIT_VINTAGE!
        if self.quality_status == 'VERIFIED_PIT_VINTAGE':
            if self.data_origin == 'SYNTHETIC_TEST_ONLY':
                raise ValueError('SYNTHETIC_CANNOT_CLAIM_VERIFIED_PIT_VINTAGE')
            if not is_hex64(self.provenance_receipt_sha256) or not (
                isinstance(self.release_archive_ref, str) and bool(self.release_archive_ref.strip())
            ):
                raise ValueError('VERIFIED_PIT_REQUIRES_PROVENANCE_RECEIPT_AND_ARCHIVE_REF')
        if self.provenance_receipt_sha256 is not None and not is_hex64(self.provenance_receipt_sha256):
            raise ValueError('INVALID_PROVENANCE_RECEIPT_SHA256')

    @property
    def has_verified_historical_provenance(self) -> bool:
        return bool(
            self.data_origin != 'SYNTHETIC_TEST_ONLY'
            and is_hex64(self.provenance_receipt_sha256)
            and isinstance(self.release_archive_ref, str)
            and bool(self.release_archive_ref.strip())
        )


class PITStore:
    """Strictly isolated REAL-DATA Point-in-Time vintage store (R1 P1-02 hardened).

    - Hard-rejects `SYNTHETIC_TEST_ONLY` records (use `SyntheticPITStore` for synthetic tests).
    - Separates `MARKET_INFORMATION_REPLAY` (requires verified historical provenance) from
      `SYSTEM_RECEIPT_REPLAY` (strictly requires `ingested_at <= cutoff`, blocking fake backfill).
    - Enforces canonical UTC timestamps, per-series unit consistency, idempotent deduplication,
      conflict detection/quarantine, and default exclusion of unverified/degraded records.
    """

    namespace: str = 'REAL_DATA_STORE'

    def __init__(self, *, on_conflict: str = 'RAISE') -> None:
        if on_conflict not in ('RAISE', 'QUARANTINE'):
            raise ValueError(f'INVALID_ON_CONFLICT_POLICY:{on_conflict}')
        self._on_conflict = on_conflict
        self._records: list[PITObservation] = []
        self._series_units: dict[str, str] = {}
        self._seen_keys: dict[tuple[str, str, str], PITObservation] = {}
        self._conflicted_obs_keys: set[tuple[str, str]] = set()
        self.duplicate_ignored_count: int = 0
        self.conflict_quarantined_count: int = 0

    def _check_namespace_origin(self, obs: PITObservation) -> None:
        if obs.data_origin == 'SYNTHETIC_TEST_ONLY':
            raise ValueError('SYNTHETIC_DATA_FORBIDDEN_IN_REAL_PIT_STORE')

    def add(self, obs: PITObservation) -> None:
        self._check_namespace_origin(obs)
        # Unit consistency check per series_id
        prev_unit = self._series_units.get(obs.series_id)
        if prev_unit is None:
            self._series_units[obs.series_id] = obs.unit
        elif prev_unit != obs.unit:
            raise ValueError(f'UNIT_MISMATCH_FOR_SERIES:{obs.series_id}:{prev_unit}!={obs.unit}')

        key = (obs.series_id, obs.observation_time, obs.vintage)
        existing = self._seen_keys.get(key)
        if existing is not None:
            if (
                existing.value == obs.value
                and existing.publication_time == obs.publication_time
                and existing.available_at == obs.available_at
                and existing.ingested_at == obs.ingested_at
                and existing.source_id == obs.source_id
            ):
                self.duplicate_ignored_count += 1
                return
            if self._on_conflict == 'RAISE':
                raise ValueError(f'CONFLICTING_PIT_OBSERVATION:{obs.series_id}:{obs.observation_time}:{obs.vintage}')
            self._conflicted_obs_keys.add((obs.series_id, obs.observation_time))
            self.conflict_quarantined_count += 1
            return

        # Also check conflicting values at identical (series_id, observation_time, available_at) across vintages
        for prev in self._records:
            if (
                prev.series_id == obs.series_id
                and prev.observation_time == obs.observation_time
                and prev.available_at == obs.available_at
                and prev.value != obs.value
            ):
                if self._on_conflict == 'RAISE':
                    raise ValueError(
                        f'CONFLICTING_SAME_TIMESTAMP_VINTAGES:{obs.series_id}:{obs.observation_time}:{obs.available_at}'
                    )
                self._conflicted_obs_keys.add((obs.series_id, obs.observation_time))
                self.conflict_quarantined_count += 1
                return

        self._seen_keys[key] = obs
        self._records.append(obs)

    def add_many(self, items: list[PITObservation]) -> None:
        for item in items:
            self.add(item)

    def query_as_of_with_audit(
        self,
        series_id: str,
        as_of_utc: str,
        *,
        replay_mode: str = 'SYSTEM_RECEIPT_REPLAY',
        require_verified_pit: bool = True,
        exclude_unverified_and_degraded: bool = True,
        allow_synthetic: bool = False,
    ) -> dict[str, Any]:
        """Return PIT-visible observations plus full exclusion/coverage audit."""
        if replay_mode not in VALID_REPLAY_MODES:
            raise ValueError(f'INVALID_REPLAY_MODE:{replay_mode}')
        cutoff = parse_utc(as_of_utc)
        by_obs_time: dict[str, PITObservation] = {}
        excluded = {
            'future_publication_or_available': 0,
            'post_cutoff_system_receipt': 0,
            'unverified_market_provenance': 0,
            'degraded_or_unverified_quality': 0,
            'conflicted_quarantined': 0,
            'synthetic_blocked': 0,
        }
        total_series_records = 0

        for rec in self._records:
            if rec.series_id != series_id:
                continue
            total_series_records += 1
            if rec.data_origin == 'SYNTHETIC_TEST_ONLY' and not allow_synthetic:
                excluded['synthetic_blocked'] += 1
                continue
            if (rec.series_id, rec.observation_time) in self._conflicted_obs_keys:
                excluded['conflicted_quarantined'] += 1
                continue

            pub_dt = parse_utc(rec.publication_time)
            avl_dt = parse_utc(rec.available_at)
            ing_dt = parse_utc(rec.ingested_at)

            if pub_dt > cutoff or avl_dt > cutoff:
                excluded['future_publication_or_available'] += 1
                continue

            if replay_mode == 'SYSTEM_RECEIPT_REPLAY':
                if ing_dt > cutoff:
                    excluded['post_cutoff_system_receipt'] += 1
                    continue
            elif replay_mode == 'MARKET_INFORMATION_REPLAY':
                if require_verified_pit and not rec.has_verified_historical_provenance:
                    excluded['unverified_market_provenance'] += 1
                    continue

            if exclude_unverified_and_degraded:
                if rec.quality_status in EXCLUDED_FROM_FORMAL_RESEARCH_QUALITIES:
                    if not (allow_synthetic and rec.quality_status == 'SYNTHETIC_TEST_FIXTURE'):
                        excluded['degraded_or_unverified_quality'] += 1
                        continue
                if require_verified_pit and rec.quality_status == 'PROVISIONAL_UNREVISED' and not rec.has_verified_historical_provenance:
                    excluded['degraded_or_unverified_quality'] += 1
                    continue

            prev = by_obs_time.get(rec.observation_time)
            if prev is None:
                by_obs_time[rec.observation_time] = rec
            else:
                if (parse_utc(rec.available_at), parse_utc(rec.ingested_at), rec.vintage) >= (
                    parse_utc(prev.available_at), parse_utc(prev.ingested_at), prev.vintage
                ):
                    by_obs_time[rec.observation_time] = rec

        visible = [by_obs_time[k] for k in sorted(by_obs_time.keys(), key=parse_utc)]
        coverage = round(len(visible) / total_series_records, 6) if total_series_records > 0 else 0.0
        return dict(
            series_id=series_id,
            store_namespace=self.namespace,
            replay_mode=replay_mode,
            as_of_utc=iso_utc(cutoff),
            unit=self._series_units.get(series_id, ''),
            total_series_records=total_series_records,
            visible_count=len(visible),
            coverage_ratio=coverage,
            excluded_counts=excluded,
            observations=visible,
        )

    def query_as_of(
        self,
        series_id: str,
        as_of_utc: str,
        *,
        replay_mode: str = 'SYSTEM_RECEIPT_REPLAY',
        require_verified_pit: bool = True,
        exclude_unverified_and_degraded: bool = True,
        allow_synthetic: bool = False,
    ) -> list[PITObservation]:
        """Return strictly PIT-visible observations as of `as_of_utc`."""
        return self.query_as_of_with_audit(
            series_id,
            as_of_utc,
            replay_mode=replay_mode,
            require_verified_pit=require_verified_pit,
            exclude_unverified_and_degraded=exclude_unverified_and_degraded,
            allow_synthetic=allow_synthetic,
        )['observations']

    def latest_as_of(
        self,
        series_id: str,
        as_of_utc: str,
        *,
        replay_mode: str = 'SYSTEM_RECEIPT_REPLAY',
        require_verified_pit: bool = True,
        exclude_unverified_and_degraded: bool = True,
        allow_synthetic: bool = False,
    ) -> PITObservation | None:
        rows = self.query_as_of(
            series_id,
            as_of_utc,
            replay_mode=replay_mode,
            require_verified_pit=require_verified_pit,
            exclude_unverified_and_degraded=exclude_unverified_and_degraded,
            allow_synthetic=allow_synthetic,
        )
        return rows[-1] if rows else None

    def data_origin_summary(
        self,
        as_of_utc: str,
        *,
        replay_mode: str = 'SYSTEM_RECEIPT_REPLAY',
        allow_synthetic: bool = False,
    ) -> dict[str, Any]:
        cutoff = parse_utc(as_of_utc)
        real_series: set[str] = set()
        syn_series: set[str] = set()
        for rec in self._records:
            if parse_utc(rec.available_at) > cutoff or parse_utc(rec.publication_time) > cutoff:
                continue
            if replay_mode == 'SYSTEM_RECEIPT_REPLAY' and parse_utc(rec.ingested_at) > cutoff:
                continue
            if rec.data_origin == 'SYNTHETIC_TEST_ONLY':
                if allow_synthetic:
                    syn_series.add(rec.series_id)
            else:
                real_series.add(rec.series_id)
        return dict(
            store_namespace=self.namespace,
            replay_mode=replay_mode,
            real_series_count=len(real_series),
            real_series=sorted(real_series),
            synthetic_series_count=len(syn_series),
            synthetic_series=sorted(syn_series),
            synthetic_mixed_with_real=bool(real_series and syn_series),
            duplicate_ignored_count=self.duplicate_ignored_count,
            conflict_quarantined_count=self.conflict_quarantined_count,
            pit_valid_certified=0,
        )


class SyntheticPITStore(PITStore):
    """Strictly isolated SYNTHETIC-DATA store (P1-02 #7) — accepts ONLY `SYNTHETIC_TEST_ONLY`."""

    namespace: str = 'SYNTHETIC_TEST_STORE'

    def _check_namespace_origin(self, obs: PITObservation) -> None:
        if obs.data_origin != 'SYNTHETIC_TEST_ONLY':
            raise ValueError('REAL_DATA_FORBIDDEN_IN_SYNTHETIC_STORE')

    def query_as_of_with_audit(
        self,
        series_id: str,
        as_of_utc: str,
        *,
        replay_mode: str = 'SYSTEM_RECEIPT_REPLAY',
        require_verified_pit: bool = False,
        exclude_unverified_and_degraded: bool = True,
        allow_synthetic: bool = True,
    ) -> dict[str, Any]:
        return super().query_as_of_with_audit(
            series_id,
            as_of_utc,
            replay_mode=replay_mode,
            require_verified_pit=False,
            exclude_unverified_and_degraded=exclude_unverified_and_degraded,
            allow_synthetic=allow_synthetic,
        )


def request_live_external_fetch(source_id: str) -> None:
    """Explicit fail-closed guard: MCSRE is prohibited from making unauthorized live network calls."""
    if source_id not in DATA_SOURCE_CATALOG:
        raise PermissionError(f'MCSRE_EXTERNAL_NETWORK_UNAUTHORIZED:UNKNOWN_SOURCE:{source_id}')
    spec = DATA_SOURCE_CATALOG[source_id]
    if not spec.network_authorized:
        raise PermissionError(
            f'MCSRE_EXTERNAL_NETWORK_UNAUTHORIZED:{source_id}:{spec.network_block_reason}'
        )
    raise PermissionError(
        f'MCSRE_DIRECT_FETCH_FORBIDDEN:{source_id}:USE_EXISTING_AUTHORIZED_LOCAL_BUS_ONLY'
    )


# --- Supplemental Directive #7: Strict 5-Tier Epistemic Separation Guard ---
EPISTEMIC_LEVELS = (
    'THEORY',
    'OBSERVED_FACT',
    'STATISTICAL_CORRELATION',
    'CAUSAL_INFERENCE',
    'PREDICTIVE_CAPABILITY',
)

VALID_CAUSAL_IDENTIFICATION_DESIGNS = frozenset((
    'INSTRUMENTAL_VARIABLE',
    'DIFFERENCE_IN_DIFFERENCES',
    'REGRESSION_DISCONTINUITY',
    'NATURAL_EXPERIMENT',
    'HIGH_FREQUENCY_IDENTIFICATION',
))


TRUSTED_INDEPENDENT_AUDITORS = frozenset((
    'CHAT_INDEPENDENT_AUDITOR',
))


def compute_evidence_receipt_hashes(
    *,
    receipt_id: str,
    experiment_run_id: str,
    dataset_sha256: str,
    oos_report: Mapping[str, Any],
    issued_at_utc: str,
    expires_at_utc: str,
    independent_audit_status: str,
    independent_auditor_id: str,
) -> tuple[str, str]:
    """Compute canonical `(oos_report_sha256, receipt_sha256)` for verifiable research receipts."""
    oos_sha = canonical_sha256(oos_report)
    receipt_sha = canonical_sha256({
        'receipt_id': receipt_id,
        'experiment_run_id': experiment_run_id,
        'dataset_sha256': dataset_sha256,
        'oos_report_sha256': oos_sha,
        'issued_at_utc': iso_utc(parse_utc(issued_at_utc)),
        'expires_at_utc': iso_utc(parse_utc(expires_at_utc)),
        'independent_audit_status': independent_audit_status,
        'independent_auditor_id': independent_auditor_id,
    })
    return oos_sha, receipt_sha


@dataclass(frozen=True)
class ResearchEvidenceReceipt:
    """Verifiable, hash-bound research receipt required by P1-03 for CAUSAL_INFERENCE / PREDICTIVE_CAPABILITY."""
    receipt_id: str
    experiment_run_id: str
    dataset_sha256: str
    oos_report: Mapping[str, Any]
    oos_report_sha256: str
    issued_at_utc: str
    expires_at_utc: str
    independent_audit_status: str
    independent_auditor_id: str
    receipt_sha256: str

    def __post_init__(self) -> None:
        object.__setattr__(self, 'oos_report', _freeze_val(self.oos_report))
        if not self.receipt_id or not self.experiment_run_id:
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:RECEIPT_AND_RUN_ID_REQUIRED')
        if not is_hex64(self.dataset_sha256):
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:INVALID_DATASET_SHA256')
        iss = parse_utc(self.issued_at_utc)
        exp = parse_utc(self.expires_at_utc)
        if exp <= iss:
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:INVALID_RECEIPT_VALIDITY_WINDOW')
        object.__setattr__(self, 'issued_at_utc', iso_utc(iss))
        object.__setattr__(self, 'expires_at_utc', iso_utc(exp))

        expected_oos_sha, expected_receipt_sha = compute_evidence_receipt_hashes(
            receipt_id=self.receipt_id,
            experiment_run_id=self.experiment_run_id,
            dataset_sha256=self.dataset_sha256,
            oos_report=self.oos_report,
            issued_at_utc=self.issued_at_utc,
            expires_at_utc=self.expires_at_utc,
            independent_audit_status=self.independent_audit_status,
            independent_auditor_id=self.independent_auditor_id,
        )
        if self.oos_report_sha256 != expected_oos_sha:
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:OOS_REPORT_SHA256_MISMATCH')
        if self.receipt_sha256 != expected_receipt_sha:
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:RECEIPT_SHA256_MISMATCH')


@dataclass(frozen=True)
class EpistemicClaim:
    """Typed scientific claim enforcing P1-03 evidence-backed boundaries (ZERO caller boolean trust!)."""
    claim_id: str
    statement: str
    epistemic_level: str
    data_origin: str
    supporting_source_ids: tuple[str, ...] = ()
    identification_design: str | None = None
    evidence_receipt: ResearchEvidenceReceipt | None = None
    as_of_utc: str | None = None
    notes: str = ''

    def __post_init__(self) -> None:
        if self.epistemic_level not in EPISTEMIC_LEVELS:
            raise ValueError(f'INVALID_EPISTEMIC_LEVEL:{self.epistemic_level}')
        if self.data_origin not in VALID_DATA_ORIGINS and self.data_origin != 'LITERATURE_AND_THEORY_ONLY':
            raise ValueError(f'INVALID_CLAIM_DATA_ORIGIN:{self.data_origin}')

        # Validate supporting_source_ids against registered DATA_SOURCE_CATALOG (blocks empty/forged sources!)
        for sid in self.supporting_source_ids:
            if sid not in DATA_SOURCE_CATALOG:
                raise ValueError(f'EPISTEMIC_UPGRADE_FORBIDDEN:FORGED_OR_UNREGISTERED_SOURCE:{sid}')
        if self.epistemic_level != 'THEORY' and len(self.supporting_source_ids) == 0:
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:SUPPORTING_SOURCES_REQUIRED')

        if self.epistemic_level == 'OBSERVED_FACT' and self.data_origin in ('SYNTHETIC_TEST_ONLY', 'LITERATURE_AND_THEORY_ONLY'):
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:SYNTHETIC_OR_THEORY_CANNOT_BE_OBSERVED_FACT')

        if self.epistemic_level in ('CAUSAL_INFERENCE', 'PREDICTIVE_CAPABILITY'):
            if self.data_origin in ('SYNTHETIC_TEST_ONLY', 'LITERATURE_AND_THEORY_ONLY'):
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:REAL_DATA_REQUIRED')
            if not isinstance(self.evidence_receipt, ResearchEvidenceReceipt):
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:VERIFIABLE_EVIDENCE_RECEIPT_REQUIRED')
            if not self.as_of_utc:
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:AS_OF_UTC_REQUIRED_FOR_RECEIPT_EXPIRY_CHECK')
            now_dt = parse_utc(self.as_of_utc)
            iss_dt = parse_utc(self.evidence_receipt.issued_at_utc)
            exp_dt = parse_utc(self.evidence_receipt.expires_at_utc)
            if now_dt < iss_dt or now_dt > exp_dt:
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:EVIDENCE_RECEIPT_EXPIRED_OR_NOT_YET_VALID')

            # Re-verify receipt hash integrity on admission
            oos_sha, rec_sha = compute_evidence_receipt_hashes(
                receipt_id=self.evidence_receipt.receipt_id,
                experiment_run_id=self.evidence_receipt.experiment_run_id,
                dataset_sha256=self.evidence_receipt.dataset_sha256,
                oos_report=self.evidence_receipt.oos_report,
                issued_at_utc=self.evidence_receipt.issued_at_utc,
                expires_at_utc=self.evidence_receipt.expires_at_utc,
                independent_audit_status=self.evidence_receipt.independent_audit_status,
                independent_auditor_id=self.evidence_receipt.independent_auditor_id,
            )
            if oos_sha != self.evidence_receipt.oos_report_sha256 or rec_sha != self.evidence_receipt.receipt_sha256:
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:EVIDENCE_RECEIPT_HASH_TAMPERED')
            if self.evidence_receipt.independent_audit_status != 'APPROVED_BY_INDEPENDENT_AUDIT':
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:INDEPENDENT_AUDIT_APPROVAL_REQUIRED')
            if self.evidence_receipt.independent_auditor_id not in TRUSTED_INDEPENDENT_AUDITORS:
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:UNTRUSTED_INDEPENDENT_AUDITOR')

            rep = self.evidence_receipt.oos_report
            if rep.get('data_origin') in (None, 'SYNTHETIC_TEST_ONLY', 'LITERATURE_AND_THEORY_ONLY'):
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:RECEIPT_REPORT_IS_SYNTHETIC_OR_MISSING_ORIGIN')

            if self.epistemic_level == 'CAUSAL_INFERENCE':
                if self.identification_design not in VALID_CAUSAL_IDENTIFICATION_DESIGNS:
                    raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:CAUSAL_INFERENCE_REQUIRES_VALID_IDENTIFICATION_DESIGN')
                if rep.get('identification_design') != self.identification_design:
                    raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:RECEIPT_IDENTIFICATION_DESIGN_MISMATCH')
            elif self.epistemic_level == 'PREDICTIVE_CAPABILITY':
                if int(rep.get('oos_count', 0)) < 30:
                    raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:INSUFFICIENT_OOS_COUNT_IN_RECEIPT')
                if float(rep.get('mse_skill_vs_m0', 0.0)) <= 0.0:
                    raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:NO_POSITIVE_OOS_SKILL_IN_RECEIPT')
                mtc = rep.get('multiple_testing') or {}
                if not (isinstance(mtc, Mapping) and mtc.get('bh_fdr_pass') is True):
                    raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:MULTIPLE_TESTING_NOT_PASSED_IN_RECEIPT')


# --- Supplemental Directive #8: Anti-Two-Sided-Filter / Causal One-Sided Filtering Guard ---
FORBIDDEN_TWO_SIDED_FILTERS = frozenset((
    'HP_TWO_SIDED',
    'BANDPASS_BK_CENTERED',
    'BANDPASS_CF_FULL_SAMPLE',
    'CENTERED_MOVING_AVERAGE',
    'FULL_SAMPLE_ZSCORE',
    'FULL_SAMPLE_PCA',
))

APPROVED_CAUSAL_ONE_SIDED_FILTERS = frozenset((
    'ONE_SIDED_TRAILING_MA',
    'ONE_SIDED_EXPANDING_ZSCORE',
    'ONE_SIDED_CAUSAL_EMA',
    'ONE_SIDED_HAMILTON_TRAILING_REGRESSION',
))


def assert_causal_filter_method(method: str) -> None:
    """Hard-block any two-sided or full-sample filter that leaks future data backwards."""
    norm = str(method or '').strip().upper()
    if norm in FORBIDDEN_TWO_SIDED_FILTERS:
        raise ValueError(f'TWO_SIDED_FILTER_LEAKAGE_FORBIDDEN:{norm}')
    if norm not in APPROVED_CAUSAL_ONE_SIDED_FILTERS:
        raise ValueError(f'UNAPPROVED_FILTER_METHOD:{norm}')


def causal_one_sided_detrend(
    values: list[float],
    window: int = 12,
    *,
    method: str = 'ONE_SIDED_TRAILING_MA',
) -> list[float | None]:
    """Strictly causal one-sided cycle extraction using ONLY indices <= t (zero lookahead)."""
    assert_causal_filter_method(method)
    if window < 2:
        raise ValueError('CAUSAL_WINDOW_AT_LEAST_2')
    n = len(values)
    out: list[float | None] = [None] * n
    if method == 'ONE_SIDED_TRAILING_MA':
        for t in range(window - 1, n):
            seg = values[t - window + 1 : t + 1]
            out[t] = round(values[t] - (sum(seg) / window), 8)
    elif method == 'ONE_SIDED_EXPANDING_ZSCORE':
        for t in range(window - 1, n):
            seg = values[: t + 1]
            mu = sum(seg) / len(seg)
            var = sum((x - mu) ** 2 for x in seg) / max(len(seg) - 1, 1)
            sd = math.sqrt(var)
            out[t] = round((values[t] - mu) / sd, 8) if sd > 1e-12 else 0.0
    elif method == 'ONE_SIDED_CAUSAL_EMA':
        alpha = 2.0 / (window + 1.0)
        ema = values[0] if n > 0 else 0.0
        for t in range(n):
            ema = values[t] if t == 0 else (alpha * values[t] + (1.0 - alpha) * ema)
            if t >= window - 1:
                out[t] = round(values[t] - ema, 8)
    elif method == 'ONE_SIDED_HAMILTON_TRAILING_REGRESSION':
        # Hamilton (2018) strictly causal projection: regress y_t on [1, y_{t-h}, y_{t-h-1}] using ONLY data <= t
        h = max(2, window // 2)
        min_obs = h + 6
        for t in range(min_obs, n):
            # Fit OLS on historical pairs (s <= t) where target is y_s and features are [1, y_{s-h}, y_{s-h-1}]
            xs = [[1.0, values[s - h], values[s - h - 1]] for s in range(h + 1, t + 1)]
            ys = [values[s] for s in range(h + 1, t + 1)]
            # 3x3 normal equations with tiny ridge 1e-8 for stability
            xtx = [[sum(xs[i][r] * xs[i][c] for i in range(len(xs))) + (1e-8 if r == c else 0.0) for c in range(3)] for r in range(3)]
            xty = [sum(xs[i][r] * ys[i] for i in range(len(xs))) for r in range(3)]
            # Gaussian elimination
            aug = [xtx[r] + [xty[r]] for r in range(3)]
            for col in range(3):
                piv = max(range(col, 3), key=lambda r: abs(aug[r][col]))
                aug[col], aug[piv] = aug[piv], aug[col]
                d = aug[col][col]
                if abs(d) < 1e-12:
                    continue
                for j in range(col, 4):
                    aug[col][j] /= d
                for r in range(3):
                    if r != col:
                        f = aug[r][col]
                        for j in range(col, 4):
                            aug[r][j] -= f * aug[col][j]
            beta = [aug[r][3] for r in range(3)]
            pred = beta[0] + beta[1] * values[t - h] + beta[2] * values[t - h - 1]
            out[t] = round(values[t] - pred, 8)
    return out


def audit_future_perturbation_invariance(
    filter_fn: Any,
    series: list[float],
    shock_index: int,
    shock_delta: float = 100.0,
    tol: float = 1e-12,
) -> dict[str, Any]:
    """Mathematical causality audit: perturbing x[t >= shock_index] MUST NOT change output[t < shock_index]."""
    if shock_index <= 0 or shock_index >= len(series):
        raise ValueError('SHOCK_INDEX_OUT_OF_RANGE')
    base = list(filter_fn(list(series)))
    perturbed = list(series)
    for i in range(shock_index, len(perturbed)):
        perturbed[i] = perturbed[i] + shock_delta
    after = list(filter_fn(perturbed))
    leaked_indices: list[int] = []
    max_diff = 0.0
    for i in range(shock_index):
        a, b = base[i], after[i]
        if (a is None) != (b is None):
            leaked_indices.append(i)
            max_diff = float('inf')
        elif a is not None and b is not None:
            diff = abs(float(a) - float(b))
            if diff > max_diff:
                max_diff = diff
            if diff > tol:
                leaked_indices.append(i)
    return dict(
        causal_invariant=(len(leaked_indices) == 0),
        shock_index=shock_index,
        leaked_pre_shock_indices=leaked_indices,
        max_pre_shock_abs_diff=(None if math.isinf(max_diff) else round(max_diff, 12)),
        verdict='CAUSAL_ONE_SIDED_VERIFIED' if not leaked_indices else 'FUTURE_LEAKAGE_DETECTED_TWO_SIDED_FILTER',
    )


def export_source_catalog_report() -> dict[str, Any]:
    return dict(
        schema=SCHEMA_VERSION,
        source_count=len(DATA_SOURCE_CATALOG),
        sources={k: asdict(v) for k, v in DATA_SOURCE_CATALOG.items()},
        epistemic_levels=list(EPISTEMIC_LEVELS),
        forbidden_two_sided_filters=sorted(FORBIDDEN_TWO_SIDED_FILTERS),
        approved_causal_filters=sorted(APPROVED_CAUSAL_ONE_SIDED_FILTERS),
        **MCSRE_SAFETY_GATES,
    )
