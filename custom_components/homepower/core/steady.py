"""The charge level the decisions are made with: a battery's own reading without its flicker and its short gaps (#1184).

A level on the edge of a point is read as 59, 60, 59, 60, and one that is missing for a single reading is no level at all: at a
limit each of them stopped and started the battery again. What is shown and recorded stays the reading itself.
"""
from __future__ import annotations

from dataclasses import dataclass, field

TURN_S = 300.0      # a step back of a point or less counts once it has lasted this long
GAP_S = 120.0       # a level that is missing: the last one stands in for it this long


@dataclass(slots=True)
class _Level:
    soc: float
    seen: float                     # when it was last read
    up: bool | None = None          # the way it last moved (None = not moved yet)
    back: float | None = None       # since when it has been read a little back from there


@dataclass(slots=True)
class SteadySoc:
    levels: dict[str, _Level] = field(default_factory=dict)

    def level(self, did: str, soc: float | None, now: float) -> float | None:
        """The level to decide with, for this reading at `now` (seconds)."""
        x = self.levels.get(did)
        if soc is None:
            return x.soc if x is not None and now - x.seen <= GAP_S else None
        if x is None or now - x.seen > TURN_S:          # new, or not read for long: nothing to compare it with
            self.levels[did] = _Level(soc, now)
            return soc
        x.seen = now
        if soc == x.soc:
            x.back = None
        elif x.up in (None, soc > x.soc) or abs(soc - x.soc) > 1 or x.back is not None and now - x.back >= TURN_S:
            x.soc, x.up, x.back = soc, soc > x.soc, None
        elif x.back is None:
            x.back = now
        return x.soc

    def forget(self, did: str) -> None:
        self.levels.pop(did, None)
