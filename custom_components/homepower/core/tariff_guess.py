"""Which tariff is this house on? A guess from when it imports, matched against common UK time-of-use tariffs (HA-free).

A house with batteries on a time-of-use tariff does most of its importing in the cheap hours: the batteries fill there and
run the house afterwards. The half-hours where the recorded import is most concentrated are compared with the windows of
well-known tariffs; the best match is offered as a one-click fill, never applied on its own.

The same list gives ready-made lines for the tariff comparison (Insights). Their prices are typical figures for late 2026
and are shown as such: the user is asked to put in their own."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from typing import Any

SLOTS = 48
MIN_DAYS = 3                 # fewer days than this with any import: too little to go on
MIN_SHARE = 0.5              # at least half the import must fall in the window
MIN_CHARGED = 0.1            # with this part of the import going into the batteries, the charging shows when the cheap hours begin
MIN_RATIO = 3.0              # and a window half-hour must import at least 3x an outside one, on average
NAMED_WITHIN = 0.9           # a named tariff is offered if it explains at least 90% of what the best window does


@dataclass(frozen=True)
class Known:
    name: str
    windows: tuple[tuple[str, str], ...]
    peak: float                # typical price per kWh (main units): a starting point for the comparison, not a quote
    cheap: float
    dear: float | None = None  # a third, peak rate in its own hours (#421)
    dear_windows: tuple[tuple[str, str], ...] = ()


# the Octopus prices: the average over the 14 regions in its public price list, 28-12-2026 (#1072)
KNOWN: tuple[Known, ...] = (
    Known("Octopus Go", (("00:30", "05:30"),), 0.34, 0.095),
    Known("Intelligent Octopus Go", (("23:30", "05:30"),), 0.34, 0.10),
    Known("Economy 7", (("00:30", "07:30"),), 0.30, 0.15),
    Known("Economy 7 (23:30-07:30)", (("23:30", "07:30"),), 0.30, 0.15),
    Known("Octopus Flux", (("02:00", "05:00"),), 0.265, 0.16, 0.37, (("16:00", "19:00"),)),
    Known("Cosy Octopus", (("04:00", "07:00"), ("13:00", "16:00"), ("22:00", "00:00")), 0.285, 0.14, 0.43, (("16:00", "19:00"),)),
)


def _slot(v: str) -> int:
    h, m = (int(x) for x in v.split(":"))
    return (h * 2 + (1 if m >= 30 else 0)) % SLOTS


def slots_of(windows: tuple[tuple[str, str], ...] | list[tuple[str, str]]) -> frozenset[int]:
    """The half-hours (0 = 00:00-00:30) inside the windows; a window that ends at or before its start crosses midnight."""
    out: set[int] = set()
    for a, b in windows:
        i, j = _slot(a), _slot(b)
        n = (j - i) % SLOTS or SLOTS
        out.update((i + k) % SLOTS for k in range(n))
    return frozenset(out)


def _hhmm(slot: int) -> str:
    return time((slot % SLOTS) // 2, 30 * (slot % 2)).strftime("%H:%M")


def _profile(days: dict[str, dict[str, list[float]]], last: int = 28, today: str = "") -> tuple[list[float], int]:
    """Mean import per half-hour over the newest `last` whole days that imported anything (today, half over, is left out),
    and how many days that was."""
    keys = [k for k in sorted(days) if k != today and len(days[k].get("imp") or []) == SLOTS and sum(days[k]["imp"]) > 0][-last:]
    if not keys:
        return [0.0] * SLOTS, 0
    return [sum(days[k]["imp"][i] for k in keys) / len(keys) for i in range(SLOTS)], len(keys)


def _from_charging(days: dict[str, dict[str, list[float]]], mean: list[float], today: str) -> list[float]:
    """`mean` less the import that no charging from the grid came before: a battery empty by the evening leaves the house on the
    grid until the cheap hours, and the two looked like one long window (#1330). Import beyond what the house uses is charging;
    what follows it counts until the batteries run the house again. As it is where the records show too little charging."""
    known = {k: d for k, d in days.items() if len(d.get("load") or []) == SLOTS}
    imp, n = _profile(known, today=today)
    if n < MIN_DAYS:
        return mean
    load = _profile({k: {"imp": d["load"]} for k, d in known.items() if sum(d.get("imp") or []) > 0}, today=today)[0]
    charged = [max(0.0, i - u) for i, u in zip(imp, load)]
    if sum(charged) < MIN_CHARGED * sum(imp):
        return mean
    out, on = [0.0] * SLOTS, False
    for i in [*range(SLOTS), *range(SLOTS)]:          # twice round: charging before midnight goes on after it
        on = charged[i] > max(charged) / 10 or (on and imp[i] > load[i] / 2)
        out[i] = mean[i] if on else 0.0
    return out


def _fit(mean: list[float], inside: frozenset[int]) -> tuple[float, float, float]:
    """(concentration, share, ratio): share = part of the import in the window, concentration = share less the part of the
    day the window takes (how much better than spread evenly), ratio = per-half-hour import inside vs outside."""
    total = sum(mean)
    if total <= 0 or not inside or len(inside) >= SLOTS:
        return 0.0, 0.0, 0.0
    share = sum(mean[i] for i in inside) / total
    out_avg = (total - share * total) / (SLOTS - len(inside))
    in_avg = share * total / len(inside)
    ratio = in_avg / out_avg if out_avg > 0 else float("inf")
    return share - len(inside) / SLOTS, share, ratio


def guess(days: dict[str, dict[str, list[float]]], today: str = "", uk: bool = True) -> dict[str, Any] | None:
    """The likeliest tariff from the recorded import, or None when the import shows no clear cheap window.
    {"name": known tariff or "", "windows": [["HH:MM", "HH:MM"], ...], "share": % of import in them, "days": n}.
    Not `uk`: the hours only, never a British tariff's name (#1312)."""
    mean, n = _profile(days, today=today)
    if n < MIN_DAYS:
        return None
    whole, mean = mean, _from_charging(days, mean, today)
    best_c, best_w = 0.0, frozenset[int]()
    for start in range(SLOTS):
        for length in range(4, 21):             # 2 to 10 hours
            w = frozenset((start + k) % SLOTS for k in range(length))
            c = _fit(mean, w)[0]
            if c > best_c + 1e-9:
                best_c, best_w = c, w
    named = max(KNOWN, key=lambda k: _fit(mean, slots_of(k.windows))[0])     # (several windows can beat any single one: Cosy)
    nc, _, nratio = _fit(mean, slots_of(named.windows))
    nshare = _fit(whole, slots_of(named.windows))[1]                 # (said to the user: of all the import)
    if uk and nc >= NAMED_WITHIN * best_c and nshare >= MIN_SHARE and nratio >= MIN_RATIO:
        return {"name": named.name, "windows": [list(w) for w in named.windows], "share": round(nshare * 100), "days": n}
    share, ratio = _fit(whole, best_w)[1], _fit(mean, best_w)[2]
    if share < MIN_SHARE or ratio < MIN_RATIO:
        return None
    start = next(i for i in best_w if (i - 1) % SLOTS not in best_w)
    return {"name": "", "windows": [[_hhmm(start), _hhmm(start + len(best_w))]], "share": round(share * 100), "days": n}


def comparison_lines(current_peak: float | None = None, current_cheap: float | None = None,
                     current_windows: list[tuple[str, str]] | None = None, live: dict[str, dict[str, Any]] | None = None,
                     current_standing: float | None = None, current_dear: float | None = None,
                     current_dear_windows: list[tuple[str, str]] | None = None, uk: bool = True) -> str:
    """Ready-made lines for the tariff comparison: what you are on now (from your own prices) first, then the common ones
    at typical prices, or at today's prices for your region where `live` has them (core/octopus_live.py, #411). The format
    is core/tariffs.py's. Standing charges only with your own known (`current_standing`): one side alone would be unfair.
    Not `uk`: your own only, as the common ones are British and priced in pounds (#1312)."""
    from .octopus_live import lines as live_lines

    lines = []
    if current_peak is not None:
        w = ", ".join(f"{a}-{b}" for a, b in (current_windows or []))
        cheap = f"; cheap={current_cheap:g}; window={w}" if current_cheap is not None and w else ""
        dw = ", ".join(f"{a}-{b}" for a, b in (current_dear_windows or []))
        dear = f"; dear={current_dear:g}; dear_window={dw}" if current_dear is not None and dw else ""
        own = f"; standing={current_standing:g}" if current_standing is not None else ""
        lines.append(f"My tariff; peak={current_peak:g}{cheap}{dear}{own}")
    if not uk:
        return "\n".join(lines)
    live = live or {}
    fair = current_standing is not None
    for k in KNOWN:
        if k.name in live and (got := live_lines({k.name: live[k.name]}, fair)):
            lines.append(got[0])
        else:
            dear = f"; dear={k.dear:g}; dear_window={', '.join(f'{a}-{b}' for a, b in k.dear_windows)}" if k.dear is not None else ""
            lines.append(f"{k.name}; peak={k.peak:g}; cheap={k.cheap:g}; window={', '.join(f'{a}-{b}' for a, b in k.windows)}{dear}")
    known = {k.name for k in KNOWN}
    lines += live_lines({n: t for n, t in live.items() if n not in known}, fair)     # (a flat one: Flexible Octopus)
    return "\n".join(lines)
