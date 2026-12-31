"""Inputs found by the full audit: junk that used to crash instead of being refused, and addresses that must not be scanned."""
import pytest

from hp.core.modbus_map import MapError, parse_map
from hp.core.serde import ValidationError, goal_from_dict, schedule_from_dict, _int
from hp.core.settings import SettingsError, clean
from hp.drivers.discovery import subnet_hosts


def test_overflow_and_junk_numbers_are_validation_errors():
    for bad in ("inf", "1e999", float("inf"), "nan"):
        with pytest.raises(ValidationError):
            _int(bad, "x", 0, 100)


def test_device_ids_must_be_a_list_of_strings():
    base = {"id": "s", "mode": "charge", "start": "01:00", "end": "05:00", "power_w": 1000}
    assert schedule_from_dict({**base, "device_ids": ["a", "b"]}).device_ids == frozenset({"a", "b"})
    assert schedule_from_dict({**base}).device_ids == frozenset()
    for bad in ("bat1", [1, "a"], [{}], 5):
        with pytest.raises(ValidationError):
            schedule_from_dict({**base, "device_ids": bad})
    with pytest.raises(ValidationError):
        goal_from_dict({"id": "g", "target_soc": 80, "by": "07:00", "device_ids": "bat1"})
    for days in ([float("inf")], [float("-inf")]):               # (a restored backup file can hold Infinity: json.loads reads it)
        with pytest.raises(ValidationError):
            goal_from_dict({"id": "g", "target_soc": 80, "by": "07:00", "days": days})


def test_settings_refuse_nan_and_infinity_and_odd_rules():
    for key in ("price_peak", "price_offpeak", "export_price"):
        for bad in ("nan", "inf", "-inf"):
            with pytest.raises(SettingsError):
                clean({key: bad})
    for bad in (["x"], [{"entity": "sensor.a", "above_w": "nan"}], [{"entity": "sensor.a", "above_w": "inf"}]):
        with pytest.raises(SettingsError):
            clean({"load_rules": bad})
    with pytest.raises(SettingsError):
        clean({"import_limit_w": "inf"})
    assert clean({"price_peak": "0.3"})["price_peak"] == 0.3


def test_register_map_with_a_junk_function_code_is_a_map_error():
    base = {"soc": {"addr": 1}, "power": {"addr": 2, "fc": "x"}}
    with pytest.raises(MapError):
        parse_map(base)
    with pytest.raises(MapError):
        parse_map({"soc": {"addr": 1}, "power": {"addr": 2, "scale": "nan"}})
    ctl = {"soc": {"addr": 1}, "power": {"addr": 2}, "setpoint": {"addr": 10}}
    for mode in ({"addr": 11, "control_value": 70000, "auto_value": 0}, {"addr": 11, "control_value": 3, "auto_value": -1},
                 {"addr": 11, "type": "i16", "control_value": 40000, "auto_value": 0}):
        with pytest.raises(MapError):                    # it would wrap round into another value: another mode
            parse_map({**ctl, "mode": mode})
    assert parse_map({**ctl, "mode": {"addr": 11, "type": "i16", "control_value": -1, "auto_value": 0}})["mode"]["control_value"] == -1


def test_network_scan_never_covers_a_public_address():
    assert subnet_hosts("8.8.8.8", 24) == []
    assert subnet_hosts("203.0.113.5", 24) == []
    assert subnet_hosts("::1", 64) == []                              # IPv6 is not scanned
    hosts = subnet_hosts("192.168.1.10", 24)
    assert hosts and "192.168.1.10" not in hosts and all(h.startswith("192.168.1.") for h in hosts)
    assert subnet_hosts("10.1.2.3", 8)[0].startswith("10.1.2.")      # never wider than a /24


def test_currency_symbol_is_short_and_markup_free():
    assert clean({"currency": "£"})["currency"] == "£"
    got = clean({"currency": '<img src=x onerror="a">'})["currency"]
    assert len(got) <= 8 and not any(c in got for c in "<>&\"'`")


def test_power_step_is_off_by_default_and_kept_in_range():
    from hp.core.settings import build
    assert build(clean({})).power_step_w == 0
    assert build(clean({"power_step_w": "20"})).power_step_w == 20
    assert build(clean({"power_step_w": ""})).power_step_w == 0
    for bad in (-1, 501):
        with pytest.raises(SettingsError):
            clean({"power_step_w": bad})


@pytest.mark.parametrize("typed", [-3680, "-3680", -0.4])
def test_a_negative_limit_is_refused_not_no_limit(typed):
    """0 is "no limit", so -3680 typed for 3680 switched the house's import limit off without a word (#1282)."""
    from core.insights import SceneError, clean_scene
    with pytest.raises(SettingsError, match="import_limit_w cannot be negative"):
        clean({"import_limit_w": typed})
    with pytest.raises(SceneError, match="import_limit_w cannot be negative"):
        clean_scene({"name": "Guests", "settings": {"import_limit_w": typed}})
    assert clean({"import_limit_w": 0})["import_limit_w"] == 0 and clean_scene({"name": "G", "settings": {"import_limit_w": "0"}})["settings"] == {"import_limit_w": 0}


def test_a_nan_price_in_a_rates_entity_is_no_price():
    from core.rates import parse_rates
    slots = parse_rates({"rates": [{"start": "2026-11-10T00:00:00Z", "end": "2026-11-10T00:30:00Z", "value_inc_vat": "nan"},
                                   {"start": "2026-11-10T00:30:00Z", "end": "2026-11-10T01:00:00Z", "value_inc_vat": float("inf")},
                                   {"start": "2026-11-10T01:00:00Z", "end": "2026-11-10T01:30:00Z", "value_inc_vat": 12.5}]})
    assert [s.price for s in slots] == [12.5]


def test_a_nan_or_infinite_forecast_leaves_a_goal_target_alone():
    from core.planner import adjust_target_for_forecast
    assert adjust_target_for_forecast(90, float("nan"), 10.0) == 90
    assert adjust_target_for_forecast(90, float("inf"), 10.0) == 90


def test_switch_settings_written_as_text_are_read_as_words():
    import pytest
    from core.settings import SettingsError, clean
    assert clean({"dry_run": "false", "peak_shaving": "on", "solar_room": "0", "weekly_digest": True}) == \
        {"dry_run": False, "peak_shaving": True, "solar_room": False, "weekly_digest": True}
    with pytest.raises(SettingsError):
        clean({"dry_run": "maybe"})


def test_a_setting_of_zero_stays_zero():
    from core.settings import build
    s = build({"divert_min_soc": 0, "divert_export_w": 0, "cheap_soon_below_pct": 0})
    assert (s.divert_min_soc, s.divert_export_w, s.cheap_soon_below_pct) == (0, 0, 0)
    d = build({})
    assert (d.divert_min_soc, d.divert_export_w, d.cheap_soon_below_pct) == (95, 500, 60)


def test_two_tariffs_with_the_same_name_are_refused():
    import pytest
    from core.tariffs import parse_tariffs
    with pytest.raises(ValueError):
        parse_tariffs("Agile; peak=0.30\nagile; peak=0.20")
    assert len(parse_tariffs("Agile; peak=0.30\nGo; peak=0.28; cheap=0.08; window=00:30-04:30")) == 2


def test_a_tariff_priced_nan_or_inf_is_refused():
    from hp.core.tariffs import parse_tariffs
    for bad in ("A; peak=nan", "A; peak=0.2; export=inf", "A; peak=0.2; cheap=-inf; window=00:30-05:30", "A; peak=0.2; standing=NaN"):
        with pytest.raises(ValueError):
            parse_tariffs(bad)
    assert parse_tariffs("A; peak=0.2; cheap=-0.05; window=00:30-05:30")[0]["cheap"] == -0.05     # negative prices are real


def test_scene_switches_are_read_as_words_and_bad_input_is_refused():
    from hp.core.insights import SceneError, clean_scene
    s = clean_scene({"name": "Night", "paused": "false", "away": "on", "settings": {"peak_shaving": "off", "import_limit_w": "5000"}})
    assert s["paused"] is False and s["away"] is True and s["settings"] == {"peak_shaving": False, "import_limit_w": 5000}
    for bad in ({"name": "X", "paused": "maybe"}, {"name": "X", "settings": {"import_limit_w": "inf"}}, {"name": "N" * 41}):
        with pytest.raises(SceneError):
            clean_scene(bad)


def test_a_saved_savings_day_missing_a_figure_does_not_break_the_totals():
    from hp.core.energy import Ledger
    led = Ledger({"2026-11-01": {"value": 2.0}, "2026-11-02": {"value": 1.0, "cost": 0.4}})
    assert round(led.saved("2026-11"), 2) == 2.6


def test_entities_battery_on_helpers_is_driven_through_the_helpers_own_services():
    from core.models import Capabilities, Desired, Mode
    from hp.core.strategies import plan
    extra = {"entities": {"mode": "input_select.batt_mode", "set_power": "input_number.batt_w", "target_soc": "number.batt_target"},
             "mode_map": {"auto": "Auto", "charge": "Charge", "discharge": "Discharge", "hold": "Hold"}}
    cmds = plan(extra, Capabilities(5000, 3000, 3000, 10), Desired(Mode.CHARGE, 1500, target_soc=90))
    assert [(c[0], c[1]) for c in cmds] == [("number", "set_value"), ("input_number", "set_value"), ("input_select", "select_option")]


def test_entities_battery_power_in_kw_is_read_and_written_in_watts():
    import asyncio, sys, types
    from core.models import Capabilities, DeviceConfig, Desired, Mode
    stub = types.ModuleType("homeassistant.core"); stub.HomeAssistant = object
    saved = {k: sys.modules.get(k) for k in ("homeassistant", "homeassistant.core")}
    sys.modules.setdefault("homeassistant", types.ModuleType("homeassistant")); sys.modules["homeassistant.core"] = sys.modules.get("homeassistant.core") or stub
    try:
        from hp.adapters.ha_entities import HaEntityAdapter
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)

    class St:
        def __init__(self, state, unit=None, **attrs):
            self.state, self.attributes = state, {**({"unit_of_measurement": unit} if unit else {}), **attrs}

    calls = []

    class Hass:
        states = types.SimpleNamespace(get=lambda e: {"sensor.p": St("1.5", "kW"), "sensor.soc": St("50", "%"), "select.m": St("Charge"),
                                                     "number.w": St("1.2", "kW")}.get(e))
        services = types.SimpleNamespace(async_call=lambda d, s, data, blocking=True: calls.append((d, s, data)) or asyncio.sleep(0))

    extra = {"entities": {"soc": "sensor.soc", "power": "sensor.p", "mode": "select.m", "set_power": "number.w"},
             "mode_map": {"auto": "Auto", "charge": "Charge", "discharge": "Discharge", "hold": "Hold"}, "strategy": "generic"}
    a = HaEntityAdapter(Hass(), DeviceConfig("x", "X", "custom", Capabilities(5000, 3000, 3000, 10), extra=extra))
    act = asyncio.run(a.read())
    assert act.power_w == 1500 and act.set_power_w == 1200
    asyncio.run(a.apply(Desired(Mode.CHARGE, 2000)))
    assert calls[0] == ("number", "set_value", {"entity_id": "number.w", "value": 2.0})
    # a charge without a target does not stop at the last one's (#1209)
    now = {"number.t": "85"}
    Hass.states = types.SimpleNamespace(get=lambda e: St(now[e]) if e in now else {"sensor.soc": St("50", "%"), "select.m": St("Charge")}.get(e))
    aim = HaEntityAdapter(Hass(), DeviceConfig("t", "T", "custom", Capabilities(5000, 3000, 3000, 10), extra={
        **extra, "entities": {"soc": "sensor.soc", "mode": "select.m", "target_soc": "number.t"}}))

    def charge(target):
        want = aim.fit(Desired(Mode.CHARGE, target_soc=target))
        calls.clear()
        asyncio.run(aim.apply(want))
        now.update({c[2]["entity_id"]: str(c[2]["value"]) for c in calls if c[1] == "set_value"})
        return want.target_soc, now["number.t"]
    assert charge(None) == (None, "85")                    # never set by HomePower: the user's own
    assert charge(60) == (60, "60") and charge(70) == (70, "70")
    assert charge(None) == (85, "85")
    assert charge(60) == (60, "60")
    now["number.t"] = "75"                                 # chosen by the user since
    assert charge(None) == (None, "75")
    now["number.t"] = "unavailable"
    assert charge(60) == (60, "60") and charge(None) == (None, "60")        # (what it was is not known)
    aim.config.extra["strategy"] = "goodwe"
    assert aim.fit(Desired(Mode.CHARGE)).target_soc == 100 and aim.fit(Desired(Mode.HOLD)).target_soc is None
    Hass.states = types.SimpleNamespace(get=lambda e: {"sensor.p": St("1.5", "kW"), "sensor.soc": St("50", "%"), "select.m": St("Charge"),
                                                     "number.w": St("1.2", "kW")}.get(e))
    calls.clear()
    # a discharge set point of its own, in kW as well (#562)
    own = HaEntityAdapter(Hass(), DeviceConfig("y", "Y", "custom", Capabilities(5000, 3000, 3000, 10), extra={
        **extra, "entities": {**extra["entities"], "set_power": "number.other", "set_power_discharge": "number.w"}}))
    calls.clear()
    asyncio.run(own.apply(Desired(Mode.DISCHARGE, 2000)))
    assert calls[0] == ("number", "set_value", {"entity_id": "number.w", "value": 2.0})
    # no power given: its most, not the power set last (#1219); less than half a step of its entity is its Hold, where that is the same option (#1220)
    Hass.states = types.SimpleNamespace(get=lambda e: {"number.w": St("0.3", "kW", min=0, max=2.5, step=0.1)}.get(e))
    assert a.fit(Desired(Mode.CHARGE)).power_w == 2500 and a.fit(Desired(Mode.HOLD)).power_w is None
    low = HaEntityAdapter(Hass(), DeviceConfig("w", "W", "custom", Capabilities(5000, 2000, 1000, 10), extra={
        **extra, "mode_map": {**extra["mode_map"], "hold": "Discharge"}}))
    assert low.fit(Desired(Mode.DISCHARGE)).power_w == 1000 and low.fit(Desired(Mode.DISCHARGE, 51)) == Desired(Mode.DISCHARGE, 51)
    assert low.fit(Desired(Mode.DISCHARGE, 50, reserve_soc=20)) == Desired(Mode.HOLD, reserve_soc=20)
    assert low.fit(Desired(Mode.CHARGE, 50)) == Desired(Mode.CHARGE, 50) and a.fit(Desired(Mode.DISCHARGE, 50)).mode is Mode.DISCHARGE
    low.config.extra["strategy"] = "goodwe"                # its power is a percentage: 1 % is 20 W here
    assert low.fit(Desired(Mode.DISCHARGE, 10)).mode is Mode.HOLD and low.fit(Desired(Mode.DISCHARGE, 11)) == Desired(Mode.DISCHARGE, 11)
    assert low.fit(Desired(Mode.DISCHARGE)).power_w == 1000 and low.fit(Desired(Mode.CHARGE)).power_w == 2000
    aim.config.extra["strategy"] = "generic"               # no power entity: left without one
    assert aim.fit(Desired(Mode.CHARGE)).power_w is None
    aim.config.extra["strategy"] = "goodwe"
    assert a.behind(Desired(Mode.CHARGE, 500, 80), 50) is None        # (all it was told reads back: nothing to say again)
    # a power limit set above what the number entity takes: the most it takes is sent, not a value Home Assistant refuses
    Hass.states = types.SimpleNamespace(get=lambda e: {"sensor.p": St("1.5", "kW"), "sensor.soc": St("50", "%"), "select.m": St("Charge"),
                                                       "number.w": St("1.2", "kW", min=0.1, max=1.5)}.get(e))
    calls.clear()
    asyncio.run(a.apply(Desired(Mode.CHARGE, 2000)))
    assert ("number", "set_value", {"entity_id": "number.w", "value": 1.5}) in calls, calls
    calls.clear()
    asyncio.run(a.apply(Desired(Mode.HOLD)))
    assert not [c for c in calls if c[1] == "set_value" and c[2]["value"] > 0], "a Hold's 0 W is never raised to the entity's minimum"
    calls.clear()                                          # (but where Hold is the option of Charge, it would go on at 1.2 kW: the least, #1215)
    runs = HaEntityAdapter(Hass(), DeviceConfig("z", "Z", "custom", Capabilities(5000, 3000, 3000, 10), extra={
        **extra, "mode_map": {**extra["mode_map"], "hold": "Charge"}}))
    asyncio.run(runs.apply(Desired(Mode.HOLD)))
    assert [c[2].get("value") for c in calls] == [0.1, None], calls
    Hass.states = types.SimpleNamespace(get=lambda e: {"sensor.p": St("1.5", "kW"), "sensor.soc": St("50", "%"), "select.m": St("Charge"),
                                                       "number.w": St("1.2", "kW", max=True)}.get(e))
    calls.clear()
    asyncio.run(a.apply(Desired(Mode.CHARGE, 2000)))
    assert ("number", "set_value", {"entity_id": "number.w", "value": 2.0}) in calls, "a max of True is not a max of 1"
    # below the entity's min: Home Assistant refuses it, and the mode change after it would never be sent
    Hass.states = types.SimpleNamespace(get=lambda e: {"sensor.p": St("0", "kW"), "sensor.soc": St("50", "%"), "select.m": St("Discharge"),
                                                       "number.w": St("0.1", "kW", min=0.1, max=1.5),
                                                       "number.r": St("10", "%", min=10, max=90)}.get(e))
    a.ent["reserve_soc"] = "number.r"
    calls.clear()
    asyncio.run(a.apply(Desired(Mode.CHARGE, 40, reserve_soc=5)))
    assert calls == [("number", "set_value", {"entity_id": "number.r", "value": 10.0}),
                     ("number", "set_value", {"entity_id": "number.w", "value": 0.1}),
                     ("select", "select_option", {"entity_id": "select.m", "option": "Charge"})], calls
    calls.clear()
    asyncio.run(a.apply(Desired(Mode.HOLD, 0)))                     # 0 W under Hold: the mode says it, the power is not sent
    assert calls == [("select", "select_option", {"entity_id": "select.m", "option": "Hold"})], calls
    Hass.states = types.SimpleNamespace(get=lambda e: {"number.w": St("0.1", "kW", min=2, max=1)}.get(e))
    calls.clear()
    asyncio.run(a.apply(Desired(Mode.CHARGE, 1500)))                # a min above the max is nonsense: the max still caps it
    assert ("number", "set_value", {"entity_id": "number.w", "value": 1.0}) in calls, calls
    calls.clear()
    asyncio.run(a.apply(Desired(Mode.CHARGE, 300)))                 # ...and the min is not used
    assert ("number", "set_value", {"entity_id": "number.w", "value": 0.3}) in calls, calls
    # what is asked is brought within the entity's range before it is compared with what is read back, and the step a device
    # may round to is allowed for: a power it cannot take is not sent again for ever (#738)
    from hp.core.reconcile import diff
    held = {"number.w": 0.1, "number.r": 10.0}
    Hass.states = types.SimpleNamespace(get=lambda e: {"sensor.p": St("0", "kW"), "sensor.soc": St("50", "%"), "select.m": St("Charge"),
                                                       "number.w": St(str(held["number.w"]), "kW", min=0.1, max=2.4, step=0.2),
                                                       "number.r": St(str(held["number.r"]), "%", min=10, max=90)}.get(e))
    for asked, got in ((3000, 2400), (40, 100), (1500, 1500)):
        want = a.fit(Desired(Mode.CHARGE, asked, reserve_soc=5))
        assert want == Desired(Mode.CHARGE, got, reserve_soc=10), want
        calls.clear()
        asyncio.run(a.apply(want))
        held.update({c[2]["entity_id"]: round(c[2]["value"] / 0.2) * 0.2 if c[2]["entity_id"] == "number.w" else c[2]["value"]
                     for c in calls if c[1] == "set_value"})
        assert diff(want, asyncio.run(a.read())) == [], (asked, held)
    assert a.fit(Desired(Mode.HOLD, 0)) == Desired(Mode.HOLD, 0) and a.fit(Desired(Mode.AUTO)) == Desired(Mode.AUTO)
    a.config.extra["strategy"] = "goodwe"                             # (its power entity is a percentage)
    assert a.fit(Desired(Mode.CHARGE, 3000)).power_w == 3000
    held["number.w"] = 0.05                                           # 50 (%), whatever the entity's own step
    act = asyncio.run(a.read())
    assert (act.set_power_w, act.set_power_step_w) == (1500, 30.0), "GoodWe's own step (1 % in W) is kept"
    a.config.extra["strategy"] = "generic"
    del a.ent["reserve_soc"]


def test_damaged_saved_insights_never_stop_start_up_or_the_daily_figures():
    from hp.core.insights import DailyStats, Health, HealthTrend
    ds = DailyStats({"2026-11-01": {"pv": 5.0}})                 # the other figures missing
    assert ds.self_consumption("2026-11-01") == 100.0
    ds.add("2026-11-01", import_kwh=1.0, cheap=True)
    assert ds.cheap_share("2026-11-01") == 100.0
    h = Health({"weeks": {"2026-W40": {"a": "junk", "b": {"in": 10, "out": 9}}}, "base": [], "base_week": 3})
    assert h.efficiency("b") == [("2026-W40", 90.0)] and h.efficiency("a") == [] and h.base == {} and h.base_week == ""
    Health("junk"); HealthTrend(["junk"])
    t = HealthTrend({"a": {"2026-11-01": {"tmax": "hot", "spread": 1.0}}})
    t.update("2026-11-01", "a", 40.0, ())
    assert t.days["a"]["2026-11-01"]["tmax"] == 40.0


def test_a_cheap_rate_that_starts_where_it_ends_is_refused_and_never_all_day():
    from datetime import time
    import pytest
    from core.rates import RateTable
    from core.settings import SettingsError, clean

    with pytest.raises(SettingsError):
        clean({"offpeak_start": "00:30", "offpeak_end": "0:30"})
    assert clean({"offpeak_start": "00:30", "offpeak_end": "04:30"})["offpeak_end"] == "04:30"
    t = RateTable(peak=30.0, offpeak=8.0, offpeak_start=time(0, 30), offpeak_end=time(0, 30), extra_windows=[(time(13, 0), time(13, 0))])
    assert t.windows == [] and not t.in_cheap_window(time(12, 0)), "a saved or guessed window like that is no window"


def test_a_price_sensors_unit_says_pence_or_main_units():
    from core.rates import per_kwh_scale, unit_kind

    assert [unit_kind(u) for u in ("p/kWh", "c/kWh", "ct / kWh", "GBP/kWh", "€/kWh", "EUR/MWh", "kWh", "", None, "GBP")] == \
        ["pence", "pence", "pence", "main", "main", "main", None, None, None, None]
    assert per_kwh_scale("EUR/MWh") == 0.001 and per_kwh_scale("GBP/kWh") == 1.0 and per_kwh_scale(None) == 1.0


def test_the_spare_solar_load_must_be_a_switch_and_settings_errors_say_what_is_wrong():
    assert clean({"divert_entity": "input_boolean.heater"}) == {"divert_entity": "input_boolean.heater"}
    assert clean({"divert_entity": " "}) == {"divert_entity": ""}
    for bad in ("scene.boost", "button.start"):
        with pytest.raises(SettingsError, match="must be a switch"):          # it could never be switched off again
            clean({"divert_entity": bad})
    with pytest.raises(SettingsError, match="is not a Home Assistant entity"):   # not an entity at all (#331)
        clean({"divert_entity": "light"})
    with pytest.raises(SettingsError, match="peak=... is required"):           # the tariff line's own reason, not "is not valid"
        clean({"compare_tariffs": "Agile: lots"})


def test_a_setting_that_names_an_entity_refuses_text_that_is_not_one():
    """#331: Edge filled a saved username ('raymond') into the grid-event entity and Settings kept it, as a setting that did
    nothing. An entity setting now takes entity ids only (the grid-event one a comma-separated list of them)."""
    with pytest.raises(SettingsError, match="event_entity: 'raymond' is not a Home Assistant entity"):
        clean({"event_entity": "raymond"})
    with pytest.raises(SettingsError, match="'Raymond Stone' is not"):
        clean({"event_entity": "binary_sensor.saving_session, Raymond Stone"})
    for k in ("grid_import_entity", "outage_calendar", "weather_entity", "rates_entity"):
        with pytest.raises(SettingsError, match="is not a Home Assistant entity"):
            clean({k: "hunter2"})
    assert clean({"event_entity": "binary_sensor.saving_session, calendar.octopus"}) == {
        "event_entity": "binary_sensor.saving_session, calendar.octopus"}
    assert clean({"outage_calendar": "calendar.power_cuts", "grid_import_entity": "sensor.grid_power_2"}) == {
        "outage_calendar": "calendar.power_cuts", "grid_import_entity": "sensor.grid_power_2"}
    assert clean({"event_entity": "", "weather_entity": " "}) == {"event_entity": "", "weather_entity": ""}     # cleared: fine


def test_a_register_map_mistake_is_always_named():
    ok = {"soc": {"addr": 1}, "power": {"addr": 2, "type": "i16"}}
    inf = float("inf")
    for bad, part in (({**ok, "soc": {"addrs": 5}}, "register address"), ({**ok, "soc": {"addr": True}}, "register address"),
                      ({**ok, "soc": {"addr": 65535, "type": "u32"}}, "register address"), ({**ok, "soc": {"addr": 1, "type": []}}, "type must"),
                      ({**ok, "soc": {"addr": 1, "fc": inf}}, "fc must"),
                      ({**ok, "setpoint": {"addr": 3}, "mode": {"addr": 4, "control_value": inf, "auto_value": 0}}, "integer control_value")):
        with pytest.raises(MapError, match=part):
            parse_map(bad)
    assert parse_map({**ok, "soc": {"addr": 65534, "type": "u32"}})["soc"]["addrs"] == [65534]
