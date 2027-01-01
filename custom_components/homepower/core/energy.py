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


OWED_KWH = 0.05      # the most of a sum below zero that is taken off what follows: a minute of a big load, not a meter set up wrongly


class EnergyMeter:
    """Integrates power into lifetime kWh totals. Positive watts -> `<key>_in`, negative -> `<key>_out`."""

    def __init__(self, totals: dict[str, Any] | None = None) -> None:
        self.totals: dict[str, float] = {k: finite(v) for k, v in (totals or {}).items() if isinstance(k, str)}
        self._last: dict[str, tuple[float, float]] = {}
        self._owed: dict[str, float] = {}         # (add's `net`) what has come out below zero and is not made up for yet

    def add(self, key: str, now_s: float, watts: float | None, bridge: bool = False, net: bool = False) -> tuple[float, float]:
        """Record a reading; returns the (in, out) kWh added by this step. `bridge`: over a short time without a reading (up to
        MAX_GAP_S) the energy is counted from the reading before it to the one after it (#1022); else it is left out. `net`: for a figure that
        cannot really be below zero: what comes out below it was counted too much a moment before or after, and is taken off what
        follows, not counted as 0 (#1354)."""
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
        if net:
            left = avg * dt / 3.6e6 + self._owed.pop(key, 0.0)
            if left < 0:
                self._owed[key] = max(-OWED_KWH, left)
            avg, kwh = 1.0, max(0.0, left)
        else:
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
        self._owed.pop(key, None)
        for end in ("_in", "_out"):
            self.totals.pop(key + end, None)

    def get(self, key: str) -> float:
        return self.totals.get(key, 0.0)


UNSEEN_KWH = 0.5     # a level this far (or 3 % of the battery) from what was counted is no rounding of a whole per cent, nor losses
ABSURD = 20.0        # a stored kWh this many times the price of one now was never paid: no losses are that great


class Ledger:
    """Estimated money saved by the batteries, per day (prices in pounds/euros per kWh).

    Each battery keeps a running average of what the energy now stored in it cost: grid charging adds its price, solar
    charging adds nothing, and the energy lost going in and out raises the average (the same money buys fewer usable
    kWh). The money is counted when the energy is *used*: every kWh discharged saves the price of the grid energy it
    replaced (or earns the export price, when it went out to the grid) minus what that kWh cost to store. So a night of
    cheap charging does not show as a loss the next morning; it shows as savings through the day as the charge is used.
    Every pound spent is counted once: what energy that was lost had cost, and nothing is left to carry (a battery that
    drained flat by itself), is a cost there and then.

    Between two changes of a battery's charge level what it holds is counted from what goes in and out: a level that is
    read slowly (every few minutes from a maker's cloud, or in whole per cents) says nothing of the energy since."""

    KEEP_DAYS = 400

    def __init__(self, data: dict[str, Any] | None = None, stores: dict[str, Any] | None = None) -> None:
        self.days: dict[str, dict[str, float]] = {k: {kk: finite(vv) for kk, vv in v.items()} for k, v in (data or {}).items()
                                                  if isinstance(v, dict) and is_day(k)}
        # battery -> [kWh stored, cost per stored kWh]
        self.stores: dict[str, list[float]] = {k: [finite(v[0]), finite(v[1])] for k, v in (stores or {}).items() if isinstance(v, (list, tuple)) and len(v) == 2}
        self._level: dict[str, list[float]] = {}      # battery -> [level last read (kWh), charged and discharged since it last changed]

    def _usual(self) -> float:
        """What a kWh bought, or used from a battery, has been worth over the days kept (the dearer): the price now may be next
        to nothing for half an hour."""
        def each(money: str, energy: str) -> float:
            kwh = sum(d.get(energy, 0.0) for d in self.days.values())
            return sum(d.get(money, 0.0) for d in self.days.values()) / kwh if kwh > 0.1 else 0.0
        return max(each("bought", "grid"), each("value", "discharged"))

    def _follow(self, device_id: str, kwh: float, charged_kwh: float, discharged_kwh: float, stored_kwh: float | None,
                capacity_kwh: float) -> tuple[float, float]:
        """What the battery holds now, and how much of it came or went while it was not being read (0: none)."""
        seen = self._level.get(device_id)
        c_in = charged_kwh + (seen[1] if seen else 0.0)
        c_out = discharged_kwh + (seen[2] if seen else 0.0)
        counted = kwh + charged_kwh - discharged_kwh
        if stored_kwh is None or (seen is not None and stored_kwh == seen[0]):
            if seen is not None:
                seen[1:] = [c_in, c_out]
            return max(0.0, min(counted, capacity_kwh) if capacity_kwh > 0 else counted), 0.0
        self._level[device_id] = [stored_kwh, 0.0, 0.0]
        unseen = stored_kwh - counted
        moved = 0.25 * (c_in + c_out)
        if unseen < 0:
            moved = max(moved, c_in)          # (all that went in since may have been lost: standby use at the floor)
        return stored_kwh, unseen if abs(unseen) > max(UNSEEN_KWH, 0.03 * capacity_kwh) + moved else 0.0

    def add(self, day: str, device_id: str, charged_kwh: float, grid_share: float, discharged_kwh: float,
            export_share: float, price: float | None, export_price: float, stored_kwh: float | None,
            first_cost: float | None = None, capacity_kwh: float = 0.0, solar_price: float = 0.0) -> float:
        """One step for one battery. `grid_share` = fraction of the charging that came from the grid (the rest was solar);
        `export_share` = fraction of the discharge that went out to the grid rather than into the house; `stored_kwh` =
        energy in the battery now, from its charge level (None if unknown); `first_cost` = what to assume the energy
        already in a battery cost when it is first seen (the cheapest rate around); `solar_price` = what a kWh of the solar put in
        would have earned if exported (#1304; 0: solar is free). Returns the savings this step added."""
        st = self.stores.get(device_id)
        if price is None:
            if st is not None:                 # follow the level; the cost per kWh is unchanged
                st[0], _ = self._follow(device_id, st[0], charged_kwh, discharged_kwh, stored_kwh, capacity_kwh)
            return 0.0
        if st is None:
            # (its level now already has this step's energy in it)
            st = self.stores[device_id] = [max(0.0, (stored_kwh or 0.0) - charged_kwh + discharged_kwh), price if first_cost is None else first_cost]
        if device_id not in self._level and 0 < max(price, first_cost or 0.0, self._usual()) * ABSURD < st[1]:
            st[1] = price if first_cost is None else first_cost      # saved by a version that let it grow without limit (#1299)
        kwh, avg = st
        share, exp = max(0.0, min(1.0, grid_share)), max(0.0, min(1.0, export_share))
        paid = share * price + (1 - share) * solar_price          # for each kWh put in
        pool = kwh * avg + charged_kwh * paid - discharged_kwh * avg
        new_kwh, unseen = self._follow(device_id, kwh, charged_kwh, discharged_kwh, stored_kwh, capacity_kwh)
        # charged or emptied while it was not being read (offline, Home Assistant stopped), or its level was misread: that
        # part is taken to have cost what the rest did, neither nothing nor the rest's money on top (#726)
        pool += unseen * avg
        if new_kwh > 0.05:
            # bounded: a blend of the old average and today's price, raised at most by charging/discharging losses
            ceiling = max(avg, paid)
            # (a negative cost is real: charging while paid to take the energy lowers the average, and is not clamped away)
            st[1] = min(pool / new_kwh, ceiling / 0.75 if ceiling > 0 else ceiling)
        elif charged_kwh > 0 and new_kwh <= 0.05:
            st[1] = paid              # empty battery: the next energy in sets the cost
        st[0] = new_kwh
        gone = pool - new_kwh * st[1]          # paid for, and no energy left to carry it: lost
        if abs(gone) < 1e-9:
            gone = 0.0                         # (the rounding of a division)
        if charged_kwh <= 0 and discharged_kwh <= 0 and not gone:
            return 0.0
        d = self.days.setdefault(day, {})
        for key in ("charged", "discharged", "cost", "value"):
            d.setdefault(key, 0.0)                         # (also in a saved day that lost one, #922)
        cost = discharged_kwh * avg + gone                                        # what the energy used (or lost) had cost to store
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
            self._level.pop(did, None)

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
