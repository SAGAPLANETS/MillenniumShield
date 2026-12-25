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
from pathlib import Path
import re
from types import MappingProxyType
from typing import Any, Mapping

from ..bus import schema as bus_schema
from ..collectors import release_binding
from . import MCSRE_SAFETY_GATES

SCHEMA_VERSION = 'MCSRE_DATA_GOVERNANCE_V4_R3'
_HEX64_RE = re.compile(r'^[0-9a-f]{64}$')
_HEX128_RE = re.compile(r'^[0-9a-f]{128}$')

# R2 Fail-Closed Trust Anchors:
# Intentionally EMPTY — research executors MUST NEVER self-generate keys or self-approve!
TRUSTED_PIT_ARCHIVE_PUBKEYS: Mapping[str, str] = MappingProxyType({})
TRUSTED_INDEPENDENT_AUDIT_PUBKEYS: Mapping[str, str] = MappingProxyType({})
PIT_ARCHIVE_AUTHORITY_STATUS = 'FAIL_CLOSED_NO_EXTERNAL_PIT_ARCHIVE_AUTHORITY_INSTALLED'
INDEPENDENT_AUDIT_INFRASTRUCTURE_STATUS = 'FAIL_CLOSED_NO_EXTERNAL_AUDITOR_PUBKEY_INSTALLED'

VALID_REAL_DATA_ORIGINS = frozenset((
    'REAL_OBSERVED_LOCAL_SEALED',
    'REAL_IMPORTED_OFFLINE_ARCHIVE',
))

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


def is_hex128(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX128_RE.match(value))


def _require_finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f'EPISTEMIC_UPGRADE_FORBIDDEN:NON_FINITE_NUMERIC:{label}')
    return float(value)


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

        # P1-02-R2: Self-filled 64-hex strings or non-existent archive refs NEVER confer verified status!
        if self.quality_status == 'VERIFIED_PIT_VINTAGE' and self.data_origin == 'SYNTHETIC_TEST_ONLY':
            raise ValueError('SYNTHETIC_CANNOT_CLAIM_VERIFIED_PIT_VINTAGE')
        if self.provenance_receipt_sha256 is not None and not is_hex64(self.provenance_receipt_sha256):
            raise ValueError('INVALID_PROVENANCE_RECEIPT_SHA256')

    @property
    def has_verified_historical_provenance(self) -> bool:
        """Always False on raw unverified observation objects; provenance is granted ONLY by verified store importers."""
        return False


def _obs_provenance_binding_payload(obs: PITObservation, archive_sha256: str) -> bytes:
    return json.dumps({
        'schema': 'MCSRE_SIGNED_PIT_OBSERVATION_V1',
        'archive_sha256': archive_sha256,
        'source_id': obs.source_id,
        'series_id': obs.series_id,
        'unit': obs.unit,
        'observation_time': obs.observation_time,
        'publication_time': obs.publication_time,
        'available_at': obs.available_at,
        'vintage': obs.vintage,
        'value': obs.value,
    }, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')


class PITStore:
    """Strictly isolated REAL-DATA Point-in-Time vintage store (R2 P1-02-R2 hardened).

    - Hard-rejects `SYNTHETIC_TEST_ONLY` records (use `SyntheticPITStore` for synthetic tests).
    - Provenance is NEVER trusted from caller-filled `provenance_receipt_sha256`, `release_archive_ref`,
      `data_origin`, `quality_status`, or `ingested_at` strings alone!
    - Real `SYSTEM_RECEIPT_REPLAY` provenance requires `add_verified_from_local_bus(...)` verifying
      actual read-only Bus V5 SQLite `raw_payloads` (id, sha256, system_received_at).
    - Real `MARKET_INFORMATION_REPLAY` provenance requires `add_verified_from_signed_archive(...)`
      verifying an existing file on disk + its content SHA-256 + Ed25519 signature against
      `TRUSTED_PIT_ARCHIVE_PUBKEYS` (currently empty -> strictly FAIL-CLOSED!).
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
        self._verified_provenance: dict[tuple[str, str, str], Mapping[str, Any]] = {}
        self.duplicate_ignored_count: int = 0
        self.conflict_quarantined_count: int = 0

    def _check_namespace_origin(self, obs: PITObservation) -> None:
        if obs.data_origin == 'SYNTHETIC_TEST_ONLY':
            raise ValueError('SYNTHETIC_DATA_FORBIDDEN_IN_REAL_PIT_STORE')

    def add(self, obs: PITObservation) -> None:
        """Ingest an observation WITHOUT granting certified provenance (fails closed under require_verified_pit=True)."""
        self._check_namespace_origin(obs)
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

    def add_verified_from_local_bus(
        self,
        obs: PITObservation,
        *,
        bus_db_path: Path | str,
        raw_id: int,
        raw_sha256: str,
        record_key: str,
        revision: int,
        causal_qualified: bool = False,
    ) -> None:
        """Verify 1-to-1 binding against read-only local Bus V5 `market_bars` + `raw_payloads` + `causal_time_records` (R3 #1)."""
        self._check_namespace_origin(obs)
        dbp = Path(bus_db_path)
        if not dbp.is_file():
            raise ValueError(f'BUS_RECEIPT_PROVENANCE_FAILED:DB_NOT_FOUND:{dbp}')
        if not is_hex64(raw_sha256):
            raise ValueError('BUS_RECEIPT_PROVENANCE_FAILED:INVALID_RAW_SHA256')
        if not isinstance(record_key, str) or not record_key.strip():
            raise ValueError('BUS_RECEIPT_PROVENANCE_FAILED:RECORD_KEY_REQUIRED')
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise ValueError('BUS_RECEIPT_PROVENANCE_FAILED:INVALID_REVISION')

        with bus_schema.Bus(dbp).read() as rd:
            rows = rd.execute(
                """
                SELECT b.record_key, b.revision, b.raw_id, b.exchange, b.instrument, b.interval,
                       b.price_basis, b.close_at, b.close, b.closed, b.system_received_at AS bar_received_at,
                       r.sha256 AS raw_sha256, r.system_received_at AS raw_received_at,
                       c.qualification_status AS causal_qualification_status
                FROM market_bars AS b
                JOIN raw_payloads AS r ON r.id = b.raw_id
                LEFT JOIN causal_time_records AS c ON c.raw_id = b.raw_id AND c.record_key = b.record_key
                WHERE b.record_key = ? AND b.revision = ?
                """,
                (record_key, int(revision)),
            )
        if not rows:
            raise ValueError(f'BUS_RECEIPT_PROVENANCE_FAILED:BAR_ROW_NOT_FOUND:{record_key}:rev={revision}')
        row = rows[0]

        # 1. Raw payload binding
        if int(row['raw_id']) != int(raw_id) or str(row['raw_sha256']) != raw_sha256:
            raise ValueError('BUS_RECEIPT_PROVENANCE_FAILED:RAW_ID_OR_SHA256_MISMATCH')
        if int(row['closed']) != 1 or str(row['exchange']) != 'OKX':
            raise ValueError('BUS_RECEIPT_PROVENANCE_FAILED:UNCLOSED_OR_UNSUPPORTED_EXCHANGE_BAR')
        if obs.source_id != 'OKX_AUTHORIZED_CRYPTO':
            raise ValueError('BUS_RECEIPT_PROVENANCE_FAILED:SOURCE_ID_MISMATCH')

        # 2. Asset, series_id, vintage, and unit binding
        expected_series_id = f"{row['instrument']}_{row['interval']}_CLOSE"
        if obs.series_id != expected_series_id:
            raise ValueError(f'BUS_RECEIPT_PROVENANCE_FAILED:SERIES_ASSET_MISMATCH:{obs.series_id}!={expected_series_id}')
        expected_vintage = f"rev-{int(row['revision'])}"
        if obs.vintage != expected_vintage:
            raise ValueError(f'BUS_RECEIPT_PROVENANCE_FAILED:VINTAGE_MISMATCH:{obs.vintage}!={expected_vintage}')
        expected_unit = 'USDT' if '-USDT-' in str(row['instrument']) else ''
        if obs.unit != expected_unit:
            raise ValueError(f'BUS_RECEIPT_PROVENANCE_FAILED:UNIT_MISMATCH:{obs.unit}!={expected_unit}')

        # 3. Derived observation value binding (exact match to Bus bar close)
        if not math.isclose(float(obs.value), float(row['close']), rel_tol=0.0, abs_tol=1e-12):
            raise ValueError(f"BUS_RECEIPT_PROVENANCE_FAILED:VALUE_MISMATCH:{obs.value}!={row['close']}")

        # 4. Exact observation / publication / receipt timestamp binding
        bar_close_utc = iso_utc(parse_utc(str(row['close_at'])))
        raw_recv_utc = iso_utc(parse_utc(str(row['raw_received_at'])))
        bar_recv_utc = iso_utc(parse_utc(str(row['bar_received_at'])))
        if obs.observation_time != bar_close_utc or obs.publication_time != bar_close_utc:
            raise ValueError('BUS_RECEIPT_PROVENANCE_FAILED:OBSERVATION_OR_PUBLICATION_TIME_MISMATCH')
        if obs.ingested_at != raw_recv_utc or obs.available_at != bar_recv_utc or raw_recv_utc != bar_recv_utc:
            raise ValueError('BUS_RECEIPT_PROVENANCE_FAILED:RECEIPT_TIMESTAMP_MISMATCH')

        # 5. Exact data quality & causal qualification binding (forbids forging QUALIFIED on warmup/quarantined rows!)
        c_status = row['causal_qualification_status']
        if c_status is not None and str(c_status) != 'QUALIFIED':
            raise ValueError(f'BUS_RECEIPT_PROVENANCE_FAILED:QUARANTINED_BUS_ROW:{c_status}')
        actual_causal_qual = (c_status == 'QUALIFIED')
        if bool(causal_qualified) != actual_causal_qual:
            raise ValueError('BUS_RECEIPT_PROVENANCE_FAILED:CAUSAL_QUALIFIED_FLAG_MISMATCH')
        expected_quality = (
            'CAUSAL_QUALIFIED_LIVE_RECEIPT' if actual_causal_qual else 'WARMUP_BACKFILL_UNVERIFIED_CAUSAL'
        )
        if obs.quality_status != expected_quality:
            raise ValueError(f'BUS_RECEIPT_PROVENANCE_FAILED:QUALITY_STATUS_MISMATCH:{obs.quality_status}!={expected_quality}')

        self.add(obs)
        key = (obs.series_id, obs.observation_time, obs.vintage)
        self._verified_provenance[key] = MappingProxyType({
            'kind': 'VERIFIED_LOCAL_BUS_RECEIPT',
            'bus_db_path': str(dbp.resolve()),
            'record_key': record_key,
            'revision': int(revision),
            'raw_id': int(raw_id),
            'raw_sha256': raw_sha256,
            'instrument': str(row['instrument']),
            'interval': str(row['interval']),
            'causal_qualified': actual_causal_qual,
            'quality_status': expected_quality,
        })

    def add_verified_from_signed_archive(
        self,
        obs: PITObservation,
        *,
        archive_path: Path | str,
        expected_archive_sha256: str,
        signer_key_id: str,
        signature_hex: str,
    ) -> None:
        """Verify an actual on-disk historical archive + Ed25519 signature (FAIL-CLOSED when no trusted pubkey installed)."""
        self._check_namespace_origin(obs)
        ap = Path(archive_path)
        if not ap.is_file():
            raise ValueError(f'PIT_ARCHIVE_PROVENANCE_FAILED:ARCHIVE_FILE_NOT_FOUND:{ap}')
        actual_sha = sha256(ap.read_bytes()).hexdigest()
        if not is_hex64(expected_archive_sha256) or actual_sha != expected_archive_sha256:
            raise ValueError('PIT_ARCHIVE_PROVENANCE_FAILED:ARCHIVE_CONTENT_SHA256_MISMATCH')
        if signer_key_id not in TRUSTED_PIT_ARCHIVE_PUBKEYS:
            raise ValueError(f'PIT_ARCHIVE_PROVENANCE_FAILED:SIGNER_NOT_TRUSTED_FAIL_CLOSED:{signer_key_id}')
        if not is_hex128(signature_hex):
            raise ValueError('PIT_ARCHIVE_PROVENANCE_FAILED:INVALID_ED25519_SIGNATURE_HEX')
        pub = bytes.fromhex(TRUSTED_PIT_ARCHIVE_PUBKEYS[signer_key_id])
        msg = _obs_provenance_binding_payload(obs, actual_sha)
        if not release_binding.ed25519_verify(pub, msg, bytes.fromhex(signature_hex)):
            raise ValueError('PIT_ARCHIVE_PROVENANCE_FAILED:ED25519_SIGNATURE_INVALID')
        self.add(obs)
        key = (obs.series_id, obs.observation_time, obs.vintage)
        self._verified_provenance[key] = MappingProxyType({
            'kind': 'SIGNED_HISTORICAL_ARCHIVE',
            'archive_path': str(ap.resolve()),
            'archive_sha256': actual_sha,
            'signer_key_id': signer_key_id,
        })

    def is_observation_provenance_verified(self, obs: PITObservation, *, replay_mode: str) -> bool:
        key = (obs.series_id, obs.observation_time, obs.vintage)
        prov = self._verified_provenance.get(key)
        if prov is None:
            return False
        if replay_mode == 'MARKET_INFORMATION_REPLAY':
            return prov.get('kind') == 'SIGNED_HISTORICAL_ARCHIVE'
        if replay_mode == 'SYSTEM_RECEIPT_REPLAY':
            return prov.get('kind') in ('VERIFIED_LOCAL_BUS_RECEIPT', 'SIGNED_HISTORICAL_ARCHIVE')
        return False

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
        """Return PIT-visible observations plus full exclusion/coverage audit (R2 fail-closed provenance)."""
        if replay_mode not in VALID_REPLAY_MODES:
            raise ValueError(f'INVALID_REPLAY_MODE:{replay_mode}')
        cutoff = parse_utc(as_of_utc)
        by_obs_time: dict[str, PITObservation] = {}
        excluded = {
            'future_publication_or_available': 0,
            'post_cutoff_system_receipt': 0,
            'unverified_system_receipt': 0,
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
                if require_verified_pit and not self.is_observation_provenance_verified(rec, replay_mode=replay_mode):
                    excluded['unverified_system_receipt'] += 1
                    continue
            elif replay_mode == 'MARKET_INFORMATION_REPLAY':
                if require_verified_pit and not self.is_observation_provenance_verified(rec, replay_mode=replay_mode):
                    excluded['unverified_market_provenance'] += 1
                    continue

            if exclude_unverified_and_degraded:
                if rec.quality_status in EXCLUDED_FROM_FORMAL_RESEARCH_QUALITIES:
                    if not (allow_synthetic and rec.quality_status == 'SYNTHETIC_TEST_FIXTURE'):
                        excluded['degraded_or_unverified_quality'] += 1
                        continue
                if require_verified_pit and rec.quality_status == 'PROVISIONAL_UNREVISED' and not self.is_observation_provenance_verified(rec, replay_mode=replay_mode):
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


def compute_evidence_bundle_hashes(
    *,
    claim_id: str,
    experiment_run_id: str,
    dataset_sha256: str,
    model_id: str,
    model_version: str,
    forecast_horizon: str,
    applicable_scope: str,
    oos_report: Mapping[str, Any],
    causal_identification_evidence: Mapping[str, Any] | None = None,
) -> tuple[str, str]:
    """Compute canonical `(oos_report_sha256, bundle_sha256)` for researcher-produced evidence."""
    oos_sha = canonical_sha256(oos_report)
    bundle_sha = canonical_sha256({
        'claim_id': claim_id,
        'experiment_run_id': experiment_run_id,
        'dataset_sha256': dataset_sha256,
        'model_id': model_id,
        'model_version': model_version,
        'forecast_horizon': forecast_horizon,
        'applicable_scope': applicable_scope,
        'oos_report_sha256': oos_sha,
        'causal_identification_evidence_sha256': (
            canonical_sha256(causal_identification_evidence)
            if causal_identification_evidence is not None
            else None
        ),
    })
    return oos_sha, bundle_sha


def approval_signing_payload(approval: 'IndependentAuditApproval') -> bytes:
    """Canonical bytes signed by an external independent auditor's Ed25519 key (separate from research evidence)."""
    return json.dumps({
        'schema': 'MCSRE_INDEPENDENT_AUDIT_APPROVAL_V1',
        'approval_id': approval.approval_id,
        'auditor_key_id': approval.auditor_key_id,
        'bound_claim_id': approval.bound_claim_id,
        'bound_experiment_run_id': approval.bound_experiment_run_id,
        'bound_dataset_sha256': approval.bound_dataset_sha256,
        'bound_model_id': approval.bound_model_id,
        'bound_model_version': approval.bound_model_version,
        'bound_horizon': approval.bound_horizon,
        'bound_scope': approval.bound_scope,
        'approved_bundle_sha256': approval.approved_bundle_sha256,
        'issued_at_utc': approval.issued_at_utc,
        'expires_at_utc': approval.expires_at_utc,
        'approval_status': approval.approval_status,
    }, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')


@dataclass(frozen=True)
class ResearchEvidenceBundle:
    """Researcher-produced evidence payload (SEPARATE from independent audit authorization — P1-03-R2 #2)."""
    claim_id: str
    experiment_run_id: str
    dataset_sha256: str
    model_id: str
    model_version: str
    forecast_horizon: str
    applicable_scope: str
    oos_report: Mapping[str, Any]
    oos_report_sha256: str
    bundle_sha256: str
    causal_identification_evidence: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, 'oos_report', _freeze_val(self.oos_report))
        if self.causal_identification_evidence is not None:
            object.__setattr__(self, 'causal_identification_evidence', _freeze_val(self.causal_identification_evidence))
        for fname in ('claim_id', 'experiment_run_id', 'model_id', 'model_version', 'forecast_horizon', 'applicable_scope'):
            v = getattr(self, fname)
            if not isinstance(v, str) or not v.strip():
                raise ValueError(f'EPISTEMIC_UPGRADE_FORBIDDEN:MISSING_BUNDLE_FIELD:{fname}')
        if not is_hex64(self.dataset_sha256):
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:INVALID_DATASET_SHA256')
        exp_oos_sha, exp_bundle_sha = compute_evidence_bundle_hashes(
            claim_id=self.claim_id,
            experiment_run_id=self.experiment_run_id,
            dataset_sha256=self.dataset_sha256,
            model_id=self.model_id,
            model_version=self.model_version,
            forecast_horizon=self.forecast_horizon,
            applicable_scope=self.applicable_scope,
            oos_report=self.oos_report,
            causal_identification_evidence=self.causal_identification_evidence,
        )
        if self.oos_report_sha256 != exp_oos_sha:
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:OOS_REPORT_SHA256_MISMATCH')
        if self.bundle_sha256 != exp_bundle_sha:
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:BUNDLE_SHA256_MISMATCH')


@dataclass(frozen=True)
class IndependentAuditApproval:
    """External independent auditor Ed25519 sign-off bound strictly to one claim/dataset/model/horizon/scope."""
    approval_id: str
    auditor_key_id: str
    bound_claim_id: str
    bound_experiment_run_id: str
    bound_dataset_sha256: str
    bound_model_id: str
    bound_model_version: str
    bound_horizon: str
    bound_scope: str
    approved_bundle_sha256: str
    issued_at_utc: str
    expires_at_utc: str
    approval_status: str
    signature_hex: str

    def __post_init__(self) -> None:
        if not self.approval_id or not self.auditor_key_id:
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:APPROVAL_METADATA_REQUIRED')
        if not is_hex64(self.bound_dataset_sha256) or not is_hex64(self.approved_bundle_sha256):
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:INVALID_APPROVAL_HASH')
        iss = parse_utc(self.issued_at_utc)
        exp = parse_utc(self.expires_at_utc)
        if exp <= iss:
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:INVALID_APPROVAL_WINDOW')
        object.__setattr__(self, 'issued_at_utc', iso_utc(iss))
        object.__setattr__(self, 'expires_at_utc', iso_utc(exp))


@dataclass(frozen=True)
class EpistemicClaim:
    """Typed scientific claim enforcing P1-03-R2 fail-closed cryptographic audit boundaries."""
    claim_id: str
    statement: str
    epistemic_level: str
    data_origin: str
    supporting_source_ids: tuple[str, ...] = ()
    identification_design: str | None = None
    evidence_bundle: ResearchEvidenceBundle | None = None
    audit_approval: IndependentAuditApproval | None = None
    as_of_utc: str | None = None
    notes: str = ''

    def __post_init__(self) -> None:
        if self.epistemic_level not in EPISTEMIC_LEVELS:
            raise ValueError(f'INVALID_EPISTEMIC_LEVEL:{self.epistemic_level}')
        if self.data_origin not in VALID_DATA_ORIGINS and self.data_origin != 'LITERATURE_AND_THEORY_ONLY':
            raise ValueError(f'INVALID_CLAIM_DATA_ORIGIN:{self.data_origin}')

        for sid in self.supporting_source_ids:
            if sid not in DATA_SOURCE_CATALOG:
                raise ValueError(f'EPISTEMIC_UPGRADE_FORBIDDEN:FORGED_OR_UNREGISTERED_SOURCE:{sid}')
        if self.epistemic_level != 'THEORY' and len(self.supporting_source_ids) == 0:
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:SUPPORTING_SOURCES_REQUIRED')

        if self.epistemic_level == 'OBSERVED_FACT' and self.data_origin not in VALID_REAL_DATA_ORIGINS:
            raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:SYNTHETIC_OR_THEORY_CANNOT_BE_OBSERVED_FACT')

        if self.epistemic_level in ('CAUSAL_INFERENCE', 'PREDICTIVE_CAPABILITY'):
            if self.data_origin not in VALID_REAL_DATA_ORIGINS:
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:REAL_DATA_REQUIRED')
            if not isinstance(self.evidence_bundle, ResearchEvidenceBundle):
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:RESEARCH_EVIDENCE_BUNDLE_REQUIRED')
            if not isinstance(self.audit_approval, IndependentAuditApproval):
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:INDEPENDENT_AUDIT_APPROVAL_REQUIRED')
            if not self.as_of_utc:
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:AS_OF_UTC_REQUIRED')

            bundle = self.evidence_bundle
            appr = self.audit_approval

            # 1. Re-verify bundle hash integrity
            exp_oos_sha, exp_bundle_sha = compute_evidence_bundle_hashes(
                claim_id=bundle.claim_id,
                experiment_run_id=bundle.experiment_run_id,
                dataset_sha256=bundle.dataset_sha256,
                model_id=bundle.model_id,
                model_version=bundle.model_version,
                forecast_horizon=bundle.forecast_horizon,
                applicable_scope=bundle.applicable_scope,
                oos_report=bundle.oos_report,
                causal_identification_evidence=bundle.causal_identification_evidence,
            )
            if exp_oos_sha != bundle.oos_report_sha256 or exp_bundle_sha != bundle.bundle_sha256:
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:BUNDLE_HASH_TAMPERED')

            # 2. Strict scope binding (P1-03-R2 #8: blocks cross-claim & cross-experiment reuse!)
            if (
                bundle.claim_id != self.claim_id
                or appr.bound_claim_id != self.claim_id
                or appr.bound_experiment_run_id != bundle.experiment_run_id
                or appr.bound_dataset_sha256 != bundle.dataset_sha256
                or appr.bound_model_id != bundle.model_id
                or appr.bound_model_version != bundle.model_version
                or appr.bound_horizon != bundle.forecast_horizon
                or appr.bound_scope != bundle.applicable_scope
                or appr.approved_bundle_sha256 != bundle.bundle_sha256
            ):
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:APPROVAL_SCOPE_OR_EXPERIMENT_BINDING_MISMATCH')

            # 3. Strict OOS report payload validation (P1-03-R2 #7 & #9: strict enum + finite numbers + causal evidence)
            rep = bundle.oos_report
            if rep.get('data_origin') not in VALID_REAL_DATA_ORIGINS:
                raise ValueError(f"EPISTEMIC_UPGRADE_FORBIDDEN:INVALID_REPORT_DATA_ORIGIN:{rep.get('data_origin')}")
            if rep.get('experiment_run_id') != bundle.experiment_run_id:
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:REPORT_EXPERIMENT_RUN_ID_MISMATCH')

            if self.epistemic_level == 'CAUSAL_INFERENCE':
                if self.identification_design not in VALID_CAUSAL_IDENTIFICATION_DESIGNS:
                    raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:INVALID_CAUSAL_IDENTIFICATION_DESIGN')
                cev = bundle.causal_identification_evidence
                if not isinstance(cev, Mapping) or cev.get('identification_design') != self.identification_design:
                    raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:CAUSAL_IDENTIFICATION_EVIDENCE_REQUIRED')
                if not cev.get('estimator') or cev.get('placebo_or_first_stage_passed') is not True:
                    raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:CAUSAL_DIAGNOSTIC_EVIDENCE_MISSING_OR_FAILED')
                _require_finite_number(cev.get('effect_estimate'), 'effect_estimate')
                ci_lo = _require_finite_number(cev.get('ci_low'), 'ci_low')
                ci_hi = _require_finite_number(cev.get('ci_high'), 'ci_high')
                if ci_hi <= ci_lo:
                    raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:INVALID_CAUSAL_CONFIDENCE_INTERVAL')
            elif self.epistemic_level == 'PREDICTIVE_CAPABILITY':
                oos_n = _require_finite_number(rep.get('oos_count'), 'oos_count')
                if oos_n < 30:
                    raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:INSUFFICIENT_OOS_COUNT_IN_RECEIPT')
                mse_skill = _require_finite_number(rep.get('mse_skill_vs_m0'), 'mse_skill_vs_m0')
                if mse_skill <= 0.0:
                    raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:NO_POSITIVE_OOS_SKILL_IN_RECEIPT')
                if 'brier_skill_vs_m0' in rep:
                    _require_finite_number(rep.get('brier_skill_vs_m0'), 'brier_skill_vs_m0')
                mtc = rep.get('multiple_testing') or {}
                if not (isinstance(mtc, Mapping) and mtc.get('bh_fdr_pass') is True):
                    raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:MULTIPLE_TESTING_NOT_PASSED_IN_RECEIPT')

            # 4. Approval validity window & status
            now_dt = parse_utc(self.as_of_utc)
            if now_dt < parse_utc(appr.issued_at_utc) or now_dt > parse_utc(appr.expires_at_utc):
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:APPROVAL_EXPIRED_OR_NOT_YET_VALID')
            if appr.approval_status != 'APPROVED_BY_INDEPENDENT_AUDIT':
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:APPROVAL_STATUS_NOT_APPROVED')

            # 5. Cryptographic Ed25519 signature check against independent trusted pubkeys (FAIL-CLOSED when empty!)
            if not TRUSTED_INDEPENDENT_AUDIT_PUBKEYS:
                raise ValueError(
                    f'EPISTEMIC_UPGRADE_FORBIDDEN:{INDEPENDENT_AUDIT_INFRASTRUCTURE_STATUS}'
                )
            if appr.auditor_key_id not in TRUSTED_INDEPENDENT_AUDIT_PUBKEYS:
                raise ValueError(f'EPISTEMIC_UPGRADE_FORBIDDEN:UNTRUSTED_AUDITOR_KEY_ID:{appr.auditor_key_id}')
            if not is_hex128(appr.signature_hex):
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:INVALID_ED25519_SIGNATURE_HEX')
            pub = bytes.fromhex(TRUSTED_INDEPENDENT_AUDIT_PUBKEYS[appr.auditor_key_id])
            if not release_binding.ed25519_verify(pub, approval_signing_payload(appr), bytes.fromhex(appr.signature_hex)):
                raise ValueError('EPISTEMIC_UPGRADE_FORBIDDEN:INVALID_INDEPENDENT_AUDIT_ED25519_SIGNATURE')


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
        pit_archive_authority_status=PIT_ARCHIVE_AUTHORITY_STATUS,
        independent_audit_infrastructure_status=INDEPENDENT_AUDIT_INFRASTRUCTURE_STATUS,
        trusted_pit_archive_pubkeys_count=len(TRUSTED_PIT_ARCHIVE_PUBKEYS),
        trusted_independent_audit_pubkeys_count=len(TRUSTED_INDEPENDENT_AUDIT_PUBKEYS),
        forbidden_two_sided_filters=sorted(FORBIDDEN_TWO_SIDED_FILTERS),
        approved_causal_filters=sorted(APPROVED_CAUSAL_ONE_SIDED_FILTERS),
        **MCSRE_SAFETY_GATES,
    )
