"""The month in one report: money, energy, cycles (HA-free).

Built from what HomePower already keeps day by day: the savings ledger (what the batteries saved and earned, what grid
charging cost), the daily energy figures (solar, grid import and export, the share bought at the cheap rate) and each
battery's capacity. A month that has not ended is reported so far."""
from __future__ import annotations

from typing import Any


def month_keys(days: dict[str, Any], month: str) -> list[str]:
    return sorted(k for k in days if k.startswith(month + "-"))


def month_report(month: str, ledger_days: dict[str, dict[str, float]], daily_days: dict[str, dict[str, float]],
                 capacity_wh: float, currency: str = "£") -> dict[str, Any] | None:
    """{"month", "days", "saved", "value", "bought", "charged_kwh", "discharged_kwh", "cycles", "pv_kwh", "import_kwh",
    "export_kwh", "self_use_pct", "cheap_pct", "text"}; None for a month with nothing recorded."""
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
    known = ds("import_known")
    cycles = dis * 1000 / capacity_wh if capacity_wh > 0 else None
    r: dict[str, Any] = {
        "month": month, "days": len(set(lk) | set(dk)), "saved": round(saved, 2), "value": round(ls("value"), 2),
        "bought": round(ls("bought"), 2), "charged_kwh": round(ls("charged"), 1), "discharged_kwh": round(dis, 1),
        "cycles": None if cycles is None else round(cycles, 1), "pv_kwh": round(pv, 1), "import_kwh": round(imp, 1),
        "export_kwh": round(exp, 1), "self_use_pct": round(100 * (1 - min(exp, used) / used)) if used >= 0.2 else None,
        "cheap_pct": round(100 * ds("import_cheap") / known) if known >= 0.2 else None,
    }
    parts = [f"{month}: the batteries saved about {currency}{saved:.2f}"
             + (f" (they cost {currency}{r['bought']:.2f} to charge from the grid)" if r["bought"] else "") + "."]
    parts.append(f"In {r['charged_kwh']:g} kWh, out {r['discharged_kwh']:g} kWh"
                 + (f", about {r['cycles']:g} full cycles" if r["cycles"] is not None else "") + ".")
    if imp or exp:
        parts.append(f"Grid: {imp:.0f} kWh in" + (f" ({r['cheap_pct']}% at the cheap rate)" if r["cheap_pct"] is not None else "")
                     + f", {exp:.0f} kWh out.")
    if pv >= 0.2:
        parts.append(f"Solar: {pv:.0f} kWh" + (f", {r['self_use_pct']}% used at home" if r["self_use_pct"] is not None else "") + ".")
    r["text"] = " ".join(parts)
    return r


def previous_month(day: str) -> str:
    """The month before the one `day` ("YYYY-MM-DD") is in."""
    y, m = int(day[:4]), int(day[5:7])
    return f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"


def csv_rows(reports: list[dict[str, Any]]) -> list[list[Any]]:
    keys = ["month", "days", "saved", "value", "bought", "charged_kwh", "discharged_kwh", "cycles", "pv_kwh", "import_kwh",
            "export_kwh", "self_use_pct", "cheap_pct"]
    return [keys] + [[r.get(k) for k in keys] for r in reports]
