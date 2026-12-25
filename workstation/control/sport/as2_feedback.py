"""Track sport feedback interruptions independently of video delivery."""

from collections import deque
from time import monotonic


class FeedbackTiming:
    stable_seconds = 90

    def __init__(self, pause_gap):
        self.pause_gap = pause_gap
        self.last_sport = self.last_recovery = None
        self.gap_ms = self.last_gap_ms = None
        self.max_gap_ms = self.interruptions = 0
        self.recent_gaps = deque(maxlen=100)
        self.reduced_until = 0

    def sport_frame(self, now):
        previous, self.last_sport = self.last_sport, now
        if previous is None:
            return
        gap = now - previous
        self.gap_ms = round(gap * 1000)
        self.max_gap_ms = max(self.max_gap_ms, self.gap_ms)
        if gap > self.pause_gap:
            self.interruptions += 1
            self.recent_gaps.append(now)
            self.last_gap_ms = self.gap_ms
            recent = self.last_recovery is not None and now - self.last_recovery < 60
            if recent or now < self.reduced_until:
                self.reduced_until = now + self.stable_seconds
            self.last_recovery = now

    def stats(self):
        now = monotonic()
        age = now - self.last_sport if self.last_sport is not None else 0
        interrupted = age > self.pause_gap
        return dict(sport_gap_ms=self.gap_ms, max_sport_gap_ms=self.max_gap_ms,
                    sport_interruptions=self.interruptions + int(interrupted),
                    interruptions_60s=sum(t > now - 60 for t in self.recent_gaps) + int(interrupted),
                    reduced=now < self.reduced_until,
                    last_interruption_ms=round(age * 1000) if interrupted else self.last_gap_ms)
