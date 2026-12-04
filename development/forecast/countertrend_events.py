"""Causal replay of the first eligible counter-trend episode."""
from dataclasses import dataclass, replace


LABEL_ID = 'FIRST_ELIGIBLE_EPISODE_CLOSE_0.5PCT_V2'
RESOLUTION_ID = 'FIRST_TERMINAL_CAUSE_CT07_V1'
CAUSES = ('RESUMPTION', 'REVERSAL', 'ENDED_WITHOUT_RESUMPTION')
ONGOING = 'ONGOING'
LABEL_THRESHOLD = .005
CONFIRM = 2
END = 4
REVERSE = 96


@dataclass
class Episode:
    onset: int
    confirmed: int
    peak: float
    streak: int
    level_streak: int = 2
    persistent: bool = False
    ended: int | None = None
    resumed: int | None = None
    reversed: int | None = None


@dataclass
class Tracker:
    direction: int
    level: float
    pivot: float
    active: Episode | None = None
    first: int | None = None
    pending_strong: int = 0
    pending_peak: float = 0.
    retreat: int = 0
    restore: int = 0
    edges: int = 0
    last_intrabar_touch: int | None = None
    confirmed_count: int = 0

    def advance(self, index, close, high, low):
        sign = self.direction
        if self.active is None and self.first is None:
            self.pivot = max(self.pivot, close) if sign == 1 else min(self.pivot, close)
        move = -sign*(close/self.pivot-1)
        extreme = -sign*((low if sign == 1 else high)/self.pivot-1)
        if extreme >= self.level:
            self.edges += 1
            self.last_intrabar_touch = index
        if self.active is None:
            if move < self.level:
                self.first = None
                self.pending_strong = 0
                return None
            self.pending_strong = self.pending_strong+1 if move >= 2*self.level else 0
            if self.first is None:
                self.first = index
                self.pending_peak = move
                return None
            self.active = Episode(self.first, index, max(move, self.pending_peak), self.pending_strong)
            self.confirmed_count += 1
            self.first = None
            self.pending_strong = 0
            self.retreat = self.restore = 0
            return self.active
        event = self.active
        event.peak = max(event.peak, move)
        self.retreat = self.retreat+1 if move <= self.level/2 else 0
        self.restore = self.restore+1 if move <= 0 else 0
        event.streak = event.streak+1 if move >= 2*self.level else 0
        event.level_streak = event.level_streak+1 if move >= self.level else 0
        event.persistent |= event.level_streak >= 4
        if event.reversed is None and event.streak >= REVERSE:
            event.reversed = index
        if self.restore >= END and event.resumed is None:
            event.resumed = index
        if self.retreat >= END:
            event.ended = index
            self.active = None
            self.pivot = close
        return None

    @property
    def phase(self):
        return ('ACTIVE' if self.active is not None else
                'PENDING' if self.first is not None else 'QUIET')

    def fork(self):
        return replace(self, active=replace(self.active) if self.active else None)


def backward(rows, sign, level):
    if not sign:
        return None
    tracker = Tracker(sign, level, rows[0].close)
    for i, row in enumerate(rows):
        tracker.advance(i, row.close, row.high, row.low)
    return tracker


def evidence(tracker, rows, source_sha256):
    if tracker is None:
        return dict(phase='UNDEFINED_ANCHOR')

    def at(index):
        return rows[index].close_at if index is not None else None

    phase = ('INTRABAR_PENDING' if tracker.phase == 'QUIET' and tracker.last_intrabar_touch == len(rows)-1
             else tracker.phase)
    return dict(phase=phase, source_sha256=source_sha256, visible_bars=len(rows),
                threshold_touches=tracker.edges, prior_confirmed_events=tracker.confirmed_count,
                last_intrabar_touch_at=at(tracker.last_intrabar_touch),
                active_onset_at=at(tracker.active.onset) if tracker.active else None,
                pending_first_breach_at=at(tracker.first))


def label(tracker, history_count, gap, future):
    count = len(future)
    meta = dict(event=None, onset=None, duration=None, censored=None, magnitude=None,
                resumed=None, reversal=None, reversal_state='NOT_CONFIRMABLE',
                horizon_can_confirm_reversal=count >= REVERSE,
                resolution=None, resolution_time=None, phase='UNDEFINED_ANCHOR',
                onset_state='UNDEFINED_ANCHOR', continuation=None, ending=None,
                additional_target_events=0)
    if tracker is None:
        return dict(meta, kind='UNDEFINED_ANCHOR')
    tracker = tracker.fork()
    old, phase = tracker.active, tracker.phase
    if phase == 'QUIET' and tracker.last_intrabar_touch == history_count-1:
        phase = 'INTRABAR_PENDING'
    first_target = history_count+len(gap)
    last = first_target+count-1
    gap_episode = False
    for i, row in enumerate(gap, history_count):
        new = tracker.advance(i, row.close, row.high, row.low)
        gap_episode |= (new is not None or tracker.first is not None or tracker.active is not None
                        or tracker.last_intrabar_touch == i)
    selected = None
    extra = 0
    for i, row in enumerate(future, first_target):
        new = tracker.advance(i, row.close, row.high, row.low)
        if new is not None and new.onset >= first_target:
            if selected is None:
                selected = new
            else:
                extra += 1
    meta.update(phase=phase, gap_episode=gap_episode, additional_target_events=extra)
    if phase == 'ACTIVE':
        if old.ended is not None and old.ended < first_target:
            return dict(meta, kind='EXCLUDED', onset_state='EXISTING_ENDED_IN_GAP')
        return dict(meta, kind='EXCLUDED', onset_state='EXISTING_EPISODE_AT_ISSUANCE',
                    continuation=old.ended is None or old.ended >= first_target+4,
                    ending=old.ended is not None)
    if phase in ('PENDING', 'INTRABAR_PENDING') or gap_episode:
        return dict(meta, kind='EXCLUDED', onset_state='EPISODE_IN_GAP_OR_PENDING_AT_ISSUANCE')
    if selected is None:
        if tracker.first is not None:
            return dict(meta, kind='UNCONFIRMED', onset_state='ONSET_RIGHT_CENSORED',
                        reversal_state='NOT_CONFIRMABLE')
        return dict(meta, kind='NOISE', event=False, onset_state='DID_NOT_OCCUR',
                    resumed=False, reversal=False, reversal_state='NOT_OCCURRED')
    if selected.reversed is not None:
        reversal = 'CONFIRMED'
    elif selected.ended is not None:
        reversal = 'NOT_OCCURRED'
    elif last-selected.onset+1 < REVERSE:
        reversal = 'NOT_CONFIRMABLE'
    else:
        reversal = 'RIGHT_CENSORED'
    end = selected.ended if selected.ended is not None else last
    terminal = [(at, priority, cause) for priority, (at, cause) in enumerate(
        ((selected.resumed, 'RESUMPTION'), (selected.reversed, 'REVERSAL'),
         (selected.ended, 'ENDED_WITHOUT_RESUMPTION'))) if at is not None]
    # Recovery and ordinary exit can be confirmed on the same close. Record
    # the more specific recovery cause at the same exposure cutoff.
    resolved_at, _, resolution = min(terminal, default=(end, 0, ONGOING))
    return dict(meta, kind='REVERSAL' if reversal == 'CONFIRMED' else
                'PERSISTENT' if selected.persistent else 'EFFECTIVE',
                event=True, onset=selected.onset-first_target, onset_state='CONFIRMED_IN_TARGET',
                duration=end-selected.onset, censored=selected.ended is None, magnitude=selected.peak,
                resumed=selected.resumed is not None, reversal_state=reversal,
                reversal=True if reversal == 'CONFIRMED' else False if reversal == 'NOT_OCCURRED' else None,
                resolution=resolution, resolution_time=resolved_at-selected.onset,
                resolution_censored=resolution == ONGOING)
