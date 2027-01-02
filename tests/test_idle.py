"""Settings switched on that cannot do anything (core/idle.py): each one is named, and nothing is named when all is well."""
from core.idle import idle_settings
from core.settings import build


def run(cfg=None, *, ids=("a", "b"), ctl=("a",), goals=(), schedules=(), missing=(), services=("notify.phone",), export=False, read_only=(), dead=(), own_zero=(), no_power=()):
    s = build(cfg or {})
    found = idle_settings(s, all_ids=set(ids), controllable=set(ctl), goals=list(goals), schedules=list(schedules),
                          exists=lambda e: e not in missing, service_exists=lambda v: v in services, has_export_price=export, read_only=set(read_only),
                          dead=lambda e: e in dead, own_zero=own_zero, no_power=no_power)
    return {x.key: x for x in found}


def test_nothing_idle_by_default():
    assert run() == {}


def test_a_zero_import_battery_that_does_it_by_itself():
    assert run({"zero_import_device": "a"}, own_zero=("b",)) == {}
    assert "by itself" in run({"zero_import_device": "a"}, own_zero=("a",))["idle_zero"].title
    assert "cannot be controlled" in run({"zero_import_device": "a"}, ctl=(), own_zero=("a",))["idle_zero"].title
    assert "takes no power" in run({"zero_import_device": "a"}, no_power=("a",))["idle_zero"].title and run({"zero_import_device": "a"}, no_power=("b",)) == {}      # (#1411)


def test_goal_and_schedule_on_monitor_only_batteries():
    g = {"id": "g1", "name": "Morning", "device_ids": ["b"], "enabled": True}
    sc = {"id": "s1", "device_ids": [], "enabled": True}
    out = run(goals=[g], schedules=[sc], ctl=())
    assert "Morning" in out["idle_goal:g1"].title and "monitor-only" in out["idle_goal:g1"].detail
    assert "idle_schedule:s1" in out                                     # no batteries named = all, none controllable
    only = run(goals=[g], schedules=[sc], ctl=(), read_only=("b",))      # b takes no commands at all: no control to allow (#952)
    assert "can only be read" in only["idle_goal:g1"].detail and "Allow control" not in only["idle_goal:g1"].detail
    assert "Allow control" in only["idle_schedule:s1"].detail             # (a could be)
    assert run(goals=[g], ctl=("b",)) == {}                             # controllable: fine
    assert run(goals=[{**g, "enabled": False}], ctl=()) == {}          # switched off: not flagged
    gone = run(goals=[{"id": "g2", "device_ids": ["zz"]}])
    assert "no battery that exists" in gone["idle_goal:g2"].title
    assert run(goals=[{"id": "g3", "device_ids": ["zz"]}], ids=()) == {}   # no batteries at all: the battery check says so


def test_switched_on_features_without_inputs():
    out = run({"export_discharge": True, "peak_shaving": True, "import_limit_w": 0, "event_charge_pct": 80,
               "divert_cheap": True, "zero_import_device": "b", "weather_boost": True, "divert_power_entity": "number.d",
               "idle_drain_notify": True, "full_charge_lift": True, "full_charge_now": True, "quiet_start": "22:00", "quiet_end": "07:00", "payback_before": 300, "solar_at_export": True})
    assert set(out) == {"idle_export", "idle_peak", "idle_event", "idle_divert", "idle_zero", "idle_weather", "idle_divert_power",
                        "idle_drain", "idle_full_lift", "idle_full_now", "idle_quiet", "idle_payback", "idle_solar_export"}
    # each names the setting its Fix opens (the Settings sub-tab holding it, #591)
    assert {k: x.setting for k, x in out.items()} == {"idle_export": "export_price", "idle_peak": "import_limit_w", "idle_event": "event_entity",
        "idle_divert": "divert_entity", "idle_zero": "zero_import_device", "idle_weather": "weather_entity", "idle_divert_power": "divert_entity",
        "idle_drain": "losses_report", "idle_full_lift": "full_charge_days", "idle_full_now": "full_charge_days", "idle_quiet": "notify_service", "idle_payback": "payback_cost", "idle_solar_export": "export_price"}
    ok = run({"solar_at_export": True, "export_discharge": True, "peak_shaving": True, "import_limit_w": 5000, "event_charge_pct": 80, "event_entity": "binary_sensor.e",
              "divert_cheap": True, "divert_entity": "switch.x", "divert_power_entity": "number.d", "zero_import_device": "a",
              "idle_drain_notify": True, "losses_report": True, "full_charge_lift": True, "full_charge_days": 30, "weather_boost": True, "weather_online": True,
              "quiet_start": "22:00", "quiet_end": "07:00", "notify_service": "notify.phone", "payback_before": 300, "payback_cost": 6000}, export=True)
    assert ok == {}
    assert run({"full_charge_days": 14, "full_charge_empty": True})["idle_full_empty"].setting == "full_charge_now"
    assert run({"full_charge_days": 14, "full_charge_now": True, "full_charge_empty": True}) == {}
    assert run({"quiet_start": "22:00", "quiet_end": "07:00", "pushover_on": True}) == {}       # Pushover alone is a phone too
    assert run({"quiet_start": "22:00", "quiet_end": "07:00", "notify_routes": "urgent: notify.phone"}) == {}   # routes too (#432)


def test_missing_entities_and_notify_service():
    out = run({"rates_entity": "sensor.gone", "storm_entity": "binary_sensor.here", "notify_service": "notify.old"}, missing=("sensor.gone",))
    assert set(out) == {"idle_entity:rates_entity", "idle_notify"}
    assert "sensor.gone" in out["idle_entity:rates_entity"].detail and "notify.old" in out["idle_notify"].detail
    assert out["idle_entity:rates_entity"].setting == "rates_entity" and out["idle_notify"].setting == "notify_service"
    assert run({"grid_import_entity": "sensor.g"}, missing=("sensor.g",))["idle_entity:grid_entity"].setting == "grid_import_entity"   # the panel's name
    assert run({"notify_service": "notify.phone"}) == {}


def test_a_list_of_grid_event_entities_is_looked_for_one_by_one():
    """event_entity is a comma-separated list: one that exists is never 'not found' as a whole, one gone is named."""
    both = "binary_sensor.saving, calendar.octopus"
    assert run({"event_entity": both}, missing=(both, "binary_sensor.saving,calendar.octopus")) == {}
    out = run({"event_entity": both}, missing=("calendar.octopus",))
    assert set(out) == {"idle_entity:event_entity"} and "'calendar.octopus'" in out["idle_entity:event_entity"].detail


def test_storm_number_frost_and_outage_entities_are_checked():
    out = run({"storm_number_entity": "sensor.strikes", "frost_entity": "switch.heater", "outage_calendar": "calendar.cuts",
               "storm_below": 5, "frost_below_c": 0, "weather_entity": "weather.home"},
              missing=("sensor.strikes", "switch.heater", "calendar.cuts"))
    assert set(out) == {"idle_entity:storm_number_entity", "idle_entity:frost_entity", "idle_entity:outage_calendar"}


def test_voltage_diverter_and_appliance_entities_are_checked():
    """The grid voltage sensor, the diverter's number and the appliance sensors (a list) are looked for like the others."""
    out = run({"voltage_entity": "sensor.volts", "divert_power_entity": "number.diverter", "divert_entity": "switch.load",
               "appliance_energy_entities": "sensor.dishwasher, sensor.washer"}, missing=("sensor.volts", "number.diverter", "sensor.washer"))
    assert set(out) == {"idle_entity:voltage_entity", "idle_entity:divert_power_entity", "idle_entity:appliance_energy_entities"}
    assert "'sensor.washer'" in out["idle_entity:appliance_energy_entities"].detail and "dishwasher" not in out["idle_entity:appliance_energy_entities"].detail
    assert run({"appliance_energy_entities": "sensor.dishwasher"}) == {}


def test_bill_check_and_heating_entities_are_checked():
    """The bill check's sensors and the heating entities (a list) are looked for like the others (#437)."""
    out = run({"bill_kwh_entity": "sensor.import_today", "bill_cost_entity": "sensor.cost_today",
               "heat_entities": "water_heater.tank, climate.hall"}, missing=("sensor.import_today", "sensor.cost_today", "climate.hall"))
    assert set(out) == {"idle_entity:bill_kwh_entity", "idle_entity:bill_cost_entity", "idle_entity:heat_entities"}
    assert "'climate.hall'" in out["idle_entity:heat_entities"].detail and "tank" not in out["idle_entity:heat_entities"].detail


def test_bill_cost_alone_and_heating_that_changes_nothing():
    """The bill check's cost sensor without its import sensor, and heating chosen with both changes at 0 degrees (#442)."""
    out = run({"bill_cost_entity": "sensor.cost_today", "heat_entities": "water_heater.tank", "heat_boost_c": 0, "heat_cut_c": 0})
    assert set(out) == {"idle_bill", "idle_heat"}
    assert run({"bill_cost_entity": "sensor.cost_today", "bill_kwh_entity": "sensor.import_today",
                "heat_entities": "water_heater.tank", "heat_boost_c": 0, "heat_cut_c": 2}) == {}
    assert run({"heat_boost_c": 0, "heat_cut_c": 0}) == {}


def test_routed_notify_services_are_looked_for():
    """Who gets which messages (#418, #432): a routed notify service that is not in Home Assistant is named; Pushover is not one."""
    out = run({"notify_routes": "urgent: notify.phone, notify.old\nreports: notify.gone, pushover"})
    assert set(out) == {"idle_routes"} and "notify.gone, notify.old are not" in out["idle_routes"].detail
    assert "notify.old is not" in run({"notify_routes": "urgent: notify.old"})["idle_routes"].detail
    assert run({"notify_routes": "urgent: notify.phone, pushover"}) == {}


def test_settings_half_filled_in():
    """What needs a second setting that is missing (#1038)."""
    out = run({"storm_number_entity": "sensor.lightning", "frost_entity": "switch.heater", "dno_postcode": "AB1 2CD", "carbon_weight": 40})
    assert {k: x.setting for k, x in out.items()} == {"idle_storm_number": "storm_above", "idle_frost": "frost_below_c", "idle_dno": "dno",
                                                      "idle_carbon": "carbon_weight"}
    assert "temperature" in out["idle_frost"].detail and "weather entity" in out["idle_frost"].detail and "Frost protection" in out["idle_frost"].detail
    assert run({"storm_below": 5})["idle_storm_number"].setting == "storm_number_entity"
    only = run({"frost_entity": "switch.heater", "frost_below_c": 0})["idle_frost"]
    assert only.setting == "weather_entity" and "Cold weather" in only.detail and "temperature" not in only.detail
    assert run({"storm_number_entity": "sensor.gusts", "storm_above": 60, "frost_entity": "switch.heater", "frost_below_c": 0, "weather_entity": "weather.home",
                "dno": "UKPN", "dno_postcode": "AB1 2CD", "carbon_weight": 40, "carbon_online": True}) == {}


def test_lightning_messages_without_the_tab():
    assert {k: x.setting for k, x in run({"lightning_notify": True}).items()} == {"idle_lightning": "lightning"}
    assert run({"lightning_notify": True, "lightning": True}) == {} == run({"lightning": True})


def test_the_satellite_picture_without_a_map():
    assert {k: x.setting for k, x in run({"map_satellite": True}).items()} == {"idle_satellite": "map_satellite"}      # (#1459)
    assert run({"map_satellite": True, "lightning": True}) == {} == run({"map_satellite": True, "dno": "UKPN", "dno_postcode": "AB1 2CD"})


def test_weather_warnings_without_a_country():
    """Set up, but not which country's to read (#1358)."""
    for half in ({"warn_notify": True}, {"warn_place": "51.5, -0.12"}, {"warn_all": True}):
        assert {k: x.setting for k, x in run(half).items()} == {"idle_warnings": "warn_country"}
        assert run({**half, "warn_country": "UK"}) == {}


def test_the_sensors_of_load_rules_and_schedules_are_looked_for():
    """A rule for the car charger, or a schedule's condition, whose sensor is gone does nothing (#1039)."""
    cfg = {"load_rules": [{"entity": "sensor.car", "above_w": 1000, "block": "discharge"}, {"entity": "switch.oven", "block": "both"}]}
    sc = {"id": "s1", "name": "Night", "device_ids": ["a"], "condition_entity": "binary_sensor.cheap"}
    assert run(cfg, schedules=[sc]) == {}
    out = run(cfg, schedules=[sc, {**sc, "id": "s2", "enabled": False}], missing=("sensor.car", "binary_sensor.cheap"))
    assert set(out) == {"idle_rules", "idle_condition:s1"} and out["idle_rules"].setting == "load_rules"
    assert "sensor.car is not" in out["idle_rules"].detail and "'binary_sensor.cheap'" in out["idle_condition:s1"].detail
    two = run(cfg, missing=("sensor.car",), dead=("switch.oven",))["idle_rules"]
    assert "sensor.car is not in" in two.detail and "switch.oven has long been unavailable" in two.detail and "not found" in two.title


def test_an_entity_long_unavailable_is_named():
    """Home Assistant keeps the entities of an integration that is gone, as unavailable (#1040)."""
    cfg = {"storm_entity": "binary_sensor.storm", "heat_entities": "water_heater.tank, climate.hall", "load_rules": [{"entity": "sensor.car", "block": "both"}]}
    sc = {"id": "s1", "name": "Night", "device_ids": ["a"], "condition_entity": "binary_sensor.cheap"}
    out = run(cfg, schedules=[sc], dead=("binary_sensor.storm", "climate.hall", "sensor.car", "binary_sensor.cheap"))
    assert set(out) == {"idle_dead:storm_entity", "idle_dead:heat_entities", "idle_rules", "idle_condition:s1"}
    assert "'climate.hall' has" in out["idle_dead:heat_entities"].detail and "unavailable" in out["idle_rules"].title and "unavailable" in out["idle_condition:s1"].detail


def test_power_cut_messages_without_a_place_to_look():
    for cfg, where in (({"dno_notify": True}, "dno_postcode"), ({"dno_prepare": True, "dno": "SP", "dno_all": True}, "dno_postcode")):
        assert {k: x.setting for k, x in run(cfg).items()} == {"idle_dno_home": where}
    assert {k: x.setting for k, x in run({"dno_notify": True, "dno_postcode": "EH14 2BN"}).items()} == {"idle_dno_home": "dno"}      # one line, not two (#1457)
    assert run({"dno_notify": True, "dno_prepare": True, "dno": "SP", "dno_postcode": "EH14 2BN"}) == {}
    assert set(run({"warn_prepare": True})) == {"idle_warnings"} and run({"warn_prepare": True, "warn_country": "UK"}) == {}
