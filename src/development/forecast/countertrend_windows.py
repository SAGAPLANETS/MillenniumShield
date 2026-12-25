"""Compare the archived 15m target with a genuinely immediate price window."""
from datetime import timedelta

from . import step05_offline as v2


ALIGNED = 'ALIGNED_15M_V2'
IMMEDIATE = 'IMMEDIATE_EXACT'
PROFILES = (ALIGNED, IMMEDIATE)
CADENCES = {'15m': timedelta(minutes=15), '1m': timedelta(minutes=1)}


def plan(issued_at, horizon, profile, truth_bar, reference_close_at=None):
    v2.require(horizon in v2.HORIZONS and profile in PROFILES and truth_bar in CADENCES,
               'UNKNOWN_WINDOW_CONTRACT')
    issued = v2.stamp(issued_at)
    width = CADENCES[truth_bar]
    if profile == ALIGNED:
        v2.require(truth_bar == '15m', 'V2_ALIGNED_REQUIRES_15M')
        closed = v2.stamp(reference_close_at) if reference_close_at else (
            issued.replace(minute=issued.minute//15*15, second=0, microsecond=0))
        start = closed+CADENCES['15m']
        v2.require(closed <= issued <= start and not (closed.minute % 15 or closed.second or closed.microsecond),
                   'ALIGNED_REFERENCE_CLOCK_INVALID')
        reason = None
    else:
        start = issued
        minute = width//timedelta(minutes=1)
        reason = ('EXACT_WINDOW_REQUIRES_FINER_TIMESTAMPED_TRUTH'
                  if issued.minute % minute or issued.second or issued.microsecond else None)
    return dict(profile=profile, horizon=horizon, truth_bar=truth_bar,
                issued_at=v2.iso(issued), target_start=v2.iso(start), target_end=v2.iso(start+v2.HORIZONS[horizon]),
                gap_seconds=(start-issued).total_seconds(),
                truth_contract='V2_FIRST_EPISODE' if profile == ALIGNED else 'PRICE_ANY_TOUCH_ONLY',
                finer_truth_requirement='TIMESTAMPED_TRADES_OR_SUBMINUTE_INTERVAL_WITH_EXACT_BOUNDARIES_AND_COVERAGE' if reason else None,
                status='BLOCKED' if reason else 'REQUIRES_COMPLETE_OBSERVED_WINDOW', reason=reason)
