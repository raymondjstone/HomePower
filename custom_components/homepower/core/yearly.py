"""The year in review (#419). HA-free.

The daily energy figures are kept for 120 days, so each month's report (core/monthly.py) is kept here as it is built,
for three years: a year can then be reported whole. The year adds the months up and names the best and worst month."""
from __future__ import annotations

from typing import Any

from .energy import finite
from .monthly import money, month_name, month_report, saved_text

KEEP_MONTHS = 36
FULL_DAYS = 20           # a month with this many of its days recorded speaks for all of it
SUMS = ("saved", "value", "bought", "charged_kwh", "discharged_kwh", "pv_kwh", "import_kwh", "export_kwh")
OPTIONAL = ("cycles", "co2_kg", "pv_used_kwh", "solar_out_kwh", "self_use_pct", "cheap_pct")      # numbers that may be missing (None)


def _is_month(k: Any) -> bool:
    return isinstance(k, str) and len(k) == 7 and k[4] == "-" and k[:4].isdigit() and k[5:].isdigit() and 1 <= int(k[5:]) <= 12


def _clean(month: str, v: dict[str, Any]) -> dict[str, Any]:
    """A kept month as the year adds it up: its figures numbers (a damaged or hand-edited save: junk read as 0 or missing,
    #440), named by its key."""
    out: dict[str, Any] = {**v, "month": month, "days": int(finite(v.get("days")))}
    out.update({k: finite(v.get(k)) for k in SUMS})
    out.update({k: (None if v.get(k) is None else finite(v.get(k), float("nan"))) for k in OPTIONAL if k in v})
    return {k: x for k, x in out.items() if not (isinstance(x, float) and x != x)}


class MonthArchive:
    def __init__(self, data: Any = None) -> None:
        d = data if isinstance(data, dict) else {}
        self.months: dict[str, dict[str, Any]] = {k: _clean(k, v) for k, v in d.items() if _is_month(k) and isinstance(v, dict)}

    def dump(self) -> dict[str, Any]:
        return self.months

    def update(self, months: list[str], ledger_days: dict[str, Any], daily_days: dict[str, Any], capacity_wh: float,
               co2: Any = None) -> None:
        """Keep each month's report as it stands now (the current and the last month, called once a day). A month whose
        days have aged out of the daily figures keeps what was kept before. The newest month kept is brought up to date too:
        with Home Assistant off for a month or more since, its last day came in after it was kept."""
        for m in sorted({*months, *sorted(self.months)[-1:]}):
            r = month_report(m, ledger_days, daily_days, capacity_wh)
            if r is None:
                continue
            r.pop("text", None)
            if co2 is not None and (kg := co2(m)) is not None:
                r["co2_kg"] = kg
            old = self.months.get(m)
            if old is None or r["days"] >= old.get("days", 0):
                self.months[m] = r
        for gone in sorted(self.months)[:-KEEP_MONTHS]:
            del self.months[gone]

    def year_rate(self, month: str) -> float | None:
        """What a day saved on average over the twelve months before `month`, each counted alike; None unless every one of them is
        kept with most of its days: what is missing would leave out a season (#1334)."""
        y, m = int(month[:4]), int(month[5:])
        rows = [self.months.get(f"{y - (m <= n)}-{(m - n - 1) % 12 + 1:02d}") for n in range(1, 13)]
        rates = [r["saved"] / r["days"] for r in rows if r is not None and r["days"] >= FULL_DAYS]
        return sum(rates) / 12 if len(rates) == 12 else None

    def year(self, year: str, currency: str) -> dict[str, Any] | None:
        """The year's figures and a few lines of text; None for a year with nothing kept."""
        ms = [self.months[k] for k in sorted(self.months) if k.startswith(year + "-")]
        if not ms:
            return None
        r: dict[str, Any] = {"year": year, "months": len(ms), "days": sum(int(m.get("days") or 0) for m in ms)}
        for k in SUMS:
            r[k] = round(sum(float(m.get(k) or 0.0) for m in ms), 2 if k in ("saved", "value", "bought") else 1)
        co2 = [float(m["co2_kg"]) for m in ms if m.get("co2_kg") is not None]
        r["co2_kg"] = round(sum(co2), 1) if co2 else None
        cyc = [float(m["cycles"]) for m in ms if m.get("cycles") is not None]
        r["cycles"] = round(sum(cyc), 1) if cyc else None
        # the solar the inverters passed on (no clipped solar), as each month's own share is worked out; a month kept before
        # that was recorded counts all its solar
        used = round(sum(float(m.get("pv_used_kwh", m.get("pv_kwh")) or 0.0) for m in ms), 1)
        out = max(0.0, sum(float(m.get("solar_out_kwh", m.get("export_kwh")) or 0.0) for m in ms))       # (without what the batteries sold, #905)
        r["self_use_pct"] = round(100 * (1 - min(out, used) / used)) if used >= 1 else None
        full = [m for m in ms if int(m.get("days") or 0) >= FULL_DAYS]
        best = max(full, key=lambda m: m.get("saved") or 0.0) if full else None
        worst = min(full, key=lambda m: m.get("saved") or 0.0) if len(full) > 1 else None
        r["best"] = None if best is None else {"month": best["month"], "saved": best["saved"]}
        r["worst"] = None if worst is None else {"month": worst["month"], "saved": worst["saved"]}
        r["by_month"] = [{"month": m["month"], "saved": m.get("saved"), "pv_kwh": m.get("pv_kwh"), "import_kwh": m.get("import_kwh")} for m in ms]
        parts = [f"{year} ({r['months']} month{'' if r['months'] == 1 else 's'} recorded): the batteries {saved_text(r['saved'], currency)}."]
        parts.append(f"In {r['charged_kwh']:g} kWh, out {r['discharged_kwh']:g} kWh"
                     + (f", about {r['cycles']:g} full cycle{'' if r['cycles'] == 1 else 's'}" if r["cycles"] is not None else "") + ".")
        if r["pv_kwh"] >= 1:
            parts.append(f"Solar: {r['pv_kwh']:.0f} kWh" + (f", {r['self_use_pct']}% used at home" if r["self_use_pct"] is not None else "") + ".")
        if r["import_kwh"] or r["export_kwh"]:            # (none counted: no grid reading, #836)
            parts.append(f"Grid: {r['import_kwh']:.0f} kWh in, {r['export_kwh']:.0f} kWh out.")
        if r["co2_kg"] and r["co2_kg"] > 0:
            parts.append(f"The batteries and solar avoided about {r['co2_kg']:g} kg of CO2.")
        elif r["co2_kg"]:
            parts.append(f"Charging from the grid added about {-r['co2_kg']:g} kg of CO2 more than the batteries and solar avoided.")
        if best is not None and worst is not None and best is not worst:
            parts.append(f"Best month {month_name(best['month'])} ({money(best['saved'], currency)}), "
                         f"weakest {month_name(worst['month'])} ({money(worst['saved'], currency)}).")
        r["text"] = " ".join(parts)
        return r
