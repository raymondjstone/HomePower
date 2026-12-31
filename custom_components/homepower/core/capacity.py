"""Battery health (HA-free): the usable capacity measured from long charge and discharge runs, and a warning when it, or the
state of health the battery reports, has fallen well below what the battery should hold.

A run is a stretch of charging (or of discharging) that moves the charge level a long way. The energy that went in (or out),
divided by how far the charge level moved, is what the whole battery holds: 6 kWh moving it 60 points means 10 kWh. A pause of
a few minutes does not end a run; a change of direction, a long pause or a gap in the readings does.

Charging reads high and discharging low, by what is lost on the way in and on the way out (10 to 20% each on real batteries).
Each kind has its own median, and the capacity is the geometric mean of the two, in which like losses cancel. One median over
both followed whichever kind came last: the same battery read 15% too much after a week of night charges, or 17% too little.
A battery with one kind only (charged in one go each night, used in short stretches) has nothing to cancel them with, so
half of its measured round trip is taken for the losses of that kind (#795)."""
from __future__ import annotations

from collections.abc import Callable
from math import sqrt
from statistics import median
from typing import Any

from .energy import finite, is_day

MIN_SWING = 30          # points of charge a run must move to give an estimate
IDLE_W = 50             # below this the battery is neither charging nor discharging
PAUSE_S = 900           # a pause inside a run is allowed this long
GAP_S = 180             # readings further apart than this end the run (the energy between them is not known)
KEEP = 12               # estimates kept per battery, of each kind (charging, discharging)
LATEST = 6              # the newest of each kind the figure is taken from
NEED = 3                # estimates needed before a measured capacity is given
LOW_SHARE = 0.8         # a measured capacity below this share of the one set is warned about
OUT_ONLY = 0.8          # ... with only discharging runs to go by, below this part of that share: they read this low on a good battery
ONE_WAY = (0.85, 1.0)   # what one way may be taken to keep: a lower round trip is mostly idle use, which a long run has little of
CHARGING, DISCHARGING, UNKNOWN = 1, -1, 0      # an estimate's kind (unknown: saved before it was recorded)
LOW_SOH = 70            # a reported state of health below this is warned about
JUMP_PTS = 3            # charge-level points a step may move beyond what its energy could (whole-point steps, a late update)


class CapacityLog:
    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.est: dict[str, list[tuple[str, float, int]]] = {}
        for did, rows in (data or {}).items() if isinstance(data, dict) else ():
            good = [(r[0], finite(r[1]), r[2] if len(r) == 3 and r[2] in (CHARGING, DISCHARGING) else UNKNOWN) for r in rows
                    if isinstance(r, (list, tuple)) and len(r) in (2, 3) and is_day(r[0]) and finite(r[1], -1.0) > 0] if isinstance(rows, list) else []
            if good:
                self.est[str(did)] = self._newest(good)
        self._run: dict[str, dict[str, Any]] = {}
        from .baddata import NONE
        self.bad = NONE           # periods marked as bad data (#285): estimates from those days are left out (set by the coordinator)

        self.round_trip: Callable[[str], float | None] = lambda did: None       # a battery's round trip in % (set by the coordinator)

    @staticmethod
    def _newest(rows: list[tuple[str, float, int]]) -> list[tuple[str, float, int]]:
        """The newest KEEP of each kind, in order: daily charges must not push the rarer long discharges out."""
        seen: dict[int, int] = {}
        out = []
        for r in reversed(rows):
            seen[r[2]] = seen.get(r[2], 0) + 1
            if seen[r[2]] <= KEEP:
                out.append(r)
        return out[::-1]

    def observe(self, did: str, day: str, now_s: float, soc: float | None, power_w: float | None, capacity_wh: float) -> float | None:
        """One reading (power + charging, - discharging). Returns the new estimate in Wh when this reading ended a run that gave one."""
        run = self._run.get(did)
        if soc is None or power_w is None:
            return self._finish(did, day, capacity_wh) if run else None      # no reading: the run cannot go on
        sign = 1 if power_w > IDLE_W else -1 if power_w < -IDLE_W else 0
        done = None
        if run is not None and now_s - run["t"] > GAP_S:
            done = self._finish(did, day, capacity_wh)        # what came before the gap still counts
            run = None
        if run is not None:
            dt = now_s - run["t"]
            run["t"] = now_s
            if sign == run["dir"]:
                step_wh = abs(power_w) * dt / 3600
                if capacity_wh > 0 and abs(soc - run["soc"]) > step_wh / (0.3 * capacity_wh) * 100 + JUMP_PTS:
                    # the charge level jumped further than that energy could move even the smallest battery believed (an X1
                    # recalibrating from 70 % to 56 % in half a minute): this run's swing is not energy, so it is dropped
                    del self._run[did]
                    return done
                run["wh"] += step_wh
                run["soc"], run["idle"] = soc, 0.0
                return None
            if sign == 0:
                if abs(soc - run["soc"]) > 1:
                    # the charge level moves while the power reads idle: the power readings miss what it does (an X1's
                    # battery-power register can read 0 W while its charge falls), so this run's energy is not known
                    del self._run[did]
                    return done
                run["idle"] += dt
                if run["idle"] <= PAUSE_S:
                    return None
            est = self._finish(did, day, capacity_wh)          # turned round, or paused too long
            if sign:
                self._start(did, sign, soc, now_s)
            return est
        if sign:
            self._start(did, sign, soc, now_s)
        return done

    def _start(self, did: str, sign: int, soc: float, now_s: float) -> None:
        self._run[did] = {"dir": sign, "soc0": soc, "soc": soc, "wh": 0.0, "t": now_s, "idle": 0.0}

    def _finish(self, did: str, day: str, capacity_wh: float) -> float | None:
        run = self._run.pop(did)
        swing = (run["soc"] - run["soc0"]) * run["dir"]
        if swing < MIN_SWING:
            return None
        cap = float(run["wh"] / (swing / 100))
        if not 0.3 * capacity_wh <= cap <= 1.5 * capacity_wh:
            return None              # far from anything this battery could be: a reading problem, not its capacity
        self.est[did] = self._newest(self.est.get(did, []) + [(day, round(cap), run["dir"])])
        return cap

    def _rows(self, did: str) -> list[tuple[str, float, int]]:
        """The estimates to go by: not those of days marked as bad, nor, once there are enough whose kind is known, the older
        ones (one of them among the newest kept the losses in the figure: 30 kWh for a battery of 25, #1296)."""
        rows = [r for r in self.est.get(did, []) if not self.bad.day(did, r[0])]
        known = [r for r in rows if r[2] != UNKNOWN]
        return known if len(known) >= NEED else rows

    def measured(self, did: str) -> float | None:
        """The usable capacity (Wh), once there are enough estimates: between what charging and what discharging give. With one
        kind only, the median of the latest less (or plus) the losses its round trip tells of; as it is while that is not
        known, or with too few estimates whose kind is."""
        rows = self._rows(did)
        into, out = ([r[1] for r in rows if r[2] == kind][-LATEST:] for kind in (CHARGING, DISCHARGING))
        if into and out and len(into) + len(out) >= NEED:
            return round(sqrt(median(into) * median(out)), 1)
        if len(rows) < NEED:
            return None
        m, one_way = float(median(r[1] for r in rows[-LATEST:])), self._one_way(did)
        if one_way and len(into) == len(rows[-LATEST:]):
            return round(m * one_way, 1)
        return round(m / one_way, 1) if one_way and len(out) == len(rows[-LATEST:]) else m

    def _one_way(self, did: str) -> float | None:
        """The part of the energy kept going one way: the square root of the round trip, within what is believable."""
        pct = self.round_trip(did)
        return min(ONE_WAY[1], max(ONE_WAY[0], sqrt(pct / 100))) if pct and pct > 0 else None

    def _out_only(self, did: str) -> bool:
        """Discharging runs only, with their losses still in the figure."""
        return self._one_way(did) is None and all(r[2] == DISCHARGING for r in self._rows(did))

    def warning(self, did: str, capacity_wh: float, soh: float | None = None) -> str | None:
        """Plain words when the battery holds clearly less than it should, else None."""
        m = self.measured(did)
        if m is not None and capacity_wh > 0 and m < LOW_SHARE * capacity_wh * (OUT_ONLY if self._out_only(did) else 1):
            return (f"its measured usable capacity is about {m / 1000:.1f} kWh, {round(100 * m / capacity_wh)}% of the "
                    f"{capacity_wh / 1000:.1f} kWh set for it. Check its state of health in the battery's own app, or set its capacity "
                    "to match so the plans use what it really holds")
        if soh is not None and soh < LOW_SOH:
            return f"it reports a state of health of {soh:g}%: it holds clearly less than when it was new"
        return None

    def resized(self, did: str, capacity_wh: float) -> None:
        """Another capacity was set for it. A pack was added (or taken away) when what was measured is far from that: it is of
        the battery as it was, and measuring starts again (#1013). Set to match what was measured, it stands."""
        m = self.measured(did)
        if m is None or not LOW_SHARE * capacity_wh <= m <= capacity_wh / LOW_SHARE:
            self.forget(did)

    def forget(self, did: str) -> None:
        self.est.pop(did, None)
        self._run.pop(did, None)

    def dump(self) -> dict[str, Any]:
        return {did: [list(r) for r in rows] for did, rows in self.est.items()}
