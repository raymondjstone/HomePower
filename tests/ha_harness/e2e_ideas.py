"""The December 2026 feature set through the real coordinator: the setup check naming settings that do nothing, and the
features that followed it (each section prints one line)."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests"), os.path.dirname(__file__)]

import asyncio
from dataclasses import replace
import conftest  # noqa: F401
import _harness  # noqa: F401
import _home
from homeassistant.core import CoreState


async def idle_check(h):
    """Settings that cannot do anything are listed in the setup check, with the tab to fix them on."""
    hass, mgr, coord = h.hass, h.mgr, h.coord
    await mgr.save_goal({"id": "g", "name": "Morning", "device_ids": ["b"], "target_soc": 90, "by": "07:00"})
    await mgr.save_schedule({"id": "s", "name": "Night", "device_ids": ["b"], "start": "01:00", "end": "02:00", "mode": "charge", "power_w": 1000})
    coord.apply_settings({**coord.config_entry.options, "rates_entity": "sensor.gone", "notify_service": "notify.nowhere"})
    hass.set_state(CoreState.starting)                       # still starting: other integrations' entities may come yet
    chk = {i["key"]: i for i in coord.setup_check()}
    assert "idle_entity:rates_entity" not in chk and "idle_notify" not in chk, chk.keys()
    assert chk["idle_goal:g"]["target"] == "plan" and chk["idle_schedule:s"]["target"] == "schedules", chk
    hass.set_state(CoreState.running)
    chk = {i["key"]: i for i in coord.setup_check()}
    assert not chk["idle_entity:rates_entity"]["ok"] and chk["idle_entity:rates_entity"]["target"] == "settings"
    assert "notify.nowhere" in chk["idle_notify"]["detail"]
    hass.services.async_register("notify", "nowhere", lambda call: None)
    hass.states.async_set("sensor.gone", "0.25")
    chk = {i["key"]: i for i in coord.setup_check()}
    assert "idle_notify" not in chk and "idle_entity:rates_entity" not in chk
    # kept by Home Assistant as unavailable, its integration gone: after a day, or an hour when no integration has claimed it (#1040)
    from datetime import timedelta
    from homeassistant.util import dt as dt_util
    real = dt_util.utcnow
    for attrs, hours, said in (({}, 23, False), ({}, 25, True), ({"restored": True}, 0.5, False), ({"restored": True}, 2, True)):
        hass.states.async_remove("sensor.gone")
        hass.states.async_set("sensor.gone", "unavailable", attrs)
        dt_util.utcnow = lambda h=hours: real() + timedelta(hours=h)
        keys = {i["key"] for i in coord.setup_check()}
        dt_util.utcnow = real
        assert ("idle_dead:rates_entity" in keys) is said and "idle_entity:rates_entity" not in keys, (attrs, hours, keys)
    hass.states.async_set("sensor.gone", "0.25")
    # limits typed far above what the battery says it can do: said, for the one that is (#772)
    drv, caps = coord.adapters[0].driver, coord.adapters[0].config.caps
    key = f"limits:{coord.adapters[0].config.device_id}"
    assert key not in chk
    drv.rated_w = (caps.max_charge_w, caps.max_discharge_w // 2)
    line = next(i for i in coord.setup_check() if i["key"] == key)
    assert not line["ok"] and line["target"] == "inverters" and f"discharging {caps.max_discharge_w} W, but it reports" in line["detail"] \
        and "charging " + str(caps.max_charge_w) + " W, but it reports " + str(caps.max_charge_w) not in line["detail"], line
    drv.rated_w = (None, caps.max_discharge_w)
    assert key not in {i["key"] for i in coord.setup_check()}
    drv.rated_w = None
    was, coord.settings = coord.settings, replace(coord.settings, engine=replace(coord.settings.engine, import_limit_w=500))      # told its watts, it takes what room there is (#1397)
    assert not any(i["key"].startswith("room:") for i in coord.setup_check())
    coord.settings = was
    # added while it was cold: it offers clearly more than the odd figure filled in then (#1064); a round one is the user's own
    cfg, did = coord.adapters[0].config, coord.adapters[0].config.device_id
    act = coord._snap.devices[did].actual
    coord._snap.devices[did].actual = replace(act, avail_charge_w=2500.0, avail_discharge_w=2500.0)
    for typed, extra, said in ((1039, {}, True), (2400, {}, False), (1500, {}, False), (1039, {"house_meter": True}, False),
                               (2391, {}, False), (1039, {"driver": "marstek"}, False)):
        coord.adapters[0].config = replace(cfg, caps=replace(caps, max_charge_w=typed, max_discharge_w=1500), extra={**cfg.extra, **extra})
        line = next((i for i in coord.setup_check() if i["key"] == key), None)
        assert (line is not None) is said, (typed, extra, line)
        assert not said or "charging 1039 W, and it offers 2500 W now" in line["detail"] and "discharging" not in line["detail"], line
    coord.adapters[0].config, coord._snap.devices[did].actual = cfg, act
    coord.apply_settings({**coord.config_entry.options, "rates_entity": "", "notify_service": ""})
    await mgr.delete_goal("g")
    await mgr.delete_schedule("s")
    print("idle     : a goal and schedule for a monitor-only battery, a missing sensor and notify service are named")


async def tariff_guess(h):
    """A week of importing in Octopus Go's hours is recognised; the comparison lines carry your own prices first."""
    coord = h.coord
    for d in range(7):
        coord.usage.days[f"2026-11-{d + 1:02d}"] = {"imp": [1.0 if 1 <= s < 11 else 0.01 for s in range(48)], "exp": [0.0] * 48}
    coord._guess_cache = None
    v = coord.view()
    assert v["tariff_guess"]["name"] == "Octopus Go", v["tariff_guess"]
    assert v["tariff_lines"].splitlines()[0].startswith("Octopus Go;")              # no prices of your own: no "My tariff"
    coord.usage.days.clear()
    assert coord.view()["tariff_guess"]["name"] == "Octopus Go"                    # worked out at most once an hour
    was = dict(coord.config_entry.options)
    coord.apply_settings({**was, "currency": "Kč", "price_peak": 7.5})             # not in pounds: no British tariffs (#1312)
    v = coord.view()
    assert v["tariff_lines"] == "My tariff; peak=7.5" and not v["uk_tariffs"] and not (v["tariff_guess"] or {}).get("name"), v["tariff_lines"]
    coord.apply_settings(was)
    assert coord.view()["uk_tariffs"] is True
    coord.apply_settings({**coord.config_entry.options, "price_peak": 28.0, "price_offpeak": 7.0, "offpeak_start": "00:30", "offpeak_end": "05:30"})
    first = coord.view()["tariff_lines"].splitlines()[0]
    assert first == "My tariff; peak=0.28; cheap=0.07; window=00:30-05:30", first      # pence typed: main units in the lines
    coord.apply_settings({**coord.config_entry.options, "price_peak": None, "price_offpeak": None, "offpeak_start": "", "offpeak_end": ""})
    h.hass.states.async_set("sensor.rate_now", "0.2886")
    coord.apply_settings({**coord.config_entry.options, "rates_entity": "sensor.rate_now"})
    first = coord.view()["tariff_lines"].splitlines()[0]
    assert first == "My tariff; peak=0.2886", first                                 # a plain price-now sensor: a flat tariff
    # its recorded levels known (#339): the cheapest is the cheap rate with its times, the dearer ones the peak
    two = [{"price": 0.1358, "windows": [["23:30", "07:30"]], "hours": 8.0}, {"price": 0.2886, "windows": [["07:30", "23:30"]], "hours": 16.0}]
    coord.tariff_bands = {"levels": two, "varies": False, "entity": "sensor.rate_now"}
    first = coord.view()["tariff_lines"].splitlines()[0]
    assert first == "My tariff; peak=0.2886; cheap=0.1358; window=23:30-07:30", first
    three = [{"price": 0.1, "windows": [["00:00", "06:00"]], "hours": 6.0}, {"price": 0.4, "windows": [["16:00", "19:00"]], "hours": 3.0},
             {"price": 0.25, "windows": [["06:00", "16:00"], ["19:00", "00:00"]], "hours": 15.0}]
    coord.tariff_bands = {"levels": three, "varies": False, "entity": "sensor.rate_now"}
    first = coord.view()["tariff_lines"].splitlines()[0]
    # three levels (#421): the dearest is the peak rate in its own hours, the day rate the standard one
    assert first == "My tariff; peak=0.25; cheap=0.1; window=00:00-06:00; dear=0.4; dear_window=16:00-19:00", first
    coord.apply_settings({**coord.config_entry.options, "rates_entity": "sensor.rate_now", "price_dear": 0.45, "dear_windows": "16:00-20:00"})
    first = coord.view()["tariff_lines"].splitlines()[0]
    assert first == "My tariff; peak=0.25; cheap=0.1; window=00:00-06:00; dear=0.45; dear_window=16:00-20:00", first   # typed in: wins
    coord.apply_settings({**coord.config_entry.options, "rates_entity": "sensor.rate_now", "price_dear": None, "dear_windows": ""})
    coord.tariff_bands = {"levels": [*three[:2], {**three[2], "price": 0.5, "windows": []}], "varies": False, "entity": "sensor.rate_now"}
    first = coord.view()["tariff_lines"].splitlines()[0]
    assert first.startswith("My tariff; peak=") and "dear" not in first, first    # the dearest with no times: weighted in, as before
    coord.tariff_bands = {"levels": [{"price": 0.1, "windows": [], "hours": 0}, {"price": 0.3, "windows": [], "hours": 0}],
                          "varies": False, "entity": "sensor.rate_now"}
    assert coord.view()["tariff_lines"].splitlines()[0] == "My tariff; peak=0.3", coord.view()["tariff_lines"][:60]   # (no times: no cheap rate to price)
    for other in ({"levels": two, "varies": False, "entity": "sensor.another"}, {"levels": [], "varies": True, "entity": "sensor.rate_now"},
                  {"levels": two[:1], "varies": False, "entity": "sensor.rate_now"}):
        coord.tariff_bands = other                 # another sensor's, a market price, or one level: the flat tariff as before
        assert coord.view()["tariff_lines"].splitlines()[0] == "My tariff; peak=0.2886", other
    # ...and planned with, its prices and hours left blank (#612): not the price now alone
    opts = {**coord.config_entry.options, "rates_entity": "sensor.rate_now", "price_peak": None, "price_offpeak": None,
            "offpeak_start": "", "offpeak_end": "", "price_dear": None, "dear_windows": "", "offpeak_auto": False, "rates_unit": "auto"}
    def settings(**kw):          # (apply_settings does not write the options back: each change carries the rest)
        opts.update(kw)
        coord.apply_settings(dict(opts))
    settings()
    coord.tariff_bands = {"levels": two, "varies": False, "entity": "sensor.rate_now"}
    def prices_ok():
        return next(x for x in coord.setup_check() if x["key"] == "prices")["ok"]
    r = coord._rates()
    assert (r.peak, r.offpeak, [(a.strftime("%H:%M"), b.strftime("%H:%M")) for a, b in r.windows]) == (0.2886, 0.1358, [("23:30", "07:30")]), r.windows
    assert prices_ok() and coord.view()["band_prices"]["offpeak"] == 0.1358
    coord.tariff_bands = None                        # nothing recorded yet: the price now alone, and the setup check says so
    assert coord._rates().peak is None and not prices_ok() and coord.view()["band_prices"] is None
    # typed prices and hours win; the bands fill only the blanks
    settings(**{"price_offpeak": 0.09, "offpeak_start": "00:30", "offpeak_end": "04:30"})
    coord.tariff_bands = {"levels": two, "varies": False, "entity": "sensor.rate_now"}      # (settings saved: worked out again)
    r = coord._rates()
    assert (r.peak, r.offpeak, r.offpeak_start.strftime("%H:%M")) == (0.2886, 0.09, "00:30"), (r.peak, r.offpeak)
    # three levels: the dearest in its own hours; a cheap rate in two windows is both
    split = [{"price": 0.1, "windows": [["00:00", "05:00"], ["13:00", "16:00"]], "hours": 8.0}, three[1], three[2]]
    settings(**{"price_offpeak": None, "offpeak_start": "", "offpeak_end": ""})
    coord.tariff_bands = {"levels": split, "varies": False, "entity": "sensor.rate_now"}
    r = coord._rates()
    assert (r.offpeak, r.peak, r.dear, len(r.windows), [(a.strftime("%H:%M"), b.strftime("%H:%M")) for a, b in r.dear_windows]) \
        == (0.1, 0.25, 0.4, 2, [("16:00", "19:00")]), (r.offpeak, r.peak, r.dear, r.windows)
    settings(**{"offpeak_extra": "02:00-03:00"})     # cheap hours typed: kept as they are
    coord.tariff_bands = {"levels": split, "varies": False, "entity": "sensor.rate_now"}
    assert len(coord._rates().windows) == 1
    settings(**{"offpeak_extra": ""})
    # a sensor in pence: the bands (main units) are put back in pence, as the price now is
    h.hass.states.async_set("sensor.rate_now", "28.86", {"unit_of_measurement": "p/kWh"})
    coord.tariff_bands = {"levels": two, "varies": False, "entity": "sensor.rate_now"}
    r = coord._rates()
    assert (round(r.peak, 2), round(r.offpeak, 2)) == (28.86, 13.58), (r.peak, r.offpeak)
    h.hass.states.async_set("sensor.rate_now", "28.86", {})      # no unit: 5 or more is pence
    assert round(coord._rates().offpeak, 2) == 13.58
    settings(**{"rates_unit": "main"})      # the unit chosen in Settings wins
    coord.tariff_bands = {"levels": two, "varies": False, "entity": "sensor.rate_now"}
    assert coord._rates().offpeak == 0.1358
    settings(**{"rates_unit": "auto"})
    h.hass.states.async_set("sensor.rate_now", "0.2886")
    coord.tariff_bands = None
    import datetime as dtm
    from homeassistant.util import dt as dt_util
    t0 = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    h.hass.states.async_set("sensor.rate_now", "0.2", {"rates": [{"start": (t0 + dtm.timedelta(minutes=30 * i)).isoformat(),
                                                                "end": (t0 + dtm.timedelta(minutes=30 * i + 30)).isoformat(), "value": 0.1 + i / 100}
                                                               for i in range(6)]})
    coord.apply_settings({**coord.config_entry.options, "rates_entity": "sensor.rate_now"})
    assert not coord.view()["tariff_lines"].startswith("My tariff"), coord.view()["tariff_lines"][:60]   # Agile-like: no flat line
    coord.apply_settings({**coord.config_entry.options, "rates_entity": ""})
    print("tariff   : a week of importing in Octopus Go's hours is recognised; comparison lines start with your own prices")
    await anker_rates(h)


async def anker_rates(h):
    """The X1's rate plan in the Anker app fills prices still blank, with Settings > Anker app's switch on (#636)."""
    from types import SimpleNamespace

    from custom_components.homepower.core import anker_app as aapp
    coord = h.coord
    rows = [{"start_time_period": a, "end_time_period": b, "peak_type": t, "day_type": d, "buy": p}
            for d in (1, 2) for a, b, t, p in (("00:00", "07:00", 1, 0.15), ("07:00", "24:00", 4, 0.28))]
    plan = {"peak_sessions": [{"start_time": "2026-01-01 00:00:00", "end_time": "2026-12-01 00:00:00", "peak_valley_prices": rows}]}
    real = coord.manager.anker
    coord.manager.anker = SimpleNamespace(sites=[aapp.Site("e", "Solarbank", [("AE103", "S1")]), aapp.Site("x", "X1", [("A5102", "S2")], rate_plan=plan)])
    opts = {**coord.config_entry.options, "rates_entity": "", "price_peak": None, "price_offpeak": None, "offpeak_start": "", "offpeak_end": "",
            "price_dear": None, "dear_windows": "", "offpeak_extra": "", "offpeak_auto": False, "rates_unit": "auto"}
    coord.apply_settings(dict(opts))
    coord.tariff_bands = None
    assert coord._base_rates() is None                              # off (the default): nothing from the app
    coord.apply_settings({**opts, "anker_rate_prices": True})
    r = coord._base_rates()
    assert (r.peak, r.offpeak, [(a.strftime("%H:%M"), b.strftime("%H:%M")) for a, b in r.windows]) == (0.28, 0.15, [("00:00", "07:00")]), r
    coord.apply_settings({**opts, "anker_rate_prices": True, "price_offpeak": 0.09})
    assert (coord._base_rates().offpeak, coord._base_rates().peak) == (0.09, 0.28)          # typed in: wins
    coord.apply_settings({**opts, "anker_rate_prices": True, "rates_entity": "sensor.rate_now"})
    h.hass.states.async_set("sensor.rate_now", "28.86", {"unit_of_measurement": "p/kWh"})
    assert round(coord._base_rates().offpeak, 2) == 15.0            # a price sensor in pence: in pence
    coord.manager.anker = SimpleNamespace(sites=[aapp.Site("e", "Solarbank", [("AE103", "S1")])])
    coord.apply_settings({**opts, "anker_rate_prices": True})
    assert coord._base_rates() is None and coord.anker_tariff() is None       # no rate plan in the account
    coord.manager.anker = None
    assert coord.anker_tariff() is None                             # no Anker login
    coord.manager.anker = real
    coord.apply_settings({**coord.config_entry.options, "rates_entity": ""})
    print("anker    : the X1's rate plan in the Anker app fills blank prices, with its switch on")


async def shadow(h):
    """A monitor-only battery: what control would have done is worked out with the guards included, and costed."""
    import datetime as dtm
    from homeassistant.util import dt as dt_util
    from custom_components.homepower.core import engine
    from custom_components.homepower.core.models import Actual, Desired, Mode

    hass, mgr, coord = h.hass, h.mgr, h.coord
    coord.apply_settings({**coord.config_entry.options, "price_peak": 30.0, "export_price": 15.0})
    t = dt_util.now()
    hm = lambda d: d.strftime("%H:%M")
    await mgr.save_schedule({"id": "sb", "name": "B now", "device_ids": ["b"], "start": hm(t - dtm.timedelta(hours=1)),
                             "end": hm(t + dtm.timedelta(hours=1)), "mode": "charge", "power_w": 1000})
    await coord.async_refresh()
    assert coord.shadow_wants["b"].mode is Mode.CHARGE and "a" not in coord.shadow_wants, coord.shadow_wants
    # each branch of the recording, straight: charge, a full battery, hold, discharge, its own control, offline
    now = dt_util.now()
    day = now.strftime("%Y-%m-%d")
    coord.shadow = type(coord.shadow)()
    on = Actual(online=True, soc=50.0, power_w=0.0, mode=Mode.AUTO)
    for i, want in enumerate([Desired(Mode.CHARGE, 1000), Desired(Mode.CHARGE, None, target_soc=40), Desired(Mode.HOLD),
                              Desired(Mode.DISCHARGE, None), None, Desired(Mode.CHARGE, 1000)]):
        coord.shadow_wants = {"b": want} if want else {}
        acts = {"a": on, "b": on if i < 5 else Actual(online=False)}
        coord._record_shadow(now, 1000.0 + i * 10, acts, coord._rates(), 300.0)
    v = coord.shadow.view("b", now)
    assert v is not None and v["days"][0][0] == day and coord.shadow.days[day]["b"]["e"] > 0 and "a" not in coord.shadow.days[day], v
    assert coord.view()["shadow"]["b"]["hours"] >= 0
    # a battery Held through its reserve (EcoFlow over the cloud) still charges from its own panels: no difference counted
    from dataclasses import replace as _rep
    bat = next(x for x in coord.adapters if x.config.device_id == "b")
    real_caps, bat.config.caps = bat.config.caps, _rep(bat.config.caps, power_control=False)
    coord.shadow = type(coord.shadow)()
    coord.shadow_wants = {"b": Desired(Mode.HOLD)}
    for i in range(3):
        coord._record_shadow(now, 2000.0 + i * 10, {"b": Actual(online=True, soc=50.0, power_w=300.0)}, coord._rates(), -300.0)
    assert coord.shadow.days[day]["b"]["e"] == 0, coord.shadow.days
    bat.config.caps = real_caps
    # told 0 W it does nothing: not its full power (#1135)
    for zero in (Desired(Mode.CHARGE, 0), Desired(Mode.DISCHARGE, 0)):
        coord.shadow = type(coord.shadow)()
        coord.shadow_wants = {"b": zero}
        for i in range(3):
            coord._record_shadow(now, 2300.0 + i * 10, {"b": Actual(online=True, soc=50.0, power_w=0.0)}, coord._rates(), 300.0)
        assert coord.shadow.days[day]["b"]["e"] == 0, (zero, coord.shadow.days)
    # ... and charging at its own charge limit (#1059)
    full = {}
    for limits in (None, (51, 10, None, False)):
        coord.shadow = type(coord.shadow)()
        coord.shadow_wants = {"b": Desired(Mode.CHARGE, 60000)}
        for i in range(12):
            coord._record_shadow(now, 2500.0 + i * 60, {"b": Actual(online=True, soc=50.0, power_w=0.0, limits=limits)}, coord._rates(), 300.0)
        full[limits is None] = coord.shadow.offset["b"]
    assert 0 < full[False] <= bat.config.caps.capacity_wh / 1e5 + 1e-9 < full[True], full
    # discharging stops at the battery's own backup reserve, not only at the minimum in HomePower (#790)
    real_kept, sums = mgr.kept_back, []
    for kept in (0, 50):
        mgr.kept_back = lambda did, k=kept: k
        coord.shadow = type(coord.shadow)()
        coord.shadow_wants = {"b": Desired(Mode.DISCHARGE, 1000)}
        for i in range(3):
            coord._record_shadow(now, 3000.0 + i * 10, {"b": Actual(online=True, soc=50.0, power_w=0.0)}, coord._rates(), 1000.0)
        sums.append(abs(coord.shadow.days[day]["b"]["e"]))
    assert sums[0] > 0 and sums[1] == 0, sums
    mgr.kept_back = real_kept
    # once control is allowed, its would-be figures are no longer shown
    await mgr.save_device({**mgr.devices["b"], "control_enabled": True})
    assert "b" not in coord.view()["shadow"]
    await mgr.save_device({**mgr.devices["b"], "control_enabled": False})
    # the shadow run failing costs nothing but the estimate
    real = engine.compute
    engine.compute = lambda w: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        assert coord._shadow_compute(coord_world(coord)) == {}
    finally:
        engine.compute = real
    # saved with the rest, and forgotten with the battery
    assert "shadow" in (await _saved(mgr))
    await mgr.delete_schedule("sb")
    coord.apply_settings({**coord.config_entry.options, "price_peak": None, "export_price": None})
    print("shadow   : a monitor-only battery's would-be instructions are recorded and costed; a failing run is only logged")


async def trial(h):
    """Guided first control on the real coordinator: started from monitor-only, stepped, passed; failed and handed back;
    stopped either way; refused when it cannot run."""
    import datetime as dtm
    from homeassistant.util import dt as dt_util
    from custom_components.homepower.core.models import Actual, Mode

    mgr, coord = h.mgr, h.coord
    notes = []

    async def note(key, msg, raised):
        notes.append(msg)
    real_notify, coord._notify = coord._notify, note
    await mgr.save_device({**mgr.devices["b"], "control_enabled": False})
    await coord.async_refresh()
    for bad, days, why in (("zz", 7, "unknown"), ("b", 0, "1 to 14"), ("b", 15, "1 to 14")):
        try:
            await coord.start_trial(bad, days)
            raise AssertionError("accepted")
        except ValueError as err:
            assert why in str(err), err
    shown = coord.shown_actual                                   # no power reading: nothing to judge it by, so no trial (#937)
    coord.shown_actual = lambda did: Actual(online=True, soc=50, power_w=None)
    try:
        await coord.start_trial("b", 1)
        raise AssertionError("a trial with no power reading")
    except ValueError as err:
        assert "no power reading" in str(err) and not mgr.devices["b"]["control_enabled"], err
    coord.shown_actual = lambda did: Actual(online=True, soc=80, power_w=0.0, limits=(80, 10, None, False))
    assert (await coord.start_trial("b", 1))["mode"] == "discharge", "at its own charge limit: full (#1054)"
    await coord.stop_trial("b", False)
    coord.shown_actual = shown
    v = await coord.start_trial("b", 1)
    assert v["stage"] == "hold" and mgr.devices["b"]["control_enabled"] and "b" in mgr.confirmed
    assert coord.overrides["b"][0].mode is Mode.HOLD
    was, coord.trials = coord.trials, {}
    try:
        with mgr._leaving("b"):
            await coord.start_trial("b", 1)
        raise AssertionError("started while it is handed back")
    except ValueError as err:
        assert "still being handed back" in str(err) and not coord.trials, err
    coord.trials = was
    try:
        await coord.start_trial("b", 1)
        raise AssertionError("two at once")
    except ValueError as err:
        assert "already running" in str(err)
    t = coord.trials["b"]
    coord.overrides.pop("b")                                       # lost (a restart after it ran out): told again
    await coord._watch_trials(dtm.datetime.fromisoformat(t.stage_started) + dtm.timedelta(minutes=1), {"b": Actual(online=True, soc=50.0, power_w=0.0)})
    assert coord.overrides["b"][0].mode is Mode.HOLD
    t0 = dtm.datetime.fromisoformat(t.stage_started)
    on = lambda p: {"b": Actual(online=True, soc=50.0, power_w=p)}
    for m in range(1, 62):                                       # an hour holding
        await coord._watch_trials(t0 + dtm.timedelta(minutes=m), on(0.0))
    assert t.stage == "charge" and coord.overrides["b"][0].mode is Mode.CHARGE
    t1 = dtm.datetime.fromisoformat(t.stage_started)
    for m in range(1, 62):                                       # an hour charging as asked
        await coord._watch_trials(t1 + dtm.timedelta(minutes=m), on(t.power_w))
    assert t.stage == "watch" and "b" not in coord.overrides
    assert coord.view()["trials"]["b"]["stage"] == "watch"
    t2 = dtm.datetime.fromisoformat(t.stage_started)
    for m in range(10, 24 * 60 + 11, 10):
        await coord._watch_trials(t2 + dtm.timedelta(minutes=m), on(0.0))
    assert t.stage == "passed" and mgr.devices["b"]["control_enabled"] and "passed its trial" in notes[-1]
    # paused: nothing is judged
    t2 = await coord.start_trial("b", 1)
    mgr.paused = True
    await coord._watch_trials(dt_util.now() + dtm.timedelta(hours=2), on(-900.0))
    assert coord.trials["b"].stage == "hold" and coord.trials["b"].n == 0      # paused: the step starts again
    mgr.paused = False
    # a step not followed: handed back, monitor-only again, told why
    start = dtm.datetime.fromisoformat(coord.trials["b"].stage_started)
    for m in range(1, 62):
        await coord._watch_trials(start + dtm.timedelta(minutes=m), on(-900.0))
    assert coord.trials["b"].stage == "failed" and not mgr.devices["b"]["control_enabled"] and "handed back" in notes[-1]
    assert t2["stage"] == "hold"
    # ... and when that hand-back's save fails, it is still told, and handed back at a later cycle (#333)
    from custom_components.homepower.core.serde import ValidationError as _VE
    await coord.start_trial("b", 1)
    keep_save = mgr.save_device

    async def busy(raw, new=False):
        raise _VE("storage busy")
    mgr.save_device = busy
    start = dtm.datetime.fromisoformat(coord.trials["b"].stage_started)
    for m in range(1, 62):
        await coord._watch_trials(start + dtm.timedelta(minutes=m), on(-900.0))
    assert coord.trials["b"].stage == "failed" and coord.trials["b"].hand_back and mgr.devices["b"]["control_enabled"]
    assert "handed back" in notes[-1]
    mgr.save_device = keep_save
    await coord._watch_trials(start + dtm.timedelta(minutes=63), on(0.0))
    assert not coord.trials["b"].hand_back and not mgr.devices["b"]["control_enabled"]
    # an order given by hand, a control test or a power cut in a guided step: not judged, and it starts again afterwards (#1231)
    from custom_components.homepower.core.models import Desired
    await coord.start_trial("b", 1)
    t, mine = coord.trials["b"], Desired(Mode.DISCHARGE, 900)
    start = dtm.datetime.fromisoformat(t.stage_started)
    down = {"b": Actual(online=True, soc=50.0, power_w=-900.0, off_grid=True, protected=True)}
    for m in range(1, 200):
        if m == 10:
            coord.set_override(["b"], mine, 120)
        if m == 70:
            mgr.paused = True                                    # (paused: the order given by hand is left alone too)
        if m == 75:
            mgr.paused = False
            assert coord.overrides["b"][0] == mine
        if m == 80:
            coord.clear_override(["b"])
            coord.testing.add("b")
        if m == 100:
            coord.testing.discard("b")
        await coord._watch_trials(start + dtm.timedelta(minutes=m), down if m >= 120 else on(-900.0 if 10 <= m < 100 else 0.0))
        assert t.stage == "hold" and (m != 101 or coord.overrides["b"][0] == Desired(Mode.HOLD) and t.n == 0), (m, t)
    assert t.ok == t.n == 0 and mgr.devices["b"]["control_enabled"]
    coord.set_override(["b"], mine, 30)
    await coord.stop_trial("b", keep=True)                       # control kept: so is the order given by hand
    assert t.stage == "stopped" and coord.overrides.pop("b")[0] == mine
    await mgr.save_device({**mgr.devices["b"], "control_enabled": False})
    # control switched off by hand during a trial: it simply ends
    await coord.start_trial("b", 1)
    await mgr.save_device({**mgr.devices["b"], "control_enabled": False})
    await coord._watch_trials(dt_util.now(), on(0.0))
    assert coord.trials["b"].stage == "stopped" and coord.trials["b"].reason == "control was switched off" and "b" not in coord.overrides
    # stopped: keep control, or hand back
    await coord.start_trial("b", 1)
    await coord.stop_trial("b", keep=True)
    assert coord.trials["b"].stage == "stopped" and mgr.devices["b"]["control_enabled"] and "b" not in coord.overrides
    await mgr.save_device({**mgr.devices["b"], "control_enabled": False})
    await coord.start_trial("b", 1)
    await coord.stop_trial("b", keep=False)
    assert not mgr.devices["b"]["control_enabled"]
    try:
        await coord.stop_trial("b", keep=False)
        raise AssertionError("stopped twice")
    except ValueError as err:
        assert "no trial" in str(err)
    from custom_components.homepower.core.serde import ValidationError
    real_save = mgr.save_device
    # a hand-back whose save fails is kept as still to do and tried again each cycle (#333), not left with control on
    await coord.start_trial("b", 1)

    async def fail(raw, new=False):
        raise ValidationError("storage busy")
    mgr.save_device = fail
    try:
        await coord.stop_trial("b", keep=False)
        raise AssertionError("hand-back did not fail")
    except ValidationError:
        pass
    t3 = coord.trials["b"]
    assert t3.stage == "stopped" and t3.hand_back and mgr.devices["b"]["control_enabled"] and t3.dump()["hand_back"]
    await coord._watch_trials(dt_util.now(), on(0.0))                     # still failing: still to do
    assert t3.hand_back and mgr.devices["b"]["control_enabled"]
    mgr.save_device = real_save
    with mgr._leaving("b"):                                               # one still going on is not a failed one (#1082)
        await coord._watch_trials(dt_util.now(), on(0.0))
    assert t3.hand_back and mgr.devices["b"]["control_enabled"]
    await coord._watch_trials(dt_util.now(), on(0.0))
    assert not t3.hand_back and not mgr.devices["b"]["control_enabled"]
    # switching control on refused: no trial is left behind

    async def refuse(raw, new=False):
        raise ValidationError("refused")
    mgr.save_device = refuse
    try:
        await coord.start_trial("b", 1)
        raise AssertionError("accepted")
    except ValidationError:
        pass
    finally:
        mgr.save_device = real_save
    assert coord.trials["b"].stage == "stopped", coord.trials["b"]          # (still the last one: no new trial)
    # a removed battery's trial is ignored, then forgotten; safe mode, a read-only battery and no readings are refused
    coord.trials["gone"] = coord.trials["b"]
    await coord._watch_trials(dt_util.now(), {})
    assert "gone" not in coord.view()["trials"]
    coord.trials.pop("gone")
    mgr.safe = True
    try:
        await coord.start_trial("b", 1)
        raise AssertionError("safe mode")
    except ValueError as err:
        assert "Safe mode" in str(err)
    mgr.safe = False
    real_shown = coord.shown_actual
    coord.shown_actual = lambda did: Actual(online=False)
    try:
        await coord.start_trial("b", 1)
        raise AssertionError("offline")
    except ValueError as err:
        assert "not reporting" in str(err)
    coord.shown_actual = real_shown
    a = next(x for x in coord.adapters if x.config.device_id == "b")
    from dataclasses import replace
    real_caps, a.config.caps = a.config.caps, replace(a.config.caps, supported_modes=frozenset({Mode.AUTO}))
    try:
        await coord.start_trial("b", 1)
        raise AssertionError("read only")
    except ValueError as err:
        assert "read only" in str(err)
    a.config.caps = real_caps
    coord._notify = real_notify
    print("trial    : a guided trial steps through Hold and Charge to watched control; one not followed is handed back")


def coord_world(coord):
    """A World with one controllable and one monitor-only battery, enough for the shadow run."""
    from homeassistant.util import dt as dt_util
    from custom_components.homepower.core.engine import DevIn, World
    from custom_components.homepower.core.models import Actual
    devs = [DevIn(a.config, Actual(online=True, soc=50.0), controllable=a.config.device_id == "a") for a in coord.adapters]
    return World(now=dt_util.now(), devices=devs)


async def _saved(mgr):
    seen = {}

    async def grab(data):
        seen.update(data)
    real, mgr._store.async_save = mgr._store.async_save, grab
    try:
        await mgr.save_runtime()
    finally:
        mgr._store.async_save = real
    return seen


async def setup_dismiss(h):
    """A setup-check item the user does not want: dismissed from Overview (still listed, marked), kept, backed up, shown
    again; a removed battery's dismissed items go with it (#243)."""
    mgr, coord = h.mgr, h.coord
    chk = {i["key"]: i for i in coord.setup_check()}
    assert chk["control:b"]["ok"] is False and chk["control:b"]["dismissed"] is False
    await mgr.dismiss_setup("control:b")
    await mgr.dismiss_setup("control:b")                                           # (again: no harm)
    chk = {i["key"]: i for i in coord.setup_check()}
    assert chk["control:b"]["dismissed"] is True and chk["prices"]["dismissed"] is False
    assert (await _saved(mgr))["setup_dismissed"] == ["control:b"]
    assert mgr.export_all({})["setup_dismissed"] == ["control:b"]
    await mgr.dismiss_setup("prices", False)                                       # (not dismissed: nothing to do)
    try:
        await mgr.dismiss_setup("x" * 201)
        raise AssertionError("too long")
    except Exception as err:  # noqa: BLE001
        assert "unknown setup item" in str(err)
    await mgr.dismiss_setup("control:b", False)
    assert not mgr.setup_dismissed
    exp = mgr.export_all({})
    await mgr.import_all({**exp, "setup_dismissed": ["control:b", "", 5, "y" * 300]}, None)
    assert mgr.setup_dismissed == {"control:b"}                                     # (restored; junk left out)
    real = mgr._import_rows
    async def broken(data, entry):
        mgr.setup_dismissed.add("tariff")
        raise RuntimeError("boom")
    mgr._import_rows = broken
    try:
        await mgr.import_all(exp, None)
    except Exception:  # noqa: BLE001
        pass
    mgr._import_rows = real
    assert mgr.setup_dismissed == {"control:b"}                                     # (a failed restore changes nothing)
    stored = await _saved(mgr)
    mgr.setup_dismissed = set()
    real_load = mgr._store.async_load
    async def load():
        return {**stored, "setup_dismissed": ["control:b", 7, ""]}
    mgr._store.async_load = load
    try:
        await mgr.async_load()
    finally:
        mgr._store.async_load = real_load
    assert mgr.setup_dismissed == {"control:b"}                                     # (kept over a restart)
    print("dismiss  : a setup item off Overview: marked, kept, backed up, restored, shown again")


async def planning_extras(h):
    """Goal ranges, the monthly report, firmware changes, the timeline, EV protection, wear weights and the card's fields."""
    import datetime as dtm
    from homeassistant.util import dt as dt_util
    from custom_components.homepower.core.models import Actual
    from custom_components.homepower.core.planner import Alloc
    from dataclasses import replace as dtm_replace

    hass, mgr, coord = h.hass, h.mgr, h.coord
    notes = []

    async def note(key, msg, raised):
        notes.append((key, msg))
    real_notify, coord._notify = coord._notify, note
    now = dt_util.now()
    # ---- goal range: still learning, then a range from recorded charging
    await mgr.save_goal({"id": "G", "device_ids": ["a"], "target_soc": 90, "by": (now + dtm.timedelta(hours=3)).strftime("%H:%M")})
    await mgr.save_goal({"id": "Off", "device_ids": ["a"], "target_soc": 90, "by": "07:00", "enabled": False})
    acts = {"a": Actual(online=True, soc=50.0), "b": Actual(online=False)}
    r = coord._goal_ranges(now, acts)
    assert r == {"G": None}, r
    day = now.strftime("%Y-%m-%d")
    coord.plan_log.days[day] = {"a": {"ps": [2000.0] * 48, "pn": [1] * 48, "as": [1800.0] * 48, "an": [1] * 48}}
    coord.last_result.allocs = [Alloc("a", now, now + dtm.timedelta(hours=1), 2000, 0.1, "G"),
                                Alloc("a", now, now + dtm.timedelta(hours=1), 3000, 0.1, "Other"),     # another goal's: not G's (#313)
                                Alloc("a", now + dtm.timedelta(hours=9), now + dtm.timedelta(hours=10), 2000, 0.1, "G")]
    r = coord._goal_ranges(now, acts)["G"]
    assert r["mid"] == 68 and r["slots"] == 48 and r["short"], r                    # 10 kWh battery, 2 kWh planned, 92% of it kept (#877); hours left to make up for the 90% (#1333)
    # ... unless the limits leave no room for it: by the goal's own, the total charge limit, the import limit less the house's use
    for key, cfg in (("max_power_w", None), ("total_charge_limit_w", {"total_charge_limit_w": 667, "import_limit_w": 0}), ("import_limit_w", {"import_limit_w": 1067})):
        goal = coord.goals[0]
        if cfg is None:
            coord.goals[0] = dtm_replace(goal, max_power_w=667)
        else:
            coord.apply_settings(cfg)
        real_use, coord._usage_wh = coord._usage_wh, (lambda start, hours: 400.0 * hours) if key == "import_limit_w" else coord._usage_wh
        r = coord._goal_ranges(now, acts)["G"]
        assert 66 <= r["mid"] <= 67, (key, r)
        coord.goals[0], coord._usage_wh = goal, real_use
        coord.apply_settings({})
    assert coord._goal_ranges(now, {"a": Actual(online=False)})["G"] is None        # nothing online: nothing to say
    extra = next(x for x in coord.adapters if x.config.device_id == "a").config.extra
    was, extra["control_enabled"] = extra.get("control_enabled", True), False
    assert coord._goal_ranges(now, acts) == {}, "monitor-only: it is sent nothing (#1243)"
    extra["control_enabled"] = was
    await mgr.delete_goal("G")
    await mgr.delete_goal("Off")
    coord.plan_log.days.pop(day)
    # ---- monthly report: in the view, and sent on the 1st (once)
    coord.ledger.days["2026-11-05"] = {"charged": 4.0, "discharged": 3.0, "cost": 0.2, "value": 0.9}
    coord.daily.days["2026-11-05"] = {"pv": 1.0, "export": 0.0, "import": 2.0, "import_cheap": 1.0, "import_known": 2.0}
    months = coord.view()["monthly"]
    assert any(m["month"] == "2026-11" and m["saved"] == 0.7 for m in months), months
    coord.apply_settings({**coord.config_entry.options, "monthly_report": True, "daily_summary_time": "08:00"})
    first = dtm.datetime(2026, 12, 1, 9, 0, tzinfo=now.tzinfo)
    await coord._check_events(first, 0, {}, None)
    assert any(k == "event_monthly" and m.startswith("November 2026: ") for k, m in notes), notes
    n = len(notes)
    await coord._check_events(first + dtm.timedelta(minutes=5), 0, {}, None)
    assert len(notes) == n                                                          # once
    coord.apply_settings({**coord.config_entry.options, "monthly_report": True, "weekly_digest": True, "daily_summary_time": "08:00"})
    coord._event_state.update(week_sent="2026-W53", month_sent="2026-12")           # off on Friday 1 and Monday 4 January
    await coord._check_events(dtm.datetime(2027, 1, 6, 7, 0, tzinfo=now.tzinfo), 0, {}, None)
    assert not [k for k, _m in notes[n:] if k in ("event_monthly", "event_digest")]
    for minute in (0, 5):
        await coord._check_events(dtm.datetime(2027, 1, 6, 8, minute, tzinfo=now.tzinfo), 0, {}, None)
    assert sorted(k for k, _m in notes[n:] if k in ("event_monthly", "event_digest")) == ["event_digest", "event_monthly"], notes[n:]
    assert coord._monthly_text(dtm.datetime(2026, 3, 1, tzinfo=now.tzinfo)) == "Nothing was recorded in February 2026."
    coord.apply_settings({**coord.config_entry.options, "monthly_report": False, "daily_summary_time": ""})
    # ---- firmware: the first version is remembered, a new one is told with what to check
    await coord._watch_firmware(now, {"a": Actual(online=True, firmware="1.0"), "b": Actual(online=False)})
    await coord._watch_firmware(now, {"a": Actual(online=True, firmware="1.1")})
    assert any(k == "firmware:a" and "1.0 → 1.1" in m and "registers" in m for k, m in notes), notes
    # ---- the battery's details: its timeline and firmware changes
    coord.why.append({"t": now.isoformat(timespec="seconds"), "did": "a", "mode": "hold", "power_w": None, "reason": "test", "inputs": {}})
    det = await mgr.device_details("a")
    assert det["firmware"] == [[day, "1.0", "1.1"]] and any(e["text"] == "hold: test" for e in det["timeline"]), det["timeline"][:3]
    # ---- EV protection: a found charger blocks discharging while it draws, only when switched on
    hass.states.async_set("sensor.zappi_power", "7.2", {"unit_of_measurement": "kW", "device_class": "power"})
    coord._big_cache = None
    assert coord._load_blocks() == set()
    assert {i["key"] for i in coord.setup_check()} >= {"big_loads"}
    coord.apply_settings({**coord.config_entry.options, "ev_protect": True})
    coord._big_cache = None
    assert coord._load_blocks() == {"discharge"} and "big_loads" not in {i["key"] for i in coord.setup_check()}
    assert coord.view()["big_loads"] == ["sensor.zappi_power"]
    coord.apply_settings({**coord.config_entry.options, "ev_protect": False})
    hass.states.async_remove("sensor.zappi_power")
    coord._big_cache = None
    # ---- wear weights: one figure each from the battery's own counter or HomePower's, and safe when it fails
    coord.meter.totals["bat:a_out"], coord.meter.totals["bat:b_out"] = 50.0, 50.0
    w = coord._wear_weights({"a": Actual(online=True, own_kwh=(9000.0, 8000.0)), "b": Actual(online=True)})
    assert w["a"] == w["b"] == 1.0, w                         # b has no counter of its own: HomePower's for both, the same
    w = coord._wear_weights({"a": Actual(online=True, own_kwh=(9000.0, 8000.0)), "b": Actual(online=True, own_kwh=(100.0, 90.0))})
    assert w["a"] < 1 < w["b"], w                             # both have their own: those
    real_health, coord.health = coord.health, None
    assert coord._wear_weights({}) == {}
    coord.health = real_health
    # ---- the card's fields for one battery
    from custom_components.homepower.sensor import HomeBattery
    one = HomeBattery._battery(next(a for a in coord.adapters if a.config.device_id == "b").config, {"soc": 40, "mode": "hold", "reason": "x"})
    assert one["id"] == "b" and one["monitor_only"] and one["mode"] == "hold" and one["capacity_kwh"] == 10.0, one
    coord._notify = real_notify
    print("planning : goal ranges, the monthly report, firmware changes, the timeline, EV protection and wear weights")


async def appliances(h):
    """An appliance run: planned at the cheapest time, switched on and off, cancelled; refused when it cannot work."""
    import datetime as dtm
    from homeassistant.util import dt as dt_util

    hass, mgr, coord = h.hass, h.mgr, h.coord
    calls = []
    hass.services.async_register("homeassistant", "turn_on", lambda call: calls.append(("on", call.data["entity_id"])))
    hass.services.async_register("homeassistant", "turn_off", lambda call: calls.append(("off", call.data["entity_id"])))
    hass.states.async_set("switch.dishwasher", "off", {"friendly_name": "Dishwasher"})
    now = dt_util.now()
    coord.apply_settings({**coord.config_entry.options, "price_peak": 30.0, "price_offpeak": 8.0,
                          "offpeak_start": (now + dtm.timedelta(hours=2)).strftime("%H:%M"), "offpeak_end": (now + dtm.timedelta(hours=5)).strftime("%H:%M")})
    v = await coord.plan_appliance("switch.dishwasher", 60, (now + dtm.timedelta(hours=8)).strftime("%H:%M"))
    assert v["name"] == "Dishwasher" and v["price"] == 0.08 and v["state"] == "waiting", v
    start = dtm.datetime.fromisoformat(v["start"])
    assert start >= now + dtm.timedelta(hours=1, minutes=29), (start, now)
    for bad, mins, by, why in (("light.x", 60, "07:00", "not a switch"), ("switch.dishwasher", 5, "07:00", "15 minutes"),
                               ("switch.dishwasher", 60, "nope", "not a time")):
        try:
            await coord.plan_appliance(bad, mins, by)
            raise AssertionError("accepted")
        except ValueError as err:
            assert why in str(err), err
    await coord._run_appliances(now)
    assert calls == []
    await coord._run_appliances(start)
    assert calls == [("on", "switch.dishwasher")] and coord.appliances[v["id"]].state == "running"
    await coord._run_appliances(start + dtm.timedelta(minutes=61))
    assert calls[-1] == ("off", "switch.dishwasher") and coord.appliances[v["id"]].state == "done"
    # only a price-now sensor, but the cheap hours are known: the run goes in them
    hass.states.async_set("sensor.rate_now2", "0.28")
    cs = (now + dtm.timedelta(hours=4)).replace(minute=0)
    coord.apply_settings({**coord.config_entry.options, "price_peak": None, "price_offpeak": None, "rates_entity": "sensor.rate_now2",
                          "offpeak_start": cs.strftime("%H:%M"), "offpeak_end": (cs + dtm.timedelta(hours=3)).strftime("%H:%M")})
    v7 = await coord.plan_appliance("switch.dishwasher", 60, (now + dtm.timedelta(hours=9)).strftime("%H:%M"))
    assert v7["price"] is None and "cheap-rate hours" in v7["note"], v7
    assert dtm.datetime.fromisoformat(v7["start"]).astimezone(cs.tzinfo).strftime("%H:%M") == cs.strftime("%H:%M"), (v7["start"], cs)
    await coord.cancel_appliance(v7["id"])
    coord.apply_settings({**coord.config_entry.options, "price_peak": 30.0, "price_offpeak": 8.0, "rates_entity": "",
                          "offpeak_start": (now + dtm.timedelta(hours=2)).strftime("%H:%M"), "offpeak_end": (now + dtm.timedelta(hours=5)).strftime("%H:%M")})
    # tomorrow's prices published after it was asked for: a waiting run moves to a cheaper time, never to a dearer one (#816)
    from custom_components.homepower.core.rates import RateTable, Slot
    lo = now.replace(minute=now.minute // 30 * 30, second=0, microsecond=0)

    def table(*prices):
        t = RateTable([Slot(lo + dtm.timedelta(minutes=30 * i), lo + dtm.timedelta(minutes=30 * i + 30), p) for i, p in enumerate(prices)], None, None)
        coord._rates = lambda: t
    real_rates = coord._rates
    table(0.3, 0.3, 0.25, 0.3)
    v12 = await coord.plan_appliance("switch.dishwasher", 30, (lo + dtm.timedelta(hours=6)).strftime("%H:%M"))
    r12, at = coord.appliances[v12["id"]], lambda i: (lo + dtm.timedelta(minutes=30 * i)).isoformat()
    assert (r12.start, r12.price) == (at(2), 0.25), r12
    n_calls = len(calls)
    for prices, want in (((0.3, 0.3, 0.25, 0.3), (at(2), 0.25)), ((0.3, 0.3, 0.25, 0.3, 0.3, 0.1, 0.3), (at(5), 0.1)),
                         ((0.3, 0.3, 0.25, 0.3, 0.3, 0.2, 0.3), (at(5), 0.2))):              # (its time costs more now, still the cheapest: #912)
        table(*prices)
        await coord._run_appliances(now)
        assert (r12.start, r12.price) == want and len(calls) == n_calls, (prices, r12)
    r12.price = 0.5                                                  # (would move) the same prices again: not planned again
    await coord._run_appliances(now)
    assert (r12.start, r12.price) == (at(5), 0.5), r12
    coord._rates = lambda: None                                      # and the prices gone: it stays where it is
    await coord._run_appliances(now)
    assert (r12.start, r12.state) == (at(5), "waiting")
    await coord.cancel_appliance(r12.id)
    # prices known for two hours more only: the rest by those of a day earlier, said so, and put right once they are out (#912)
    def known(first, prices):
        t = RateTable([Slot(lo + dtm.timedelta(minutes=30 * (first + i)), lo + dtm.timedelta(minutes=30 * (first + i + 1)), p) for i, p in enumerate(prices)])
        coord._rates = lambda: t
    known(-48, [0.3] * 8 + [0.1] + [0.3] * 41 + [0.25, 0.3])           # the day before, four hours on from now: 0.1
    r13 = coord.appliances[(await coord.plan_appliance("switch.dishwasher", 30, (lo + dtm.timedelta(hours=6)).strftime("%H:%M")))["id"]]
    assert (r13.start, r13.price, r13.note) == (at(8), 0.1, "by today's prices, until tomorrow's are out"), r13
    await coord._run_appliances(now)
    assert (r13.start, r13.price) == (at(8), 0.1) and r13.note, r13
    known(0, [0.3, 0.3, 0.25, 0.3] + [0.4] * 8)                         # out: that time is dear after all
    await coord._run_appliances(now)
    assert (r13.start, r13.price, r13.note) == (at(2), 0.25, ""), r13
    await coord.cancel_appliance(r13.id)
    known(-48, [0.3] * 8 + [0.1] + [0.3] * 43)
    r14 = coord.appliances[(await coord.plan_appliance("switch.dishwasher", 30, (lo + dtm.timedelta(hours=6)).strftime("%H:%M")))["id"]]
    known(0, [0.3] * 8 + [0.12] + [0.3] * 3)                            # out, and that time is the cheapest: kept, at its real price
    await coord._run_appliances(now)
    assert (r14.start, r14.price, r14.note) == (at(8), 0.12, ""), r14
    await coord.cancel_appliance(r14.id)
    coord._rates = real_rates
    # paused, or in a test run: a run that is due waits and says so, then begins; one already running is still switched off (#1273)
    run_of = lambda v: coord.appliances[v["id"]]
    for hold, note in ((lambda on: setattr(mgr, "paused", on), "waits: HomePower is paused"),
                       (lambda on: coord.apply_settings({**coord.config_entry.options, "dry_run": on}), "waits: a test run is on")):
        vh = await coord.plan_appliance("switch.dishwasher", 30, (now + dtm.timedelta(hours=3)).strftime("%H:%M"))
        sh, n_calls = dtm.datetime.fromisoformat(vh["start"]), len(calls)
        hold(True)
        await coord._run_appliances(sh)
        await coord._run_appliances(sh)
        assert (run_of(vh).state, run_of(vh).note, len(calls)) == ("waiting", note, n_calls), run_of(vh)
        said = [m for _t, who, m in coord._snap.events if who == "appliance" and "waits: " in m]
        assert said[-1] == "switch.dishwasher: " + note and said.count(said[-1]) == 1, said           # said once, not every cycle
        hold(False)
        await coord._run_appliances(sh)
        assert (run_of(vh).state, run_of(vh).note, len(calls)) == ("running", "", n_calls + 1), run_of(vh)
        hold(True)
        await coord._run_appliances(sh + dtm.timedelta(minutes=31))
        assert run_of(vh).state == "done" and len(calls) == n_calls + 2, run_of(vh)
        vm = await coord.plan_appliance("switch.dishwasher", 30, (now + dtm.timedelta(hours=3)).strftime("%H:%M"))
        await coord._run_appliances(dtm.datetime.fromisoformat(vm["start"]))
        await coord._run_appliances(dtm.datetime.fromisoformat(vm["by"]))
        assert run_of(vm).state == "failed" and run_of(vm).note == f"missed: it could no longer finish in time ({note[7:]})", run_of(vm)
        hold(False)
    # left on at the end: the run is over without touching the switch
    v6 = await coord.plan_appliance("switch.dishwasher", 30, (now + dtm.timedelta(hours=3)).strftime("%H:%M"), switch_off=False)
    s6 = dtm.datetime.fromisoformat(v6["start"])
    await coord._run_appliances(s6)
    n_calls = len(calls)
    await coord._run_appliances(s6 + dtm.timedelta(minutes=31))
    assert coord.appliances[v6["id"]].state == "done" and len(calls) == n_calls
    # with no prices: now; cancelled while running switches it off; a failing switch marks the run failed
    coord.apply_settings({**coord.config_entry.options, "price_peak": None, "price_offpeak": None, "offpeak_start": "", "offpeak_end": ""})
    real_rates = coord._rates
    coord._rates = lambda: None
    import custom_components.homepower.coord_appliance as CA
    from types import SimpleNamespace
    was_util, late = CA.dt_util, now.replace(hour=23, minute=55, second=30)          # too soon for the run, also just before midnight (#920)
    CA.dt_util = SimpleNamespace(**{**vars(was_util), "now": lambda: late})
    try:
        v0 = await coord.plan_appliance("switch.dishwasher", 30, "00:05")
        assert dtm.datetime.fromisoformat(v0["by"]).date() == (late + dtm.timedelta(days=2)).date(), v0
        await coord.cancel_appliance(v0["id"])
    finally:
        CA.dt_util = was_util
    # the half-hour of a price-now sensor lasts half an hour, also in the hour the clocks repeat (#921)
    import custom_components.homepower.coord_prices as CP
    from zoneinfo import ZoneInfo
    CP.dt_util = SimpleNamespace(**{**vars(was_util), "now": lambda: dtm.datetime(2026, 10, 25, 0, 40, tzinfo=dtm.timezone.utc).astimezone(ZoneInfo("Europe/London"))})
    try:
        coord.apply_settings({**coord.config_entry.options, "rates_entity": "sensor.rate_now2", "export_rates_entity": "sensor.rate_now2"})
        for t in (real_rates(), coord._export_table()):
            assert [s.end.timestamp() - s.start.timestamp() for s in t.slots] == [1800], t.slots
            assert t.price_at(CP.dt_util.now()) is not None, t.slots               # (and holds the moment it was made in, #924)
        # an override given then lasts its minutes: it did not end at once, 01:05 the second time round being "before" 01:40 (#924)
        import custom_components.homepower.coordinator as CC
        was_cc, CC.dt_util = CC.dt_util, CP.dt_util
        try:
            before = dict(coord.overrides)
            did = coord.adapters[0].config.device_id
            coord.set_override([did], CC.Desired(CC.Mode.HOLD), 30)
            t0 = CP.dt_util.now()
            ahead = lambda m: (t0.astimezone(dtm.timezone.utc) + dtm.timedelta(minutes=m)).astimezone(t0.tzinfo)
            assert did in coord._active_overrides(t0) and did in coord._active_overrides(ahead(29)), coord.overrides
            assert did not in coord._active_overrides(ahead(30))
            coord.overrides.clear()
            coord.overrides.update(before)
        finally:
            CC.dt_util = was_cc
        # a run "finished by" a time that is an hour off by the clock's second round is not planned into the past
        CA.dt_util = CP.dt_util
        try:
            va = await coord.plan_appliance("switch.dishwasher", 30, "01:45")
            assert dtm.datetime.fromisoformat(va["by"]).timestamp() >= t0.timestamp() + 1800, va
            coord.appliances.pop(va["id"])
        finally:
            CA.dt_util = was_util
    finally:
        CP.dt_util = was_util
        coord.apply_settings({**coord.config_entry.options, "rates_entity": "", "export_rates_entity": ""})
    v2 = await coord.plan_appliance("switch.dishwasher", 30, (now + dtm.timedelta(minutes=10)).strftime("%H:%M"))
    coord._rates = real_rates
    assert v2["price"] is None and "starts now" in v2["note"]
    await coord._run_appliances(dtm.datetime.fromisoformat(v2["start"]))
    await coord.cancel_appliance(v2["id"])
    assert calls[-1] == ("off", "switch.dishwasher") and coord.appliances[v2["id"]].note == "cancelled"
    try:
        await coord.cancel_appliance(v2["id"])
        raise AssertionError("cancelled twice")
    except ValueError as err:
        assert "no such run" in str(err)
    # cancelled while running, but the switch will not go off: said so, not "cancelled" with the appliance still on
    coord._rates = lambda: None
    v8 = await coord.plan_appliance("switch.dishwasher", 30, (now + dtm.timedelta(minutes=10)).strftime("%H:%M"))
    coord._rates = real_rates
    await coord._run_appliances(dtm.datetime.fromisoformat(v8["start"]))
    assert coord.appliances[v8["id"]].state == "running"
    real_off = hass.services._services["homeassistant"]["turn_off"]
    hass.services.async_remove("homeassistant", "turn_off")
    try:
        await coord.cancel_appliance(v8["id"])
        raise AssertionError("said cancelled")
    except ValueError as err:
        assert "may still be on" in str(err), err
    r8 = coord.appliances[v8["id"]]
    assert r8.state == "stopping" and r8.note.startswith("cancelled, but could not switch off"), r8      # tried again, not given up
    t8 = dtm.datetime.fromisoformat(v8["start"])
    await coord._run_appliances(t8)                                   # tried less than a minute ago: not yet
    assert r8.state == "stopping"
    coord._off_tried()[r8.id] = -1e18                                 # (a minute on) still refused: still cancelled, still trying
    await coord._run_appliances(t8)
    assert r8.state == "stopping" and r8.note.startswith("cancelled, but could not switch off"), r8
    hass.services._services["homeassistant"]["turn_off"] = real_off
    coord._off_tried()[r8.id] = -1e18
    await coord._run_appliances(t8)                                   # it answers again: off, and only now cancelled
    assert calls[-1] == ("off", "switch.dishwasher") and (r8.state, r8.note) == ("done", "cancelled"), r8
    # its time up, but the switch will not go off: tried again until it goes, and given up long after the deadline
    coord._rates = lambda: None
    v9 = await coord.plan_appliance("switch.dishwasher", 30, (now + dtm.timedelta(minutes=10)).strftime("%H:%M"))
    hass.states.async_set("switch.washer", "off")
    v10 = await coord.plan_appliance("switch.washer", 30, (now + dtm.timedelta(minutes=10)).strftime("%H:%M"))
    coord._rates = real_rates
    t9 = max(dtm.datetime.fromisoformat(v9["start"]), dtm.datetime.fromisoformat(v10["start"]))
    await coord._run_appliances(t9)
    hass.services.async_remove("homeassistant", "turn_off")
    await coord._run_appliances(t9 + dtm.timedelta(minutes=31))
    r9, r10 = coord.appliances[v9["id"]], coord.appliances[v10["id"]]
    assert r9.state == r10.state == "stopping" and "trying again" in r9.note, (r9, r10)
    assert coord.view()["appliances"] and any(a["state"] == "stopping" for a in coord.view()["appliances"])
    coord.appliances.pop(r9.id)                                       # (only r10 long past its deadline)
    await coord._run_appliances(dtm.datetime.fromisoformat(r10.by) + dtm.timedelta(hours=13))
    coord.appliances[r9.id] = r9
    assert r10.state == "failed" and "gave up" in r10.note and r10.id not in coord._off_tried(), r10
    hass.services._services["homeassistant"]["turn_off"] = real_off
    coord._off_tried()[r9.id] = -1e18
    await coord._run_appliances(t9 + dtm.timedelta(minutes=32))
    assert (r9.state, r9.note) == ("done", "switched off late"), r9
    hass.services.async_remove("homeassistant", "turn_off")
    coord._rates = lambda: None
    v11 = await coord.plan_appliance("switch.dishwasher", 30, (now + dtm.timedelta(minutes=10)).strftime("%H:%M"))
    coord._rates = real_rates
    t11 = dtm.datetime.fromisoformat(v11["start"])
    await coord._run_appliances(t11)
    await coord._run_appliances(t11 + dtm.timedelta(minutes=31))
    hass.services._services["homeassistant"]["turn_off"] = real_off
    await coord.cancel_appliance(v11["id"])                           # cancelled while still trying: off at once
    assert (coord.appliances[v11["id"]].state, coord.appliances[v11["id"]].note) == ("done", "cancelled")
    from custom_components.homepower.core import appliance as ap_core
    assert ap_core.load({"x": {**r9.dump(), "id": "x", "state": "stopping"}})["x"].state == "stopping"   # kept over a restart
    v3 = await coord.plan_appliance("switch.dishwasher", 30, (now + dtm.timedelta(hours=3)).strftime("%H:%M"))
    hass.services.async_remove("homeassistant", "turn_on")
    was = hass.states.get("switch.dishwasher").state
    hass.states.async_set("switch.dishwasher", "on")          # it went on, though the command failed: it runs (#1150)
    before = coord.appliances[v3["id"]].state
    await coord._run_appliances(dtm.datetime.fromisoformat(v3["start"]))
    assert coord.appliances[v3["id"]].state == "running", coord.appliances[v3["id"]]
    coord.appliances[v3["id"]].state = before
    hass.states.async_set("switch.dishwasher", was if was != "on" else "off")
    await coord._run_appliances(dtm.datetime.fromisoformat(v3["start"]))
    assert coord.appliances[v3["id"]].state == "failed" and "could not switch on" in coord.appliances[v3["id"]].note
    # a switch that never answers: the run fails after the time limit instead of holding up the cycle
    import custom_components.homepower.coord_appliance as CA
    real_limit, CA.SWITCH_TIMEOUT_S = CA.SWITCH_TIMEOUT_S, 0.05

    async def silent(call):
        await asyncio.sleep(5)
    hass.services.async_register("homeassistant", "turn_on", silent)
    v5 = await coord.plan_appliance("switch.dishwasher", 30, (now + dtm.timedelta(hours=3)).strftime("%H:%M"))
    await coord._run_appliances(dtm.datetime.fromisoformat(v5["start"]))
    CA.SWITCH_TIMEOUT_S = real_limit
    assert coord.appliances[v5["id"]].state == "failed" and "no answer" in coord.appliances[v5["id"]].note, coord.appliances[v5["id"]]
    hass.services.async_remove("homeassistant", "turn_on")
    v4 = await coord.plan_appliance("switch.dishwasher", 30, (now + dtm.timedelta(hours=3)).strftime("%H:%M"))
    await coord._run_appliances(now + dtm.timedelta(hours=5))                          # Home Assistant was down when it was due
    assert coord.appliances[v4["id"]].state == "failed" and "missed" in coord.appliances[v4["id"]].note
    # a switch that is unavailable takes a command without an error and does nothing (#828): waited for at the start, and tried
    # again at the end
    st_on = h.hass.states.get("switch.dishwasher")
    coord.appliances.clear()
    calls.clear()
    hass.services.async_register("homeassistant", "turn_on", lambda call: calls.append(("on", call.data["entity_id"])))
    hass.services.async_register("homeassistant", "turn_off", lambda call: calls.append(("off", call.data["entity_id"])))

    def reads(state):
        h.hass.states.async_set("switch.dishwasher", state, st_on.attributes)
    v13 = await coord.plan_appliance("switch.dishwasher", 30, (now + dtm.timedelta(hours=3)).strftime("%H:%M"))
    v14 = await coord.plan_appliance("switch.dishwasher", 30, (now + dtm.timedelta(hours=3)).strftime("%H:%M"))
    r13, r14 = coord.appliances[v13["id"]], coord.appliances.pop(v14["id"])
    t13 = dtm.datetime.fromisoformat(v13["start"])
    reads("unavailable")
    await coord._run_appliances(t13)
    await coord._run_appliances(t13)
    assert not calls and r13.state == "waiting" and "does not answer" in r13.note, r13
    assert [m for _t, who, m in coord._snap.events if who == "appliance"][-1].endswith(f"{r13.note}, its run waits for it")
    reads("off")
    await coord._run_appliances(t13 + dtm.timedelta(minutes=2))
    assert calls == [("on", "switch.dishwasher")] and r13.state == "running" and not r13.note, r13
    reads("unavailable")
    await coord._run_appliances(t13 + dtm.timedelta(minutes=33))
    assert len(calls) == 1 and r13.state == "stopping" and "does not answer" in r13.note, r13
    reads("on")
    coord._off_tried().clear()
    await coord._run_appliances(t13 + dtm.timedelta(minutes=34))
    assert calls[-1] == ("off", "switch.dishwasher") and r13.state == "done", r13
    coord.appliances[r14.id] = r14
    reads("unavailable")
    await coord._run_appliances(dtm.datetime.fromisoformat(v14["start"]))
    await coord._run_appliances(now + dtm.timedelta(hours=5))
    assert r14.state == "failed" and "missed" in r14.note and "does not answer" in r14.note, r14
    reads(st_on.state)
    for i in range(10):
        await coord.plan_appliance("switch.dishwasher", 30, "23:59" if i % 2 else "06:00")
    try:
        await coord.plan_appliance("switch.dishwasher", 30, "07:00")
        raise AssertionError("too many")
    except ValueError as err:
        assert "at most" in str(err)
    assert len(coord.view()["appliances"]) >= 10
    coord.appliances.clear()
    print("appliance: planned in the cheapest hour, switched on and off, cancelled; refused when it cannot work")


async def main():
    h = await _home.Home().start(batteries=("a",))
    await h.mgr.save_device({**h.mgr.devices["a"], "device_id": "b", "name": "B", "control_enabled": False,
                             "connection": {**h.mgr.devices["a"]["connection"], "unit_id": 2}})
    await idle_check(h)
    await tariff_guess(h)
    await shadow(h)
    await trial(h)
    await planning_extras(h)
    await appliances(h)
    await setup_dismiss(h)
    await h.mgr.delete_device("b")
    assert all("b" not in v for v in h.coord.shadow.days.values())
    assert "control:b" not in h.mgr.setup_dismissed                                 # (gone with its battery)
    await h.stop()
    print("E2E IDEAS OK")


asyncio.run(main())
