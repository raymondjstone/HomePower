"""How much of the solar forecast these panels really give (#1445), from the days both are recorded, in place of a typed percentage.
HA-free.

All the solar of the last six weeks against all that was forecast for the same days: what counts is the energy, so a day that gives much
counts for more than a dull one. The few days furthest off either way are left out first (a day the meter was not read, snow). Days
still count that were a tenth of the usual: a forecast that is too high on dull days is too high."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

DAYS = 42
MIN_DAYS = 10
MIN_KWH = 0.5                # a forecast below this says nothing
CUT = 0.1                    # this part of the days is left out at either end
LOW, HIGH = 50, 130          # never further from the forecast than this: a battery that was full and turned its panels down must not make
#                              the forecast count for less and less


def learn(rows: dict[str, tuple[float | None, float | None]], today: str) -> dict[str, Any]:
    """{"pct": what to count on (None: too few days yet), "days", "need"}. `rows`: day -> (forecast kWh, measured kWh); today is left out."""
    first, good = date.fromisoformat(today) - timedelta(days=DAYS), []
    for d in range(DAYS):
        fc, got = rows.get((first + timedelta(days=d)).isoformat(), (None, None))
        if fc is not None and got is not None and fc >= MIN_KWH and got >= 0:
            good.append((got / fc, fc, got))
    if len(good) < MIN_DAYS:
        return {"pct": None, "days": len(good), "need": MIN_DAYS}
    good.sort()
    n = int(len(good) * CUT)
    kept = good[n:len(good) - n]
    return {"pct": min(HIGH, max(LOW, round(100 * sum(g for _, _, g in kept) / sum(f for _, f, _ in kept)))), "days": len(good), "need": MIN_DAYS}
