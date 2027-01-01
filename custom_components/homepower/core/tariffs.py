"""'What would the same usage have cost on another tariff?' (HA-free).

Tariffs are typed one per line in Settings, in main currency units per kWh:
    Name; peak=0.28; cheap=0.07; window=00:30-05:30, 13:00-16:00; dear=0.40; dear_window=16:00-19:00; export=0.15; standing=0.45
`cheap` and `window` are optional (a flat tariff), and so are `dear` and `dear_window` (a third, peak rate in its hours:
Flux, Cosy, #421); a decimal comma reads too (#1084). `export` and `standing` (per day) default to 0. `peak` is the standard rate, the one the rest of the day."""
from __future__ import annotations
from typing import Any

import re
from datetime import time
from math import isfinite

MAX_TARIFFS = 8
MAX_PRICE = 1000.0      # a price per kWh (or standing charge a day) beyond this is a typo: it would make every cost infinite
MAX_SMALL = 100_000.0   # ... in a currency of small units, where 3,000 a kWh is a price (dong, rupiah: #1310)


def parse_tariffs(text: str, small_units: bool = False) -> list[dict[str, Any]]:
    most = MAX_SMALL if small_units else MAX_PRICE
    out: list[dict[str, Any]] = []
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        name, *parts = [p.strip() for p in line.split(";")]
        if not name or "=" in name:
            raise ValueError(f"'{line}': start the line with the tariff's name")
        if len(name) > 60:
            raise ValueError(f"'{name[:60]}...': keep the tariff's name to 60 characters")
        if any(t["name"].lower() == name.lower() for t in out):
            raise ValueError(f"'{name}' is listed twice: give each tariff its own name")     # results are kept by name
        kv: dict[str, str] = {}
        for p in parts:
            if "=" not in p:
                raise ValueError(f"'{name}': '{p}' should look like peak=0.28")
            k, v = p.split("=", 1)
            kv[k.strip().lower()] = v.strip()
        unknown = set(kv) - {"peak", "cheap", "window", "dear", "dear_window", "export", "standing"}
        if unknown:
            raise ValueError(f"'{name}': unknown field {sorted(unknown)[0]} (use peak, cheap, window, dear, dear_window, export, standing)")
        if "peak" not in kv:
            raise ValueError(f"'{name}': peak=... is required")
        price = {k: _price(name, k, kv[k]) for k in ("peak", "cheap", "dear", "export", "standing") if k in kv}
        peak, cheap, dear = price["peak"], price.get("cheap"), price.get("dear")
        export, standing = price.get("export", 0.0), price.get("standing", 0.0)
        try:
            windows, dear_windows = _windows(kv.get("window", "")), _windows(kv.get("dear_window", ""))
        except ValueError as err:                  # (it says which part: '13:00 16:00' is not a time range, '25:00' not a time)
            raise ValueError(f"'{name}': {err}") from err
        if any(a == b for a, b in windows + dear_windows):  # it would read as cheap (or dear) round the clock
            raise ValueError(f"'{name}': a window must start and end at different times")
        rates = (peak, export) + tuple(x for x in (cheap, dear) if x is not None)
        if not all(isfinite(x) for x in rates + (standing,)):
            raise ValueError(f"'{name}': a price must be a number")       # 'nan' or 'inf' parse as floats
        if any(abs(x) > most for x in rates) or not 0 <= standing <= most:
            raise ValueError(f"'{name}': a price must be within ±{most:.0f} a kWh, and the standing charge 0-{most:.0f} a day")   # (a typo, not a tariff)
        if (cheap is None) != (not windows):
            raise ValueError(f"'{name}': give both cheap=... and window=..., or neither")
        if (dear is None) != (not dear_windows):
            raise ValueError(f"'{name}': give both dear=... and dear_window=..., or neither")
        out.append({"name": name, "peak": peak, "cheap": cheap, "windows": windows, "dear": dear, "dear_windows": dear_windows,
                    "export": export, "standing": standing})
    if len(out) > MAX_TARIFFS:
        raise ValueError(f"at most {MAX_TARIFFS} tariffs")
    return out


def _price(name: str, key: str, text: str) -> float:
    """A price as typed: 0.28, with a decimal comma (0,28) or a currency sign before it too (#1084)."""
    t = text.lstrip("£€$ ")
    try:
        return float(t.replace(",", ".") if re.fullmatch(r"[-+]?\d*,\d+", t) else t)
    except ValueError as err:
        raise ValueError(f"'{name}': {key}={text[:20]} is not a number (a price looks like 0.28)") from err


def _windows(text: str) -> list[tuple[time, time]]:
    """Read as the Settings boxes read them (13:00-16:00, 13.00 to 16.00, 22:00-24:00), several split by commas."""
    from .settings import parse_windows
    return parse_windows(text, same_ok=True)


def _inside(minute: int, windows: list[tuple[time, time]]) -> bool:
    t = time(minute // 60, minute % 60)
    return any((a <= t < b) if a < b else (t >= a or t < b) for a, b in windows)


def day_rates(t: dict[str, Any]) -> list[tuple[float, bool]]:
    """The tariff's import price in each half-hour of the day, and whether that is (mostly) the cheap rate: the peak rate in its
    hours, the cheap one in its, else the standard. The use is recorded by the half-hour, so one the price changes in
    (Economy 7 at 00:45-07:45) costs each rate for its part of it (#721)."""
    out = []
    for slot in range(48):
        minutes = range(slot * 30, slot * 30 + 30)
        dear = sum(_inside(m, t.get("dear_windows") or []) for m in minutes) if t.get("dear") is not None else 0
        cheap = 0 if t["cheap"] is None else sum(_inside(m, t["windows"]) and not (dear and _inside(m, t["dear_windows"])) for m in minutes)
        rest = 30 - dear - cheap
        parts = [(n, float(t[k])) for n, k in ((dear, "dear"), (cheap, "cheap"), (rest, "peak")) if n]
        out.append((parts[0][1] if len(parts) == 1 else sum(n * p for n, p in parts) / 30, cheap >= 15))
    return out


def compare(usage: dict[str, dict[str, list[float]]], tariffs: list[dict[str, Any]], days: int = 30) -> dict[str, Any]:
    """Cost of the recorded half-hourly import/export under each tariff, over the newest `days` days that have data."""
    keys = sorted(usage)[-days:]
    res = []
    for t in tariffs:
        buy = earn = 0.0
        rates = [p for p, _cheap in day_rates(t)]
        for k in keys:
            for i in range(48):
                buy += usage[k]["imp"][i] * rates[i]
                earn += usage[k]["exp"][i] * t["export"]
        standing = t["standing"] * len(keys)
        res.append({"name": t["name"], "import_cost": round(buy, 2), "export_earned": round(earn, 2),
                    "standing": round(standing, 2), "total": round(buy - earn + standing, 2)})
    return {"days": len(keys), "import_kwh": round(sum(sum(usage[k]["imp"]) for k in keys), 1),
            "export_kwh": round(sum(sum(usage[k]["exp"]) for k in keys), 1), "tariffs": sorted(res, key=lambda r: r["total"]),
            "monthly": monthly(usage, tariffs)}


def monthly(usage: dict[str, dict[str, list[float]]], tariffs: list[dict[str, Any]]) -> dict[str, Any]:
    """Each tariff's cost month by month over all the recorded days, and which tariff has been cheaper than the first
    one listed (taken to be the one you are on) for the last few complete months running."""
    months: dict[str, list[str]] = {}
    for k in sorted(usage):
        months.setdefault(k[:7], []).append(k)
    names = sorted(months)
    try:
        lowest = 0 if not names or int(months[names[0]][0][8:10]) <= 3 else 1       # recording began part way through the first month
    except ValueError:
        lowest = 0
    totals: dict[str, list[float]] = {}
    for t in tariffs:
        row = []
        rates = [p for p, _cheap in day_rates(t)]
        for m in names:
            buy = earn = 0.0
            for k in months[m]:
                for i in range(48):
                    buy += usage[k]["imp"][i] * rates[i]
                    earn += usage[k]["exp"][i] * t["export"]
            row.append(round(buy - earn + t["standing"] * len(months[m]), 2))
        totals[t["name"]] = row
    flag = None
    if len(tariffs) > 1 and len(names) > 1:
        cur = tariffs[0]["name"]
        for t in tariffs[1:]:
            run, saved = 0, 0.0
            # the newest month is still in progress: leave it out; so is the first one when recording began part way through it
            for i in range(len(names) - 2, lowest - 1, -1):
                gain = totals[cur][i] - totals[t["name"]][i]
                if gain <= 0:
                    break
                run, saved = run + 1, saved + gain
            if run >= 3 and (flag is None or saved > flag["saved"]):
                flag = {"tariff": t["name"], "current": cur, "months": run, "saved": round(saved, 2)}
    return {"months": names, "totals": totals, "cheaper_than_current": flag}
