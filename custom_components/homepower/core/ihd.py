"""In-home displays (IHD) and the smart-meter data they give (HA-free): the rules for a Hildebrand Glow account's data.

The MQTT part follows the Hildebrand Glow (DCC) integration (github.com/raymondjstone/ha-hildebrandglow-dcc, mqtt.py, MIT
licence, Copyright (c) 2019 Harley Watson; see drivers/glow_api.py for the notice): a Glow display publishes JSON to
<prefix>/<device id>/SENSOR/electricitymeter and .../gasmeter every few seconds, e.g.

    {"electricitymeter": {"timestamp": "2022-06-11T20:38:00Z",
      "energy": {"export": {"cumulative": 0.000, "units": "kWh"},
                 "import": {"cumulative": 6613.405, "day": 13.252, "units": "kWh", "mpan": "1234", "supplier": "ABC",
                            "price": {"unitrate": 0.04998, "standingcharge": 0.24030}}},
      "power": {"value": 0.951, "units": "kW"}}}

The gas message has the same shape under "gasmeter", with "mprn" and the volume register in "cumulativevol" /
"cumulativevolunits". Prices are in pounds.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

ELECTRICITY_USAGE = "electricity.consumption"
GAS_USAGE = "gas.consumption"
USAGE_CLASSIFIERS = (ELECTRICITY_USAGE, GAS_USAGE)
COST_CLASSIFIERS = (f"{ELECTRICITY_USAGE}.cost", f"{GAS_USAGE}.cost")
ELECTRICITY_EXPORT = "electricity.export"

METER_POLL_S = 300              # the DCC data: asked for only in the half-hour windows (should_update)
ACCOUNT_POLL_S = 60             # the displays' last-seen times
LIVE_STALE_S = 600              # a power reading older than this is not the power now
FEED_QUIET_S = 300              # the display's MQTT feed silent this long: its figures come from Hildebrand's API instead
GATEWAY_OFFLINE_S = 600         # a display silent this long is offline
DAY_RESET_GRACE = time(2, 0)    # the display's clock and Home Assistant's differ: the day total may reset up to 02:00
REPLACED_S = 3600                # a register lower for this long is another meter's, not a dip (#1076)
INVALID_POWER = -8388.608       # the display's "no reading"

# Statuses that mean the account will never have the endpoint, unlike a rate limit or an outage
UNSUPPORTED_STATUSES = (400, 401, 403, 404, 405, 501)

ENERGY_KWH = {"wh": 0.001, "kwh": 1.0, "mwh": 1000.0}
POWER_KW = {"w": 0.001, "kw": 1.0}
VOLUME_M3 = {"m3": 1.0, "m³": 1.0, "ft3": 0.028316846592, "ft³": 0.028316846592}

_PREFIX_RX = re.compile(r"^[^#+/\x00][^#+\x00]*$")       # as the Glow integration takes it: a topic may hold a space


def unit_key(units: Any) -> str:
    return units.strip().lower() if isinstance(units, str) else ""


def should_update(now: datetime) -> bool:
    """0-5 or 30-35 minutes past the hour: the DCC data comes half-hourly, so only then can there be anything new."""
    return now.minute <= 5 or 30 <= now.minute <= 35


def current_window(now: datetime) -> tuple[date, int, int] | None:
    return (now.date(), now.hour, now.minute // 30) if should_update(now) else None


def day_span(now: datetime, start_of_day: Any) -> tuple[datetime, datetime]:
    """(start, end) of the day whose totals to ask for. Until 01:05 yesterday's, as the DCC is still completing it (gas
    can be half an hour behind electricity); after that today's so far. start_of_day(dt) is local midnight of dt's day."""
    if now.time() <= time(1, 5):
        return start_of_day(now - timedelta(days=1)), start_of_day(now) - timedelta(seconds=1)
    return start_of_day(now), now.replace(second=0, microsecond=0)


def valid_prefix(prefix: str) -> bool:
    return bool(_PREFIX_RX.match(prefix))


def scaled(value: Any, divisor: float, digits: int) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value) / divisor, digits)
    except (TypeError, ValueError, OverflowError):
        return None


def current_tariff(history: list[Any], now: datetime) -> Any:
    """The newest tariff already in force (the newest of all when every one starts later)."""
    if not history:
        return None
    current = None
    for entry in history:
        if entry.effective_from is None or entry.effective_from <= now:
            current = entry
    return current or history[-1]


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _in(value: float | None, units: Any, table: dict[str, float]) -> float | None:
    """A value in the unit its sensor is registered in; a missing or unknown unit is taken as that unit already."""
    if value is None:
        return None
    return value * table.get(unit_key(units), 1.0)


@dataclass
class MqttMeterData:
    """The latest a display sent for one meter (energy in kWh, power in kW, volume in m³, prices in pounds)."""
    received: datetime
    timestamp: datetime | None = None
    power: float | None = None
    import_cumulative: float | None = None
    import_day: float | None = None
    export_cumulative: float | None = None
    volume_cumulative: float | None = None
    unit_rate: float | None = None
    standing_charge: float | None = None
    supplier: str | None = None
    day_reset_on: date | None = None        # the local day the day total last fell (once a day), and what it fell from
    day_before_reset: float | None = None
    lower_since: dict[str, datetime] = field(default_factory=dict)       # the registers now read lower than kept, since when


def parse_meter_payload(body: dict[str, Any], received: datetime) -> MqttMeterData:
    energy = _dict(body.get("energy"))
    imported, exported = _dict(energy.get("import")), _dict(energy.get("export"))
    price, power = _dict(imported.get("price")), _dict(body.get("power"))
    pw = _number(power.get("value"))
    if pw is not None and round(pw, 3) == INVALID_POWER:
        pw = None
    stamp = None
    if isinstance(body.get("timestamp"), str):
        try:
            stamp = datetime.fromisoformat(body["timestamp"].replace("Z", "+00:00"))
            stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
        except ValueError:
            stamp = None
    iu = imported.get("units")
    supplier = imported.get("supplier")
    return MqttMeterData(
        received=received, timestamp=stamp, power=_in(pw, power.get("units"), POWER_KW),
        import_cumulative=_in(_number(imported.get("cumulative")), iu, ENERGY_KWH),
        import_day=_in(_number(imported.get("day")), iu, ENERGY_KWH),
        export_cumulative=_in(_number(exported.get("cumulative")), exported.get("units"), ENERGY_KWH),
        volume_cumulative=_in(_number(imported.get("cumulativevol")), imported.get("cumulativevolunits"), VOLUME_M3),
        unit_rate=_number(price.get("unitrate")), standing_charge=_number(price.get("standingcharge")),
        supplier=supplier if isinstance(supplier, str) else None)


def merge_meter_data(previous: MqttMeterData | None, new: MqttMeterData, local: Any) -> MqttMeterData:
    """The new message over the last values. The display now and then sends zeros or dips, which would make Home
    Assistant's statistics count the whole register again when it recovers, so: a missing value keeps the last one; a
    register (cumulative) that is 0 or lower than before is left out, until it has been lower for REPLACED_S (the meter was exchanged);
    the day total may fall only once a day (_day_total);
    a zero price is left out (sent before the display knows the tariff). local(dt) is dt in Home Assistant's time zone."""
    regs = ("import_cumulative", "export_cumulative", "volume_cumulative")
    if previous is None:
        merged = replace(new)
        for attr in (*regs, "unit_rate", "standing_charge"):
            if not getattr(merged, attr):
                setattr(merged, attr, None)
        return merged
    merged = replace(previous, received=new.received, power=new.power, lower_since=dict(previous.lower_since))      # power: better unknown than old
    for attr in ("timestamp", "supplier"):
        if getattr(new, attr) is not None:
            setattr(merged, attr, getattr(new, attr))
    for attr in regs:
        value, old = getattr(new, attr), getattr(previous, attr)
        if not value:
            continue
        if old is None or value >= old or (new.received - merged.lower_since.setdefault(attr, new.received)).total_seconds() >= REPLACED_S:
            setattr(merged, attr, value)
            merged.lower_since.pop(attr, None)
    if new.import_day is not None:
        _day_total(previous, new, merged, local)
    for attr in ("unit_rate", "standing_charge"):
        if getattr(new, attr):
            setattr(merged, attr, getattr(new, attr))
    return merged


def _day_total(previous: MqttMeterData, new: MqttMeterData, merged: MqttMeterData, local: Any) -> None:
    """A rise is taken. A fall is the daily reset only once a day, and only shortly after local midnight or after a feed
    quiet over that time: anything else is a glitch. By the time of day, not the last message's date, as the display's
    first messages after midnight can still carry yesterday's total."""
    now = local(new.received)
    assert new.import_day is not None
    if previous.import_day is None or new.import_day >= previous.import_day:
        if (previous.day_reset_on == now.date() and previous.day_before_reset is not None and now.time() < DAY_RESET_GRACE
                and new.import_day >= previous.day_before_reset):
            return          # yesterday's total again just after the fall: hold the low one rather than count yesterday twice
        merged.import_day = new.import_day
        return
    last = local(previous.received)       # (one that went quiet just after midnight can have ended on yesterday's total, too)
    quiet_over_reset = last.date() != now.date() or last.time() < DAY_RESET_GRACE
    if previous.day_reset_on != now.date() and (now.time() < DAY_RESET_GRACE or quiet_over_reset):
        merged.import_day, merged.day_reset_on, merged.day_before_reset = new.import_day, now.date(), previous.import_day


def day_total_shown(value: float, now: datetime, shown: tuple[datetime, float] | None) -> float:
    """Today's usage as it is shown: never falling within the day, whichever source it came from (the DCC runs behind the
    display), since the Energy dashboard counts a fall as a new day. `shown`: what was shown last, and when (local). Only from
    DAY_RESET_GRACE on: before that the display can still be sending yesterday's total, which would stay all day (#793)."""
    held = shown is not None and shown[0].date() == now.date() and shown[0].time() >= DAY_RESET_GRACE and value < shown[1]
    return shown[1] if held and shown is not None else value


@dataclass
class MeterData:
    """The latest polled from the API for one meter: today's totals (kWh, or pence for the cost), the tariff, the times."""
    usage: float | None = None
    cost: float | None = None
    export: float | None = None
    cost_day_start: datetime | None = None
    usage_day: Any = None                       # the local date `usage` is the total of (until 01:05: yesterday)
    rates: Any = None
    tariff_history: list[Any] = field(default_factory=list)
    last_time: datetime | None = None
    meter_read: Any = None


def mqtt_route(meters: list[Any], kind: str, mpxn: str | None) -> Any:
    """The meter a display's message is for: by its MPAN / MPRN, else the one meter of that supply."""
    supply = "electricity" if kind == "electricitymeter" else "gas"
    candidates = [m for m in meters if m.supply == supply]
    if mpxn:
        for m in candidates:
            if m.mpxn == mpxn:
                return m
    return candidates[0] if len(candidates) == 1 else None
