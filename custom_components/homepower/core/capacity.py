"""Battery health (HA-free): the usable capacity measured from long charge and discharge runs, and a warning when it, or the
state of health the battery reports, has fallen well below what the battery should hold.

A run is a stretch of charging (or of discharging) that moves the charge level a long way. The energy that went in (or out),
divided by how far the charge level moved, is what the whole battery holds: 6 kWh moving it 60 points means 10 kWh. A pause of
a few minutes does not end a run; a change of direction, a long pause or a gap in the readings does. Charging reads a little
high and discharging a little low (losses inside the battery), so the median of several runs of both kinds is taken."""
from __future__ import annotations

from statistics import median
from typing import Any

from .energy import finite, is_day

MIN_SWING = 30          # points of charge a run must move to give an estimate
IDLE_W = 50             # below this the battery is neither charging nor discharging
PAUSE_S = 900           # a pause inside a run is allowed this long
GAP_S = 180             # readings further apart than this end the run (the energy between them is not known)
KEEP = 12               # estimates kept per battery
NEED = 3                # estimates needed before a measured capacity is given
LOW_SHARE = 0.8         # a measured capacity below this share of the one set is warned about
LOW_SOH = 70            # a reported state of health below this is warned about
JUMP_PTS = 3            # charge-level points a step may move beyond what its energy could (whole-point steps, a late update)


class CapacityLog:
    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.est: dict[str, list[tuple[str, float]]] = {}
        for did, rows in (data or {}).items() if isinstance(data, dict) else ():
            good = [(r[0], finite(r[1])) for r in rows if isinstance(r, (list, tuple)) and len(r) == 2 and is_day(r[0])
                    and finite(r[1], -1.0) > 0] if isinstance(rows, list) else []
            if good:
                self.est[str(did)] = good[-KEEP:]
        self._run: dict[str, dict[str, Any]] = {}
        from .baddata import NONE
        self.bad = NONE           # periods marked as bad data (#285): estimates from those days are left out (set by the coordinator)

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
        self.est[did] = (self.est.get(did, []) + [(day, round(cap))])[-KEEP:]
        return cap

    def measured(self, did: str) -> float | None:
        """The usable capacity (Wh): the median of the latest estimates, once there are enough of them."""
        rows = [r for r in self.est.get(did, []) if not self.bad.day(did, r[0])]
        return float(median(v for _d, v in rows[-6:])) if len(rows) >= NEED else None

    def warning(self, did: str, capacity_wh: float, soh: float | None = None) -> str | None:
        """Plain words when the battery holds clearly less than it should, else None."""
        m = self.measured(did)
        if m is not None and capacity_wh > 0 and m < LOW_SHARE * capacity_wh:
            return (f"its measured usable capacity is about {m / 1000:.1f} kWh, {round(100 * m / capacity_wh)}% of the "
                    f"{capacity_wh / 1000:.1f} kWh set for it. Check its state of health in the battery's own app, or set its capacity "
                    "to match so the plans use what it really holds")
        if soh is not None and soh < LOW_SOH:
            return f"it reports a state of health of {soh:g}%: it holds clearly less than when it was new"
        return None

    def forget(self, did: str) -> None:
        self.est.pop(did, None)
        self._run.pop(did, None)

    def dump(self) -> dict[str, Any]:
        return {did: [list(r) for r in rows] for did, rows in self.est.items()}
