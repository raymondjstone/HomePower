"""Live prices for the ready-made UK tariff lines (#411), from Octopus Energy's public products API: no account, no key,
nothing about the house sent (only the region letter). HA-free: the coordinator fetches, this reads.

For each tariff compared, the current product (the newest one by that name still on sale) is looked up, then its unit
rates and standing charge for the day in the chosen region. A tariff with several rates is put in the comparison's
two-rate form: the cheapest rate in its windows, the rest as one peak price weighted by its hours."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, cast
from urllib.parse import urlencode

BASE = "https://api.octopus.energy/v1/products/"
REGIONS = "ABCDEFGHJKLMNP"          # the 14 GSP regions (I and O are not used)
REGION_NAMES = {"A": "Eastern England", "B": "East Midlands", "C": "London", "D": "Merseyside and North Wales",
                "E": "West Midlands", "F": "North Eastern England", "G": "North Western England", "H": "Southern England",
                "J": "South Eastern England", "K": "Southern Wales", "L": "South Western England", "M": "Yorkshire",
                "N": "Southern Scotland", "P": "Northern Scotland"}
# the names in the comparison (core/tariff_guess.KNOWN, plus a flat one) -> the product's display name at Octopus
PRODUCTS = {"Octopus Go": "Octopus Go", "Intelligent Octopus Go": "Intelligent Octopus Go", "Octopus Flux": "Octopus Flux Import",
            "Cosy Octopus": "Cosy Octopus", "Flexible Octopus": "Flexible Octopus"}
REFRESH_S = 6 * 3600                # prices change at most daily; asked for four times a day at most


def products_url() -> str:
    return BASE + "?" + urlencode({"brand": "OCTOPUS_ENERGY", "is_business": "false", "is_variable": "true"})


def _when(v: Any) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo is not None else t.replace(tzinfo=timezone.utc)


def pick_products(body: Any, now: datetime) -> dict[str, str]:
    """{comparison name: product code} for each product found: the newest one with that display name that is on sale
    now, for import, not prepay and not a fixed-term version."""
    results = body.get("results") if isinstance(body, dict) else None
    best: dict[str, tuple[datetime, str]] = {}
    wanted = {v: k for k, v in PRODUCTS.items()}
    for p in results if isinstance(results, list) else []:
        if not isinstance(p, dict) or p.get("direction") != "IMPORT" or p.get("is_prepay") or p.get("is_business") \
                or p.get("is_variable") is False:      # (a fixed-term version may share the name)
            continue
        name = wanted.get(str(p.get("display_name") or ""))
        code = str(p.get("code") or "")
        start, end = _when(p.get("available_from")), _when(p.get("available_to")) if p.get("available_to") else None
        if name is None or not code or start is None or start > now or (end is not None and end <= now):
            continue
        if name not in best or start > best[name][0]:
            best[name] = (start, code)
    return {k: v[1] for k, v in best.items()}


def tariff_code(product: str, region: str) -> str:
    return f"E-1R-{product}-{region}"


def rates_url(product: str, region: str, kind: str, start: datetime, end: datetime) -> str:
    """kind: "standard-unit-rates", "day-unit-rates", "night-unit-rates" or "standing-charges"."""
    q = urlencode({"period_from": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "period_to": end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    return f"{BASE}{product}/electricity-tariffs/{tariff_code(product, region)}/{kind}/?{q}"


def _rows(body: Any) -> list[dict[str, Any]]:
    """The rates that apply to a direct-debit customer (those with no payment method apply to everyone)."""
    res = body.get("results") if isinstance(body, dict) else None
    rows = [r for r in res if isinstance(r, dict)] if isinstance(res, list) else []
    dd = [r for r in rows if r.get("payment_method") in (None, "DIRECT_DEBIT")]
    return dd


def _pence(r: dict[str, Any]) -> float | None:
    try:
        v = float(r["value_inc_vat"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    return v if v == v and 0 <= abs(v) <= 1000 else None


def day_rates(body: Any, start: datetime, end: datetime, tz: tzinfo) -> dict[str, Any] | None:
    """The day's unit rates in the comparison's form: {"peak": main units, "cheap": main units or None, "windows": [(HH:MM,
    HH:MM), ...] local}, and with three rates or more (Flux, Cosy) the dearest as "dear" in its "dear_windows" (#421), the
    ones between weighted by their hours as "peak". None when the reply holds no rate for the day."""
    spans: list[tuple[datetime, datetime, float]] = []
    for r in _rows(body):
        p = _pence(r)
        a = _when(r.get("valid_from"))
        b = _when(r.get("valid_to")) if r.get("valid_to") else end
        if p is None or a is None or b is None:
            continue
        a, b = max(a, start), min(b, end)
        if b > a:
            spans.append((a, b, p))
    if not spans:
        return None
    prices = sorted({p for _, _, p in spans})
    if len(prices) == 1:
        return {"peak": round(prices[0] / 100, 4), "cheap": None, "windows": []}
    low = prices[0]
    top = prices[-1] if len(prices) >= 3 else None
    mid = [s for s in spans if s[2] not in (low, top)]
    peak = sum((b - a).total_seconds() * p for a, b, p in mid) / sum((b - a).total_seconds() for a, b, _ in mid)
    windows = _windows_at(spans, low, tz)
    dear_w = _windows_at(spans, top, tz) if top is not None else []
    out: dict[str, Any] = {"peak": round(peak / 100, 4), "cheap": round(low / 100, 4) if windows else None, "windows": windows}
    if dear_w:
        out.update(dear=round(cast(float, top) / 100, 4), dear_windows=dear_w)
    return out


def two_rates(day: Any, night: Any, start: datetime, end: datetime, windows: tuple[tuple[str, str], ...]) -> dict[str, Any] | None:
    """A tariff sold as separate day and night rates with no standard one (Intelligent Octopus Go since November 2026, whose
    car rates are the same two, #757): the night rate in the tariff's own hours, which the reply does not give."""
    def one(body: Any) -> float | None:
        got = [(a, p) for r in _rows(body) if (p := _pence(r)) is not None and (a := _when(r.get("valid_from"))) is not None
               and a < end and (not r.get("valid_to") or ((b := _when(r["valid_to"])) is not None and b > start))]
        return max(got)[1] if got else None
    d, n = one(day), one(night)
    if d is None or n is None or not windows:
        return None
    return {"peak": round(d / 100, 4), "cheap": round(n / 100, 4), "windows": list(windows)}


def _windows_at(spans: list[tuple[datetime, datetime, float]], price: float, tz: tzinfo) -> list[tuple[str, str]]:
    """The local times of day the spans at `price` cover, back-to-back ones joined, one over midnight made whole."""
    windows: list[tuple[str, str]] = []
    for a, b, _p in sorted((s for s in spans if s[2] == price), key=lambda s: s[0]):
        la, lb = a.astimezone(tz), b.astimezone(tz)
        if lb.replace(tzinfo=None) <= la.replace(tzinfo=None):     # it ends as the clocks go back: 01:30 to 02:00, not to 01:00 (#1228)
            lb = la + (b.astimezone(timezone.utc) - a.astimezone(timezone.utc))
        sa, sb = la.strftime("%H:%M"), lb.strftime("%H:%M")
        if windows and windows[-1][1] == sa:
            windows[-1] = (windows[-1][0], sb)         # back to back: one window
        else:
            windows.append((sa, sb))
    if len(windows) > 1 and windows[-1][1] == windows[0][0]:
        windows[0] = (windows[-1][0], windows[0][1])  # one running over midnight was cut at the day's edges
        windows.pop()
    return [(a, b) for a, b in windows if a != b]


def standing(body: Any) -> float | None:
    """The standing charge a day, main units (the newest that applies)."""
    rows = sorted(_rows(body), key=lambda r: str(r.get("valid_from") or ""))
    vals = [p for r in rows if (p := _pence(r)) is not None]
    return round(vals[-1] / 100, 4) if vals else None


def day_span(now: datetime) -> tuple[datetime, datetime]:
    """Today, local midnight to midnight."""
    a = now.replace(hour=0, minute=0, second=0, microsecond=0)
    b = (a + timedelta(days=1, hours=2)).replace(hour=0)     # (the next midnight, also across a clock change)
    return a, b


def _price(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if f == f and abs(f) <= 10 else None


def _pairs(v: Any) -> list[list[str]]:
    return [[str(w[0]), str(w[1])] for w in v if isinstance(w, (list, tuple)) and len(w) == 2] if isinstance(v, list) else []


def clean(saved: Any) -> dict[str, Any]:
    """The prices kept over a restart, as fetched: a damaged or hand-edited save keeps only tariffs with a peak price, each
    figure a number or left out (#440)."""
    if not isinstance(saved, dict) or not isinstance(saved.get("tariffs"), dict):
        return {}
    tariffs: dict[str, Any] = {}
    for name, t in saved["tariffs"].items():
        if name not in PRODUCTS or not isinstance(t, dict) or (peak := _price(t.get("peak"))) is None:
            continue
        one: dict[str, Any] = {"peak": peak, "cheap": _price(t.get("cheap")), "windows": _pairs(t.get("windows"))}
        if (dear := _price(t.get("dear"))) is not None and _pairs(t.get("dear_windows")):
            one.update(dear=dear, dear_windows=_pairs(t.get("dear_windows")))
        if "standing" in t:
            one["standing"] = _price(t["standing"])        # (None: not known)
        if isinstance(t.get("product"), str):
            one["product"] = t["product"]
        tariffs[name] = one
    return {**{k: saved[k] for k in ("region", "day", "at") if isinstance(saved.get(k), str)}, "tariffs": tariffs}


def lines(live: dict[str, dict[str, Any]], standing: bool = True) -> list[str]:
    """Comparison lines (core/tariffs.py's form) from the live prices, in PRODUCTS' order. `standing` False: without the
    standing charge (compared with a tariff whose own is not known, it would count against these alone)."""
    out = []
    for name in PRODUCTS:
        t = live.get(name)
        if not t or t.get("peak") is None:
            continue
        line = f"{name}; peak={t['peak']:g}"
        if t.get("cheap") is not None and t.get("windows"):
            line += f"; cheap={t['cheap']:g}; window={', '.join(f'{a}-{b}' for a, b in t['windows'])}"
        if t.get("dear") is not None and t.get("dear_windows"):
            line += f"; dear={t['dear']:g}; dear_window={', '.join(f'{a}-{b}' for a, b in t['dear_windows'])}"
        if standing and t.get("standing") is not None:
            line += f"; standing={t['standing']:g}"
        out.append(line)
    return out
