"""License-constrained HTTP 429 shared rate-limit backoff & recovery (Stage 3 Section 7)."""

from collections import deque
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import time


PROTECTIVE_HARD_STOP_STATUSES = (401, 403, 451)
BASE_WAIT_SECONDS = 5.0
MAX_WAIT_SECONDS = 120.0
INVALID_RETRY_AFTER_FLOOR_SECONDS = 15.0
MAX_CONSECUTIVE_429 = 5
MAX_CONSECUTIVE_TRANSPORT_ERRORS = 12
TRANSPORT_BASE_WAIT_SECONDS = 5.0
TRANSPORT_MAX_WAIT_SECONDS = 120.0
WINDOW_SECONDS = 900.0
MAX_WINDOW_429_RATIO = 0.20
MIN_WINDOW_SAMPLES = 10
HEARTBEAT_INTERVAL_SECONDS = 30.0


def parse_retry_after(header_value, now_utc: datetime) -> tuple[str, float | None]:
    """Parse HTTP Retry-After header cleanly without trusting invalid values.

    Returns ('ABSENT', None), ('VALID', seconds), or ('INVALID', None).
    """
    if header_value is None:
        return 'ABSENT', None
    text = str(header_value).strip()
    if not text:
        return 'INVALID', None
    try:
        seconds = float(text)
    except ValueError:
        seconds = None
    if seconds is not None:
        if not math.isfinite(seconds) or seconds < 0:
            return 'INVALID', None
        return 'VALID', seconds
    try:
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        return 'INVALID', None
    if dt is None:
        return 'INVALID', None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = (dt.astimezone(timezone.utc) - now_utc.astimezone(timezone.utc)).total_seconds()
    if not math.isfinite(delta) or delta < 0:
        return 'INVALID', None
    return 'VALID', delta


class RateLimitBackoffController:
    """Global multi-track HTTP 429 rate-limit controller bounded by permit budget & revocation."""

    def __init__(
        self,
        *,
        base_seconds: float = BASE_WAIT_SECONDS,
        max_wait_seconds: float = MAX_WAIT_SECONDS,
        invalid_retry_after_floor: float = INVALID_RETRY_AFTER_FLOOR_SECONDS,
        max_consecutive_429: int = MAX_CONSECUTIVE_429,
        window_seconds: float = WINDOW_SECONDS,
        max_window_ratio: float = MAX_WINDOW_429_RATIO,
        min_window_samples: int = MIN_WINDOW_SAMPLES,
        heartbeat_interval_seconds: float = HEARTBEAT_INTERVAL_SECONDS,
    ) -> None:
        self.base_seconds = base_seconds
        self.max_wait_seconds = max_wait_seconds
        self.invalid_retry_after_floor = invalid_retry_after_floor
        self.max_consecutive_429 = max_consecutive_429
        self.window_seconds = window_seconds
        self.max_window_ratio = max_window_ratio
        self.min_window_samples = min_window_samples
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.consecutive_429 = 0
        self.consecutive_transport_errors = 0
        self.cooldown_until_mono = 0.0
        self._outcomes: deque[tuple[float, bool]] = deque()
        self.last_heartbeat_mono = 0.0

    def _prune(self, mono_now: float) -> None:
        cutoff = mono_now - self.window_seconds
        while self._outcomes and self._outcomes[0][0] < cutoff:
            self._outcomes.popleft()

    def window_stats(self, mono_now: float) -> tuple[int, int, float]:
        self._prune(mono_now)
        total = len(self._outcomes)
        hits = sum(1 for _, is_429 in self._outcomes if is_429)
        ratio = (hits / total) if total else 0.0
        return total, hits, ratio

    def record_outcome(
        self,
        http_status: int | None,
        *,
        mono_now: float,
        now_utc: datetime,
        remaining_grant_seconds: float,
        remaining_budget: int,
        retry_after_header=None,
        sustained: bool = True,
    ) -> dict:
        """Evaluate one finished HTTP response (slot already consumed).

        Returns dict(action='CONTINUE'|'WAIT'|'STOP', reason=str|None, wait_seconds=float, ...).
        """
        if http_status in PROTECTIVE_HARD_STOP_STATUSES or (http_status is not None and 300 <= http_status < 400):
            return {'action': 'STOP', 'reason': f'PROTECTIVE_HTTP_STOP:{http_status}', 'wait_seconds': 0.0}

        if http_status != 429:
            is_transport_or_5xx = (http_status is None) or (500 <= http_status < 600)
            if http_status == 200:
                self.consecutive_429 = 0
                self.consecutive_transport_errors = 0
                self._outcomes.append((mono_now, False))
                self._prune(mono_now)
                return {'action': 'CONTINUE', 'reason': None, 'wait_seconds': 0.0}
            self._outcomes.append((mono_now, False))
            self._prune(mono_now)
            if sustained and is_transport_or_5xx:
                self.consecutive_transport_errors += 1
                if self.consecutive_transport_errors >= MAX_CONSECUTIVE_TRANSPORT_ERRORS:
                    return {
                        'action': 'STOP',
                        'reason': 'PROTECTIVE_TRANSPORT_STOP:CONSECUTIVE_LIMIT',
                        'wait_seconds': 0.0,
                        'consecutive_transport_errors': self.consecutive_transport_errors,
                    }
                if remaining_budget <= 0:
                    return {'action': 'STOP', 'reason': 'REQUEST_LIMIT', 'wait_seconds': 0.0}
                if self.consecutive_transport_errors >= 3:
                    wait_seconds = min(
                        TRANSPORT_MAX_WAIT_SECONDS,
                        TRANSPORT_BASE_WAIT_SECONDS * (2 ** min(self.consecutive_transport_errors - 3, 5)),
                    )
                    if remaining_grant_seconds <= wait_seconds + 2.0:
                        return {
                            'action': 'STOP',
                            'reason': 'DURATION_LIMIT',
                            'wait_seconds': 0.0,
                            'consecutive_transport_errors': self.consecutive_transport_errors,
                        }
                    self.cooldown_until_mono = max(self.cooldown_until_mono, mono_now + wait_seconds)
                    return {
                        'action': 'WAIT',
                        'reason': 'TRANSPORT_OUTAGE_CIRCUIT_BREAKER',
                        'wait_seconds': wait_seconds,
                        'consecutive_transport_errors': self.consecutive_transport_errors,
                    }
            return {'action': 'CONTINUE', 'reason': None, 'wait_seconds': 0.0}

        # Non-sustained scopes preserve strict fail-closed stop on 429.
        if not sustained:
            return {'action': 'STOP', 'reason': 'PROTECTIVE_HTTP_STOP:429', 'wait_seconds': 0.0}

        self.consecutive_429 += 1
        self._outcomes.append((mono_now, True))
        total, hits, ratio = self.window_stats(mono_now)

        if self.consecutive_429 >= self.max_consecutive_429:
            return {
                'action': 'STOP',
                'reason': 'PROTECTIVE_HTTP_STOP:429_CONSECUTIVE_LIMIT',
                'wait_seconds': 0.0,
                'consecutive_429': self.consecutive_429,
            }

        if total >= self.min_window_samples and ratio > self.max_window_ratio:
            return {
                'action': 'STOP',
                'reason': 'PROTECTIVE_HTTP_STOP:429_WINDOW_RATIO_EXCEEDED',
                'wait_seconds': 0.0,
                'window_total': total,
                'window_429': hits,
                'window_ratio': ratio,
            }

        if remaining_budget <= 0:
            return {'action': 'STOP', 'reason': 'REQUEST_LIMIT', 'wait_seconds': 0.0}

        kind, ra_seconds = parse_retry_after(retry_after_header, now_utc)
        if kind == 'VALID' and ra_seconds > self.max_wait_seconds:
            # Never retry early when exchange asks for longer than MAX_WAIT_SECONDS.
            return {
                'action': 'STOP',
                'reason': 'PROTECTIVE_HTTP_STOP:429_RETRY_AFTER_EXCEEDS_MAX_WAIT',
                'wait_seconds': 0.0,
                'retry_after_seconds': ra_seconds,
            }

        exp_wait = min(self.max_wait_seconds, self.base_seconds * (3 ** (self.consecutive_429 - 1)))
        if kind == 'VALID':
            wait_seconds = min(self.max_wait_seconds, max(exp_wait, ra_seconds))
        elif kind == 'INVALID':
            wait_seconds = min(self.max_wait_seconds, max(exp_wait, self.invalid_retry_after_floor))
        else:
            wait_seconds = exp_wait

        if wait_seconds >= remaining_grant_seconds:
            return {
                'action': 'STOP',
                'reason': 'DURATION_LIMIT_DURING_429_BACKOFF',
                'wait_seconds': 0.0,
                'requested_wait_seconds': wait_seconds,
            }

        self.cooldown_until_mono = max(self.cooldown_until_mono, mono_now + wait_seconds)
        return {
            'action': 'WAIT',
            'reason': None,
            'wait_seconds': wait_seconds,
            'retry_after_kind': kind,
            'retry_after_seconds': ra_seconds,
            'consecutive_429': self.consecutive_429,
            'cooldown_until_mono': self.cooldown_until_mono,
        }

    def pending_cooldown_seconds(self, mono_now: float) -> float:
        return max(0.0, self.cooldown_until_mono - mono_now)

    def wait_sliced(
        self,
        wait_seconds: float,
        *,
        remaining_fn,
        heartbeat_fn,
        sleep_fn=time.sleep,
        mono_fn=time.monotonic,
        slice_seconds: float = 1.0,
    ) -> None:
        """Sleep in short slices checking revocation/expiry/stop and emitting backoff heartbeats only."""
        end = mono_fn() + max(0.0, wait_seconds)
        while True:
            now = mono_fn()
            if now >= end:
                break
            left = remaining_fn()
            if now - self.last_heartbeat_mono >= self.heartbeat_interval_seconds:
                heartbeat_fn(max(0.0, end - now))
                self.last_heartbeat_mono = now
            step = min(end - now, left, slice_seconds)
            if step <= 0:
                break
            sleep_fn(step)
        remaining_fn()
