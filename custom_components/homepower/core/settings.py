"""All user settings in one place: parsing, defaults and validation (HA-free)."""
from __future__ import annotations
from typing import Any

import json
import re
from dataclasses import dataclass, field
from datetime import time

from .engine import Settings as EngineSettings

# key -> default. Everything the panel / Configure flow can change lives under these keys.
DEFAULTS: dict[str, Any] = {
    "import_limit_w": 7000, "cooldown_s": 120, "total_charge_limit_w": 0, "total_discharge_limit_w": 0,
    "export_limit_w": 0, "peak_shaving": False,
    "grid_import_entity": "", "grid_export_entity": "", "grid_invert": False, "grid_order": "sensor,meter,battery,glow,ihd,cloud", "zero_import_device": "",
    "rates_entity": "", "rates_unit": "auto", "price_peak": None, "price_offpeak": None, "export_price": None,
    "offpeak_start": "", "offpeak_end": "", "offpeak_auto": True, "currency": "£",
    "forecast_entity": "", "forecast_share": 0.5, "forecast_use_pct": 100,
    "storm_entity": "", "backup_reserve_pct": 50, "away_entity": "", "notify_service": "",
    "load_rules": [],
    "ecoflow_live": False, "dry_run": False, "erase_on_remove": False, "solar_room": True, "base_load_w": 0, "base_load_auto": False, "notify_full": False, "offpeak_extra": "", "save_for_peak": False, "hold_for_dearer": False, "hold_with_sun": False,
    "weather_boost": False, "weather_entity": "", "temp_sensor_entity": "", "forecast_temp_entity": "", "weather_online": False,
    "compare_tariffs": "", "weekly_digest": False, "export_rates_entity": "", "export_discharge": False, "export_keep_pct": 0, "wear_cost": None, "event_entity": "", "event_charge_pct": 0, "forecast_reserve_kwh": 0, "forecast_reserve_pct": 50, "divert_cheap": False, "x1_grid_limits": False, "x1_export_limit_plan": False, "daily_summary_time": "", "divert_entity": "", "divert_export_w": 500, "divert_min_soc": 95, "notify_low_pct": 0, "notify_cheap_soon": False, "cheap_soon_below_pct": 60,
    "offline_after_min": 5, "auto_discover": True, "paid_import": False, "dispatch_entity": "",
    "carbon_entity": "", "carbon_online": False, "carbon_weight": 0,
    "away_rest_pct": 0, "ev_protect": False, "monthly_report": False,
    # optional advice and extras (#256-#263): each off until switched on
    "losses_report": False, "efficient_first": False, "peak_import_watch": False, "peak_import_notify": False,
    "sized_charge": False, "sized_margin_pct": 15, "base_load_watch": False, "setup_hints": False,
    "storm_number_entity": "", "storm_below": None, "storm_above": None,
    "appliance_extras": False, "appliance_energy_entities": "", "update_button": False, "update_betas": False, "update_check_min": 15,
    "frost_below_c": None, "frost_entity": "", "frost_load_w": 0,
    "bad_data": "", "spread_charge": False, "power_eff_report": False, "power_eff_first": False, "temp_load": False,
    "pushover_user": "", "pushover_token": "", "pushover_device": "", "pushover_sound": "", "pushover_priority": "0", "phone_actions": False, "pushover_on": False, "plan_calendar": False, "remember_tab": False, "warranty": "", "voice": False, "outage_calendar": "", "outage_lead_h": 6,
    # more optional extras (#359-#367): each off until switched on or filled in
    "cross_charge_watch": False, "full_charge_days": 0, "full_charge_lift": False, "full_charge_now": False, "full_charge_empty": False, "idle_drain_notify": False, "solar_at_export": False,
    "payback_cost": None, "payback_before": None, "carbon_report": False, "quiet_start": "", "quiet_end": "",
    "voltage_entity": "", "voltage_high": 253, "divert_power_entity": "",
    # more optional extras (#410-#420): each off until switched on or filled in
    "bill_kwh_entity": "", "bill_cost_entity": "", "bill_standing": None, "bill_drift_pct": 10, "octopus_region": "",
    "preview_time": "", "heat_entities": "", "heat_boost_c": 5.0, "heat_cut_c": 2.0, "good_time_sensors": False,
    "soiling_watch": False, "gauge_watch": False, "alarm_help": False, "notify_routes": "", "year_report": False,
    "clock_change_notify": False,    # a message the day before the clocks change (#904)
    # a third, peak rate and its hours (#421: Flux, Cosy, 100Green...), and export prices that follow the same hours
    "price_dear": None, "dear_windows": "", "export_price_dear": None, "export_price_cheap": None,
    "solar_curtail": False,          # limit plug-in solar output while exporting costs money or goes over the export limit (#498)
    # from the Anker and EcoFlow apps' analysis: each off until switched on
    "anker_rate_prices": False, "anker_battery_check": False, "eco_overlap_warn": False,
    "dno": "", "dno_postcode": "",   # power cuts the network operator lists for the postcode (#886): off without both ...
    "dno_all": False,                # ... or, with this, every cut it lists: no postcode needed (#887)
    "dno_part": "",                  # ... in one part of its area only (core/powercuts.PARTS, #1366); empty: all of it
    # official weather warnings (#1358): off without a country; the place empty: Home Assistant's home location
    "warn_country": "", "warn_place": "", "warn_all": False, "warn_notify": False, "warn_level": 2,
    # recent lightning (#1429): the tab, messages, and how near (km)
    "lightning": False, "lightning_notify": False, "lightning_km": 30,
    "map_satellite": False,          # a satellite picture under both maps, from EOX's server (#1459)
    # each off until switched on or filled in: messages about the postcode's power cuts (#1439), backup mode for a planned one or a
    # weather warning (#1440), free electricity sessions (#1442), what to switch off without the grid (#1443), the reminder after a
    # long power cut (#1444), the solar forecast's percentage learnt (#1445), and what each money setting would save (#1441)
    "dno_notify": False, "dno_prepare": False, "warn_prepare": False, "free_entity": "", "shed_entities": "", "outage_claim": False,
    "forecast_learn": False, "savings_check": False,
    "power_step_w": 0,               # a power sensor is written again once it has moved by this much, or after a minute (#768; 0: any change)
}
INT_KEYS = ("import_limit_w", "cooldown_s", "total_charge_limit_w", "total_discharge_limit_w", "export_limit_w", "backup_reserve_pct",
            "notify_low_pct", "cheap_soon_below_pct", "forecast_reserve_kwh", "forecast_reserve_pct", "divert_export_w", "divert_min_soc", "base_load_w", "export_keep_pct", "event_charge_pct",
            "offline_after_min", "forecast_use_pct", "carbon_weight", "away_rest_pct", "sized_margin_pct", "frost_load_w", "update_check_min", "outage_lead_h",
            "full_charge_days", "voltage_high", "bill_drift_pct", "power_step_w", "warn_level", "lightning_km")
FLOAT_KEYS = ("price_peak", "price_offpeak", "forecast_share", "export_price", "wear_cost", "storm_below", "storm_above", "frost_below_c", "payback_cost", "payback_before",
              "bill_standing", "heat_boost_c", "heat_cut_c", "price_dear", "export_price_dear", "export_price_cheap")
BOOL_KEYS = ("weekly_digest", "x1_grid_limits", "x1_export_limit_plan", "divert_cheap", "dry_run", "peak_shaving", "grid_invert", "offpeak_auto", "ecoflow_live", "erase_on_remove", "solar_room", "save_for_peak", "hold_for_dearer", "hold_with_sun", "weather_boost", "weather_online", "notify_full", "notify_cheap_soon", "export_discharge", "auto_discover", "base_load_auto", "paid_import", "carbon_online", "ev_protect", "monthly_report",
             "losses_report", "efficient_first", "peak_import_watch", "peak_import_notify", "sized_charge", "base_load_watch", "setup_hints",
             "appliance_extras", "update_button", "update_betas", "spread_charge",
             "power_eff_report", "power_eff_first", "temp_load", "phone_actions", "pushover_on", "plan_calendar", "remember_tab", "voice",
             "cross_charge_watch", "full_charge_lift", "full_charge_now", "full_charge_empty", "idle_drain_notify", "solar_at_export", "carbon_report",
             "good_time_sensors", "soiling_watch", "gauge_watch", "alarm_help", "year_report", "solar_curtail", "clock_change_notify",
             "anker_rate_prices", "anker_battery_check", "eco_overlap_warn", "dno_all", "warn_all", "warn_notify", "lightning", "lightning_notify", "map_satellite",
             "dno_notify", "dno_prepare", "warn_prepare", "outage_claim", "forecast_learn", "savings_check")
# settings that name Home Assistant entities (#331): each must look like one (event_entity: a comma-separated list of them)
ENTITY_KEYS = ("grid_import_entity", "grid_export_entity", "rates_entity", "forecast_entity", "storm_entity", "away_entity",
               "weather_entity", "temp_sensor_entity", "forecast_temp_entity", "divert_entity", "export_rates_entity", "event_entity",
               "dispatch_entity", "carbon_entity", "storm_number_entity", "frost_entity", "outage_calendar", "voltage_entity",
               "divert_power_entity", "bill_kwh_entity", "bill_cost_entity", "heat_entities", "free_entity", "shed_entities")
ENTITY_LIST_KEYS = ("event_entity", "heat_entities", "free_entity", "shed_entities")
_ENTITY_RX = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
_SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$", "AUD": "$", "CAD": "$", "NZD": "$", "SEK": "kr", "NOK": "kr", "DKK": "kr", "ISK": "kr",
            "PLN": "zł", "CZK": "Kč", "JPY": "¥", "CNY": "¥", "INR": "₹", "ZAR": "R", "ILS": "₪", "UAH": "₴", "TRY": "₺", "KRW": "₩"}


def currency_symbol(code: str | None) -> str:
    """The symbol for a currency code (EUR: €), or the code itself where there is none to go by (CHF)."""
    return _SYMBOLS.get(str(code or "").upper(), str(code or "").upper()[:8]) or "£"


def before_amount(symbol: str) -> str:
    """The symbol as it stands in front of an amount: one of letters with a space, which never breaks over a line (kr 12.30, #1112)."""
    return f"{symbol}\u00a0" if symbol[-1:].isalpha() else symbol


STR_KEYS = ("rates_unit", "grid_import_entity", "grid_export_entity", "zero_import_device", "rates_entity", "offpeak_start", "offpeak_end", "currency",
            "forecast_entity", "storm_entity", "away_entity", "notify_service", "weather_entity", "temp_sensor_entity", "forecast_temp_entity",
            "offpeak_extra", "daily_summary_time", "divert_entity", "grid_order", "compare_tariffs", "export_rates_entity", "event_entity", "dispatch_entity", "carbon_entity",
            "storm_number_entity", "appliance_energy_entities", "frost_entity", "bad_data",
            "pushover_user", "pushover_token", "pushover_device", "pushover_sound", "pushover_priority", "warranty", "outage_calendar",
            "quiet_start", "quiet_end", "voltage_entity", "divert_power_entity",
            "bill_kwh_entity", "bill_cost_entity", "octopus_region", "preview_time", "heat_entities", "notify_routes", "dear_windows", "dno", "dno_postcode", "dno_part", "warn_country", "warn_place",
            "free_entity", "shed_entities")


class SettingsError(ValueError):
    pass


# 23:30, 23.30, 23:30:00, 2330, 7, 7pm, 7:30 a.m.
_TIME_RX = re.compile(r"(\d{1,2})(?:[:.](\d{1,2})(?:[:.]\d{1,2}(?:\.\d+)?)?|(\d\d))?\s*(?:([ap])\.?m\.?)?", re.ASCII)


def _t(v: str) -> time | None:
    if not v:
        return None
    try:
        got = _TIME_RX.fullmatch(re.sub(r"\s*([:.])\s*", r"\1", str(v).strip().lower()))      # ("7 : 30" too, as before #942)
        if got is None:
            raise ValueError("not a time")
        h, m, half = int(got[1]), int(got[2] or got[3] or 0), got[4]
        if half:                                                        # 4pm, 7:30 am: 12am is midnight, 12pm noon (#942)
            if not 1 <= h <= 12:
                raise ValueError("not an hour of am or pm")
            h = h % 12 + (12 if half == "p" else 0)
        elif (h, m) == (24, 0):
            return time(0, 0)                                           # the end of the day, as people write it
        return time(h, m)
    except (ValueError, TypeError) as e:
        raise SettingsError(f"'{v}' is not a time (HH:MM)") from e


GRID_SOURCES = ("sensor", "meter", "battery", "glow", "ihd", "cloud")


_ONE_METER = re.compile(r"meter:[a-z0-9_]{1,80}")      # one smart meter by its id, in its own place in the order (#634)


def _grid_parts(v: Any) -> tuple[list[str], list[str]]:
    on: list[str] = []
    off: list[str] = []
    for part in str(v or "").replace(";", ",").split(","):
        part = part.strip().lower()
        if not part:
            continue
        name = part.lstrip("-")
        if name not in GRID_SOURCES and not _ONE_METER.fullmatch(name):
            raise SettingsError(f"'{name}' is not a grid reading source ({', '.join(GRID_SOURCES)}, or meter:<a meter's id>)")
        if part.startswith("-"):
            if name not in off:
                off.append(name)
        elif name not in on:
            on.append(name)
    return on, [x for x in off if x not in on]


def parse_grid_order(v: Any) -> list[str]:
    """'battery, sensor' -> ['battery', 'sensor']: which grid readings to use, most trusted first. Left-out ones are never used,
    except a source added after the order was saved: "meter" (a smart meter added in HomePower) goes in after "sensor", and
    "ihd" (a meter reader added on the IHD tab) after "glow" (without "glow", last but the cloud), unless it was switched off
    ("-meter"), as the panel saves an unticked source.
    "meter:<id>": that smart meter in its own place (#634); "-meter:<id>": never that one. Each comes back with a "-" in
    front after the sources in use, so that "meter" (any other smart meter) can leave out the ones named."""
    on, off = _grid_parts(v)
    if not on:
        raise SettingsError("choose at least one source for the grid reading")
    if "meter" not in on and "meter" not in off:          # (after the meters named on their own, if any)
        named = [i for i, x in enumerate(on) if x.startswith("meter:")]
        on.insert(named[-1] + 1 if named else on.index("sensor") + 1 if "sensor" in on else 0, "meter")
    if "ihd" not in on and "ihd" not in off:
        on.insert(on.index("glow") + 1 if "glow" in on else on.index("cloud") if "cloud" in on else len(on), "ihd")
    return on + [f"-{x}" for x in off if x.startswith("meter:")]


def grid_order_text(v: Any) -> str:
    """The order as saved: the sources in use, then the ones switched off ("-name")."""
    on, off = _grid_parts(v)
    parse_grid_order(v)
    return ",".join(on + [f"-{x}" for x in GRID_SOURCES if x in off] + [f"-{x}" for x in off if x.startswith("meter:")])


def parse_windows(v: str, same_ok: bool = False) -> list[tuple[time, time]]:
    """'13:00-16:00, 22:00-00:00' -> [(13:00, 16:00), (22:00, 00:00)]. (same_ok: a window that starts where it ends is left
    for the caller to refuse in its own words.)"""
    out = []
    for part in str(v or "").replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        bits = re.split(r"\s*(?:-|–|—|\bto\b)\s*", part, flags=re.IGNORECASE)        # 13:00-16:00, 13:00 to 16:00
        if len(bits) != 2:
            raise SettingsError(f"'{part}' is not a time range (HH:MM-HH:MM)")
        if len({bool(re.search(r"m\.?$", b.strip(), re.IGNORECASE)) for b in bits}) == 2:
            raise SettingsError(f"'{part}' has am or pm on one end only: give it on both, such as 4pm-7pm")       # (4-7pm: not guessed)
        a, b = _t(bits[0].strip()), _t(bits[1].strip())
        if a is None or b is None:
            raise SettingsError(f"'{part}' is not a time range (HH:MM-HH:MM)")
        if a == b and not same_ok:
            raise SettingsError(f"'{part}' starts and ends at the same time: give the hours it covers, such as 00:30-05:30")
        out.append((a, b))
    return out


# a cleared box means the usual figure here, not 0: 0 % of the solar forecast, no reserve in backup mode, or a surplus load that needs
# no surplus (#1132). For the others 0 is "none" or "no limit"
BLANK_IS_USUAL = frozenset({"forecast_use_pct", "update_check_min", "voltage_high", "bill_drift_pct", "heat_boost_c", "heat_cut_c", "sized_margin_pct",
                            "divert_export_w", "divert_min_soc", "backup_reserve_pct", "forecast_reserve_pct", "cheap_soon_below_pct", "cooldown_s",
                            "outage_lead_h", "offline_after_min", "warn_level", "lightning_km"})


def clean(raw: dict[str, Any], currency: str = "") -> dict[str, Any]:
    """Validate/normalise user-supplied settings; unknown keys are dropped. Partial updates allowed (`currency`: the one saved
    already, for those without it)."""
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if k not in DEFAULTS:
            continue
        try:
            if k in BLANK_IS_USUAL and v in (None, ""):
                out[k] = DEFAULTS[k]
            elif k in INT_KEYS:
                n = float(v or 0)
                out[k] = int(n) if n >= 0 else min(-1, int(n))       # (below zero: refused below, not quietly turned into 0, #1282)
            elif k in FLOAT_KEYS:
                out[k] = None if v in (None, "") else _finite(v)
            elif k in BOOL_KEYS:
                out[k] = _bool(v)
            elif k in STR_KEYS:
                out[k] = str(v or "").strip()
                if k == "currency":
                    out[k] = "".join(c for c in out[k] if c not in "<>&\"'`")[:8].strip()     # a short symbol: it is shown in the panel
                if k in ENTITY_KEYS and out[k]:
                    # an entity's id, or a list of them: anything else (a browser's saved username filled into the box, #331)
                    # is refused here rather than kept as a setting that silently does nothing
                    for part in (out[k].split(",") if k in ENTITY_LIST_KEYS else [out[k]]):
                        if part.strip() and not _ENTITY_RX.fullmatch(part.strip()):
                            raise SettingsError(f"{k}: '{part.strip()[:60]}' is not a Home Assistant entity (they look like sensor.grid_power): "
                                                "pick one from the list")
                if k == "divert_entity" and out[k] and out[k].split(".", 1)[0] not in ("switch", "input_boolean"):
                    # switched on and off: a scene or a button cannot be switched off, so the load would never stop
                    raise SettingsError("the load for spare solar must be a switch (switch.* or input_boolean.*)")
                if k == "warranty":
                    from .warranty import parse as parse_warranty
                    try:
                        parse_warranty(out[k])
                    except ValueError as err:
                        raise SettingsError(str(err)) from err
                if k == "bad_data":
                    from .baddata import parse as parse_bad
                    try:
                        parse_bad(out[k])
                    except ValueError as err:
                        raise SettingsError(str(err)) from err
                if k == "notify_routes":
                    from .routes import parse as parse_routes
                    try:
                        parse_routes(out[k])
                    except ValueError as err:
                        raise SettingsError(f"who gets which messages: {err}") from err
                if k == "dno":
                    from .powercuts import DNOS
                    if out[k] and out[k] not in DNOS:
                        raise SettingsError(f"the network operator must be one of {', '.join(DNOS)} (or empty)")
                if k == "dno_part":
                    from .powercuts import PARTS
                    if out[k] and out[k] not in PARTS:
                        raise SettingsError(f"the part of the network operator's area must be one of {', '.join(PARTS)} (or empty)")
                if k == "dno_postcode" and out[k]:
                    from .powercuts import postcode
                    try:
                        out[k] = postcode(out[k])
                    except ValueError as err:
                        raise SettingsError(str(err)) from err
                if k == "warn_country":
                    from .meteoalarm import COUNTRIES
                    if out[k] and out[k] not in COUNTRIES:
                        raise SettingsError(f"the country for weather warnings must be one of {', '.join(COUNTRIES)} (or empty)")
                if k == "warn_place" and out[k]:
                    from .meteoalarm import place_text
                    try:
                        out[k] = place_text(out[k])
                    except ValueError as err:
                        raise SettingsError(str(err)) from err
                if k == "octopus_region":
                    from .octopus_live import REGIONS
                    out[k] = out[k].upper()
                    if out[k] and (len(out[k]) != 1 or out[k] not in REGIONS):
                        raise SettingsError(f"octopus_region must be one letter of {REGIONS} (or empty)")
                if k == "compare_tariffs":
                    from .rates import small_unit
                    from .tariffs import parse_tariffs
                    try:
                        parse_tariffs(out[k], small_unit(raw.get("currency") or currency))
                    except ValueError as err:
                        raise SettingsError(str(err)) from err
            elif k == "load_rules":
                out[k] = clean_rules(v)
        except SettingsError:
            raise                                  # already says what is wrong (a tariff line, a rule): not "is not valid"
        except (TypeError, ValueError, OverflowError, AttributeError) as err:
            raise SettingsError(f"{k} is not valid") from err
    for k in ("offpeak_start", "offpeak_end", "daily_summary_time", "quiet_start", "quiet_end", "preview_time"):
        if k in out:
            at = _t(out[k])
            out[k] = f"{at:%H:%M}" if at is not None else ""       # as a time box shows it: 23.30 or 7 would leave it empty (#976)
    if out.get("offpeak_start") and out.get("offpeak_end") and _t(out["offpeak_start"]) == _t(out["offpeak_end"]):
        raise SettingsError("the cheap rate must start and end at different times")    # (it would read as cheap all day)
    if bool(out.get("quiet_start")) != bool(out.get("quiet_end")) and "quiet_start" in out and "quiet_end" in out:
        raise SettingsError("quiet hours need both a start and an end")
    if out.get("quiet_start") and out.get("quiet_end") and _t(out["quiet_start"]) == _t(out["quiet_end"]):
        raise SettingsError("quiet hours must start and end at different times")
    if out.get("dno") and out.get("dno_postcode") == "" and not out.get("dno_all"):
        raise SettingsError("looking up power cuts needs your postcode as well as your network operator, or the option to show every cut it lists")
    if out.get("dno") and out.get("dno_part") and not _dno_part(out["dno_part"], out["dno"]):
        raise SettingsError("the part of its area to list belongs to another network operator: pick one of yours, or all of its area")
    if "full_charge_days" in out and out["full_charge_days"] > 365:
        raise SettingsError("full_charge_days must be 0-365 days")
    if "warn_level" in out and not 2 <= out["warn_level"] <= 4:
        raise SettingsError("warn_level must be 2 (yellow), 3 (orange) or 4 (red)")
    if "lightning_km" in out and not 1 <= out["lightning_km"] <= 200:
        raise SettingsError("the distance for a lightning message must be 1-200 km")
    if "voltage_high" in out and not 200 <= out["voltage_high"] <= 300:
        raise SettingsError("voltage_high must be 200-300 V")
    if out.get("weather_entity") and not out["weather_entity"].startswith("weather."):
        # read through the weather.get_forecasts action, which only a weather entity has: anything else silently gave nothing
        raise SettingsError("tomorrow's forecast comes from a weather entity (weather.*); a temperature sensor goes in the box below it")
    if out.get("voltage_entity") and not out["voltage_entity"].startswith("sensor."):
        raise SettingsError("the grid voltage comes from a sensor (sensor.*)")
    if out.get("divert_power_entity") and out["divert_power_entity"].split(".", 1)[0] not in ("number", "input_number"):
        raise SettingsError("the diverter's power must be a number entity (number.* or input_number.*)")
    for k in ("payback_cost", "payback_before", "bill_standing"):
        if out.get(k) is not None and out[k] < 0:
            raise SettingsError(f"{k} cannot be negative")
    for k in ("bill_kwh_entity", "bill_cost_entity"):
        if out.get(k) and not out[k].startswith("sensor."):
            raise SettingsError("the bill check reads a sensor (sensor.*)")
    if "bill_drift_pct" in out and not 1 <= out["bill_drift_pct"] <= 100:
        raise SettingsError("bill_drift_pct must be 1-100 %")
    if out.get("heat_entities"):
        parts = [p.strip() for p in out["heat_entities"].split(",") if p.strip()]
        if any(p.split(".", 1)[0] not in ("water_heater", "climate") for p in parts):
            raise SettingsError("heating as storage drives water heaters and thermostats (water_heater.* or climate.*)")
        if len(parts) > 10:
            raise SettingsError("heating as storage: at most 10 entities")
    if out.get("shed_entities"):
        parts = _listed(out["shed_entities"])
        if any(p.split(".", 1)[0] not in ("switch", "input_boolean") for p in parts):
            raise SettingsError("what to switch off without the grid must be switches (switch.* or input_boolean.*)")
        if len(parts) > 30:
            raise SettingsError("what to switch off without the grid: at most 30 switches")
    if out.get("free_entity") and out.get("event_entity") and set(_listed(out["free_entity"])) & set(_listed(out["event_entity"])):
        raise SettingsError("a free electricity session charges the batteries and a grid event empties them: give each its own entity")
    for k in ("heat_boost_c", "heat_cut_c"):
        if out.get(k) is not None and not 0 <= out[k] <= 20:
            raise SettingsError(f"{k} must be 0-20 degrees")
    if "grid_order" in out:
        out["grid_order"] = grid_order_text(out["grid_order"])
    if "offpeak_extra" in out:
        parse_windows(out["offpeak_extra"])
    if "dear_windows" in out:
        parse_windows(out["dear_windows"])
        # (both sent, as the panel and the Configure form do): a peak price with no hours to charge it in would do nothing
        for k in ("price_dear", "export_price_dear"):
            if k in out and out[k] is not None and not out["dear_windows"]:
                raise SettingsError("a peak-rate price needs the peak hours too (e.g. 16:00-19:00)")
    if "cooldown_s" in out and out["cooldown_s"] > 3600:
        # the wait before a battery's command is changed again: a slip of a few zeros would stop HomePower steering at all
        raise SettingsError("cooldown_s must be 0-3600 seconds (an hour at most)")
    if "offline_after_min" in out and not 1 <= out["offline_after_min"] <= 1440:
        raise SettingsError("offline_after_min must be 1-1440 minutes")
    if "forecast_use_pct" in out and not 0 <= out["forecast_use_pct"] <= 200:
        raise SettingsError("forecast_use_pct must be 0-200 %")
    if "sized_margin_pct" in out and out["sized_margin_pct"] > 100:
        raise SettingsError("sized_margin_pct must be 0-100 %")
    if "update_check_min" in out and not 1 <= out["update_check_min"] <= 1440:
        raise SettingsError("update_check_min must be 1-1440 minutes")
    if out.get("outage_calendar") and not out["outage_calendar"].startswith("calendar."):
        raise SettingsError("planned power cuts come from a calendar (calendar.*)")
    if "outage_lead_h" in out and out["outage_lead_h"] > 48:
        raise SettingsError("outage_lead_h must be 0-48 hours")
    if "frost_load_w" in out and out["frost_load_w"] > 20000:
        raise SettingsError("frost_load_w must be 0-20000 W")
    if out.get("frost_below_c") is not None and not -40 <= out["frost_below_c"] <= 15:
        raise SettingsError("frost_below_c must be -40 to 15 °C")
    if out.get("storm_number_entity") and out["storm_number_entity"].split(".", 1)[0] not in ("sensor", "weather", "number", "input_number"):
        raise SettingsError("the storm number must come from a sensor or a weather entity")
    if out.get("frost_entity") and out["frost_entity"].split(".", 1)[0] not in ("sensor", "switch", "binary_sensor", "input_boolean"):
        raise SettingsError("the frost heater must be a power sensor or a switch")
    if "appliance_energy_entities" in out:
        out["appliance_energy_entities"] = ", ".join(_entity_list(out["appliance_energy_entities"]))
    if "power_step_w" in out and not 0 <= out["power_step_w"] <= 500:
        raise SettingsError("power_step_w must be 0-500 W")
    if "base_load_w" in out and not 0 <= out["base_load_w"] <= 50000:
        raise SettingsError("base_load_w must be 0-50000 W")
    for k in ("divert_min_soc", "notify_low_pct", "cheap_soon_below_pct", "event_charge_pct", "export_keep_pct", "carbon_weight", "away_rest_pct"):
        if out.get(k) is not None and out[k] > 100:
            raise SettingsError(f"{k} must be 0-100 %")
    if out.get("wear_cost") is not None and out["wear_cost"] < 0:
        raise SettingsError("battery wear cost cannot be negative")
    if "forecast_reserve_pct" in out and out["forecast_reserve_pct"] > 100:
        raise SettingsError("reserve must be 0-100")
    if "backup_reserve_pct" in out and out["backup_reserve_pct"] > 100:
        raise SettingsError("backup reserve must be 0-100")
    if "forecast_share" in out and out["forecast_share"] is not None and not 0 <= out["forecast_share"] <= 1:
        raise SettingsError("forecast share must be between 0 and 1")
    if "rates_unit" in out and out["rates_unit"] not in ("auto", "pence", "main"):
        raise SettingsError("rates unit must be auto, pence or main")
    if any(k in out for k in ("pushover_user", "pushover_token", "pushover_device", "pushover_sound", "pushover_priority")):
        from .pushover import check
        try:
            check(out.get("pushover_user", ""), out.get("pushover_token", ""), out.get("pushover_device", ""), out.get("pushover_sound", ""),
                  out.get("pushover_priority", "0") or "0")
        except ValueError as err:
            raise SettingsError(str(err)) from err
        if out.get("pushover_priority") == "":
            out["pushover_priority"] = "0"
    if out.get("notify_service") and "." not in out["notify_service"]:
        raise SettingsError("notify service must look like notify.mobile_app_phone")
    for k in INT_KEYS:
        if k in out and out[k] < 0:                # (for a limit, 0 is "no limit": -3680 typed for 3680 switched it off, #1282)
            raise SettingsError(f"{k} cannot be negative")
    return out


def _entity_list(v: Any, strict: bool = True) -> list[str]:
    """'sensor.a, sensor.b' -> ['sensor.a', 'sensor.b']: sensors only, each once (not strict: a stored list's others dropped)."""
    out: list[str] = []
    for part in str(v or "").replace(";", ",").replace("\n", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.startswith("sensor.") or len(part) < 8:
            if not strict:
                continue
            raise SettingsError(f"'{part[:60]}' is not a sensor (sensor.*)")
        if part not in out:
            out.append(part)
    return out


def clean_rules(v: Any) -> list[dict[str, Any]]:
    if isinstance(v, str):
        v = json.loads(v) if v.strip() else []
    rules = []
    for r in v or []:
        ent = str(r.get("entity") or "").strip()
        block = str(r.get("block") or "discharge")
        if not ent and r.get("above_w") not in (None, ""):
            raise SettingsError(f"the load rule for above {r['above_w']} W has no sensor: choose one, or remove the rule")
        if not ent:
            continue
        if block not in ("charge", "discharge", "both"):
            raise SettingsError("a load rule must block charge, discharge or both")
        above = r.get("above_w")
        rules.append({"entity": ent, "block": block, "above_w": None if above in (None, "") else _finite(above)})
    return rules


def _bool(v: Any) -> bool:
    """A switch setting. bool("false") is True, so text from a restored or hand-edited file is read as words."""
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("", "0", "false", "no", "off"):
            return False
        if t in ("1", "true", "yes", "on"):
            return True
        raise ValueError(f"'{v}' is not on or off")
    return bool(v)


def _finite(v: Any) -> float:
    """float(v), but NaN and infinity are refused (they would flow into prices, savings and comparisons)."""
    f = float(v)
    if f != f or f in (float("inf"), float("-inf")):
        raise ValueError("not a finite number")
    return f


@dataclass
class AppSettings:
    engine: EngineSettings = field(default_factory=EngineSettings)
    cooldown_s: float = 120
    grid_entity: str = ""
    grid_export_entity: str = ""
    grid_invert: bool = False
    grid_order: list[Any] = field(default_factory=lambda: list(GRID_SOURCES))   # grid reading sources, most trusted first
    rates_entity: str = ""
    rates_unit: str = "auto"   # auto | pence | main
    price_peak: float | None = None
    price_offpeak: float | None = None
    export_price: float | None = None   # what you are paid per kWh exported (same unit as the import prices)
    offpeak_start: time | None = None
    offpeak_end: time | None = None
    offpeak_auto: bool = True   # learn the cheap window from the rates entity's price history
    currency: str = "£"
    forecast_entity: str = ""
    forecast_use_pct: int = 100     # how much of the solar forecast to count on: every decision uses forecast x this
    hold_with_sun: bool = False     # keep energy for dearer hours only where the solar forecast does not bring it back first (#1188)
    weather_boost: bool = False     # raise the overnight target before a cold day
    weather_entity: str = ""        # a Home Assistant weather entity (tomorrow's forecast)
    temp_sensor_entity: str = ""    # outdoor temperature sensor (learning how cold affects use)
    forecast_temp_entity: str = ""  # a sensor holding tomorrow's temperature (fallback)
    weather_online: bool = False    # also ask Open-Meteo (sends the home's rounded location to it)
    storm_entity: str = ""
    away_entity: str = ""
    notify_service: str = ""
    load_rules: list[dict[str, Any]] = field(default_factory=list)
    ecoflow_live: bool = False
    x1_grid_limits: bool = False   # mirror the import/export limits into an Anker X1's own registers
    x1_export_limit_plan: bool = False   # plan paid export within an Anker X1's own export limit (an installer's, #687)
    divert_cheap: bool = False     # also run the surplus load during cheap-rate hours
    compare_tariffs: str = ""
    weekly_digest: bool = False    # a summary message every Monday
    forecast_reserve_kwh: int = 0   # on a day forecast below this many kWh of solar, keep the batteries above forecast_reserve_pct (0 = off)
    forecast_reserve_pct: int = 50
    dry_run: bool = False          # work everything out and log it, but send no commands
    solar_room: bool = True        # cap overnight charging of batteries with panels to leave room for the solar forecast
    power_step_w: int = 0          # the smallest change of a power sensor written at once (#768)
    base_load_w: int = 0           # the house's steady use, assumed taken from the batteries outside cheap hours
    base_load_auto: bool = False   # use the base load learnt from the house's recorded use instead (when it is known)
    offpeak_extra: list[Any] = field(default_factory=list)   # further cheap windows [(start, end)]
    daily_summary_time: time | None = None
    divert_entity: str = ""
    divert_export_w: int = 500
    divert_min_soc: int = 95
    notify_full: bool = False
    notify_low_pct: int = 0
    notify_cheap_soon: bool = False
    cheap_soon_below_pct: int = 60
    export_rates_entity: str = ""     # a sensor with the export price slots (Agile Outgoing, Flux...)
    export_keep_pct: int = 0          # paid export never takes a battery below this
    wear_cost: float | None = None    # what a kWh through the battery costs in wear (same unit as the prices)
    event_entity: str = ""            # on while a demand-flexibility event runs (saving-session calendar / binary sensor)
    event_charge_pct: int = 0         # charge to this before the next event starts (0 = off; needs an entity that gives the times)
    offline_after_min: int = 5        # a battery whose reads keep failing is shown offline after this long (stale readings before)
    dispatch_entity: str = ""         # Intelligent Octopus: the Octopus Energy integration's intelligent dispatching sensor
    carbon_entity: str = ""           # a carbon intensity forecast (gCO2/kWh slots in its attributes)
    carbon_online: bool = False       # ask National Grid ESO's free carbon intensity API (Great Britain, national forecast)
    ev_protect: bool = False          # EV chargers / heat pumps found automatically act as load rules (no discharging into them)
    monthly_report: bool = False      # a message on the 1st about the month before
    losses_report: bool = False       # Insights: each battery's losses per day and their cost (#256)
    efficient_first: bool = False     # shared discharge leans hard towards the battery with the best round trip (#256)
    peak_import_watch: bool = False   # Insights: standard-rate import while the batteries still hold charge (#257)
    peak_import_notify: bool = False  # ... and a message the first time it passes 0.5 kWh in a day
    sized_charge: bool = False        # Insights: the overnight charge sized to what the next day needs (#258)
    sized_margin_pct: int = 15        # the margin on top of the usual use (also a goal's "follow usual use" target)
    base_load_watch: bool = False     # Insights: the always-on load split into sockets and the rest; a message when it rises (#259)
    setup_hints: bool = False         # setup check: what is installed in Home Assistant but not used (#260)
    storm_number_entity: str = ""     # backup mode from a number: lightning distance, a strike count or gusts (#261)
    storm_below: float | None = None
    storm_above: float | None = None
    appliance_extras: bool = False    # appliances: energy and cost per run, their own delay start (#262)
    update_button: bool = False       # the panel offers HomePower's updates and installs them through HACS (#281)
    update_betas: bool = False        # and beta versions with them
    update_check_min: int = 15        # how often the releases are looked at (minutes), and when the panel is opened
    appliance_energy_entities: list[str] = field(default_factory=list)
    frost_below_c: float | None = None   # keep the frost heater's usual night's energy on nights forecast below this (#263)
    frost_entity: str = ""
    frost_load_w: int = 0
    bad_data: str = ""                # periods of a battery's readings left out of its figures (#285), as typed
    bad_periods: list[Any] = field(default_factory=list)   # ... read (core/baddata.Period)
    pushover_on: bool = False         # alerts to Pushover (#294): through its Home Assistant integration when installed, else
    pushover_user: str = ""           # straight to its API with this user key and application token; device(s), sound
    pushover_token: str = ""
    pushover_device: str = ""
    pushover_sound: str = ""
    pushover_priority: int = 0        # -1 quiet, 0 normal, 1 high (a "resolved" message is always quiet)
    warranty: list[Any] = field(default_factory=list)   # each battery's warranty terms (core/warranty.Terms, #291)
    outage_calendar: str = ""         # a calendar of planned power cuts: backup mode from outage_lead_h before each until it ends (#293)
    outage_lead_h: int = 6
    voice: bool = False               # Assist sentences and intents: battery level, runtime, backup, pause (#292)
    plan_calendar: bool = False       # a calendar entity with the plan (#290)
    phone_actions: bool = False       # more buttons on phone alerts: snooze, backup now, hold 2 h (#289)
    temp_load: bool = False           # the usual use goals charge for follows tomorrow's temperature (#288)
    power_eff_report: bool = False    # Insights: each battery's efficiency at each power level (#287)
    power_eff_first: bool = False     # a shared discharge leans towards the battery most efficient at the power it would give
    cross_charge_watch: bool = False  # Insights + a message: batteries charging from each other (#359)
    full_charge_days: int = 0         # a battery not at 100 % for this many days: a reminder (0: off, #360)
    full_charge_lift: bool = False    # ... and the room-for-solar cap is let off it until it gets there
    full_charge_now: bool = False     # ... and it is charged to 100 % at its next charge from the grid, one battery at a time (#1250)
    full_charge_empty: bool = False   # ... after being emptied into the house first (warned against: wear, and nothing left for a power cut)
    solar_at_export: bool = False   # solar put in the batteries counts in the savings at what exporting it would have earned (#1304)
    idle_drain_notify: bool = False   # a message when a battery's drain while idle rises (#361)
    payback_cost: float | None = None     # what the system cost, for the payback tracker (#362)
    payback_before: float | None = None   # savings before HomePower counted them
    carbon_report: bool = False       # Insights: CO2 avoided per day and month (#364)
    quiet_start: time | None = None   # phone messages that are not urgent are held from here ... (#365)
    quiet_end: time | None = None     # ... to here, then sent together
    voltage_entity: str = ""          # the grid voltage watch (#366)
    voltage_high: int = 253
    divert_power_entity: str = ""     # solar surplus: also set this number to the spare power (#367)
    bill_kwh_entity: str = ""         # the bill check: the supplier's import (#410) ...
    bill_cost_entity: str = ""        # ... and cost (optional)
    bill_standing: float | None = None    # a day's standing charge, added to HomePower's cost for the comparison
    bill_drift_pct: int = 10          # further apart than this: a message
    octopus_region: str = ""          # Compare tariffs: live Octopus prices for this region (#411)
    preview_time: time | None = None  # the evening preview of tonight's plan (#412)
    heat_entities: tuple[str, ...] = ()   # heating and hot water as storage (#413)
    heat_boost_c: float = 5.0
    heat_cut_c: float = 2.0
    good_time_sensors: bool = False   # sensors: a good time to use power (#414)
    soiling_watch: bool = False       # dirty or shaded panels (#415)
    gauge_watch: bool = False         # a charge level that jumps or sticks (#416)
    alarm_help: bool = False          # battery alarms in plain words (#417)
    notify_routes: dict[str, list[str]] = field(default_factory=dict)    # who gets which messages (#418)
    year_report: bool = False         # the year in review (#419)
    clock_change_notify: bool = False  # a message the day before the clocks change (#904)
    solar_curtail: bool = False       # limit plug-in solar output when exporting does harm (#498, core/curtail.py)
    anker_rate_prices: bool = False   # blank prices filled from the X1's rate plan in the Anker app (#636)
    anker_battery_check: bool = False  # an E5000 Pro schedule saved: its own answer heard over Anker's MQTT (#637)
    eco_overlap_warn: bool = False    # the Schedules tab warns about EcoFlow tasks set to overlap in the app (#638)
    price_dear: float | None = None   # the peak rate (#421), in its hours; the standard rate the rest of the day
    dear_windows: list[Any] = field(default_factory=list)   # the peak hours [(start, end)]
    export_price_dear: float | None = None    # what export pays in the peak hours (Flux), else export_price
    export_price_cheap: float | None = None   # ... and in the cheap hours
    dno: str = ""                     # the network operator whose power cuts are looked up (core/powercuts.DNOS, #886) ...
    dno_postcode: str = ""            # ... for this postcode
    dno_all: bool = False             # ... or all of them, with a postcode or without (#887)
    dno_part: str = ""                # ... in this part of its area only (core/powercuts.PARTS, #1366)
    warn_country: str = ""            # the country whose weather warnings are read (core/meteoalarm.COUNTRIES, #1358)
    warn_place: str = ""              # where the home is, "55.92, -3.3"; empty: Home Assistant's home location
    warn_all: bool = False            # every warning in the country too
    warn_notify: bool = False         # messages about those for the home ...
    warn_level: int = 2               # ... from this level up (2 yellow, 3 orange, 4 red)
    lightning: bool = False           # the Lightning tab (core/lightning.py, #1429)
    lightning_notify: bool = False    # a message when the satellite sees lightning ...
    lightning_km: int = 30            # ... within this distance
    map_satellite: bool = False       # a satellite picture under the Lightning and Power cuts maps, which the browser asks EOX's server for (#1459)
    dno_notify: bool = False          # messages about the power cuts listed for the postcode (core/cutnews.py, #1439)
    dno_prepare: bool = False         # backup mode before planned work listed for it (#1440) ...
    warn_prepare: bool = False        # ... and before an orange or red weather warning that can bring lines down
    free_entities: tuple[str, ...] = ()       # free electricity sessions: room before, charge during (#1442)
    shed_entities: tuple[str, ...] = ()       # switched off while a battery runs the house without the grid (#1443)
    outage_claim: bool = False        # a message after a long power cut that may be worth a payment (#1444)
    forecast_learn: bool = False      # how much of the solar forecast to count on, from what the panels gave (#1445)
    savings_check: bool = False       # Insights: what each money setting would save (#1441)


def _int_or(v: Any, default: int) -> int:
    """The saved number, with 0 kept as 0 (only a missing value falls back to the default)."""
    return default if v in (None, "") else int(v)


def damaged(cfg: dict[str, Any]) -> list[str]:
    """Stored settings that cannot be used (a hand-edited or damaged file, a value from a much older version): each is left
    at its default by build(), rather than Home Assistant failing to load HomePower at all (#647)."""
    out = []
    for k, v in cfg.items():
        if k in DEFAULTS and v != DEFAULTS[k]:
            try:
                _build({k: v})
            except Exception:  # noqa: BLE001 - any failure: this one value cannot be used
                out.append(k)
    return sorted(out)


def build(cfg: dict[str, Any]) -> AppSettings:
    try:
        return _build(cfg)
    except Exception:  # noqa: BLE001 - see damaged(): the rest of the settings still apply
        bad = set(damaged(cfg))
        try:
            return _build({k: v for k, v in cfg.items() if k not in bad})
        except Exception:  # noqa: BLE001 - damaged only together: the defaults, never no HomePower at all
            return _build({})


def _build(cfg: dict[str, Any]) -> AppSettings:
    c = {**DEFAULTS, **{k: v for k, v in cfg.items() if k in DEFAULTS}}
    # each number a number (as clean() saves them): text or a list from a damaged store raises here, so damaged() names it,
    # rather than being taken as a price or a limit and failing later in every cycle (#649)
    for k in FLOAT_KEYS:
        c[k] = None if c[k] in (None, "") else _finite(c[k])
    for k in INT_KEYS:
        if c[k] not in (None, "") and not isinstance(c[k], bool):
            c[k] = int(_finite(c[k]))
    for k in STR_KEYS:                       # (and each text setting text, as clean() saves them; an older file's None: none)
        if c[k] is None:
            c[k] = DEFAULTS[k]
        elif not isinstance(c[k], str):
            raise SettingsError(f"{k} is not text")
    c["load_rules"] = clean_rules(c["load_rules"])
    eng = EngineSettings(
        charge_cap_w=c["total_charge_limit_w"] or None, discharge_cap_w=c["total_discharge_limit_w"] or None,
        import_limit_w=c["import_limit_w"] or None, export_limit_w=c["export_limit_w"] or None,
        zero_import_device=c["zero_import_device"] or None, peak_shaving=bool(c["peak_shaving"]),
        backup_pct=int(c["backup_reserve_pct"]), save_for_peak=bool(c["save_for_peak"]), hold_for_dearer=bool(c["hold_for_dearer"]), export_discharge=bool(c["export_discharge"]), paid_import=bool(c["paid_import"]), away_rest_pct=int(c["away_rest_pct"] or 0), auto_margin=1 + _int_or(c["sized_margin_pct"], 15) / 100, spread_charge=bool(c["spread_charge"]), temp_load=bool(c["temp_load"]), carbon_weight=int(c["carbon_weight"] or 0) / 100, forecast_share=float(c["forecast_share"] if c["forecast_share"] is not None else 0.5),
    )
    return AppSettings(
        engine=eng, cooldown_s=c["cooldown_s"], grid_entity=c["grid_import_entity"], grid_export_entity=c["grid_export_entity"], grid_invert=bool(c["grid_invert"]), grid_order=parse_grid_order(c["grid_order"] or ",".join(GRID_SOURCES)),
        rates_entity=c["rates_entity"], rates_unit=c["rates_unit"] or "auto", price_peak=c["price_peak"],
        price_offpeak=c["price_offpeak"], export_price=c["export_price"], offpeak_start=_t(c["offpeak_start"]), offpeak_end=_t(c["offpeak_end"]), offpeak_auto=bool(c["offpeak_auto"]),
        currency=before_amount(c["currency"] or "£"), forecast_entity=c["forecast_entity"], forecast_use_pct=_int_or(c["forecast_use_pct"], 100), hold_with_sun=bool(c["hold_with_sun"]), weather_boost=bool(c["weather_boost"]), weather_entity=c["weather_entity"], temp_sensor_entity=c["temp_sensor_entity"], forecast_temp_entity=c["forecast_temp_entity"], weather_online=bool(c["weather_online"]), storm_entity=c["storm_entity"],
        away_entity=c["away_entity"], notify_service=c["notify_service"], load_rules=c["load_rules"],
        ecoflow_live=bool(c["ecoflow_live"]), dry_run=bool(c["dry_run"]), divert_cheap=bool(c["divert_cheap"]), x1_grid_limits=bool(c["x1_grid_limits"]), x1_export_limit_plan=bool(c["x1_export_limit_plan"]), compare_tariffs=c["compare_tariffs"], weekly_digest=bool(c["weekly_digest"]), forecast_reserve_kwh=int(c["forecast_reserve_kwh"] or 0), forecast_reserve_pct=int(c["forecast_reserve_pct"] or 0), solar_room=bool(c["solar_room"]), base_load_w=int(c["base_load_w"] or 0), base_load_auto=bool(c["base_load_auto"]), offpeak_extra=parse_windows(c["offpeak_extra"]),
        daily_summary_time=_t(c["daily_summary_time"]), divert_entity=c["divert_entity"],
        divert_export_w=_int_or(c["divert_export_w"], 500), divert_min_soc=_int_or(c["divert_min_soc"], 95), notify_full=bool(c["notify_full"]), notify_low_pct=int(c["notify_low_pct"] or 0),
        notify_cheap_soon=bool(c["notify_cheap_soon"]), cheap_soon_below_pct=_int_or(c["cheap_soon_below_pct"], 60),
        export_rates_entity=c["export_rates_entity"] or "", export_keep_pct=int(c["export_keep_pct"] or 0),
        wear_cost=c["wear_cost"], event_entity=c["event_entity"] or "", event_charge_pct=int(c["event_charge_pct"] or 0),
        offline_after_min=max(1, _int_or(c["offline_after_min"], 5)), dispatch_entity=c["dispatch_entity"] or "",
        carbon_entity=c["carbon_entity"] or "", carbon_online=bool(c["carbon_online"]),
        ev_protect=bool(c["ev_protect"]), monthly_report=bool(c["monthly_report"]),
        losses_report=bool(c["losses_report"]), efficient_first=bool(c["efficient_first"]), peak_import_watch=bool(c["peak_import_watch"]),
        peak_import_notify=bool(c["peak_import_notify"]), sized_charge=bool(c["sized_charge"]), sized_margin_pct=_int_or(c["sized_margin_pct"], 15),
        base_load_watch=bool(c["base_load_watch"]), power_step_w=int(c["power_step_w"]), setup_hints=bool(c["setup_hints"]), storm_number_entity=c["storm_number_entity"] or "",
        storm_below=c["storm_below"], storm_above=c["storm_above"], appliance_extras=bool(c["appliance_extras"]),
        update_button=bool(c["update_button"]), update_betas=bool(c["update_betas"]), update_check_min=_int_or(c["update_check_min"], 15),
        appliance_energy_entities=_entity_list(c["appliance_energy_entities"], strict=False), frost_below_c=c["frost_below_c"],
        frost_entity=c["frost_entity"] or "", frost_load_w=int(c["frost_load_w"] or 0),
        bad_data=str(c["bad_data"] or ""), bad_periods=_bad_periods(c["bad_data"]),
        pushover_user=str(c["pushover_user"] or ""), pushover_token=str(c["pushover_token"] or ""),
        pushover_device=str(c["pushover_device"] or ""), pushover_sound=str(c["pushover_sound"] or ""),
        pushover_priority=_int_or(c["pushover_priority"], 0) if str(c["pushover_priority"] or "0") in ("-1", "0", "1") else 0,
        phone_actions=bool(c["phone_actions"]), pushover_on=bool(c["pushover_on"]), plan_calendar=bool(c["plan_calendar"]), voice=bool(c["voice"]), outage_calendar=str(c["outage_calendar"] or ""), outage_lead_h=_int_or(c["outage_lead_h"], 6), warranty=_warranty(c["warranty"]),
        temp_load=bool(c["temp_load"]), power_eff_report=bool(c["power_eff_report"]), power_eff_first=bool(c["power_eff_first"]),
        cross_charge_watch=bool(c["cross_charge_watch"]), full_charge_days=int(c["full_charge_days"] or 0), full_charge_lift=bool(c["full_charge_lift"]),
        full_charge_now=bool(c["full_charge_now"]), full_charge_empty=bool(c["full_charge_empty"]),
        idle_drain_notify=bool(c["idle_drain_notify"]), solar_at_export=bool(c["solar_at_export"]), payback_cost=c["payback_cost"], payback_before=c["payback_before"],
        carbon_report=bool(c["carbon_report"]), quiet_start=_quiet(c, "quiet_start"), quiet_end=_quiet(c, "quiet_end"),
        voltage_entity=str(c["voltage_entity"] or ""), voltage_high=_int_or(c["voltage_high"], 253), divert_power_entity=str(c["divert_power_entity"] or ""),
        bill_kwh_entity=str(c["bill_kwh_entity"] or ""), bill_cost_entity=str(c["bill_cost_entity"] or ""),
        bill_standing=_float_or(c["bill_standing"], None), bill_drift_pct=_int_or(c["bill_drift_pct"], 10) or 10,
        octopus_region=str(c["octopus_region"] or "").upper()[:1], preview_time=_time_or(c["preview_time"]),
        heat_entities=tuple(p.strip() for p in str(c["heat_entities"] or "").split(",") if p.strip()),
        heat_boost_c=_float_or(c["heat_boost_c"], 5.0) or 0.0, heat_cut_c=_float_or(c["heat_cut_c"], 2.0) or 0.0,
        good_time_sensors=bool(c["good_time_sensors"]), soiling_watch=bool(c["soiling_watch"]), gauge_watch=bool(c["gauge_watch"]),
        alarm_help=bool(c["alarm_help"]), notify_routes=_routes(c["notify_routes"]), year_report=bool(c["year_report"]), clock_change_notify=bool(c["clock_change_notify"]),
        solar_curtail=bool(c["solar_curtail"]), anker_rate_prices=bool(c["anker_rate_prices"]),
        anker_battery_check=bool(c["anker_battery_check"]), eco_overlap_warn=bool(c["eco_overlap_warn"]),
        price_dear=c["price_dear"], dear_windows=parse_windows(c["dear_windows"]), export_price_dear=c["export_price_dear"],
        export_price_cheap=c["export_price_cheap"], dno=_dno(c["dno"]), dno_postcode=_postcode(c["dno_postcode"]), dno_all=bool(c["dno_all"]), dno_part=_dno_part(c["dno_part"], c["dno"]),
        warn_country=_warn_country(c["warn_country"]), warn_place=_warn_place(c["warn_place"]), warn_all=bool(c["warn_all"]),
        warn_notify=bool(c["warn_notify"]), warn_level=min(4, max(2, _int_or(c["warn_level"], 2))),
        map_satellite=bool(c["map_satellite"]), lightning=bool(c["lightning"]), lightning_notify=bool(c["lightning_notify"]), lightning_km=min(200, max(1, _int_or(c["lightning_km"], 30))),
        dno_notify=bool(c["dno_notify"]), dno_prepare=bool(c["dno_prepare"]), warn_prepare=bool(c["warn_prepare"]), outage_claim=bool(c["outage_claim"]),
        free_entities=tuple(_listed(c["free_entity"])), shed_entities=tuple(_listed(c["shed_entities"])), forecast_learn=bool(c["forecast_learn"]),
        savings_check=bool(c["savings_check"]),
    )


def _float_or(v: float | None, default: float | None) -> float | None:
    return default if v is None else v          # (a number or None by now: _build made it so)


def _listed(v: Any) -> list[str]:
    """The entities in a comma-separated list, each once."""
    return list(dict.fromkeys(p.strip() for p in str(v or "").split(",") if p.strip()))


def _dno(v: str) -> str:
    """The network operator (#886); one that is not in the list (edited by hand) is off."""
    from .powercuts import DNOS
    return v if v in DNOS else ""


def _dno_part(v: str, dno: str) -> str:
    """A part of the operator's area (#1366); another operator's is none."""
    from .powercuts import part_of
    return part_of(v, dno)


def _postcode(v: str) -> str:
    from .powercuts import postcode
    try:
        return postcode(v)
    except ValueError:
        return ""


def _warn_country(v: str) -> str:
    """The country for weather warnings (#1358); one that is not in the list (edited by hand) is off."""
    from .meteoalarm import COUNTRIES
    return v if v in COUNTRIES else ""


def _warn_place(v: str) -> str:
    from .meteoalarm import place_text
    try:
        return place_text(v)
    except ValueError:
        return ""


def _time_or(v: Any) -> time | None:
    """A time setting; one that no longer reads (edited by hand) is off rather than a failed start."""
    try:
        return _t(v)
    except SettingsError:
        return None


def _routes(text: Any) -> dict[str, list[str]]:
    """Who gets which messages (#418); a stored text that no longer reads is none (every message goes everywhere)."""
    from .routes import parse
    try:
        return parse(str(text or ""))
    except ValueError:
        return {}


def _quiet(c: dict[str, Any], key: str) -> time | None:
    """Quiet hours: both ends or neither (one end alone, from a hand-edited save, is no quiet hours)."""
    try:
        a, b = _t(c["quiet_start"]), _t(c["quiet_end"])
    except SettingsError:
        return None
    return (a if key == "quiet_start" else b) if a is not None and b is not None and a != b else None


def _bad_periods(text: Any) -> list[Any]:
    """The bad-data periods (#285); a stored text that no longer reads (edited by hand) is none rather than a failed start."""
    from .baddata import parse
    try:
        return list(parse(str(text or "")))
    except ValueError:
        return []


def _warranty(text: Any) -> list[Any]:
    """The warranty terms (#291); a stored text that no longer reads is none rather than a failed start."""
    from .warranty import parse
    try:
        return list(parse(str(text or "")))
    except ValueError:
        return []
