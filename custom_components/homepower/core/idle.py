"""Settings that are switched on but cannot do anything as things stand (HA-free).

The setup check lists each one with what is missing, so a feature that quietly does nothing (a goal for batteries that are
all monitor-only, paid export with no export price, a sensor that no longer exists) is visible instead of silently idle."""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from typing import Any

# settings that name a Home Assistant entity -> what the setting is called in the panel (Settings tab)
ENTITY_SETTINGS = (
    ("rates_entity", "Rates sensor"), ("export_rates_entity", "Export price sensor"), ("grid_entity", "Grid import sensor"),
    ("grid_export_entity", "Grid export sensor"), ("forecast_entity", "Solar forecast sensor"), ("storm_entity", "Backup mode entity"),
    ("away_entity", "Away entity"), ("event_entity", "Grid event entity"), ("dispatch_entity", "Intelligent Octopus dispatch entity"),
    ("divert_entity", "Solar surplus switch"), ("carbon_entity", "Carbon intensity sensor"), ("weather_entity", "Weather entity"),
    ("temp_sensor_entity", "Outdoor temperature sensor"), ("forecast_temp_entity", "Tomorrow's temperature sensor"),
    ("storm_number_entity", "Backup mode number"), ("frost_entity", "Frost heater"), ("outage_calendar", "Planned power cuts calendar"),
    ("voltage_entity", "Grid voltage sensor"), ("divert_power_entity", "Diverter power number"),
    ("appliance_energy_entities", "Appliance sensors"), ("bill_kwh_entity", "Bill check import sensor"),
    ("bill_cost_entity", "Bill check cost sensor"), ("heat_entities", "Heating and hot water entities"),
    ("free_entities", "Free electricity session entity"), ("shed_entities", "Switches for when the grid is down"),
)
PANEL_KEY = {"grid_entity": "grid_import_entity", "free_entities": "free_entity"}      # a setting's name here -> its key in the panel's Settings, where they differ
LIST_SETTINGS = ("event_entity", "heat_entities", "free_entities", "shed_entities")      # a comma-separated list of entities: each is looked for on its own (as is a list)


@dataclass(frozen=True)
class Idle:
    key: str
    title: str
    detail: str
    setting: str = ""        # the setting to change (its key in the panel's Settings, where its Fix button goes)


def _covers(ids: Iterable[str], all_ids: set[str]) -> set[str]:
    """The batteries a goal or schedule names (none named = all of them)."""
    named = set(ids)
    return (named & all_ids) if named else set(all_ids)


def idle_settings(s: Any, *, all_ids: set[str], controllable: set[str], goals: Iterable[dict[str, Any]],
                  schedules: Iterable[dict[str, Any]], exists: Callable[[str], bool],
                  service_exists: Callable[[str], bool], has_export_price: bool, read_only: Collection[str] = (),
                  dead: Callable[[str], bool] = lambda _e: False, own_zero: Collection[str] = (), no_power: Collection[str] = ()) -> list[Idle]:
    """Everything switched on that has nothing to work with. `s` is the AppSettings; goals and schedules are the stored
    dicts (id, name, device_ids, enabled); `controllable` = batteries HomePower may send commands to; `read_only` = those that take none at all;
    `dead` = is this entity there, but unavailable for so long that its integration must be off (#1040);
    `own_zero` = batteries that keep the grid at 0 W by themselves (#1199); `no_power` = those that take no power setting."""
    out: list[Idle] = []

    def why(e: str) -> str:
        """What is wrong with an entity ("" when nothing is)."""
        return "is not in Home Assistant (renamed or removed)" if not exists(e) else (
            "has long been unavailable (its integration may be off or removed)" if dead(e) else "")
    for kind, rows in (("goal", goals), ("schedule", schedules)):
        for r in rows:
            if not r.get("enabled", True):
                continue
            name = str(r.get("name") or r.get("id") or kind)
            covered = _covers(r.get("device_ids") or [], all_ids)
            if covered and not covered & controllable:
                out.append(Idle(f"idle_{kind}:{r.get('id')}", f"The {kind} '{name}' moves no battery",
                                f"Every battery it covers can only be read, so nothing is ever sent. Switch the {kind} off."
                                if covered <= set(read_only) else
                                f"Every battery it covers is monitor-only, so it is planned but never sent. Allow control on "
                                f"the Inverters tab, or switch the {kind} off."))
            elif all_ids and not covered:
                out.append(Idle(f"idle_{kind}:{r.get('id')}", f"The {kind} '{name}' names no battery that exists",
                                f"The batteries it was set up for have been removed. Edit the {kind} and pick batteries."))
            cond = str(r.get("condition_entity") or "")
            if kind == "schedule" and cond and (bad := why(cond)):       # (#1039)
                out.append(Idle(f"idle_condition:{r.get('id')}", f"The schedule '{name}' waits for a sensor that is not there",
                                f"It runs only while '{cond}' is on, which {bad}, so it never runs. "
                                "Edit the schedule and pick it again."))
    eng = s.engine
    if eng.export_discharge and not has_export_price:
        out.append(Idle("idle_export", "Paid export has no export price",
                        "Discharge to the grid is on, but there is no export price or export price sensor, so it never finds a "
                        "half-hour worth exporting in. Add a price in Settings > Tariff & prices or a price sensor in "
                        "Settings > Paid export, or switch it off.", "export_price"))
    if eng.peak_shaving and not eng.import_limit_w:
        out.append(Idle("idle_peak", "Peak shaving has no import limit",
                        "Peak shaving keeps import under the house import limit, which is 0 (none). Set a limit in Settings > Limits.", "import_limit_w"))
    if s.event_charge_pct and not s.event_entity:
        out.append(Idle("idle_event", "Charge before a grid event has no event entity",
                        "A level to reach before saving sessions is set, but no entity says when they run. Pick one in "
                        "Settings > Grid events.", "event_entity"))
    if s.solar_at_export and not has_export_price:
        out.append(Idle("idle_solar_export", "Stored solar has no export price to count at",
                        "Counting stored solar at what exporting it would have earned is on, but there is no export price or export "
                        "price sensor, so it still counts as free. Add a price in Settings > Tariff & prices, or switch it off.", "export_price"))
    if s.divert_cheap and not s.divert_entity:
        out.append(Idle("idle_divert", "Solar surplus load has no switch",
                        "Running the surplus load in cheap hours is on, but no switch is chosen. Pick one in Settings > Solar surplus.", "divert_entity"))
    if s.divert_power_entity and not s.divert_entity:
        out.append(Idle("idle_divert_power", "Diverter power has no surplus load",
                        "A number to follow the spare solar is chosen, but no surplus load switch, so it is only ever kept at its "
                        "lowest. Pick the load's switch in Settings > Solar surplus, or clear the number.", "divert_entity"))
    if s.idle_drain_notify and not s.losses_report:
        out.append(Idle("idle_drain", "The idle drain message has no losses report",
                        "A message when a battery's drain while idle rises is on, but it is worked out from the battery losses "
                        "report, which is off. Switch that on in Settings > Advice and extras.", "losses_report"))
    if s.full_charge_lift and not s.full_charge_days:
        out.append(Idle("idle_full_lift", "Letting the room for solar off has no full-charge reminder",
                        "It acts on a battery overdue a full charge, but no number of days is set for the reminder. Set one in "
                        "Settings > Advice and extras.", "full_charge_days"))
    if s.full_charge_now and not s.full_charge_days:
        out.append(Idle("idle_full_now", "Charging an overdue battery to 100% has no number of days",
                        "It acts on a battery overdue a full charge, but no number of days is set for the reminder. Set one in "
                        "Settings > Advice and extras.", "full_charge_days"))
    if s.full_charge_empty and not s.full_charge_now:
        out.append(Idle("idle_full_empty", "Emptying before a full charge has no full charge",
                        "Emptying a battery first is on, but charging an overdue battery to 100% is off, so nothing is emptied. "
                        "Switch that on in Settings > Advice and extras, or switch this off.", "full_charge_now"))
    routes = getattr(s, "notify_routes", None) or {}          # who gets which messages (#418): phones too
    if s.quiet_start and s.quiet_end and not s.notify_service and not s.pushover_on and not routes:
        out.append(Idle("idle_quiet", "Quiet hours have no phone to hold messages for",
                        "Quiet hours hold phone messages overnight, but alerts go to no phone (alerts in Home Assistant are "
                        "never held). Pick one in Settings > Alerts, or set up Pushover.", "notify_service"))
    if s.payback_before and not s.payback_cost:
        out.append(Idle("idle_payback", "Savings from before have no system cost",
                        "Payback weighs savings against what the system cost, which is not set. Type it in Settings > Advice "
                        "and extras.", "payback_cost"))
    if getattr(s, "bill_cost_entity", "") and not getattr(s, "bill_kwh_entity", ""):
        out.append(Idle("idle_bill", "The bill check's cost sensor has no import sensor",
                        "The bill check compares the supplier's cost day by day with the import it measured, so the cost sensor "
                        "alone is never used. Pick the supplier's import sensor too in Settings > Advice and extras.", "bill_kwh_entity"))
    if getattr(s, "heat_entities", None) and not getattr(s, "heat_boost_c", 0) and not getattr(s, "heat_cut_c", 0):
        out.append(Idle("idle_heat", "Heating and hot water as storage changes nothing",
                        "Water heaters or thermostats are chosen, but both the rise in cheap hours and the drop in the dearest "
                        "hours are 0 degrees. Set either in Settings > Heating and hot water as storage.", "heat_boost_c"))
    zid = eng.zero_import_device
    if zid and zid not in controllable:
        out.append(Idle("idle_zero", "The zero-import battery cannot be controlled",
                        "The battery chosen to keep import at 0 W is monitor-only or has been removed. Allow its control, or "
                        "pick another in Settings > Zero-import battery.", "zero_import_device"))
    elif zid in own_zero:
        out.append(Idle("idle_zero", "The zero-import battery does this by itself",
                        "This make of inverter keeps the grid at 0 W on its own control, and a power it is sent is kept in its settings "
                        "memory, which wears with every write. HomePower leaves it to that: clear Settings > Zero-import battery.", "zero_import_device"))
    elif zid in no_power:
        out.append(Idle("idle_zero", "The zero-import battery takes no power setting",
                        "It can be told to charge or to hold, but not how much, so HomePower cannot steer it by the meter. On its own "
                        "control it covers the house and stores spare solar by itself, and HomePower leaves it to that: clear "
                        "Settings > Zero-import battery, or pick one that takes a power.", "zero_import_device"))
    if s.weather_boost and not (s.weather_entity or s.forecast_temp_entity or s.weather_online):
        out.append(Idle("idle_weather", "Cold-weather target has no forecast",
                        "It needs tomorrow's temperature: pick a weather entity or a temperature sensor in Settings > Cold "
                        "weather, or allow Open-Meteo.", "weather_entity"))
    # the same of what was half filled in (#1038)
    levels = s.storm_below is not None or s.storm_above is not None
    if s.storm_number_entity and not levels:
        out.append(Idle("idle_storm_number", "The backup mode number has no level",
                        "A number to start backup mode by is chosen, but no level below or above which to start it, so it never does. Set "
                        "one in Settings > Backup & away, or clear the number.", "storm_above"))
    elif levels and not s.storm_number_entity:
        out.append(Idle("idle_storm_number", "The backup mode level has no number to watch",
                        "A level to start backup mode at is set, but no sensor to compare it with, so it never starts by it. Pick one in "
                        "Settings > Backup & away, or clear the level.", "storm_number_entity"))
    if s.frost_below_c is not None or s.frost_entity:
        lacks = [(k, t) for k, t, there in (("frost_below_c", "the temperature to keep it below", s.frost_below_c is not None),
                                            ("frost_entity", "the frost heater", bool(s.frost_entity)),
                                            ("weather_entity", "a weather entity for the night's forecast", bool(s.weather_entity))) if not there]
        if lacks:
            out.append(Idle("idle_frost", "The reserve for frosty nights is not complete",
                            f"It keeps nothing back without {' and '.join(t for _, t in lacks)}. Set it in Settings > "
                            f"{'Cold weather' if lacks[0][0] == 'weather_entity' else 'Frost protection'}, or clear the rest.", lacks[0][0]))
    if s.dno_postcode and not s.dno and not (s.dno_notify or s.dno_prepare):      # (with those on it is said below, once: #1457)
        out.append(Idle("idle_dno", "Power cuts have no network operator",
                        "Your postcode is set, but not which network operator to ask, so no power cuts are looked for. Pick it in "
                        "Settings > Power cuts (UK only), or clear the postcode.", "dno"))
    if (s.warn_notify or s.warn_place or s.warn_all or s.warn_prepare) and not s.warn_country:
        out.append(Idle("idle_warnings", "Weather warnings have no country",
                        "Weather warnings are set up, but not which country's to read, so none are looked for. Pick it in Settings > Weather "
                        "warnings, or switch the rest off.", "warn_country"))
    if (s.dno_notify or s.dno_prepare) and not (s.dno and s.dno_postcode):
        out.append(Idle("idle_dno_home", "Power cuts for your postcode have none to look for",
                        "Messages or backup mode for the power cuts listed for your postcode are on, but they need both your postcode and your "
                        "network operator. Fill them in in Settings > Power cuts (UK only), or switch the two off.", "dno" if s.dno_postcode else "dno_postcode"))
    if s.lightning_notify and not s.lightning:
        out.append(Idle("idle_lightning", "Lightning messages need the Lightning tab",
                        "Messages about lightning near your home are on, but the Lightning tab is not, so none is looked for. Switch it on in "
                        "Settings > Lightning, or switch the messages off.", "lightning"))
    if s.map_satellite and not s.lightning and not s.dno:
        out.append(Idle("idle_satellite", "The satellite picture has no map to go under",
                        "It goes under the Lightning and Power cuts maps, and both are off. Switch one of them on in Settings, or switch the picture "
                        "off.", "map_satellite"))
    if eng.carbon_weight and not s.carbon_entity and not s.carbon_online:
        out.append(Idle("idle_carbon", "Choosing by carbon has no carbon forecast",
                        "Goals should choose half-hours by the grid's carbon, but nothing gives its forecast, so they go by price alone. Pick a "
                        "carbon intensity sensor or allow the National Grid's forecast in Settings, or set the share to 0.", "carbon_weight"))
    if lost := {e: bad for r in s.load_rules if (bad := why(e := str(r["entity"])))}:
        out.append(Idle("idle_rules", "A load rule's sensor not found" if any(not exists(e) for e in lost) else "A load rule's sensor is unavailable",
                        f"{'; '.join(f'{e} {bad}' for e, bad in sorted(lost.items()))}: the batteries are not kept from that load. "
                        "Pick it again in Settings > Protect loads, or delete the rule.", "load_rules"))
    svc = s.notify_service
    if svc and not service_exists(svc):
        out.append(Idle("idle_notify", "The notify service does not exist",
                        f"'{svc}' is not a notify service or entity in Home Assistant, so no alert reaches the phone (they still show in Home "
                        "Assistant). Pick another in Settings > Alerts.", "notify_service"))
    gone = sorted({t for ts in routes.values() for t in ts if t != "pushover" and not service_exists(t)})
    if gone:
        out.append(Idle("idle_routes", "A notify service in who gets which messages does not exist",
                        f"{', '.join(gone)} {'is' if len(gone) == 1 else 'are'} not a notify service or entity in Home Assistant, so those messages do "
                        "not reach that phone (they still show in Home Assistant). Correct it in Settings > Alerts.", "notify_routes"))
    for attr, label in ENTITY_SETTINGS:
        val = getattr(s, attr, "") or ""
        if isinstance(val, (list, tuple)):
            names = [str(e).strip() for e in val if str(e).strip()]
        else:
            raw = str(val)
            names = [e.strip() for e in raw.split(",") if e.strip()] if attr in LIST_SETTINGS else [raw] if raw else []
        if ent := ", ".join(e for e in names if not exists(e)):
            out.append(Idle(f"idle_entity:{attr}", f"{label} not found",
                            f"'{ent}' is not in Home Assistant (renamed or removed), so this setting does nothing. Pick it "
                            "again in Settings.", PANEL_KEY.get(attr, attr)))
        if ent := ", ".join(e for e in names if exists(e) and dead(e)):
            out.append(Idle(f"idle_dead:{attr}", f"{label} unavailable",
                            f"'{ent}' has long been unavailable (its integration may be off or removed), so this setting does nothing. Look at it "
                            "in Home Assistant, or pick another in Settings.", PANEL_KEY.get(attr, attr)))
    return out
