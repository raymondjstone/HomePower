"""Battery warranty tracker (Settings > Warranty, #291): how much of each warranty limit is used, and when it would be
reached at the last 30 days' rate. HA-free.

Typed one battery per line: `<battery name or id>: from 2026-01-15, 10 years, 6000 cycles, 30 MWh` (any of the three
limits; at least one). Cycles are equivalent full cycles (energy out over the usable capacity); the energy is what came
out of the battery (the throughput warranties count). From the battery's own lifetime counter where it reports one, else
HomePower's own count, which starts when HomePower first saw it."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from .energy import finite, is_day

_HEAD = re.compile(r"^\s*(?P<who>[^:]+?)\s*:\s*(?P<rest>.+)$")
_FROM = re.compile(r"^from\s+(\d{4}-\d{2}-\d{2})$", re.IGNORECASE)
_TERM = re.compile(r"^(\d+(?:\.\d+)?)\s*(years?|cycles?|mwh)$", re.IGNORECASE)
RATE_DAYS = 30          # the rate a limit is projected at: energy out over this many days
KEEP_DAYS = 60
MAX_LINES = 30


@dataclass(frozen=True)
class Terms:
    who: str
    start: date | None = None
    years: float | None = None
    cycles: float | None = None
    mwh: float | None = None


def parse(text: str) -> list[Terms]:
    out: list[Terms] = []
    for n, line in enumerate(str(text or "").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _HEAD.match(line)
        if m is None:
            raise ValueError(f"warranty, line {n}: write it as 'battery: from 2026-01-15, 10 years, 6000 cycles, 30 MWh'")
        kw: dict[str, Any] = {}
        for part in (p.strip() for p in m["rest"].split(",") if p.strip()):
            if (f := _FROM.match(part)) is not None:
                try:
                    kw["start"] = date.fromisoformat(f[1])
                except ValueError as err:
                    raise ValueError(f"warranty, line {n}: {err}") from err
            elif (t := _TERM.match(part)) is not None:
                v, unit = float(t[1]), t[2].lower()
                if v <= 0:
                    raise ValueError(f"warranty, line {n}: '{part}' must be more than 0")
                if unit.startswith("year") and v > 100:
                    raise ValueError(f"warranty, line {n}: '{part}' is longer than any warranty (100 years at most)")
                kw["years" if unit.startswith("year") else "cycles" if unit.startswith("cycle") else "mwh"] = v
            else:
                raise ValueError(f"warranty, line {n}: '{part[:40]}' is not 'from <date>', 'N years', 'N cycles' or 'N MWh'")
        if not any(k in kw for k in ("years", "cycles", "mwh")):
            raise ValueError(f"warranty, line {n}: give at least one of years, cycles or MWh")
        if "years" in kw and "start" not in kw:
            raise ValueError(f"warranty, line {n}: years need the date it started (from 2026-01-15)")
        out.append(Terms(m["who"].strip(), **kw))
    if len(out) > MAX_LINES:
        raise ValueError(f"warranty: at most {MAX_LINES} lines")
    return out


class OutLog:
    """Each battery's lifetime energy out (kWh) at the end of each day, for the rate a limit is projected at."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.days: dict[str, dict[str, float]] = {}
        for day, devs in (data or {}).items() if isinstance(data, dict) else ():
            if is_day(day) and isinstance(devs, dict):
                self.days[day] = {str(k): finite(v) for k, v in devs.items() if finite(v, -1.0) >= 0}

    def dump(self) -> dict[str, Any]:
        return self.days

    def forget(self, did: str) -> None:
        for d in self.days.values():
            d.pop(did, None)

    def add(self, day: str, did: str, out_kwh: float | None) -> None:
        if out_kwh is None or out_kwh < 0:
            return
        self.days.setdefault(day, {})[did] = out_kwh
        for old in sorted(self.days)[:-KEEP_DAYS]:
            del self.days[old]

    def rate(self, did: str, today: str) -> float | None:
        """kWh out a day over (up to) the last RATE_DAYS days; None with under a week recorded or a counter that went back."""
        rows = [(d, v[did]) for d, v in sorted(self.days.items()) if did in v and d <= today]
        if len(rows) < 2:
            return None
        first = next(((d, v) for d, v in rows if date.fromisoformat(d) >= date.fromisoformat(rows[-1][0]) - timedelta(days=RATE_DAYS)), rows[0])
        days = (date.fromisoformat(rows[-1][0]) - date.fromisoformat(first[0])).days
        if days < 7 or rows[-1][1] < first[1]:
            return None
        return (rows[-1][1] - first[1]) / days


def status(t: Terms, today: date, out_kwh: float | None, capacity_wh: float, rate_kwh_day: float | None) -> list[dict[str, Any]]:
    """Each limit: what it is, how much is used (%), and the date it would be reached (None: not known / not at this rate)."""
    rows: list[dict[str, Any]] = []
    if t.years is not None and t.start is not None:
        days = round(t.years * 365.25)
        try:
            end: date | None = t.start + timedelta(days=days)
        except OverflowError:
            end = None                       # past the year 9999 (a start date typed far ahead): no date to give
        used = (today - t.start).days / max(1, days)
        rows.append({"kind": "years", "limit": t.years, "used_pct": round(100 * max(0.0, used), 1),
                     "reached": None if end is None else end.isoformat()})

    def by_energy(kind: str, limit_kwh: float, limit: float) -> None:
        if out_kwh is None:
            rows.append({"kind": kind, "limit": limit, "used_pct": None, "reached": None})
            return
        left = limit_kwh - out_kwh
        reached = (today if left <= 0 else today + timedelta(days=round(left / rate_kwh_day))
                   if rate_kwh_day and rate_kwh_day > 0 and left / rate_kwh_day < 365 * 100 else None)
        rows.append({"kind": kind, "limit": limit, "used_pct": round(100 * out_kwh / limit_kwh, 1),
                     "reached": None if reached is None else reached.isoformat()})

    if t.cycles is not None and capacity_wh > 0:
        by_energy("cycles", t.cycles * capacity_wh / 1000, t.cycles)
    if t.mwh is not None:
        by_energy("mwh", t.mwh * 1000, t.mwh)
    return rows
