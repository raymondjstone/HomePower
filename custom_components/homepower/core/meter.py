"""Smart-meter readings: a sensor may report power (W/kW) or a cumulative energy counter (Wh/kWh)."""
from __future__ import annotations
from typing import Any, cast

# every unit Home Assistant lets a power or an energy sensor be shown in (a counter in MJ was read as watts, #940, #1025)
POWER_W = {"w": 1.0, "kw": 1000.0, "mw": 1e6, "gw": 1e9, "tw": 1e12, "milliw": 0.001, "btu/h": 0.29307107}
_ENERGY_KWH = {"wh": 0.001, "kwh": 1.0, "mwh": 1000.0, "gwh": 1e6, "twh": 1e9, "milliwh": 1e-6, "j": 1 / 3.6e6, "kj": 1 / 3600, "mj": 1 / 3.6,
               "gj": 1000 / 3.6, "cal": 4.184 / 3.6e6, "kcal": 4.184 / 3600, "mcal": 4.184 / 3.6, "gcal": 4184 / 3.6, "thm": 29.307107}


def unit_key(unit: Any) -> str:
    """A sensor's unit, lower case to look it up, except that milli (mW, mWh) is kept apart from mega (MW, MWh): Home
    Assistant has both, and read alike a milliwatt plug would show gigawatts."""
    u = str(unit or "").strip()
    if u in ("mW", "mWh"):
        return "milli" + u[1:].lower()
    return u.lower()


def watts_per(unit: Any) -> float:
    """How many watts one of a power entity's units is; with no unit, or one that is not a power, it is taken as W."""
    return POWER_W.get(unit_key(unit), 1.0)


def in_kwh(value: float, unit: Any) -> float:
    """An energy reading in kWh; with no unit, or one that is not an energy, it is taken as kWh already."""
    return value * _ENERGY_KWH.get(unit_key(unit), 1.0)


MAX_HOME_W = 200_000.0      # more than any home's supply can carry: a glitch, not a reading (#744)
MAX_WINDOW_S = 900  # a counter that has not moved for this long means "no power", not "stale"
GONE_MAX_S = 300    # a counter with no reading for no longer than this goes on from its count (energy.MAX_GAP_S, as power does)
DIP_S = 600         # a counter read lower than before and not moving: a reset once it has stayed there this long


def possible(watts: float | None) -> float | None:
    """A power reading, or None where no home could have it: counted once, it would stay in the lifetime totals for good."""
    return watts if watts is not None and abs(watts) <= MAX_HOME_W else None          # (NaN is neither)


class MeterReader:
    """Turns sensor states into watts. Power sensors convert units; energy counters are differentiated.

    Counters update in coarse steps, so the last derived power is held until the counter moves again,
    and falls to 0 once it has been still for twice the previous step (or MAX_WINDOW_S)."""

    def __init__(self, most_w: float = float("inf")) -> None:
        self._c: dict[str, dict[str, Any]] = {}
        self._most_w = most_w           # a counter going up faster than this is a misread

    def forget(self, *keys: str) -> None:
        for k in keys:
            self._c.pop(k, None)

    def elsewhere(self, *keys: str) -> None:
        """Their energy is counted from another source now: those with no reading start afresh, or it would count twice."""
        self.forget(*(k for k in keys if "gone" in self._c.get(k, {})))

    def take_kwh(self, key: str) -> float | None:
        """What the counter has gone up by since this was last asked: its energy as it counted it (#847). None: not a counter,
        or no reading now."""
        c = self._c.get(key)
        return None if c is None or "gone" in c else cast(float, c.pop("up", 0.0))

    def read(self, key: str, state: str | None, unit: str | None, now_s: float) -> float | None:
        try:
            v = float(state)  # type: ignore[arg-type]
            if v != v or abs(v) == float("inf"):
                raise ValueError("not a finite number")          # a sensor saying "nan" / "inf" is no reading at all
        except (TypeError, ValueError):
            # a counter gone for a moment goes on from its count when it is back (#1307); for longer, it starts afresh
            if (c := self._c.get(key)) is not None and now_s - c.setdefault("gone", now_s) > GONE_MAX_S:
                del self._c[key]
            return None
        u = unit_key(unit)
        if u in _ENERGY_KWH:
            return self._counter(key, v * _ENERGY_KWH[u], now_s)
        self._c.pop(key, None)
        return possible(v * watts_per(unit))  # no unit: assume watts, as before

    def window(self, key: str, now_s: float) -> tuple[float, float] | None:
        """For a counter whose last power is held: (how long ago it last moved, over how long that power is the average), else
        None (a power sensor, no power yet, or fallen to 0 for standing still, which is said of now)."""
        c = self._c.get(key)
        if c is None or not c["w"] or not c["step"] or now_s - c["t"] > min(MAX_WINDOW_S, 2 * max(c["step"], 60)):
            return None
        return max(0.0, now_s - c["t"]), float(c["step"])

    def _counter(self, key: str, kwh: float, now: float) -> float | None:
        c = self._c.get(key)
        if c is not None and now - c.pop("gone", now) > GONE_MAX_S:
            c = None
        if c is not None and kwh < c["kwh"]:
            # lower than before: a reset (a daily counter at midnight) or a misread (a meter reading 0 for a moment); no
            # reading until the count tells which. Taken at once as a reset, a misread's return a few seconds later read as the
            # whole counter in that time: megawatts. Rising from the lower count (or staying there DIP_S): a reset, counted
            # from it; back where it was: a misread, counted from before it
            low = c.get("low")
            if low is None or kwh < low[0]:
                c["low"] = low = (kwh, now)
            if kwh == low[0] and now - low[1] < DIP_S:
                return None
            self._c[key] = c = {"kwh": low[0], "t": low[1], "w": None, "step": None, "up": c.get("up", 0.0)}
        if c is None:                             # first sight
            self._c[key] = {"kwh": kwh, "t": now, "w": None, "step": None}
            return None
        c.pop("low", None)
        if kwh > c["kwh"]:
            dt = now - c["t"]
            if dt > 0 and possible(avg := (kwh - c["kwh"]) * 3.6e6 / dt) is not None and avg <= self._most_w:
                c["up"] = c.get("up", 0.0) + kwh - c["kwh"]
            if 0 < dt <= MAX_WINDOW_S * 4:
                c["w"], c["step"] = possible((kwh - c["kwh"]) * 3.6e6 / dt), dt
            else:
                c["w"], c["step"] = None, None
            c["kwh"], c["t"] = kwh, now
            return cast("float | None", c["w"])
        if c["w"] is None:
            # never moved since it was first seen: no power yet, but once it has been still a full window that is "no power"
            # (a solar counter at night, after a restart), not "no reading"
            return 0.0 if now - c["t"] > MAX_WINDOW_S else None
        if now - c["t"] > min(MAX_WINDOW_S, 2 * max(c["step"] or 60, 60)):
            return 0.0
        return cast("float | None", c["w"])
