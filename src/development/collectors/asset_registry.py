"""Unified four-asset registry and offline data contract for BTC, ETH, SOL, and XAUT (Stage 4 Section 6).

No exchange specs or live endpoints are assumed or fabricated for unverified assets (SOL, XAUT).
All live network collection remains disabled unless explicitly verified and authorized.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
from typing import Any


SAFETY = {
    'PIT_VALID': 0,
    'STEP05_REAL_FORECAST': 'ABSTAIN',
    'STEP06_REAL_ROUTE': 'WAIT',
    'FORMAL_TRADE_PERMISSION': 'DENY',
    'AUTO_TRADE': 'PROHIBITED',
}

CORE_TRACKS = ('TRADE', 'MARK', 'OI', 'BARS|1m', 'BARS|1H', 'BARS|4H', 'BARS|1D')
DEFAULT_TRACK_TTL_SECONDS = {
    'TRADE': 120,
    'MARK': 120,
    'OI': 1800,
    'BARS|1m': 120,
    'BARS|1H': 4500,
    'BARS|4H': 15300,
    'BARS|1D': 87300,
}


@dataclass(frozen=True)
class AssetSpec:
    """Contract descriptor for a supported logical asset."""

    symbol: str
    asset_class: str
    exchange: str | None
    instrument_id: str | None
    exchange_spec_status: str  # 'VERIFIED_CANDIDATE_SPEC' | 'UNVERIFIED_OFFLINE_CANDIDATE'
    endpoint_verified: bool
    live_collection_eligible: bool
    spec_verification_required: bool
    required_tracks: tuple[str, ...] = CORE_TRACKS


ASSET_REGISTRY: dict[str, AssetSpec] = {
    'BTC': AssetSpec(
        symbol='BTC',
        asset_class='CRYPTO_PERP',
        exchange='OKX',
        instrument_id='BTC-USDT-SWAP',
        exchange_spec_status='VERIFIED_CANDIDATE_SPEC',
        endpoint_verified=True,
        live_collection_eligible=False,  # Offline Stage 4 safety lock
        spec_verification_required=False,
    ),
    'ETH': AssetSpec(
        symbol='ETH',
        asset_class='CRYPTO_PERP',
        exchange='OKX',
        instrument_id='ETH-USDT-SWAP',
        exchange_spec_status='VERIFIED_CANDIDATE_SPEC',
        endpoint_verified=True,
        live_collection_eligible=False,  # Offline Stage 4 safety lock
        spec_verification_required=False,
    ),
    'SOL': AssetSpec(
        symbol='SOL',
        asset_class='CRYPTO_PERP',
        exchange=None,
        instrument_id=None,
        exchange_spec_status='UNVERIFIED_OFFLINE_CANDIDATE',
        endpoint_verified=False,
        live_collection_eligible=False,
        spec_verification_required=True,
    ),
    'XAUT': AssetSpec(
        symbol='XAUT',
        asset_class='COMMODITY_TOKEN_PERP',
        exchange=None,
        instrument_id=None,
        exchange_spec_status='UNVERIFIED_OFFLINE_CANDIDATE',
        endpoint_verified=False,
        live_collection_eligible=False,
        spec_verification_required=True,
    ),
}


def get_asset_spec(symbol: str) -> AssetSpec:
    if not isinstance(symbol, str) or symbol not in ASSET_REGISTRY:
        raise ValueError(f'UNREGISTERED_ASSET:{symbol}')
    return ASSET_REGISTRY[symbol]


def require_live_spec_verified(symbol: str) -> AssetSpec:
    """Fail closed if exchange specs/endpoints are unverified or live eligibility is locked."""
    spec = get_asset_spec(symbol)
    if spec.exchange_spec_status != 'VERIFIED_CANDIDATE_SPEC' or not spec.endpoint_verified or not spec.instrument_id:
        raise ValueError(f'UNVERIFIED_EXCHANGE_SPEC_FORBIDDEN:{symbol}')
    if not spec.live_collection_eligible:
        raise PermissionError(f'LIVE_COLLECTION_LOCKED_OFFLINE_CANDIDATE:{symbol}')
    return spec


def _parse_utc(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() != timedelta(0):
        raise ValueError('UTC_TIMESTAMP_REQUIRED')
    return dt


class FourAssetContractEvaluator:
    """Evaluates per-asset health, missing-data degradation, and error isolation for BTC/ETH/SOL/XAUT."""

    def __init__(self, *, ttls: dict[str, int] | None = None):
        self.ttls = dict(DEFAULT_TRACK_TTL_SECONDS if ttls is None else ttls)

    def validate_observation(self, symbol: str, track: str, payload: Any, asof_utc: datetime) -> dict:
        """Validate one synthetic/offline observation without mutating sibling assets on error."""
        spec = get_asset_spec(symbol)
        if track not in spec.required_tracks:
            return {'ok': False, 'reason': f'UNSUPPORTED_TRACK:{track}'}
        if isinstance(payload, (bytes, str)):
            try:
                payload = json.loads(payload)
            except (ValueError, UnicodeDecodeError):
                return {'ok': False, 'reason': 'ASSET_CORRUPT_PAYLOAD_JSON'}
        if not isinstance(payload, dict):
            return {'ok': False, 'reason': 'ASSET_PAYLOAD_OBJECT_REQUIRED'}
        if payload.get('source_mode') != 'SYNTHETIC_TEST_ONLY':
            return {'ok': False, 'reason': 'SYNTHETIC_SOURCE_MARKER_REQUIRED'}
        if spec.exchange_spec_status == 'VERIFIED_CANDIDATE_SPEC':
            if payload.get('instrument_id') != spec.instrument_id:
                return {'ok': False, 'reason': 'ASSET_INSTRUMENT_MISMATCH'}
        try:
            ev = _parse_utc(payload['event_time'])
            rx = _parse_utc(payload['received_at'])
            eff = _parse_utc(payload.get('effective_available_at') or payload['received_at'])
        except (KeyError, TypeError, ValueError):
            return {'ok': False, 'reason': 'ASSET_INVALID_TIMESTAMPS'}
        if ev > rx or eff < rx:
            return {'ok': False, 'reason': 'ASSET_CAUSAL_ORDER_VIOLATION'}
        if eff > asof_utc:
            return {'ok': False, 'reason': 'ASSET_NOT_YET_CAUSALLY_AVAILABLE'}
        try:
            price = Decimal(str(payload['price']))
        except (KeyError, InvalidOperation, ValueError):
            return {'ok': False, 'reason': 'ASSET_INVALID_PRICE'}
        if not price.is_finite() or price <= 0:
            return {'ok': False, 'reason': 'ASSET_NONPOSITIVE_PRICE'}
        ttl = self.ttls.get(track, 120)
        age = (asof_utc - ev).total_seconds()
        if age > ttl:
            return {'ok': False, 'reason': f'ASSET_STALE:{track}'}
        return {'ok': True, 'reason': None, 'price': str(price), 'age_seconds': age}

    def evaluate_all(self, observations_by_asset: dict[str, dict[str, Any]], asof_utc: datetime) -> dict:
        """Independently evaluate all four assets; faults in one asset never contaminate another."""
        if asof_utc.utcoffset() != timedelta(0):
            raise ValueError('ASOF_UTC_REQUIRED')
        per_asset = {}
        for symbol, spec in ASSET_REGISTRY.items():
            obs_map = observations_by_asset.get(symbol)
            if obs_map is None:
                obs_map = {}
            elif not isinstance(obs_map, dict):
                per_asset[symbol] = {
                    'symbol': symbol,
                    'exchange_spec_status': spec.exchange_spec_status,
                    'health': 'BLIND',
                    'reason': 'ASSET_CONTAINER_CORRUPT',
                    'fresh_tracks': [],
                    'missing_tracks': list(spec.required_tracks),
                    'track_errors': {'*': 'ASSET_CONTAINER_CORRUPT'},
                }
                continue

            fresh = []
            missing = []
            errors = {}
            for track in spec.required_tracks:
                if track not in obs_map:
                    missing.append(track)
                    continue
                verdict = self.validate_observation(symbol, track, obs_map[track], asof_utc)
                if verdict['ok']:
                    fresh.append(track)
                else:
                    errors[track] = verdict['reason']

            if spec.exchange_spec_status != 'VERIFIED_CANDIDATE_SPEC':
                # Unverified assets stay explicitly gated even if offline research fixtures are valid.
                if len(fresh) == len(spec.required_tracks):
                    health = 'UNVERIFIED_SPEC_FIXTURE_COMPLETE'
                elif fresh:
                    health = 'UNVERIFIED_SPEC_DEGRADED'
                else:
                    health = 'UNVERIFIED_SPEC_BLOCKED'
                reason = 'SPEC_VERIFICATION_REQUIRED'
            else:
                if len(fresh) == len(spec.required_tracks):
                    health = 'FRESH'
                    reason = None
                elif fresh:
                    health = 'DEGRADED'
                    reason = 'PARTIAL_TRACKS_MISSING_OR_INVALID'
                else:
                    health = 'BLIND'
                    reason = 'ALL_TRACKS_MISSING_OR_INVALID'

            per_asset[symbol] = {
                'symbol': symbol,
                'asset_class': spec.asset_class,
                'instrument_id': spec.instrument_id,
                'exchange_spec_status': spec.exchange_spec_status,
                'spec_verification_required': spec.spec_verification_required,
                'live_collection_eligible': spec.live_collection_eligible,
                'health': health,
                'reason': reason,
                'fresh_tracks': fresh,
                'missing_tracks': missing,
                'track_errors': errors,
            }

        return {
            'schema': 'MILLENNIUMSHIELD_FOUR_ASSET_CONTRACT_V1',
            'as_of': asof_utc.isoformat(),
            'assets': per_asset,
            **SAFETY,
        }
