"""Smart-meter readings: a sensor may report power (W/kW) or a cumulative energy counter (Wh/kWh)."""
from __future__ import annotations
from typing import Any, cast

_POWER = {"w": 1.0, "kw": 1000.0, "mw": 1e6}
_ENERGY_KWH = {"wh": 0.001, "kwh": 1.0, "mwh": 1000.0}
MAX_WINDOW_S = 900  # a counter that has not moved for this long means "no power", not "stale"
DIP_S = 600         # a counter read lower than before: a misread until it has stayed lower this long, then a reset


class MeterReader:
    """Turns sensor states into watts. Power sensors convert units; energy counters are differentiated.

    Counters update in coarse steps, so the last derived power is held until the counter moves again,
    and falls to 0 once it has been still for twice the previous step (or MAX_WINDOW_S)."""

    def __init__(self) -> None:
        self._c: dict[str, dict[str, Any]] = {}

    def read(self, key: str, state: str | None, unit: str | None, now_s: float) -> float | None:
        try:
            v = float(state)  # type: ignore[arg-type]
            if v != v or abs(v) == float("inf"):
                raise ValueError("not a finite number")          # a sensor saying "nan" / "inf" is no reading at all
        except (TypeError, ValueError):
            self._c.pop(key, None)
            return None
        u = str(unit or "").strip().lower()
        if u in _ENERGY_KWH:
            return self._counter(key, v * _ENERGY_KWH[u], now_s)
        self._c.pop(key, None)
        return v * _POWER.get(u, 1.0)  # no unit: assume watts, as before

    def _counter(self, key: str, kwh: float, now: float) -> float | None:
        c = self._c.get(key)
        if c is not None and kwh < c["kwh"]:
            # lower than before: a misread (a meter reading 0 for a moment) until it lasts, and no reading meanwhile. Taken at
            # once as a reset, the count's return a few seconds later read as the whole counter in that time: megawatts
            if now - c.setdefault("dip", now) < DIP_S:
                return None
            c = None                              # it lasted: the counter really reset
        if c is None:                             # first sight, or the counter reset
            self._c[key] = {"kwh": kwh, "t": now, "w": None, "step": None}
            return None
        c.pop("dip", None)
        if kwh > c["kwh"]:
            dt = now - c["t"]
            if 0 < dt <= MAX_WINDOW_S * 4:
                c["w"], c["step"] = (kwh - c["kwh"]) * 3.6e6 / dt, dt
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
