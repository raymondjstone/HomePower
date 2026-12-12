"""Settings that are switched on but cannot do anything as things stand (HA-free).

The setup check lists each one with what is missing, so a feature that quietly does nothing (a goal for batteries that are
all monitor-only, paid export with no export price, a sensor that no longer exists) is visible instead of silently idle."""
from __future__ import annotations

from collections.abc import Callable, Iterable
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
)
LIST_SETTINGS = ("event_entity", "heat_entities")      # a comma-separated list of entities: each is looked for on its own (as is a list)


@dataclass(frozen=True)
class Idle:
    key: str
    title: str
    detail: str


def _covers(ids: Iterable[str], all_ids: set[str]) -> set[str]:
    """The batteries a goal or schedule names (none named = all of them)."""
    named = set(ids)
    return (named & all_ids) if named else set(all_ids)


def idle_settings(s: Any, *, all_ids: set[str], controllable: set[str], goals: Iterable[dict[str, Any]],
                  schedules: Iterable[dict[str, Any]], exists: Callable[[str], bool],
                  service_exists: Callable[[str], bool], has_export_price: bool) -> list[Idle]:
    """Everything switched on that has nothing to work with. `s` is the AppSettings; goals and schedules are the stored
    dicts (id, name, device_ids, enabled); `controllable` = batteries HomePower may send commands to."""
    out: list[Idle] = []
    for kind, rows in (("goal", goals), ("schedule", schedules)):
        for r in rows:
            if not r.get("enabled", True):
                continue
            name = str(r.get("name") or r.get("id") or kind)
            covered = _covers(r.get("device_ids") or [], all_ids)
            if covered and not covered & controllable:
                out.append(Idle(f"idle_{kind}:{r.get('id')}", f"The {kind} '{name}' moves no battery",
                                f"Every battery it covers is monitor-only, so it is planned but never sent. Allow control on "
                                f"the Batteries tab, or switch the {kind} off."))
            elif all_ids and not covered:
                out.append(Idle(f"idle_{kind}:{r.get('id')}", f"The {kind} '{name}' names no battery that exists",
                                f"The batteries it was set up for have been removed. Edit the {kind} and pick batteries."))
    eng = s.engine
    if eng.export_discharge and not has_export_price:
        out.append(Idle("idle_export", "Paid export has no export price",
                        "Discharge to the grid is on, but there is no export price or export price sensor, so it never finds a "
                        "half-hour worth exporting in. Add one in Settings > Paid export, or switch it off."))
    if eng.peak_shaving and not eng.import_limit_w:
        out.append(Idle("idle_peak", "Peak shaving has no import limit",
                        "Peak shaving keeps import under the house import limit, which is 0 (none). Set a limit in Settings > Limits."))
    if s.event_charge_pct and not s.event_entity:
        out.append(Idle("idle_event", "Charge before a grid event has no event entity",
                        "A level to reach before saving sessions is set, but no entity says when they run. Pick one in "
                        "Settings > Grid events."))
    if s.divert_cheap and not s.divert_entity:
        out.append(Idle("idle_divert", "Solar surplus load has no switch",
                        "Running the surplus load in cheap hours is on, but no switch is chosen. Pick one in Settings > Solar surplus."))
    if s.divert_power_entity and not s.divert_entity:
        out.append(Idle("idle_divert_power", "Diverter power has no surplus load",
                        "A number to follow the spare solar is chosen, but no surplus load switch, so it is only ever kept at its "
                        "lowest. Pick the load's switch in Settings > Solar surplus, or clear the number."))
    if s.idle_drain_notify and not s.losses_report:
        out.append(Idle("idle_drain", "The idle drain message has no losses report",
                        "A message when a battery's drain while idle rises is on, but it is worked out from the battery losses "
                        "report, which is off. Switch that on in Settings > Advice and extras."))
    if s.full_charge_lift and not s.full_charge_days:
        out.append(Idle("idle_full_lift", "Letting the room for solar off has no full-charge reminder",
                        "It acts on a battery overdue a full charge, but no number of days is set for the reminder. Set one in "
                        "Settings > Advice and extras."))
    routes = getattr(s, "notify_routes", None) or {}          # who gets which messages (#418): phones too
    if s.quiet_start and s.quiet_end and not s.notify_service and not s.pushover_on and not routes:
        out.append(Idle("idle_quiet", "Quiet hours have no phone to hold messages for",
                        "Quiet hours hold phone messages overnight, but alerts go to no phone (alerts in Home Assistant are "
                        "never held). Pick one in Settings > Alerts, or set up Pushover."))
    if s.payback_before and not s.payback_cost:
        out.append(Idle("idle_payback", "Savings from before have no system cost",
                        "Payback weighs savings against what the system cost, which is not set. Type it in Settings > Advice "
                        "and extras."))
    if getattr(s, "bill_cost_entity", "") and not getattr(s, "bill_kwh_entity", ""):
        out.append(Idle("idle_bill", "The bill check's cost sensor has no import sensor",
                        "The bill check compares the supplier's cost day by day with the import it measured, so the cost sensor "
                        "alone is never used. Pick the supplier's import sensor too in Settings > Advice and extras."))
    if getattr(s, "heat_entities", None) and not getattr(s, "heat_boost_c", 0) and not getattr(s, "heat_cut_c", 0):
        out.append(Idle("idle_heat", "Heating and hot water as storage changes nothing",
                        "Water heaters or thermostats are chosen, but both the rise in cheap hours and the drop in the dearest "
                        "hours are 0 degrees. Set either in Settings > Heating and hot water as storage."))
    zid = eng.zero_import_device
    if zid and zid not in controllable:
        out.append(Idle("idle_zero", "The zero-import battery cannot be controlled",
                        "The battery chosen to keep import at 0 W is monitor-only or has been removed. Allow its control, or "
                        "pick another in Settings > Zero-import battery."))
    if s.weather_boost and not (s.weather_entity or s.forecast_temp_entity or s.weather_online):
        out.append(Idle("idle_weather", "Cold-weather target has no forecast",
                        "It needs tomorrow's temperature: pick a weather entity or a temperature sensor in Settings > Cold "
                        "weather, or allow Open-Meteo."))
    svc = s.notify_service
    if svc and not service_exists(svc):
        out.append(Idle("idle_notify", "The notify service does not exist",
                        f"'{svc}' is not a service in Home Assistant, so no alert reaches the phone (they still show in Home "
                        "Assistant). Pick another in Settings > Alerts."))
    gone = sorted({t for ts in routes.values() for t in ts if t != "pushover" and not service_exists(t)})
    if gone:
        out.append(Idle("idle_routes", "A notify service in who gets which messages does not exist",
                        f"{', '.join(gone)} {'is' if len(gone) == 1 else 'are'} not a service in Home Assistant, so those messages do "
                        "not reach that phone (they still show in Home Assistant). Correct it in Settings > Alerts."))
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
                            "again in Settings."))
    return out
