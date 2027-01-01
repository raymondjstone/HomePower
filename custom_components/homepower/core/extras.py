"""More optional extras built on the readings (HA-free, tested without Home Assistant), each behind its own setting:

- batteries charging from each other: energy one battery gives out that another takes in, lost twice over (#359)
- when each battery last reached 100 %, for the full-charge reminder (#360)
- a battery's drain while idle rising (#361)
- payback: what the system cost against what it has saved (#362)
- CO2 the batteries and solar avoided (#364)
- quiet hours for phone messages (#365)
- the grid voltage: each day's highest, the minutes above a level, solar dropping out while it was high (#366)
- a diverter's power following the spare solar (#367)

Everything here only records and works out figures; the coordinator decides what to show, send or do with them."""
from __future__ import annotations

import math
from datetime import date, time, timedelta
from typing import Any

from .energy import finite, is_day

MAX_STEP_S = 120.0          # a longer gap between readings (offline, a restart) is not counted as one step
CROSS_MIN_W = 50.0          # less than this moving between batteries is noise (meters disagreeing by a few watts)
CROSS_LOSS = 0.15           # what a kWh loses going out of one battery and into another (both conversions)
FULL_PCT = 99.0             # a battery reading this or more has reached full
KEEP_DAYS = 62


def _trim(days: dict[str, Any], keep: int = KEEP_DAYS) -> None:
    for old in sorted(days)[:-keep]:
        del days[old]


def _days(data: Any) -> dict[str, Any]:
    return {k: v for k, v in data.items() if is_day(k) and isinstance(v, dict)} if isinstance(data, dict) else {}


# ---------------------------------------------------------------- batteries charging from each other (#359)


def cross_w(batteries: list[tuple[float | None, float | None]], other_solar_w: float | None, grid_w: float | None) -> float:
    """Power moving from one battery to another now. `batteries`: each one's (power: + charging, its own panels' power).
    A battery's charging beyond its own panels has to come from somewhere: other solar, the grid, or another battery
    discharging. Only what is left after the other solar and any import is counted, so this never blames a battery for
    charging from the sun or the grid; with no grid reading (none, or too old) nothing is counted: a battery charging from
    the grid while another runs the house would look the same."""
    if grid_w is None:
        return 0.0
    out = sum(max(0.0, -(p or 0.0)) for p, _ in batteries)
    taken = sum(max(0.0, (p or 0.0) - max(0.0, pv or 0.0)) for p, pv in batteries)
    moved = min(out, max(0.0, taken - max(0.0, other_solar_w or 0.0) - max(0.0, grid_w)))
    return moved if moved >= CROSS_MIN_W else 0.0


class CrossLog:
    """Energy moved between batteries per day, and what the energy lost doing it cost."""

    def __init__(self, data: Any = None) -> None:
        self.days: dict[str, dict[str, float]] = {k: {"kwh": finite(v.get("kwh")), "cost": finite(v.get("cost"))}
                                                  for k, v in _days(data).items()}

    def dump(self) -> dict[str, Any]:
        return self.days

    def add(self, day: str, watts: float, step_s: float, price: float | None) -> None:
        if watts <= 0 or not 0 < step_s <= MAX_STEP_S:
            return
        kwh = watts * step_s / 3_600_000
        d = self.days.setdefault(day, {"kwh": 0.0, "cost": 0.0})
        d["kwh"] += kwh
        d["cost"] += kwh * CROSS_LOSS * (price or 0.0)
        _trim(self.days)

    def view(self, today: str, days: int = 7) -> dict[str, Any]:
        rows = [{"day": k, "kwh": round(v["kwh"], 2), "lost_kwh": round(v["kwh"] * CROSS_LOSS, 2), "cost": round(v["cost"], 3)}
                for k, v in sorted(self.days.items()) if k <= today][-days:]
        return {"days": rows, "today_kwh": round(self.days.get(today, {}).get("kwh", 0.0), 2), "loss_share": CROSS_LOSS}


# ---------------------------------------------------------------- full-charge reminder (#360)


class FullCharge:
    """The last day each battery read full (FULL_PCT or more), and the day it was first seen (so a battery added a day ago
    is not "never full in 400 days")."""

    def __init__(self, data: Any = None) -> None:
        d = data if isinstance(data, dict) else {}

        def days(x: Any) -> dict[str, str]:      # (a damaged file: what reads is kept, never a failure to start)
            return {k: v for k, v in x.items() if isinstance(k, str) and is_day(v)} if isinstance(x, dict) else {}
        self.last, self.first = days(d.get("last")), days(d.get("first"))

    def dump(self) -> dict[str, Any]:
        return {"last": self.last, "first": self.first}

    def forget(self, did: str) -> None:
        self.last.pop(did, None)
        self.first.pop(did, None)

    def observe(self, did: str, soc: float | None, day: str, limit: float | None = None) -> None:
        """A reading. `limit`: the charge limit the battery itself is set to, where it reports one: reaching it is as full
        as that battery gets (one capped at 90 % in its own app would otherwise never count as full)."""
        self.first.setdefault(did, day)
        if soc is not None and soc >= (FULL_PCT if not limit or limit >= 100 else limit - 1):
            self.last[did] = day

    def days_since(self, did: str, today: str) -> int | None:
        """Whole days since it last read full; with none recorded, since it was first seen. None: not seen at all."""
        since = self.last.get(did) or self.first.get(did)
        return None if since is None else max(0, (date.fromisoformat(today) - date.fromisoformat(since)).days)

    def overdue(self, did: str, today: str, limit: int) -> bool:
        n = self.days_since(did, today)
        return bool(limit) and n is not None and n >= limit


# ---------------------------------------------------------------- idle drain rising (#361)


def idle_risen(rows: list[dict[str, Any]], step_kwh: float = 0.0) -> tuple[float, float] | None:
    """From the losses view's whole days (oldest first, each with idle_kwh and idle_h, the hours it sat idle): the drain per
    hour idle over the last 3 days against the days before them, in watts, when it is clearly higher (half as much again,
    and 5 W more). Per hour idle, not per day: a battery that simply sat idle for longer (held full for a few days) drains
    more in a day without anything having changed. Needs 3 days before, and 6 hours idle in each part.
    `step_kwh`: what one step of its charge reading is (a whole percent): the drain is only seen as such steps, so with few
    hours idle it is a matter of luck how many fall in them. The rise must be well beyond that luck (#736)."""
    if len(rows) < 6:
        return None
    if step_kwh > 0:
        def part(p: list[dict[str, Any]], k: str) -> float:
            return sum(max(0.0, finite(r.get(k))) for r in p)
        ratio = part(rows[-3:], "idle_h") / max(part(rows[:-3], "idle_h"), 0.1)
        steps, usual = part(rows[-3:], "idle_kwh") / step_kwh, part(rows[:-3], "idle_kwh") / step_kwh * ratio
        if steps - usual < 2 * (steps + usual * ratio + 1) ** 0.5:
            return None

    def watts(part: list[dict[str, Any]]) -> float | None:
        hours = sum(max(0.0, finite(r.get("idle_h"))) for r in part)
        return 1000 * sum(finite(r.get("idle_kwh")) for r in part) / hours if hours >= 6 else None
    recent, before = watts(rows[-3:]), watts(rows[:-3])
    if recent is None or before is None:
        return None
    return (round(recent), round(before)) if recent >= before * 1.5 and recent - before >= 5 else None


def yearly(kwh_day: float | None, price: float | None) -> float | None:
    return None if kwh_day is None or price is None else round(kwh_day * 365 * price, 2)


# ---------------------------------------------------------------- payback (#362)


def payback(cost: float | None, before: float | None, saved: float, rate_day: float | None, today: date, year: bool = False) -> dict[str, Any] | None:
    """What the system cost against what it has saved: so far, the share, and when it would be paid back at the recent rate (`year`:
    that of a whole year, which no season pulls about, #1334)."""
    if not cost:
        return None
    total = max(0.0, before or 0.0) + saved
    left = cost - total
    when = None
    if left > 0 and rate_day and rate_day > 0:
        days = left / rate_day
        when = (today + timedelta(days=round(days))).isoformat() if days < 365 * 60 else None
    return {"cost": round(cost, 2), "saved": round(total, 2), "pct": round(100 * total / cost, 1), "left": round(max(0.0, left), 2),
            "rate_day": None if rate_day is None else round(rate_day, 3), "paid_back": left <= 0, "date": when, "year": year}


# ---------------------------------------------------------------- CO2 avoided (#364)


class CarbonLog:
    """Grams of CO2 avoided per day: each step, (the house's use - the grid import) x the grid's intensity now. Solar used
    at home and battery energy used instead of import count; charging from the grid counts against, at the intensity then.
    So charging when the grid is green and using it when it is not comes out ahead."""

    def __init__(self, data: Any = None) -> None:
        self.days: dict[str, float] = {k: finite(v) for k, v in (data or {}).items() if is_day(k)} if isinstance(data, dict) else {}

    def dump(self) -> dict[str, Any]:
        return self.days

    def add(self, day: str, load_kwh: float, import_kwh: float, g_per_kwh: float | None) -> None:
        if g_per_kwh is None or not 0 <= g_per_kwh <= 2000:
            return
        self.days[day] = self.days.get(day, 0.0) + (load_kwh - import_kwh) * g_per_kwh
        _trim(self.days, 400)

    def view(self, today: str, days: int = 7) -> dict[str, Any]:
        rows = [{"day": k, "kg": round(v / 1000, 2)} for k, v in sorted(self.days.items()) if k <= today][-days:]
        return {"days": rows, "month_kg": self.month_kg(today[:7]), "year_kg": round(sum(v for k, v in self.days.items() if k[:4] == today[:4]) / 1000, 1)}

    def month_kg(self, month: str) -> float:
        return round(sum(v for k, v in self.days.items() if k.startswith(month)) / 1000, 1)


# ---------------------------------------------------------------- quiet hours (#365)


def in_quiet(t: time, start: time | None, end: time | None) -> bool:
    """Is `t` within the quiet hours (which may run over midnight)?"""
    if start is None or end is None or start == end:
        return False
    return start <= t < end if start < end else t >= start or t < end


# ---------------------------------------------------------------- grid voltage (#366)


class VoltageLog:
    """Each day's highest and lowest grid voltage, the minutes above the set level, and the times the solar dropped out
    (fell by more than half within a minute, from 500 W or more) while it was that high: what a network operator asks for."""

    def __init__(self, data: Any = None) -> None:
        self.days: dict[str, dict[str, float]] = {k: {x: finite(v.get(x)) for x in ("max", "min", "mins", "trips")}
                                                  for k, v in _days(data).items()}
        self._pv: tuple[float, float] | None = None       # (solar W, wall time) a minute or so ago
        self.high: tuple[float, float] | None = None      # (volts, wall time) when it was last above the set level

    def dump(self) -> dict[str, Any]:
        return self.days

    def add(self, day: str, volts: float | None, step_s: float, high: float, pv_w: float | None, wall: float) -> bool:
        """One reading; True when the solar dropped out while the voltage was high (worth a log line)."""
        if volts is None or not 50 <= volts <= 500:
            return False
        d = self.days.setdefault(day, {"max": volts, "min": volts, "mins": 0.0, "trips": 0.0})
        d["max"], d["min"] = max(d["max"], volts), min(d["min"], volts)
        trip = False
        if volts >= high:
            self.high = (volts, wall)
            if 0 < step_s <= MAX_STEP_S:
                d["mins"] += step_s / 60
        # (high now or just before: the solar stopping is itself what brings the voltage down, #1317)
        if self.high is not None and self.high[0] >= high and 0 <= wall - self.high[1] <= 90:
            if pv_w is not None and self._pv is not None and 0 < wall - self._pv[1] <= 90 and self._pv[0] >= 500 and pv_w < self._pv[0] / 2:
                d["trips"] += 1
                trip = True
        if pv_w is not None and (self._pv is None or wall - self._pv[1] >= 60 or trip):
            self._pv = (pv_w, wall)
        _trim(self.days)
        return trip

    def view(self, today: str, days: int = 7) -> list[dict[str, Any]]:
        return [{"day": k, "max_v": round(v["max"], 1), "min_v": round(v["min"], 1), "mins_high": round(v["mins"]), "trips": int(v["trips"])}
                for k, v in sorted(self.days.items()) if k <= today][-days:]


# ---------------------------------------------------------------- a diverter's power (#367)


def divert_scale(unit: object) -> float | None:
    """Watts in one of the diverter number's units: 1 for W (or no unit), 1000 for kW; None for another unit (a
    percentage, amps), which the spare solar in watts cannot be added to."""
    u = str(unit or "").strip().lower()
    return {"": 1.0, "w": 1.0, "kw": 1000.0}.get(u)


def divert_power(current: float | None, export_w: float, lo: float, hi: float, step: float | None) -> float | None:
    """The diverter's next power: raised by what is being exported, lowered by what is being imported (`export_w` < 0),
    within its range and rounded to its step. None: leave it as it is (no change worth sending)."""
    if hi <= lo:
        return None
    base = lo if current is None else min(hi, max(lo, current))
    want = min(hi, max(lo, base + export_w))
    if step and step > 0:
        # rounded down: rounded to the nearest, 60 W spare on a 100 W step took 100 W and imported the other 40 for good
        want = min(hi, max(lo, lo + math.floor((want - lo) / step + 1e-9) * step))
    return None if current is not None and abs(want - current) < max(step or 0.0, 1.0) else want
