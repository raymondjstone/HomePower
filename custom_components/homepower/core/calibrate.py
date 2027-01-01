"""Charging a battery that is overdue a full charge to 100 % by itself, and emptying it first where that is asked for (#1250).
HA-free: it keeps whose turn it is and how far that got; the engine (core/engine.py) turns it into orders.

One battery at a time, so the others go on running the house. A battery's turn ends when it has read full (core/extras.FullCharge
then no longer counts it as overdue). One that takes no more though told to charge is most likely at a charge limit set in its own
app: that is said once, and it is left alone for RETRY_DAYS. So is one whose charging hours are too few to fill it (FILL_MAX_S), which
would keep the others waiting for good (#1255). Emptying ends at EMPTY_PCT, when it gives no more, or after EMPTY_MAX_S,
whichever comes first: the full charge must never wait for it for good."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

from .energy import finite, is_day

EMPTY, CHARGE = "empty", "charge"
EMPTY_PCT = 1.0                # as good as empty: the last point may never be read
EMPTY_MAX_S = 48 * 3600.0
FILL_MAX_S = 72 * 3600.0       # three nights
STALL_CHARGE_S = 45 * 60.0     # told to charge this long, taking nothing and not rising: it takes no more (within the shortest cheap hours, #1258)
STALL_EMPTY_S = 3 * 3600.0     # told to discharge this long with the level not falling: it gives no more (a small house takes 1 % an hour)
MAX_STEP_S = 120.0             # a longer gap (a restart, offline) is not counted as time it was told to
RETRY_DAYS = 7
GOAL_ID = "full charge"         # the goal made for a battery no goal or schedule of the user's charges


class Calibration:
    def __init__(self, data: Any = None) -> None:
        d = data if isinstance(data, dict) else {}      # (a damaged file: what reads is kept, never a failure to start)
        did, phase, stopped = d.get("did"), d.get("phase"), d.get("stopped")
        ok = isinstance(did, str) and bool(did) and phase in (EMPTY, CHARGE)
        self.did: str | None = did if ok else None
        self.phase: str = str(phase) if ok else CHARGE
        self.emptied = ok and d.get("emptied") is True
        self.age = max(0.0, finite(d.get("age"))) if ok else 0.0         # how long this phase has gone on, by its cycles: whatever the clock does
        self.stopped: dict[str, tuple[str, float, str]] = {           # battery -> the day, its level, "stopped" or "short"
            k: (v[0], finite(v[1]), "short" if v[2:] == ["short"] else "stopped") for k, v in (stopped if isinstance(stopped, dict) else {}).items()
            if isinstance(k, str) and isinstance(v, list) and len(v) in (2, 3) and is_day(v[0])}
        self._level: float | None = None        # where it got to, and how long it has been told to go on since
        self._told_s = 0.0
        self._top = max(0.0, finite(d.get("top"))) if ok else 0.0        # the highest it got to since its charge was due (#1263)
        self._last: float | None = None

    def dump(self) -> dict[str, Any]:
        return {"did": self.did, "phase": self.phase, "emptied": self.emptied, "age": self.age, "top": self._top,
                "stopped": {k: list(v) for k, v in self.stopped.items()}}

    def forget(self, did: str) -> None:
        self.stopped.pop(did, None)
        if self.did == did:
            self._end()

    def _end(self) -> None:
        self.did, self.phase, self.emptied = None, CHARGE, False
        self._restart()

    def _restart(self) -> None:
        self._level, self._told_s, self._top, self.age = None, 0.0, 0.0, 0.0

    def waiting(self, did: str, today: str) -> bool:
        """It took no more a few days ago: not tried again yet."""
        row = self.stopped.get(did)
        return row is not None and 0 <= (date.fromisoformat(today) - date.fromisoformat(row[0])).days < RETRY_DAYS

    def step(self, now_s: float, today: str, due: Iterable[str], free: set[str], can_empty: set[str], soc: float | None,
             told: str | None, bottom: float = 0.0) -> tuple[str, str, float | None] | None:
        """One cycle. `due`: the batteries overdue a full charge; `free`: those that can be told to charge now; `can_empty`: those
        to be emptied first; `soc` and `told` ("charge", "discharge" or None: also while energy does flow that way) are of the
        battery whose turn it is, and `bottom` the level its own settings let it go no lower than. Returns what changed:
        (battery, "emptying" / "charging" / "empty" / "not_empty" / "full" / "stopped" / "short", its level), or None."""
        late = list(due)
        dt = 0.0 if self._last is None else min(MAX_STEP_S, max(0.0, now_s - self._last))
        self._last = now_s
        self.age += dt
        bottom = max(EMPTY_PCT, bottom)
        for k in [k for k in self.stopped if k not in late]:
            del self.stopped[k]                          # full since (from the sun, or its limit raised), or the option is off
        did = self.did
        if did is not None and did not in late:
            self._end()
            return did, "full", soc
        if did is None or did not in free:
            nxt = next((k for k in late if k in free and not self.waiting(k, today)), None)
            if nxt is None:
                return None                              # (one that is offline for now keeps its turn)
            self._end()
            self.did = nxt
            # (emptied first, it did not get full in time: charged from where it is this time, or it never would be, #1331)
            short = self.stopped.get(nxt, ("", 0.0, ""))[2] == "short"
            self.phase = EMPTY if nxt in can_empty and not short else CHARGE
            return nxt, "emptying" if self.phase == EMPTY else "charging", None
        if self.phase == EMPTY:
            if did not in can_empty:                     # the choice was taken back, or it cannot be told to discharge any more
                self.phase = CHARGE
                self._restart()
                return did, "charging", soc
            stuck = self._stuck(soc, told == "discharge", dt, -1) >= STALL_EMPTY_S
            if soc is not None and soc <= bottom or stuck or self.age >= EMPTY_MAX_S:
                self.phase = CHARGE
                self.emptied = soc is not None and (soc <= bottom or stuck)
                self._restart()
                return did, "empty" if self.emptied else "not_empty", soc
            return None
        if self._stuck(soc, told == "charge", dt, 1) >= STALL_CHARGE_S:
            self.stopped[did] = (today, float(soc or 0.0), "stopped")
            self._end()
            return did, "stopped", soc
        self._top = max(self._top, soc or 0.0)
        if self.age >= FILL_MAX_S:
            top = self._top
            self.stopped[did] = (today, top, "short")
            self._end()
            return did, "short", top
        return None

    def _stuck(self, soc: float | None, told: bool, dt: float, way: int) -> float:
        """How long it has been told to go on (`way`: 1 up, -1 down) without its level getting any further. One that went the
        other way since (it ran the house all evening before its charge) starts from where it is now (#1254)."""
        if soc is None:
            return 0.0
        if self._level is None or not -1 <= (soc - self._level) * way <= 0:
            self._level, self._told_s = soc, 0.0
        elif told:
            self._told_s += dt
        return self._told_s
