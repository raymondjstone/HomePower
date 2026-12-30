"""The readings the decisions are made with: a battery's own without its flicker and its short gaps (#1184, #1185).

A level on the edge of a point is read as 59, 60, 59, 60, and one that is missing for a single reading is no level at all: at a
limit each of them stopped and started the battery again; so did a power, or a grid meter, missing once. What is shown and recorded stays the reading itself.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from .models import Actual

TURN_S = 300.0      # a step back of a point or less counts once it has lasted this long
GAP_S = 120.0       # a level that is missing: the last one stands in for it this long
POWER_GAP_S = 60.0  # and a power (a battery's, its panels', the grid's), which changes faster


@dataclass(slots=True)
class _Level:
    soc: float
    seen: float                     # when it was last read
    up: bool | None = None          # the way it last moved (None = not moved yet)
    back: float | None = None       # since when it has been read a little back from there


@dataclass(slots=True)
class Steady:
    levels: dict[str, _Level] = field(default_factory=dict)
    powers: dict[tuple[str, str], tuple[float, float]] = field(default_factory=dict)       # (battery, field) -> its last reading, when
    whole: dict[str, tuple[Actual, float]] = field(default_factory=dict)                   # battery -> what was last decided with, when

    def reading(self, did: str, act: Actual, now: float) -> Actual:
        """A battery's reading to decide with. One that did not answer once or twice goes on with what it was doing: left out at
        once, the others took its share of the limits on top (#1186). (Nothing is sent to it meanwhile: that goes by the reading itself.)"""
        if not act.online:
            last = self.whole.get(did)
            return last[0] if last is not None and not act.gone and now - last[1] <= POWER_GAP_S else act
        known: dict[str, Any] = {k: self.power(did, k, getattr(act, k), now) for k in ("power_w", "pv_w")}
        got = replace(act, soc=self.level(did, act.soc, now), **known)
        self.whole[did] = (got, now)
        return got

    def power(self, did: str, name: str, w: float | None, now: float) -> float | None:
        if w is not None:
            self.powers[did, name] = (w, now)
            return w
        last = self.powers.get((did, name))
        return last[0] if last is not None and now - last[1] <= POWER_GAP_S else None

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
        self.whole.pop(did, None)
        for k in [k for k in self.powers if k[0] == did]:
            del self.powers[k]
