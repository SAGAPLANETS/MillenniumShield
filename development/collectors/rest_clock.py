"""Record local UTC observations separately from monotonic measurements."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import time


# Tolerance for a discontinuity check between local clocks, in nanoseconds.
# It is never added to the receipt used by the exchange event-time gate.
MAX_CLOCK_RESIDUAL_NS = 100_000_000
MAX_SAMPLE_BRACKET_NS = 20_000_000
SOURCE = 'PYTHON_SYSTEM_UTC_BRACKETED_BY_MONOTONIC_NS'


@dataclass(frozen=True)
class ClockSample:
    utc: datetime
    before_ns: int
    after_ns: int

    def as_json(self):
        return dict(utc=self.utc.isoformat(timespec='microseconds'),
                    monotonic_before_ns=self.before_ns, monotonic_after_ns=self.after_ns)


def capture():
    before = time.monotonic_ns()
    utc = datetime.now(timezone.utc)
    after = time.monotonic_ns()
    return ClockSample(utc, before, after).as_json()


def parse_sample(item):
    try:
        utc = datetime.fromisoformat(item['utc'])
        before = item['monotonic_before_ns']
        after = item['monotonic_after_ns']
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError('INVALID_CLOCK_SAMPLE') from exc
    if utc.utcoffset() != timedelta(0) or type(before) is not int or type(after) is not int or not 0 <= before <= after:
        raise ValueError('INVALID_CLOCK_SAMPLE')
    return ClockSample(utc, before, after)


def qualification(samples):
    """Validate capture phases and report observed UTC/monotonic residuals."""
    parsed = [(name, parse_sample(item)) for name, item in samples.items()]
    if len(parsed) < 2:
        raise ValueError('CLOCK_PHASES_REQUIRED')
    errors = []
    residuals = []
    for name, sample in parsed:
        if sample.after_ns - sample.before_ns > MAX_SAMPLE_BRACKET_NS:
            errors.append(dict(code='UTC_CAPTURE_UNCERTAIN', phase=name))
    for (previous_name, previous), (name, current) in zip(parsed, parsed[1:]):
        wall_ns = ((current.utc-previous.utc) // timedelta(microseconds=1))*1000
        low_ns = current.before_ns-previous.after_ns
        high_ns = current.after_ns-previous.before_ns
        residuals.append(dict(start=previous_name, finish=name, wall_elapsed_ns=wall_ns,
                              monotonic_min_ns=low_ns, monotonic_max_ns=high_ns))
        if low_ns < 0:
            errors.append(dict(code='MONOTONIC_PHASE_ORDER', phase=name))
        elif wall_ns < 0 or not low_ns-MAX_CLOCK_RESIDUAL_NS <= wall_ns <= high_ns+MAX_CLOCK_RESIDUAL_NS:
            errors.append(dict(code='UTC_CLOCK_DISCONTINUITY', phase=name))
    return dict(source=SOURCE, utc_offset_correction_applied=False, absolute_calibration='NOT_ESTABLISHED',
                max_clock_residual_ns=MAX_CLOCK_RESIDUAL_NS, max_sample_bracket_ns=MAX_SAMPLE_BRACKET_NS,
                error=errors[0]['code'] if errors else None, errors=errors, samples=samples, residuals=residuals)
