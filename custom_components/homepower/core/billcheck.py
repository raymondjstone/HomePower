"""Bill check (#410): HomePower's own grid import and what it cost, day by day, against the supplier's own figures read from
a sensor (a smart meter's or in-home display's "import today", or any total that only goes up). HA-free.

The supplier bills from the smart meter, so when the two drift apart one of HomePower's inputs is wrong: the grid reading
(every saving is worked out from it), or the tariff, cheap hours or standing charge typed into Settings. Compared over the
last week of whole days rather than day by day, so a meter reading that arrives half an hour late barely matters."""
from __future__ import annotations

from datetime import date
from typing import Any

from .energy import finite, is_day
from .rates import in_hundredths

KEEP_DAYS = 62
MAX_RISE_KWH = 100.0        # more than this between two readings is a misread (or a unit change), not a house's use
MAX_RISE_COST = 100.0       # (in pounds, euros and the like)
SMALL_UNITS_TIMES = 10_000   # ... and this many times it in yen, won or rupiah (#1310)
WINDOW_DAYS = 7             # the drift is judged over this many whole days ...
MIN_DAYS = 5                # ... once at least this many of them have both figures
LAST_H = 23                 # a day is whole only when its supplier's sensor was read in its last hour, and the next day's follows it (by RESET_BY_H)
RESET_BY_H = 3              # a daily total may start again this late after midnight (its supplier's data arriving late)


def kwh_from(value: Any, unit: Any) -> float | None:
    """A reading in kWh, from a sensor in any energy unit (no unit: kWh). None when it is no number or no energy."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v != v or v in (float("inf"), float("-inf")) or v < 0:
        return None
    from .meter import _ENERGY_KWH, unit_key
    u = unit_key(unit or "kWh")
    return v * _ENERGY_KWH[u] if u in _ENERGY_KWH else None


def money_from(value: Any, unit: Any) -> float | None:
    """A cost reading in main units (pounds, euros): pence or cents are divided by 100."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v != v or v in (float("inf"), float("-inf")) or v < 0:
        return None
    return v / 100 if in_hundredths(unit) else v


class BillLog:
    """Per day: "own_kwh", "own_cost" (HomePower: its grid import and that import at the price in Settings at the time),
    "sup_kwh", "sup_cost" (the supplier's sensors' rises) and whether each side was counted from the day's start."""

    def __init__(self, data: Any = None) -> None:
        d = data if isinstance(data, dict) else {}
        raw_days, raw_last = d.get("days"), d.get("last")
        days: dict[Any, Any] = raw_days if isinstance(raw_days, dict) else {}
        self.days: dict[str, dict[str, float]] = {k: {x: finite(v.get(x)) for x in v if x in ("own_kwh", "own_cost", "sup_kwh", "sup_cost", "own_whole", "sup_whole")}
                                                  for k, v in days.items() if is_day(k) and isinstance(v, dict)}
        last: dict[Any, Any] = raw_last if isinstance(raw_last, dict) else {}
        # each supplier sensor's last reading, kept over a restart so the rise while Home Assistant was stopped still counts
        self.last: dict[str, float] = {k: finite(v) for k, v in last.items() if k in ("kwh", "cost") and v is not None}
        raw_at = d.get("last_day")
        self.last_day: dict[str, str] = {k: v for k, v in raw_at.items() if k in self.last and is_day(v)} if isinstance(raw_at, dict) else {}
        raw_reset = d.get("reset_day")
        raw_hour = d.get("last_hour")           # the hour of day of that reading (absent in older saves: not judged by it)
        self.last_hour: dict[str, int] = {k: int(finite(v)) for k, v in raw_hour.items() if k in self.last_day} if isinstance(raw_hour, dict) else {}
        self.reset_day: dict[str, str] = {k: v for k, v in raw_reset.items() if k in self.last and is_day(v)} if isinstance(raw_reset, dict) else {}

    def dump(self) -> dict[str, Any]:
        return {"days": self.days, "last": self.last, "last_day": self.last_day, "last_hour": self.last_hour, "reset_day": self.reset_day}

    def _day(self, day: str) -> dict[str, float]:
        d = self.days.setdefault(day, {})
        for old in sorted(self.days)[:-KEEP_DAYS]:
            del self.days[old]
        return d

    def add_own(self, day: str, kwh: float, price: float | None, from_start: bool) -> None:
        """One step of HomePower's own import. `from_start`: HomePower was counting when the day began (its first step of the
        day came within its first quarter of an hour), so the day is whole."""
        if day not in self.days or "own_kwh" not in self.days[day]:
            d = self._day(day)
            d["own_kwh"], d["own_cost"], d["own_whole"] = 0.0, 0.0, 1.0 if from_start else 0.0
        d = self.days[day]
        d["own_kwh"] += max(0.0, kwh)
        if price is not None:
            d["own_cost"] += max(0.0, kwh) * price

    def add_supplier(self, day: str, key: str, value: float | None, hour: int = 23, small_units: bool = False) -> None:
        """A supplier sensor's reading ("kwh" or "cost"): its rise since the last reading is the day's. A reading lower than
        the last is the counter starting again (a daily total), once a day: at the first reading of a new day, or in the
        small hours (a total that starts again a little after midnight). Lower at any other time it is a glitch (an
        integration restarting reads 0 for a moment): ignored, or the day would be counted twice when it comes back.
        A sensor not read over a midnight (offline for hours, or days) leaves neither day whole: the rise since then is put on
        the wrong day, or is lost with a daily total (#729)."""
        if value is None:
            return
        last, last_day, last_hour = self.last.get(key), self.last_day.get(key), self.last_hour.get(key, LAST_H)
        if last is not None and value < last:
            new_day = last_day != day
            if not new_day and not (hour < RESET_BY_H and self.reset_day.get(key) != day):
                return
            self.reset_day[key] = day
        self.last[key], self.last_day[key], self.last_hour[key] = value, day, hour
        ended = last_day is not None and last_day < day and last_hour >= LAST_H and (date.fromisoformat(day) - date.fromisoformat(last_day)).days == 1
        # (first read again in the morning, after a night of cheap charging, a daily total can stand above where it ended: that it
        # started again is not seen, and only the difference counted, #1342)
        followed = ended and hour < RESET_BY_H
        if last_day is not None and last_day < day and not ended and last_day in self.days:
            self.days[last_day]["sup_whole"] = 0.0
        top = MAX_RISE_KWH if key == "kwh" else MAX_RISE_COST * (SMALL_UNITS_TIMES if small_units else 1)
        if last is None:
            return                                     # the first reading: only where counting starts from
        d = self._day(day)
        if f"sup_{key}" not in d:
            d[f"sup_{key}"] = 0.0
            if key == "kwh":                           # whole when counted from a reading taken before the day began (#436)
                d["sup_whole"] = 1.0 if followed else 0.0
            elif not followed and last_day is not None and last_day < day:
                d["sup_whole"] = 0.0                   # (its cost missed a midnight, though its kWh did not)
        rise = value - last if value >= last else value
        if 0 < rise <= top:
            d[f"sup_{key}"] += rise

    def rows(self, today: str, n: int = 30) -> list[dict[str, Any]]:
        """The last `n` whole days before today with both figures."""
        out = []
        for k in sorted(self.days):
            v = self.days[k]
            if k >= today or "own_kwh" not in v or "sup_kwh" not in v:
                continue
            out.append({"day": k, "own_kwh": round(v["own_kwh"], 2), "sup_kwh": round(v["sup_kwh"], 2),
                        "own_cost": round(v.get("own_cost", 0.0), 2),
                        "sup_cost": round(v["sup_cost"], 2) if "sup_cost" in v else None,
                        "whole": bool(v.get("own_whole")) and bool(v.get("sup_whole"))})
        return out[-n:]


def drift(rows: list[dict[str, Any]], standing: float | None) -> dict[str, Any] | None:
    """The last week's whole days compared: kWh and (with the supplier's cost) cost, as HomePower's figure over the
    supplier's in %. None until enough whole days are recorded. `standing`: a day's standing charge, added to HomePower's
    cost (suppliers' cost figures include it)."""
    whole = [r for r in rows if r["whole"]][-WINDOW_DAYS:]
    if len(whole) < MIN_DAYS:
        return None
    own_kwh, sup_kwh = sum(r["own_kwh"] for r in whole), sum(r["sup_kwh"] for r in whole)
    out: dict[str, Any] = {"days": len(whole), "own_kwh": round(own_kwh, 1), "sup_kwh": round(sup_kwh, 1),
                           "kwh_pct": round(100 * (own_kwh - sup_kwh) / sup_kwh, 1) if sup_kwh >= 1 else None}
    costed = [r for r in whole if r["sup_cost"] is not None]
    if len(costed) >= MIN_DAYS:
        own_c = sum(r["own_cost"] + (standing or 0.0) for r in costed)
        sup_c = sum(r["sup_cost"] for r in costed)
        out.update(own_cost=round(own_c, 2), sup_cost=round(sup_c, 2),
                   cost_pct=round(100 * (own_c - sup_c) / sup_c, 1) if sup_c >= 0.5 else None)
    return out


def drift_text(d: dict[str, Any], limit_pct: float, currency: str) -> str | None:
    """The message when HomePower's figures and the supplier's are further apart than `limit_pct`, else None."""
    parts = []
    if d.get("kwh_pct") is not None and abs(d["kwh_pct"]) > limit_pct:
        parts.append(f"HomePower counted {d['own_kwh']:g} kWh of grid import over the last {d['days']} days, the supplier's meter "
                     f"{d['sup_kwh']:g} kWh ({d['kwh_pct']:+g}%). Check the grid sensor in Settings (and its 'invert' option): "
                     "every saving is worked out from it.")
    if d.get("cost_pct") is not None and abs(d["cost_pct"]) > limit_pct:
        from .monthly import money          # (a week of prices below zero: -£0.40, never £-0.40)
        parts.append(f"At the prices in Settings that import cost {money(d['own_cost'], currency)}, the supplier's figure is "
                     f"{money(d['sup_cost'], currency)} ({d['cost_pct']:+g}%). Check the prices, cheap hours and standing charge "
                     "in Settings against your bill.")
    return " ".join(parts) or None
