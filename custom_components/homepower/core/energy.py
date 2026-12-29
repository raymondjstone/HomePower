"""Energy counters (for the HA Energy dashboard) and the savings ledger."""
from __future__ import annotations
from datetime import date, timedelta
from typing import Any

from .meter import MAX_HOME_W

MAX_GAP_S = 300  # don't integrate across gaps longer than this (restart, outage)


def finite(v: Any, default: float = 0.0) -> float:
    """A saved or measured number as a float; junk, null, NaN and infinity become `default` (they would poison totals for good)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if f == f and f not in (float("inf"), float("-inf")) else default


def is_day(d: Any) -> bool:
    """A saved record's day key as HomePower writes it (YYYY-MM-DD). Anything else (a damaged or hand-edited save) is dropped
    when loading: it would sort after every real day, so be taken as today, never be pruned, and count as a day of history."""
    if not isinstance(d, str) or len(d) != 10:
        return False
    try:
        return date.fromisoformat(d).isoformat() == d
    except ValueError:
        return False


class EnergyMeter:
    """Integrates power into lifetime kWh totals. Positive watts -> `<key>_in`, negative -> `<key>_out`."""

    def __init__(self, totals: dict[str, Any] | None = None) -> None:
        self.totals: dict[str, float] = {k: finite(v) for k, v in (totals or {}).items() if isinstance(k, str)}
        self._last: dict[str, tuple[float, float]] = {}

    def add(self, key: str, now_s: float, watts: float | None, bridge: bool = False) -> tuple[float, float]:
        """Record a reading; returns the (in, out) kWh added by this step. `bridge`: over a short time without a reading (up to
        MAX_GAP_S) the energy is counted from the reading before it to the one after it (#1022); else it is left out."""
        if watts is None or watts != watts or abs(watts) > MAX_HOME_W:      # no reading, NaN, infinity or a glitch: skipped, never integrated
            if not bridge:
                self._last.pop(key, None)
            return 0.0, 0.0
        last = self._last.get(key)
        self._last[key] = (now_s, watts)
        if last is None:
            return 0.0, 0.0
        dt = now_s - last[0]
        if dt <= 0 or dt > MAX_GAP_S:
            return 0.0, 0.0
        avg = (last[1] + watts) / 2
        kwh = abs(avg) * dt / 3.6e6
        d_in, d_out = (kwh, 0.0) if avg > 0 else (0.0, kwh)
        self.totals[f"{key}_in"] = self.totals.get(f"{key}_in", 0.0) + d_in
        self.totals[f"{key}_out"] = self.totals.get(f"{key}_out", 0.0) + d_out
        return d_in, d_out

    def count(self, key: str, kwh_in: float, kwh_out: float = 0.0) -> None:
        """Energy counters measured themselves, added to the totals as it is (not worked out from power)."""
        self._last.pop(key, None)
        self.totals[f"{key}_in"] = self.totals.get(f"{key}_in", 0.0) + kwh_in
        self.totals[f"{key}_out"] = self.totals.get(f"{key}_out", 0.0) + kwh_out

    def counted_to(self, key: str) -> float | None:
        """When this power was last read and counted (None: not since it began afresh)."""
        last = self._last.get(key)
        return None if last is None else last[0]

    def forget(self, key: str) -> None:
        """What had this key is gone: another given the same one starts from zero, with no reading before its own first."""
        self._last.pop(key, None)
        for end in ("_in", "_out"):
            self.totals.pop(key + end, None)

    def get(self, key: str) -> float:
        return self.totals.get(key, 0.0)


UNSEEN_KWH = 0.5     # a level this far (or 3 % of the battery) from what was counted is no rounding of a whole per cent, nor losses


class Ledger:
    """Estimated money saved by the batteries, per day (prices in pounds/euros per kWh).

    Each battery keeps a running average of what the energy now stored in it cost: grid charging adds its price, solar
    charging adds nothing, and the energy lost going in and out raises the average (the same money buys fewer usable
    kWh). The money is counted when the energy is *used*: every kWh discharged saves the price of the grid energy it
    replaced (or earns the export price, when it went out to the grid) minus what that kWh cost to store. So a night of
    cheap charging does not show as a loss the next morning; it shows as savings through the day as the charge is used."""

    KEEP_DAYS = 400

    def __init__(self, data: dict[str, Any] | None = None, stores: dict[str, Any] | None = None) -> None:
        self.days: dict[str, dict[str, float]] = {k: {kk: finite(vv) for kk, vv in v.items()} for k, v in (data or {}).items()
                                                  if isinstance(v, dict) and is_day(k)}
        # battery -> [kWh stored, cost per stored kWh]
        self.stores: dict[str, list[float]] = {k: [finite(v[0]), finite(v[1])] for k, v in (stores or {}).items() if isinstance(v, (list, tuple)) and len(v) == 2}

    def add(self, day: str, device_id: str, charged_kwh: float, grid_share: float, discharged_kwh: float,
            export_share: float, price: float | None, export_price: float, stored_kwh: float | None,
            first_cost: float | None = None, capacity_kwh: float = 0.0) -> float:
        """One step for one battery. `grid_share` = fraction of the charging that came from the grid (the rest was solar);
        `export_share` = fraction of the discharge that went out to the grid rather than into the house; `stored_kwh` =
        energy in the battery now, from its charge level (None if unknown); `first_cost` = what to assume the energy
        already in a battery cost when it is first seen (the cheapest rate around). Returns the savings this step added."""
        st = self.stores.get(device_id)
        if price is None:
            if st is not None and stored_kwh is not None:
                st[0] = stored_kwh             # follow the level; the cost per kWh is unchanged
            return 0.0
        if st is None:
            # (its level now already has this step's energy in it)
            st = self.stores[device_id] = [max(0.0, (stored_kwh or 0.0) - charged_kwh + discharged_kwh), price if first_cost is None else first_cost]
        kwh, avg = st
        share, exp = max(0.0, min(1.0, grid_share)), max(0.0, min(1.0, export_share))
        pool = kwh * avg + charged_kwh * share * price - discharged_kwh * avg
        new_kwh = stored_kwh if stored_kwh is not None else max(0.0, kwh + charged_kwh - discharged_kwh)
        unseen = new_kwh - (kwh + charged_kwh - discharged_kwh)
        if abs(unseen) > max(UNSEEN_KWH, 0.03 * capacity_kwh) + 0.25 * (charged_kwh + discharged_kwh):
            # charged or emptied while it was not being read (offline, Home Assistant stopped), or its level was misread: that
            # part is taken to have cost what the rest did, neither nothing nor the rest's money on top (#726)
            pool += unseen * avg
        if new_kwh > 0.05:
            # bounded: a blend of the old average and today's price, raised at most by charging/discharging losses
            ceiling = max(avg, price * share)
            # (a negative cost is real: charging while paid to take the energy lowers the average, and is not clamped away)
            st[1] = min(pool / new_kwh, ceiling / 0.75 if ceiling > 0 else ceiling)
        elif charged_kwh > 0 and new_kwh <= 0.05:
            st[1] = price * share              # empty battery: the next energy in sets the cost
        st[0] = new_kwh
        if charged_kwh <= 0 and discharged_kwh <= 0:
            return 0.0
        d = self.days.setdefault(day, {})
        for key in ("charged", "discharged", "cost", "value"):
            d.setdefault(key, 0.0)                         # (also in a saved day that lost one, #922)
        cost = discharged_kwh * avg                                               # what the energy used had cost to store
        value = discharged_kwh * ((1 - exp) * price + exp * export_price)        # the import it replaced, or export earnings
        d["charged"] += charged_kwh
        d["discharged"] += discharged_kwh
        d["cost"] += cost
        d["value"] += value
        d["bought"] = d.get("bought", 0.0) + charged_kwh * share * price          # spent on grid charging (shown, not netted)
        d["grid"] = d.get("grid", 0.0) + charged_kwh * share                      # kWh charged from the grid
        for old in sorted(self.days)[:-self.KEEP_DAYS]:
            del self.days[old]
        return value - cost

    def refilled(self, today: str) -> bool:
        """Were the batteries charged from the grid in the last week, by whatever told them to (their own app, say)? A small part is
        no more than a late meter while the sun charges them (#914). Days kept before the kWh were: by the money spent."""
        since = (date.fromisoformat(today) - timedelta(days=7)).isoformat()
        rows = [v for k, v in self.days.items() if since <= k <= today]
        if any("grid" not in v and v.get("bought", 0.0) > 0.1 for v in rows):
            return True
        return sum(v.get("grid", 0.0) for v in rows) >= max(1.0, 0.25 * sum(v.get("charged", 0.0) for v in rows))

    def forget(self, keep: set[str]) -> None:
        for did in [d for d in self.stores if d not in keep]:
            del self.stores[did]

    def stored_cost(self, device_id: str) -> float | None:
        st = self.stores.get(device_id)
        return None if st is None else st[1]

    def _sum(self, prefix: str, key: str) -> float:
        return sum(v.get(key, 0.0) for k, v in self.days.items() if k.startswith(prefix))     # a damaged saved day may lack a figure

    def saved(self, prefix: str) -> float:
        """Savings for a day ("2026-11-10") or a month ("2026-11")."""
        return self._sum(prefix, "value") - self._sum(prefix, "cost")

    def dump(self) -> dict[str, Any]:
        return self.days
