"""n3rgy (HA-free): a home's own smart meter data from the DCC, through n3rgy's consumer API, read into plain values.

The consumer API (consumer-api.data.n3rgy.com) is keyed by the in-home display's MAC address (16 letters and digits, no
hyphens), once the home has been signed up on n3rgy's consumer site with it. GET /<fuel>/consumption/1?start=YYYYMMDD&
end=YYYYMMDD&output=json answers {"values": [{"timestamp": "YYYY-MM-DD HH:MM", "value": <kWh or m³>}, ...]} for each half
hour (UTC), stamped at its END (12:00 is 11:30 to 12:00, as n3rgy's own help says, #758). The data is historic: the DCC's half hours, often hours behind, so there is no power now and it is never the
grid reading. Electricity in kWh; gas in the unit the answer names (m³ when it names none: the DCC's own)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

POLL_S = 30 * 60            # every half hour (a new half hour comes at most that often, usually hours late)
BACKOFF_MAX_S = 6 * 3600
DAYS_BACK = 2               # asked for: the day before yesterday to today (UTC dates, so a local day is always covered)
FUELS = ("electricity", "gas")
MAC_RX = re.compile(r"^[0-9A-F]{16}$")


class N3Error(ValueError):
    pass


class N3AuthError(N3Error):
    """n3rgy refused the MAC (not signed up, or consent withdrawn)."""


def clean_mac(mac: str) -> str | None:
    """The IHD's MAC as n3rgy wants it (no hyphens, colons or spaces; upper case), or None if it is not one."""
    m = re.sub(r"[\s:\-]", "", mac or "").upper()
    return m if MAC_RX.fullmatch(m) else None


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def values(raw: Any) -> list[tuple[datetime, float]]:
    """The answer's half hours as (start, value), oldest first; the timestamps are UTC, each the end of its half hour."""
    if not isinstance(raw, dict) or not isinstance(raw.get("values"), list):
        raise N3Error("n3rgy's answer has no readings in it")
    out: dict[datetime, float] = {}
    for r in raw["values"]:
        if not isinstance(r, dict) or (v := _num(r.get("value"))) is None or not isinstance(r.get("timestamp"), str):
            continue
        try:
            t = datetime.strptime(r["timestamp"].strip()[:16], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        out[t - timedelta(minutes=30)] = v
    return sorted(out.items())


def unit(raw: Any, fuel: str) -> str:
    """kWh, or m³ for gas unless the answer says kWh."""
    named = str(raw.get("unit") or "").strip().lower() if isinstance(raw, dict) else ""
    if fuel == "electricity" or named == "kwh":
        return "kWh"
    return "m³"


@dataclass
class N3Reading:
    unit: str
    today: float | None              # today's half hours added up (local day); None while none has come
    yesterday: float | None          # yesterday's, once all its half hours have come (46 or 50 when the clocks change)
    yesterday_so_far: float | None   # yesterday's, however many have come
    newest_at: datetime | None       # the newest half hour's start
    newest: float | None


def reading(rows: list[tuple[datetime, float]], unit_: str, yday: datetime, today: datetime, tomorrow: datetime) -> N3Reading:
    """The half hours as today's and yesterday's totals; yday, today, tomorrow: the local days' starts (aware)."""
    def within(a: datetime, b: datetime) -> list[float]:
        return [v for t, v in rows if a <= t < b]

    t_rows, y_rows = within(today, tomorrow), within(yday, today)
    want = int((today.astimezone(timezone.utc) - yday.astimezone(timezone.utc)).total_seconds() // 1800)
    newest = rows[-1] if rows else None
    return N3Reading(unit=unit_, today=round(sum(t_rows), 3) if t_rows else None,
                     yesterday=round(sum(y_rows), 3) if y_rows and len(y_rows) >= want else None,
                     yesterday_so_far=round(sum(y_rows), 3) if y_rows else None,
                     newest_at=newest[0] if newest else None, newest=newest[1] if newest else None)
