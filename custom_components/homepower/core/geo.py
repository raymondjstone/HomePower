"""geo (Green Energy Options) displays (HA-free): what geo's cloud API answers, read into plain values.

A geo Trio (with its Wi-Fi module) or a SeeZero display sends to geo's cloud (api.geotogether.com), read with the
app's login (the community Geo Home integration does the same; the Geo Home app itself was retired in October 2026,
SeeZero displays still answer). POST usersservice/v2/login {identity, password} gives an access token (sent as Bearer);
api/userapi/v2/user/detail-systems lists the systems; api/userapi/system/smets2-live-data/<id> gives the power now
(power[]: type ELECTRICITY or GAS_ENERGY, watts; powerTimestamp and latestUtc: when the display last sent, Unix seconds) and api/userapi/system/smets2-periodic-data/<id> the registers
(totalConsumptionList: kWh for electricity, the gas register in m³ x 1000), today's use and cost (currentCostsElec /
currentCostsGas, duration DAY: energyAmount kWh, costAmount pence) and the unit rate (activeTariffList, pence/kWh)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

POLL_S = 120                # as often as the community integration reads it
BACKOFF_MAX_S = 1800
STALE_S = 330.0             # a power reading older than this is not the power now
SUPPLIES = {"ELECTRICITY": "electricity", "GAS_ENERGY": "gas"}


class GeoError(ValueError):
    pass


class GeoAuthError(GeoError):
    """The login was refused."""


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float(v)
    except OverflowError:                # (a whole number too large for one, #1011)
        return None
    return f if f == f and abs(f) != float("inf") else None

def _list(v: Any) -> list[Any]:
    """A list from the answer, or none: a number or text where a list belongs is an answer to skip, not an error."""
    return v if isinstance(v, list) else []


def token(raw: Any) -> str:
    if not isinstance(raw, dict) or not raw.get("validated") or not isinstance(raw.get("accessToken"), str) or not raw["accessToken"]:
        raise GeoAuthError("geo refused the login (the email address and password of the geo app)")
    return str(raw["accessToken"])


def systems(raw: Any) -> list[tuple[str, str]]:
    """The account's systems with devices: (id, name)."""
    got = raw.get("systemDetails") if isinstance(raw, dict) else None
    out = []
    for s in got if isinstance(got, list) else []:
        if isinstance(s, dict) and s.get("systemId") and s.get("devices"):
            out.append((str(s["systemId"])[:64], str(s.get("name") or "geo")[:60]))
    return out


@dataclass
class GeoSupply:
    power_w: float | None = None
    today_kwh: float | None = None
    cost_today: float | None = None          # £
    register: float | None = None            # kWh for electricity, m³ for gas
    rate: float | None = None                # £/kWh


@dataclass
class GeoReading:
    supplies: dict[str, GeoSupply] = field(default_factory=dict)
    sent: float | None = None                # when the display last sent (Unix seconds); None when the answer does not say

    def view(self) -> dict[str, Any]:
        return {k: vars(v) for k, v in self.supplies.items()}


def live(raw: Any, into: GeoReading) -> None:
    """The live answer's power for each supply, and when the display sent it: geo goes on answering with the last reading
    after a display has stopped sending (#978)."""
    if isinstance(raw, dict):
        into.sent = max((v for k in ("powerTimestamp", "latestUtc") if (v := _num(raw.get(k))) is not None and v > 0), default=None)
    for p in _list(raw.get("power") if isinstance(raw, dict) else None):
        if isinstance(p, dict) and p.get("valueAvailable") and (s := SUPPLIES.get(str(p.get("type")))) is not None:
            into.supplies.setdefault(s, GeoSupply()).power_w = _num(p.get("watts"))


def periodic(raw: Any, into: GeoReading) -> None:
    """The periodic answer's registers, today's use and cost, and the unit rates."""
    if not isinstance(raw, dict):
        raise GeoError("geo's answer has no readings in it")
    for t in _list(raw.get("totalConsumptionList")):
        if isinstance(t, dict) and t.get("valueAvailable") and (s := SUPPLIES.get(str(t.get("commodityType")))) is not None:
            v = _num(t.get("totalConsumption"))
            into.supplies.setdefault(s, GeoSupply()).register = None if v is None else round(v / 1000.0, 3) if s == "gas" else round(v, 3)
    for key, s in (("currentCostsElec", "electricity"), ("currentCostsGas", "gas")):
        for c in _list(raw.get(key)):
            if isinstance(c, dict) and c.get("duration") == "DAY":
                sup = into.supplies.setdefault(s, GeoSupply())
                sup.today_kwh = _num(c.get("energyAmount"))
                cost = _num(c.get("costAmount"))
                sup.cost_today = None if cost is None else round(cost / 100.0, 2)
    for t in _list(raw.get("activeTariffList")):
        if isinstance(t, dict) and t.get("valueAvailable", True) and (s := SUPPLIES.get(str(t.get("commodityType")))) is not None:
            price = _num(t.get("activeTariffPrice"))
            into.supplies.setdefault(s, GeoSupply()).rate = None if price is None else round(price / 100.0, 4)
