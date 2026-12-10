"""Dirty or shaded panels (#415): the solar measured against the forecast, slowly falling. HA-free.

A forecast knows the season and the weather, so on a good day the panels give a steady share of it. Dull days, when the
forecast is least reliable, are left aside by comparing the better days only (the top quarter of each period's ratios).
The last two weeks are compared with the six weeks before: a share that has fallen by a sixth or more points to dirt, a
new shadow (a tree in leaf, a new building) or a failing panel or optimiser. String health (pv_health.py) catches one
string failing suddenly; this catches the whole array fading. A forecast service that tunes itself to the measured solar
(Solcast's tuning, say) hides it."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

MIN_FORECAST_KWH = 2.0       # days forecast below this are too dull to judge
RECENT_DAYS = 14
BASE_DAYS = 42               # the period before the recent one that sets the usual ratio
MIN_RECENT, MIN_BASE = 5, 10
DROP_PCT = 15.0              # a fall this large is flagged


def _ratios(rows: dict[str, tuple[float | None, float | None]], first: date, last: date) -> list[float]:
    out = []
    d = first
    while d <= last:
        fc, act = rows.get(d.isoformat(), (None, None))
        if fc is not None and act is not None and fc >= MIN_FORECAST_KWH and act > 0:
            out.append(act / fc)
        d += timedelta(days=1)
    return out


def _top(ratios: list[float]) -> float:
    """The better days' ratio: the upper quartile."""
    s = sorted(ratios)
    return s[min(len(s) - 1, int(len(s) * 0.75))]


def check(rows: dict[str, tuple[float | None, float | None]], today: str) -> dict[str, Any]:
    """{"recent": ratio, "usual": ratio, "drop_pct", "flagged", "weeks": [{"week": first day, "ratio"}...]}; the ratios
    None until there are enough good days. `rows`: day -> (forecast kWh, measured kWh); today itself is left out."""
    end = date.fromisoformat(today) - timedelta(days=1)
    recent = _ratios(rows, end - timedelta(days=RECENT_DAYS - 1), end)
    base = _ratios(rows, end - timedelta(days=RECENT_DAYS + BASE_DAYS - 1), end - timedelta(days=RECENT_DAYS))
    r = _top(recent) if len(recent) >= MIN_RECENT else None
    u = _top(base) if len(base) >= MIN_BASE else None
    drop = round(100 * (1 - r / u), 1) if r is not None and u is not None and u > 0 else None
    weeks = []
    for w in range(7, -1, -1):
        a = end - timedelta(days=7 * w + 6)
        got = _ratios(rows, a, a + timedelta(days=6))
        if got:
            weeks.append({"week": a.isoformat(), "ratio": round(_top(got), 2), "days": len(got)})
    return {"recent": None if r is None else round(r, 2), "usual": None if u is None else round(u, 2), "drop_pct": drop,
            "flagged": drop is not None and drop >= DROP_PCT, "weeks": weeks}


def message(v: dict[str, Any]) -> str:
    return (f"On good days the panels have given about {v['drop_pct']:g}% less of the solar forecast over the last two weeks "
            f"than over the weeks before ({v['recent']:g} of the forecast, against {v['usual']:g}). Dirt, a new shadow or a failing "
            "panel or optimiser are the usual causes: worth a look at the panels, and at each string where the inverter shows them.")
