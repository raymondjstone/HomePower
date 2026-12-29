"""A grid reading brought up to date with what the batteries have done since it was taken (#739). HA-free.

Many meters give a reading every 10 to 60 s, and HomePower decides every 10 s. A battery that follows the grid works out what
the house needs from the reading and its own power, so both must be from the same moment: with an old reading and the power
now, the change it has just made is not in the reading yet and is asked for a second time, then taken back twice over. With a
meter that reads every 30 s or more the battery swung between full charge and full discharge.

A reading can also be later than its time says: a sensor that passes on what its meter showed 10 s before. That is found out here
too (#823): the house's own use is the reading less what the batteries take, and only with the right delay does it stay the same
while the batteries change what they do.
"""
from __future__ import annotations

from collections import deque

from .models import Actual, battery_ac_w

KEEP_S = 600.0
DELAYS_S = (0.0, 5.0, 10.0, 15.0, 20.0, 30.0)
SWING_W = 300.0         # the batteries must have changed by this much between two readings for them to tell anything
MIN_SWINGS = 6


def meter_net_w(a: Actual) -> float:
    """What of a battery's power is taken from or given to the house (+ charging): charging from its own panels is neither."""
    pw = a.power_w or 0.0
    return pw - min(max(0.0, a.pv_w or 0.0), pw) if pw > 0 else pw


class GridLag:
    def __init__(self) -> None:
        self._seen: dict[str, deque[tuple[float, float]]] = {}
        self._forget("")

    def _forget(self, source: str) -> None:
        self.delay_s = 0.0                       # how much later than its time says the reading is (0 = not late, or not known)
        self._source = source
        self._wrong = dict.fromkeys(DELAYS_S, 0.0)      # delay -> how much the house's use would have jumped about with it
        self._swings = 0
        self._last: tuple[float, float, dict[float, float]] | None = None      # the last reading: when, W, the batteries' power by delay

    def learn(self, source: str, grid_w: float | None, age_s: float | None, now_s: float, span_s: float = 0.0) -> None:
        """Each cycle, after note() and before now_w(): is the reading later than its time says? source: which meter it is from
        (another one is learned anew). An average (span_s) tells nothing."""
        if source != self._source:
            self._forget(source)
        if grid_w is None or span_s > 0:
            return
        end = now_s - max(0.0, age_s or 0.0)
        last = self._last
        if last is not None and end - last[0] < 1.0:
            return                               # the same reading again
        net = {d: sum(self._at(rows, end - d) for rows in self._seen.values()) for d in DELAYS_S}
        self._last = (end, grid_w, net)
        if last is None or end - last[0] > 60.0 or max(abs(net[d] - last[2][d]) for d in DELAYS_S) < SWING_W:
            return
        for d in DELAYS_S:
            self._wrong[d] = 0.9 * self._wrong[d] + abs((grid_w - last[1]) - (net[d] - last[2][d]))
        self._swings += 1
        best = min(DELAYS_S, key=lambda d: (self._wrong[d], d))
        if self._swings >= MIN_SWINGS and self._wrong[best] < 0.5 * self._wrong[self.delay_s]:
            self.delay_s = best

    def note(self, now_s: float, actuals: dict[str, Actual], ages: dict[str, float] | None = None) -> None:
        """Each cycle, before the reading is used. A battery with no reading of its power starts again. ages: how old a
        battery's own reading is (s), where that is known: one from a cloud can be as old as the grid reading, and is then
        from the same moment, so there is nothing to add for it (#741)."""
        for did in [d for d in self._seen if d not in actuals]:
            del self._seen[did]
        for did, a in actuals.items():
            if not a.online or a.power_w is None:
                self._seen.pop(did, None)
                continue
            rows = self._seen.setdefault(did, deque())
            at = now_s - max(0.0, (ages or {}).get(did, 0.0))
            while rows and rows[-1][0] >= at - 0.5:         # the same reading again (its age is worked out anew each time)
                rows.pop()
            # what the meter sees of it is its AC side: charging more from its own panels leaves less of their power for the
            # house (counted as no change, it was asked for again at each reading and swung, #1034)
            rows.append((at, -battery_ac_w(a)))
            while len(rows) > 1 and rows[0][0] < now_s - KEEP_S:      # (the newest stays, however old: an idle battery reports nothing new)
                rows.popleft()

    @staticmethod
    def _at(rows: deque[tuple[float, float]], t: float) -> float:
        """Its power at that moment, between the two readings around it (before the first: the first)."""
        after = rows[-1]
        for row in reversed(rows):
            if row[0] <= t:
                span = after[0] - row[0]
                return row[1] + (after[1] - row[1]) * ((t - row[0]) / span if span > 0 else 0.0)
            after = row
        return after[1]

    def _mean(self, rows: deque[tuple[float, float]], a: float, b: float) -> float:
        """Its average power from a to b."""
        if b <= a:
            return self._at(rows, b)
        pts = [(a, self._at(rows, a)), *(r for r in rows if a < r[0] < b), (b, self._at(rows, b))]
        return sum((x[1] + y[1]) / 2 * (y[0] - x[0]) for x, y in zip(pts, pts[1:])) / (b - a)

    def now_w(self, grid_w: float | None, age_s: float | None, now_s: float, span_s: float = 0.0) -> float | None:
        """The reading, with each battery's change in power since it was taken added (age None: read just now). span_s: it is
        an average over that long before then (worked out from an energy counter)."""
        late = max(0.0, age_s or 0.0) + (self.delay_s if span_s <= 0 else 0.0)
        if grid_w is None or (late <= 0 and span_s <= 0):
            return grid_w
        end = now_s - late
        return grid_w + sum(rows[-1][1] - self._mean(rows, end - span_s, end) for rows in self._seen.values())
