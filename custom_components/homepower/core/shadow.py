"""What would have happened if HomePower had controlled a monitor-only battery (HA-free).

Every cycle the decision engine is also run as if every battery could be controlled. For a monitor-only battery the power
it would have been told to use is set against the power it really used. The difference is energy that would have gone
into (or come out of) the battery instead, so bought from (or sold to) the grid at that moment's price. A "virtual" battery
follows the real one with that difference on top, kept between its lowest charge and full, so the would-be battery never
holds more than it can.

It is an estimate, and the view says so: losses in the battery are left out, and so is anything the battery's own logic
would have done differently later because of a different charge level (the virtual battery carries the difference
forward until its own control has filled or emptied it, and what it holds at the end is reported apart rather than given a
price)."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .energy import is_day

MAX_STEP_S = 60.0      # a longer gap between readings (offline, a restart) is not counted


class ShadowLog:
    KEEP_DAYS = 14

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.days: dict[str, dict[str, dict[str, float]]] = {}      # day -> battery -> {"c": cost, "e": kWh moved, "s": seconds}
        self.offset: dict[str, float] = {}                         # battery -> kWh the would-be battery holds more than the real one
        self._last: dict[str, float] = {}
        src = data if isinstance(data, dict) else {}
        for day, devs in (src.get("days") or {}).items() if isinstance(src.get("days"), dict) else ():
            for did, r in (devs.items() if isinstance(devs, dict) and is_day(day) else ()):
                try:
                    row = {k: float(r[k]) for k in ("c", "e", "s")}
                except (KeyError, TypeError, ValueError):
                    continue                                            # a damaged day is dropped, never fatal
                if all(abs(v) < float("inf") for v in row.values()):     # ("nan" or "inf": the view's sums would be NaN)
                    self.days.setdefault(day, {})[did] = row
        for did, v in (src.get("offset") or {}).items() if isinstance(src.get("offset"), dict) else ():
            if isinstance(v, (int, float)) and v == v and abs(v) != float("inf"):
                self.offset[did] = float(v)

    def dump(self) -> dict[str, Any]:
        return {"days": self.days, "offset": self.offset}

    def forget(self, did: str) -> None:
        for devs in self.days.values():
            devs.pop(did, None)
        self.offset.pop(did, None)
        self._last.pop(did, None)

    def add(self, day: str, did: str, wall: float, want_w: float | None, actual_w: float | None, soc: float | None,
            capacity_wh: float, min_soc: float, price: float | None, export_price: float | None, grid_w: float | None,
            full_pct: float = 100.0) -> None:
        """One reading. `want_w` = what HomePower would have set (+ charging; None = left to its own control, i.e. doing what it
        does), `actual_w` what it did; prices in main units per kWh; `grid_w` the house's grid power (+ importing); `full_pct`: where it
        stops charging, its own charge limit if it has one (#1059)."""
        last, self._last[did] = self._last.get(did), wall
        if last is None or actual_w is None or soc is None or capacity_wh <= 0 or price is None:
            return
        dt = wall - last
        if dt <= 0 or dt > MAX_STEP_S:
            return
        delta_w = 0.0 if want_w is None else want_w - actual_w
        stored = soc / 100 * capacity_wh / 1000
        # its range: from its lowest charge (or lower, where the real one already is: its own reserve may be set lower) to full
        lo, hi = min(min_soc / 100 * capacity_wh / 1000, stored), max(full_pct / 100 * capacity_wh / 1000, stored)
        virtual = min(hi, max(lo, stored + self.offset.get(did, 0.0)))     # the real battery moved: keep the would-be one in range
        new = min(hi, max(lo, virtual + delta_w * dt / 3.6e6))
        if want_w is None and (soc >= full_pct or soc <= min_soc):
            new = stored        # its own control filled (or emptied) the real one, and would have the would-be one too (#1297)
        moved = new - virtual
        self.offset[did] = new - stored
        # more charging = more bought (or less sold); more discharging = less bought (or more sold): the part that changes what is
        # bought at the import price, the part that changes what is sold at the export price. HomePower aims for a grid near zero,
        # so a few watts either side must not decide the price of all of it (#1313)
        rate = price
        if grid_w is not None and export_price is not None:
            w = 0.0 if want_w is None else moved * 3.6e6 / dt
            bought = (max(0.0, grid_w + w) - max(0.0, grid_w)) / w if w else float(grid_w >= 0)
            rate = bought * price + (1.0 - bought) * export_price
        r = self.days.setdefault(day, {}).setdefault(did, {"c": 0.0, "e": 0.0, "s": 0.0})
        r["c"] += moved * rate
        r["e"] += abs(moved)
        r["s"] += dt
        for old in sorted(self.days)[:-self.KEEP_DAYS]:
            del self.days[old]

    def view(self, did: str, now: datetime, days: int = 7) -> dict[str, Any] | None:
        """The last `days` days for one battery: per day the cost difference (negative = following HomePower would have
        saved money) and the energy it would have moved differently, the total, and what the would-be battery holds more
        (or less) now. None while nothing has been recorded."""
        keys = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days - 1, -1, -1)]
        found = [(k, r) for k in keys if (r := self.days.get(k, {}).get(did))]
        if not found:
            return None
        cost = sum(r["c"] for _k, r in found)
        return {"days": [[k, round(r["c"], 2) + 0.0, round(r["e"], 2)] for k, r in found],      # (+ 0.0: never "-0.0")
                "cost": round(cost, 2) + 0.0, "kwh": round(sum(r["e"] for _k, r in found), 1),
                "hours": round(sum(r["s"] for _k, r in found) / 3600, 1), "held_kwh": round(self.offset.get(did, 0.0), 2) + 0.0}
