"""Four-clock separation, causal effective availability, and epoch quarantine (Stage 3 Section 5).

This module does NOT modify any of the 79 frozen files. It provides an independent
verification and adapter layer for:
1. Distinguishing exchange_event_at, local_received_at (+ persistence completion),
   local UTC wall clock, and monotonic clock.
2. Conservative effective_available_at including receive + persistence uncertainty.
3. Conservative decision-clock lower bound for zero-lookahead consumption.
4. NTP uncertainty budget accounting for RTT, network asymmetry, and crystal drift.
5. Clock-epoch quarantine on step jumps or host reboot (forbidding budget inheritance
   or advancing market heartbeats across quarantined spans).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


MAX_CLOCK_UNCERTAINTY_SECONDS = 0.250
DEFAULT_RTT_ASYMMETRY_FLOOR_SECONDS = 0.010
DEFAULT_DRIFT_PPM = 50.0
DEFAULT_INTER_STEP_SLEW_PPM = 500.0
DEFAULT_INTRA_RESIDUAL_SECONDS = 0.100
DEFAULT_MAX_SKEW_SECONDS = 0.250
DEFAULT_REANCHOR_TTL_SECONDS = 1800.0


def _require_utc(dt: datetime, code: str) -> datetime:
    if not isinstance(dt, datetime) or dt.utcoffset() != timedelta(0):
        raise ValueError(code)
    return dt


@dataclass(frozen=True)
class FourClockObservation:
    """Explicit separation of the four distinct clock domains for one observation."""

    exchange_event_at: datetime
    local_received_at: datetime
    local_persisted_at: datetime
    local_utc_sample: datetime
    monotonic_ns: int
    boot_session_id: str
    clock_epoch: int


@dataclass(frozen=True)
class ClockUncertaintyBudget:
    """Conservative uncertainty bounds derived from NTP quorum, RTT asymmetry, drift, and persistence."""

    ntp_offset_abs_seconds: float
    ntp_spread_seconds: float
    rtt_asymmetry_seconds: float
    drift_ppm: float
    elapsed_since_anchor_seconds: float
    capture_bracket_seconds: float
    persistence_duration_seconds: float
    decision_clock_uncertainty_seconds: float

    @property
    def receive_and_persist_uncertainty_seconds(self) -> float:
        drift = max(0.0, self.drift_ppm) * 1e-6 * max(0.0, self.elapsed_since_anchor_seconds)
        return (
            max(0.0, self.ntp_offset_abs_seconds)
            + max(0.0, self.ntp_spread_seconds) / 2.0
            + max(0.0, self.rtt_asymmetry_seconds)
            + drift
            + max(0.0, self.capture_bracket_seconds) / 2.0
            + max(0.0, self.persistence_duration_seconds)
        )

    @property
    def total_anchor_uncertainty_seconds(self) -> float:
        drift = max(0.0, self.drift_ppm) * 1e-6 * max(0.0, self.elapsed_since_anchor_seconds)
        return (
            max(0.0, self.ntp_offset_abs_seconds)
            + max(0.0, self.ntp_spread_seconds) / 2.0
            + max(0.0, self.rtt_asymmetry_seconds)
            + drift
            + max(0.0, self.capture_bracket_seconds) / 2.0
        )

    def within_limit(self, max_uncertainty_seconds: float = MAX_CLOCK_UNCERTAINTY_SECONDS) -> bool:
        return (
            self.total_anchor_uncertainty_seconds <= max_uncertainty_seconds
            and self.receive_and_persist_uncertainty_seconds <= max_uncertainty_seconds + max(0.0, self.persistence_duration_seconds)
        )


def compute_ntp_uncertainty_budget(
    peers: dict,
    *,
    elapsed_since_anchor_seconds: float = 0.0,
    capture_bracket_seconds: float = 0.0,
    persistence_duration_seconds: float = 0.0,
    rtt_seconds: float | None = None,
    rtt_asymmetry_floor_seconds: float = DEFAULT_RTT_ASYMMETRY_FLOOR_SECONDS,
    drift_ppm: float = DEFAULT_DRIFT_PPM,
    decision_clock_uncertainty_seconds: float | None = None,
) -> ClockUncertaintyBudget:
    """Compute conservative NTP uncertainty including RTT/asymmetry and crystal drift."""
    if not peers or len(peers) < 2:
        raise ValueError('CLOCK_REFERENCE_QUORUM_REQUIRED')
    max_abs_offset = max(abs(float(item['median_seconds'])) for item in peers.values())
    max_spread = max(float(item['spread_seconds']) for item in peers.values())
    rtt_asym = max(float(rtt_asymmetry_floor_seconds), (float(rtt_seconds) / 2.0) if rtt_seconds is not None else 0.0)
    dec_unc = (
        float(decision_clock_uncertainty_seconds)
        if decision_clock_uncertainty_seconds is not None
        else max_abs_offset + max_spread / 2.0 + rtt_asym + max(0.0, drift_ppm) * 1e-6 * max(0.0, elapsed_since_anchor_seconds)
    )
    return ClockUncertaintyBudget(
        ntp_offset_abs_seconds=max_abs_offset,
        ntp_spread_seconds=max_spread,
        rtt_asymmetry_seconds=rtt_asym,
        drift_ppm=float(drift_ppm),
        elapsed_since_anchor_seconds=max(0.0, float(elapsed_since_anchor_seconds)),
        capture_bracket_seconds=max(0.0, float(capture_bracket_seconds)),
        persistence_duration_seconds=max(0.0, float(persistence_duration_seconds)),
        decision_clock_uncertainty_seconds=max(0.0, dec_unc),
    )


def evaluate_causal_availability(
    obs: FourClockObservation,
    *,
    budget: ClockUncertaintyBudget,
    ttl_seconds: float,
    max_skew_seconds: float = DEFAULT_MAX_SKEW_SECONDS,
    epoch_valid: bool = True,
    in_flight_across_step: bool = False,
    expected_boot_session_id: str | None = None,
) -> dict:
    """Classify an observation without mutating raw timestamps or causing lookahead."""
    t_ex = _require_utc(obs.exchange_event_at, 'INVALID_EXCHANGE_UTC')
    t_rx = _require_utc(obs.local_received_at, 'INVALID_RECEIVED_UTC')
    t_persist = _require_utc(obs.local_persisted_at, 'INVALID_PERSISTED_UTC')
    _require_utc(obs.local_utc_sample, 'INVALID_LOCAL_UTC')

    if t_persist < t_rx:
        return {
            'status': 'PERSISTENCE_CLOCK_ORDER_INVALID',
            'advance_heartbeat': False,
            'effective_available_at': None,
            'raw_exchange_event_at': t_ex.isoformat(),
            'raw_local_received_at': t_rx.isoformat(),
            'raw_local_persisted_at': t_persist.isoformat(),
            'skew_seconds': (t_ex - t_rx).total_seconds(),
            'clock_epoch': obs.clock_epoch,
        }

    if expected_boot_session_id is not None and obs.boot_session_id != expected_boot_session_id:
        return {
            'status': 'QUARANTINED_BOOT_SESSION_CHANGED',
            'advance_heartbeat': False,
            'effective_available_at': None,
            'raw_exchange_event_at': t_ex.isoformat(),
            'raw_local_received_at': t_rx.isoformat(),
            'raw_local_persisted_at': t_persist.isoformat(),
            'skew_seconds': (t_ex - t_rx).total_seconds(),
            'clock_epoch': obs.clock_epoch,
        }

    if in_flight_across_step or not epoch_valid:
        return {
            'status': 'QUARANTINED_CLOCK_EPOCH',
            'advance_heartbeat': False,
            'effective_available_at': None,
            'raw_exchange_event_at': t_ex.isoformat(),
            'raw_local_received_at': t_rx.isoformat(),
            'raw_local_persisted_at': t_persist.isoformat(),
            'skew_seconds': (t_ex - t_rx).total_seconds(),
            'clock_epoch': obs.clock_epoch,
        }

    if not budget.within_limit():
        return {
            'status': 'CLOCK_UNCERTAINTY_EXCEEDS_BUDGET',
            'advance_heartbeat': False,
            'effective_available_at': None,
            'raw_exchange_event_at': t_ex.isoformat(),
            'raw_local_received_at': t_rx.isoformat(),
            'raw_local_persisted_at': t_persist.isoformat(),
            'skew_seconds': (t_ex - t_rx).total_seconds(),
            'clock_epoch': obs.clock_epoch,
        }

    u_rx_persist = budget.receive_and_persist_uncertainty_seconds
    skew_seconds = (t_ex - t_rx).total_seconds()
    age_seconds = (t_rx - t_ex).total_seconds()
    skew_cap = min(budget.total_anchor_uncertainty_seconds + 0.050, max_skew_seconds)

    if skew_seconds <= 0.0:
        if age_seconds > ttl_seconds:
            return {
                'status': 'STALE_MARKET_EVENT',
                'advance_heartbeat': False,
                'effective_available_at': None,
                'raw_exchange_event_at': t_ex.isoformat(),
                'raw_local_received_at': t_rx.isoformat(),
                'raw_local_persisted_at': t_persist.isoformat(),
                'skew_seconds': skew_seconds,
                'clock_epoch': obs.clock_epoch,
            }
        effective = max(t_rx, t_persist) + timedelta(seconds=u_rx_persist)
        return {
            'status': 'ACCEPTED_CAUSAL',
            'advance_heartbeat': True,
            'effective_available_at': effective,
            'raw_exchange_event_at': t_ex.isoformat(),
            'raw_local_received_at': t_rx.isoformat(),
            'raw_local_persisted_at': t_persist.isoformat(),
            'skew_seconds': skew_seconds,
            'uncertainty_seconds': u_rx_persist,
            'clock_epoch': obs.clock_epoch,
        }

    if skew_seconds <= skew_cap:
        # Never rewrite t_ex or t_rx; shift effective availability conservatively forward.
        effective = max(t_ex, t_rx, t_persist) + timedelta(seconds=u_rx_persist)
        return {
            'status': 'ACCEPTED_SKEW_BOUNDED',
            'advance_heartbeat': True,
            'effective_available_at': effective,
            'raw_exchange_event_at': t_ex.isoformat(),
            'raw_local_received_at': t_rx.isoformat(),
            'raw_local_persisted_at': t_persist.isoformat(),
            'skew_seconds': skew_seconds,
            'uncertainty_seconds': u_rx_persist,
            'clock_epoch': obs.clock_epoch,
        }

    return {
        'status': 'FUTURE_MARKET_EVENT',
        'advance_heartbeat': False,
        'effective_available_at': None,
        'raw_exchange_event_at': t_ex.isoformat(),
        'raw_local_received_at': t_rx.isoformat(),
        'raw_local_persisted_at': t_persist.isoformat(),
        'skew_seconds': skew_seconds,
        'clock_epoch': obs.clock_epoch,
    }


def decision_can_consume(
    effective_available_at: datetime | None,
    decision_clock_utc: datetime,
    decision_uncertainty_seconds: float,
    *,
    require_strict_causal: bool = False,
    availability_status: str = 'ACCEPTED_CAUSAL',
) -> bool:
    """Enforce zero-lookahead using the conservative lower bound of the decision clock."""
    if effective_available_at is None:
        return False
    _require_utc(effective_available_at, 'INVALID_AVAILABLE_UTC')
    _require_utc(decision_clock_utc, 'INVALID_DECISION_UTC')
    if availability_status not in ('ACCEPTED_CAUSAL', 'ACCEPTED_SKEW_BOUNDED'):
        return False
    if require_strict_causal and availability_status != 'ACCEPTED_CAUSAL':
        return False
    conservative_decision_lower_bound = decision_clock_utc - timedelta(seconds=max(0.0, float(decision_uncertainty_seconds)))
    return effective_available_at <= conservative_decision_lower_bound


class EpochChainMonitor:
    """Monitor local clock continuity across requests and quarantine on steps, reboots, or expired anchors."""

    def __init__(
        self,
        *,
        boot_session_id: str,
        grant_start: datetime,
        grant_end: datetime,
        clock_epoch: int = 1,
        anchor_utc: datetime | None = None,
        anchor_mono_ns: int | None = None,
        anchor_expires_at: datetime | None = None,
        intra_residual_seconds: float = DEFAULT_INTRA_RESIDUAL_SECONDS,
        slew_ppm_limit: float = DEFAULT_INTER_STEP_SLEW_PPM,
    ) -> None:
        self.boot_session_id = boot_session_id
        self.grant_start = _require_utc(grant_start, 'INVALID_GRANT_START')
        self.grant_end = _require_utc(grant_end, 'INVALID_GRANT_END')
        self.clock_epoch = clock_epoch
        self.anchor_utc = anchor_utc
        self.anchor_mono_ns = anchor_mono_ns
        self.anchor_expires_at = anchor_expires_at
        self.intra_residual_seconds = intra_residual_seconds
        self.slew_ppm_limit = slew_ppm_limit
        self.prev_utc: datetime | None = anchor_utc
        self.prev_mono_ns: int | None = anchor_mono_ns
        self.quarantined = False
        self.quarantine_reason: str | None = None

    def step(
        self,
        *,
        boot_session_id: str,
        utc_now: datetime,
        mono_ns: int,
        request_started_utc: datetime | None = None,
        request_started_mono_ns: int | None = None,
    ) -> dict:
        _require_utc(utc_now, 'INVALID_UTC_NOW')
        if boot_session_id != self.boot_session_id:
            self.quarantined = True
            self.quarantine_reason = 'BOOT_SESSION_CHANGED_REQUIRES_NEW_GRANT'
            return {'ok': False, 'quarantined': True, 'reason': self.quarantine_reason, 'reboot': True}
        if self.quarantined:
            return {'ok': False, 'quarantined': True, 'reason': self.quarantine_reason, 'reboot': False}
        if not (self.grant_start <= utc_now < self.grant_end):
            return {'ok': False, 'quarantined': True, 'reason': 'LIVE_WINDOW_CLOSED', 'reboot': False}
        if self.anchor_expires_at is not None and utc_now >= self.anchor_expires_at:
            return {'ok': False, 'quarantined': False, 'reason': 'CLOCK_ANCHOR_EXPIRED_REANCHOR_REQUIRED', 'reanchor_needed': True}

        if request_started_utc is not None and request_started_mono_ns is not None:
            d_mono = (mono_ns - request_started_mono_ns) / 1e9
            d_wall = (utc_now - request_started_utc).total_seconds()
            if d_mono < 0 or d_wall < 0 or abs(d_wall - d_mono) > self.intra_residual_seconds:
                self.quarantined = True
                self.quarantine_reason = 'INTRA_REQUEST_CLOCK_STEP'
                return {'ok': False, 'quarantined': True, 'reason': self.quarantine_reason, 'reboot': False}

        if self.prev_utc is not None and self.prev_mono_ns is not None:
            d_mono = (mono_ns - self.prev_mono_ns) / 1e9
            d_wall = (utc_now - self.prev_utc).total_seconds()
            if d_mono < 0 or d_wall < 0:
                self.quarantined = True
                self.quarantine_reason = 'INTER_REQUEST_CLOCK_ROLLBACK'
                return {'ok': False, 'quarantined': True, 'reason': self.quarantine_reason, 'reboot': False}
            allowed_residual = max(self.intra_residual_seconds, (self.slew_ppm_limit * 1e-6) * d_mono)
            if abs(d_wall - d_mono) > allowed_residual:
                self.quarantined = True
                self.quarantine_reason = 'INTER_REQUEST_CLOCK_STEP'
                return {'ok': False, 'quarantined': True, 'reason': self.quarantine_reason, 'reboot': False}

        self.prev_utc = utc_now
        self.prev_mono_ns = mono_ns
        return {'ok': True, 'quarantined': False, 'reason': None, 'clock_epoch': self.clock_epoch}

    def reanchor(
        self,
        *,
        boot_session_id: str,
        preflight_ok: bool,
        utc_now: datetime,
        mono_ns: int,
        ttl_seconds: float = DEFAULT_REANCHOR_TTL_SECONDS,
    ) -> dict:
        """Open a new clock epoch after a verified NTP re-anchor; refused across host reboot."""
        _require_utc(utc_now, 'INVALID_REANCHOR_UTC')
        if boot_session_id != self.boot_session_id:
            raise ValueError('LIVE_SYSTEM_REBOOT_INVALIDATES_GRANT')
        if not (self.grant_start <= utc_now < self.grant_end):
            raise ValueError('LIVE_WINDOW_CLOSED')
        if not preflight_ok:
            raise ValueError('REANCHOR_REQUIRES_VERIFIED_NTP_PREFLIGHT')
        if ttl_seconds <= 0 or ttl_seconds > 3600:
            raise ValueError('INVALID_REANCHOR_TTL')
        self.clock_epoch += 1
        self.anchor_utc = utc_now
        self.anchor_mono_ns = mono_ns
        self.anchor_expires_at = min(self.grant_end, utc_now + timedelta(seconds=ttl_seconds))
        self.prev_utc = utc_now
        self.prev_mono_ns = mono_ns
        self.quarantined = False
        self.quarantine_reason = None
        return {
            'clock_epoch': self.clock_epoch,
            'anchor_utc': self.anchor_utc.isoformat(),
            'anchor_expires_at': self.anchor_expires_at.isoformat(),
        }
