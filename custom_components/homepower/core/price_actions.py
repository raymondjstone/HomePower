"""Price lists that Home Assistant's own price integrations give only through an action (HA-free): Nord Pool, Tibber,
EnergyZero and easyEnergy. Their sensors have the price now and nothing about the hours ahead, so HomePower asks for the list
itself when one of their "current price" sensors is chosen (#811). The shapes are those of each integration's services.py."""
from __future__ import annotations

from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from .rates import Slot, parse_rates, scaled

PLATFORMS = ("nordpool", "tibber", "energyzero", "easyenergy")
_CURRENT = ("current_price", "current_hour_price")          # the sensors of the price now (not the day's highest, next hour's...)


def is_price_now(platform: str, unique_id: str, unit: Any) -> bool:
    """Is this the integration's sensor of the electricity price now? Tibber's has the home's id alone as its own."""
    if platform not in PLATFORMS or not str(unit or "").lower().endswith("/kwh"):
        return False
    return platform == "tibber" or (unique_id.endswith(_CURRENT) and "_gas_" not in unique_id)


def requests(platform: str, unique_id: str, entry_id: str, options: dict[str, Any], day: date) -> list[tuple[str, dict[str, Any]]]:
    """The action and its data for the prices of one day; a second one to try where Home Assistant's versions differ."""
    d = day.isoformat()
    if platform == "nordpool":
        return [("get_prices_for_date", {"config_entry": entry_id, "date": d})]
    if platform == "tibber":
        return [("get_prices", {"start": d + "T00:00:00", "end": (day + timedelta(days=1)).isoformat() + "T00:00:00"})]
    data: dict[str, Any] = {"config_entry": entry_id, "start": d, "end": d}
    if platform == "easyenergy" and "_return_" in unique_id:
        return [("get_energy_return_prices", data), ("get_energy_return_prices", data | {"incl_vat": True})]     # (until 2026: required)
    data["incl_vat"] = True                                  # as their sensors are
    if options.get("electricity_price_interval") == "quarter_hourly":
        data["interval"] = "quarter"
    if "_all_in_" in unique_id:
        data["price_type"] = "all_in"
    return [("get_energy_prices" if platform == "energyzero" else "get_energy_usage_prices", data)]


def slots(platform: str, unique_id: str, names: tuple[Any, ...], answer: Any, tz: tzinfo | None) -> list[Slot]:
    """The prices per kWh in an action's answer. `names`: what the home may be called (Tibber gives a list for each home)."""
    if not isinstance(answer, dict):
        return []
    if platform == "nordpool":                               # by area, per MWh whatever the sensor's unit
        area = unique_id.rsplit("-", 1)[0]
        return scaled(parse_rates({"prices": answer.get(area)}, tz), 0.001)
    got = answer.get("prices")
    if platform == "tibber" and isinstance(got, dict):
        got = next((got[n] for n in names if n in got), next(iter(got.values())) if len(got) == 1 else None)
    return parse_rates({"prices": got}, tz)


def merge(old: list[Slot], new: list[Slot], since: datetime) -> list[Slot]:
    """The new prices, and the old ones for moments these do not cover, from `since` on."""
    kept = [x for x in old if x.end > since and not any(x.start < n.end and n.start < x.end for n in new)]
    return sorted([*new, *kept], key=lambda x: x.start)
