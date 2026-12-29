"""The month in one report: money, energy, cycles (HA-free).

Built from what HomePower already keeps day by day: the savings ledger (what the batteries saved and earned, what grid
charging cost), the daily energy figures (solar, grid import and export, the share bought at the cheap rate) and each
battery's capacity. A month that has not ended is reported so far."""
from __future__ import annotations

from datetime import date
from typing import Any

from .insights import DailyStats


def saved_text(amount: float, currency: str) -> str:
    """'saved about £1.20', or for a loss 'cost about £0.50 more than they saved' (never 'saved about £-0.50')."""
    if amount > -0.005:
        return f"saved about {currency}{max(0.0, amount):.2f}"
    return f"cost about {currency}{-amount:.2f} more than they saved"


def money(amount: float, currency: str) -> str:
    """An amount that may be below zero: '-£3.20' (not '£-3.20'), and a loss under half a penny '£0.00' (#576)."""
    r = round(amount, 2)
    return f"{'-' if r < 0 else ''}{currency}{abs(r):.2f}"


def month_keys(days: dict[str, Any], month: str) -> list[str]:
    prefix = month + "-"
    return sorted([k for k in days if k.startswith(prefix)])      # (twelve reports over years of days, at every live update: #766)


def month_name(month: str) -> str:
    """'2026-11' as people read it: 'November 2026' (never a bare number that could be read month first)."""
    try:
        d = date.fromisoformat(f"{month}-01")
    except ValueError:
        return month
    return f"{_MONTHS[d.month - 1]} {d.year}"


_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


DAILY_FIGURES = ("pv_kwh", "import_kwh", "export_kwh", "pv_used_kwh", "solar_out_kwh", "self_use_pct", "cheap_pct")      # from the daily energy figures


def month_report(month: str, ledger_days: dict[str, dict[str, float]], daily_days: dict[str, dict[str, float]],
                 capacity_wh: float, currency: str = "£", kept: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """{"month", "days", "saved", "value", "bought", "charged_kwh", "discharged_kwh", "cycles", "pv_kwh", "import_kwh",
    "export_kwh", "self_use_pct", "cheap_pct", "text"}; None for a month with nothing recorded.

    The daily solar and grid figures are kept for less time than the savings: once some of the month's days have aged out,
    those figures are `kept`'s (the month as core/yearly.py kept it), or None when it was never kept, not what is left (#743)."""
    lk, dk = month_keys(ledger_days, month), month_keys(daily_days, month)
    if not lk and not dk:
        return None

    def ls(key: str) -> float:
        return sum(ledger_days[k].get(key, 0.0) for k in lk)

    def ds(key: str) -> float:
        return sum(daily_days[k].get(key, 0.0) for k in dk)
    saved = ls("value") - ls("cost")
    dis = ls("discharged")
    pv, exp, imp = ds("pv"), ds("export"), ds("import")
    used = sum(daily_days[k].get("pv_used", daily_days[k].get("pv", 0.0)) for k in dk)
    out = max(0.0, exp - ds("bat_export"))        # the solar that went out: not what the batteries sold (#905)
    known = ds("import_known")
    cycles = dis * 1000 / capacity_wh if capacity_wh > 0 else None
    r: dict[str, Any] = {
        "month": month, "days": len(set(lk) | set(dk)), "saved": round(saved, 2), "value": round(ls("value"), 2),
        "bought": round(ls("bought"), 2), "charged_kwh": round(ls("charged"), 1), "discharged_kwh": round(dis, 1),
        "cycles": None if cycles is None else round(cycles, 1), "pv_kwh": round(pv, 1), "import_kwh": round(imp, 1),
        "export_kwh": round(exp, 1), "pv_used_kwh": round(used, 1), "solar_out_kwh": round(out, 1),
        "self_use_pct": round(100 * (1 - min(out, used) / used)) if used >= 0.2 else None,
        "cheap_pct": round(100 * ds("import_cheap") / known) if known >= 0.2 else None,
    }
    if len(daily_days) >= DailyStats.KEEP_DAYS and lk and lk[0] < min(daily_days):
        r.update({k: (kept or {}).get(k) for k in DAILY_FIGURES})
    parts = [f"{month_name(month)}: the batteries {saved_text(saved, currency)}"
             + (f" (they cost {currency}{r['bought']:.2f} to charge from the grid)" if r["bought"] > 0
                else f" (they were paid {currency}{-r['bought']:.2f} to charge from the grid, at prices below zero)" if r["bought"] < 0
                else "") + "."]
    parts.append(f"In {r['charged_kwh']:g} kWh, out {r['discharged_kwh']:g} kWh"
                 + (f", about {r['cycles']:g} full cycle{'' if r['cycles'] == 1 else 's'}" if r["cycles"] is not None else "") + ".")
    if r["import_kwh"] or r["export_kwh"]:
        parts.append(f"Grid: {r['import_kwh'] or 0:.0f} kWh in" + (f" ({r['cheap_pct']}% at the cheap rate)" if r["cheap_pct"] is not None else "")
                     + f", {r['export_kwh'] or 0:.0f} kWh out.")
    if (r["pv_kwh"] or 0) >= 0.2:
        parts.append(f"Solar: {r['pv_kwh']:.0f} kWh" + (f", {r['self_use_pct']}% used at home" if r["self_use_pct"] is not None else "") + ".")
    r["text"] = " ".join(parts)
    return r


def previous_month(day: str) -> str:
    """The month before the one `day` ("YYYY-MM-DD") is in."""
    y, m = int(day[:4]), int(day[5:7])
    return f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"

