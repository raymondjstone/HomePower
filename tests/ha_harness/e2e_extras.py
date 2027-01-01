"""More optional extras (#359-#367) against real Home Assistant: each off by default and showing nothing, then switched on:
batteries charging from each other and its message, the full-charge reminder (and the room for solar let off), a rising
drain while idle, payback, CO2 avoided (and in the monthly report), quiet hours holding phone messages, the grid voltage
watch, a diverter's power following the spare solar, and all of it kept over a restart."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import asyncio, json, tempfile
from datetime import time, timedelta
from types import SimpleNamespace
from types import MappingProxyType
import conftest  # noqa: F401
import _harness  # noqa: F401 - Python 3.12+ server shutdown (see _harness.py)
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator
from custom_components.homepower import coord_extras
from custom_components.homepower.coord_base import MONEY_SAVED
from custom_components.homepower.core.models import Actual
from custom_components.homepower.core.rates import RateTable


async def main():
    dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
    tmp = tempfile.mkdtemp(); hass = HomeAssistant(tmp); hass.config.config_dir = tmp
    dev = FakeAnker(); srv = await asyncio.start_server(dev.handle, "127.0.0.1", 0); port = srv.sockets[0].getsockname()[1]
    entry = ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1, options={},
                        pref_disable_new_entities=False, pref_disable_polling=False, source="user", subentries_data=[],
                        title="HomePower", unique_id="homepower", version=1)
    mgr = HomePowerManager(hass); await mgr.async_load()
    coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build()); mgr.coordinator = coord
    _harness.attach(hass, entry, mgr)
    # (options written by HomePower itself, the warranty samples: kept on the entry as Home Assistant would)
    hass.config_entries = SimpleNamespace(async_entries=lambda d=None: [entry], async_get_known_entry=lambda i: entry,
                                          async_update_entry=lambda e, options=None, **kw: object.__setattr__(
                                              e, "options", MappingProxyType(dict(options or {}))) or True)
    opts = {}

    def save(**kw):
        opts.update(kw)
        coord.apply_settings(dict(opts))
    await mgr.save_device({"device_id": "a", "name": "A", "kind": "anker_e5000_pro", "connection": {"host": "127.0.0.1", "port": port}}, new=True)
    await coord.async_refresh()
    now = dt_util.now()
    today = now.strftime("%Y-%m-%d")
    flat = RateTable(peak=0.30, offpeak=0.10, offpeak_start=time(23, 30), offpeak_end=time(7, 30))
    coord._cheap_now = False

    # ---- everything off: nothing shown
    assert coord.extras_view(now, flat) == {} and coord.advice_view(now, flat) == {}
    assert coord.carbon_month_kg(now.strftime("%Y-%m")) is None and not coord._full_due("a", now)
    print("off      : nothing shown")

    # ---- each cycle: batteries charging from each other, full charges, CO2, the grid voltage
    hass.states.async_set("sensor.ci", "200", {})                     # the grid's carbon intensity now (gCO2/kWh)
    hass.states.async_set("sensor.volts", "258", {})
    save(cross_charge_watch=True, carbon_report=True, carbon_entity="sensor.ci", voltage_entity="sensor.volts", full_charge_days=3)
    coord.last_grid, coord.grid_age_s, coord.solar_ext_w = 0.0, 5.0, None
    t = coord.meter.totals
    acts = {"a": Actual(online=True, soc=60, power_w=-900.0, pv_w=0.0), "b": Actual(online=True, soc=100, power_w=900.0, pv_w=2400.0)}
    for i, wall in enumerate((1000.0, 1060.0, 1120.0)):
        t["load_in"], t["grid_in"] = 0.5 * i, 0.4 * i
        t["ports_in"] = 0.3 * i                          # the backup sockets, fed from the grid: no CO2 of the batteries' doing (#1301)
        acts["b"] = Actual(online=True, soc=100, power_w=900.0, pv_w=2400.0 if i < 2 else 100.0)   # its panels drop out at 258 V
        acts["c"] = Actual(online=True, soc=50, power_w=900.0, pv_w=0.0)   # charging from a's discharge
        coord._watch_advice(now, wall, acts, flat)
    coord._watch_advice(now, 1180.0, {"a": Actual(online=False)}, flat)
    v = coord.extras_view(now, flat)
    # (the cost itself, not the view's rounding: inside the cheap hours, 0.03 kWh x 15% x 0.10 rounds to 0.000)
    assert v["cross"]["today_kwh"] == 0.03 and coord.cross.days[today]["cost"] > 0, (v["cross"], coord.cross.days)
    assert v["full_charge"]["a"]["days"] == 0 and v["full_charge"]["a"]["last"] is None and not v["full_charge"]["a"]["overdue"]
    assert coord.full_charge.last.get("b") == today
    assert v["carbon"]["days"][0]["kg"] == 0.16 and v["carbon"]["source"] and coord.carbon_month_kg(today[:7]) == 0.2, v["carbon"]
    vd = v["voltage"]["days"][0]
    assert vd["max_v"] == 258 and vd["mins_high"] == 3 and vd["trips"] == 1 and v["voltage"]["high"] == 253, vd
    assert any("dropped out" in e[2] for e in coord._snap.events), list(coord._snap.events)[-3:]
    hass.states.async_set("sensor.volts", "junk", {})
    coord._watch_advice(now, 1240.0, acts, flat)                      # a reading that is no number: skipped
    assert coord.voltage_log.days[today]["max"] == 258
    json.dumps(coord.view()["advice"])
    print("cycle    : cross", v["cross"]["today_kwh"], "kWh, CO2", v["carbon"]["days"][0]["kg"], "kg, voltage", vd)

    # ---- messages: batteries charging from each other (once a day), a battery overdue a full charge, idle drain risen
    sent = []
    hass.services.async_register("notify", "phone", lambda c: sent.append(dict(c.data)))
    save(notify_service="notify.phone", losses_report=True, idle_drain_notify=True)
    coord.cross.days[today]["kwh"] = 0.8
    coord.full_charge.first["a"] = (now.date() - timedelta(days=5)).isoformat()
    for i in range(7):
        d = (now.date() - timedelta(days=7 - i)).isoformat()
        coord.losses.days[d] = {"a": {"in": 1.0, "out": 0.9, "s0": 1.0, "s1": 1.0, "cost": 0.1, "priced": 1.0, "idle": 0.1 if i < 4 else 0.5, "idle_s": 36000.0}}
    await coord._advice_messages(now)
    await coord._advice_messages(now)                                 # once a day each
    texts = [m["message"] for m in sent]
    assert sum("between each other" in x for x in texts) == 1 and sum("not been full for 5 days" in x for x in texts) == 1, texts
    assert sum("drain while idle has risen" in x for x in texts) == 1, texts
    assert coord._full_due("a", now) is False                         # only with the room let off
    v = coord.extras_view(now, flat)
    assert v["full_charge"]["a"]["overdue"] and v["idle_year"]["a"] is not None and v["idle_year"]["a"] > 0, v
    # #1130: at what its charging cost (0.10), as its losses are; the average price only while that is not known
    drain = coord.losses.view("a", today)["idle_kwh_day"]
    assert abs(v["idle_year"]["a"] - drain * 0.1 * 365) < 0.05, (v["idle_year"], drain)
    kept = {d: dict(r["a"]) for d, r in coord.losses.days.items() if "a" in r}
    for r in coord.losses.days.values():
        if "a" in r:
            r["a"]["cost"], r["a"]["priced"] = 0.0, 0.0
    dearer = coord.extras_view(now, flat)["idle_year"]["a"]
    assert abs(dearer - drain * coord._avg_price(flat, now) * 365) < 0.05, dearer
    for d, r in kept.items():
        coord.losses.days[d]["a"] = r
    save(full_charge_lift=True)
    assert coord._full_due("a", now)
    coord.full_charge.observe("a", 100, today)                        # full again: the reminder is taken down
    await coord._advice_messages(now)
    assert "full_day:a" not in coord._event_state
    save(full_charge_days=1)                                          # one day: "1 day", not "1 days"
    coord.full_charge.first["a"], coord.full_charge.last["a"] = (now.date() - timedelta(days=1)).isoformat(), None
    await coord._advice_messages(now)
    assert any("not been full for 1 day." in m["message"] for m in sent), [m["message"] for m in sent][-2:]
    save(full_charge_days=3)
    coord.full_charge.observe("a", 100, today)
    await coord._advice_messages(now)
    await coord._advice_messages(now)
    coord.losses.days.clear()
    coord._event_state.pop("idle_day:a", None)
    await coord._advice_messages(now)                                 # looked at once already today: not again
    assert coord._idle_checked == {"a": today}, coord._idle_checked
    coord._idle_checked.clear()
    await coord._advice_messages(now)                                 # no whole days: nothing to say about idle drain
    assert coord._idle_checked == {"a": today} and "idle_day:a" not in coord._event_state
    coord._event_state["full_day:a"], coord._event_state["idle_day:a"], coord._event_state["gauge_day:a"] = today, today, today
    downs, real_notify = [], coord._notify

    async def spy(key, message, raised):
        downs.append((key, message, raised))
        await real_notify(key, message, raised)
    coord._notify = spy
    coord._quiet_sent |= {"health:a", "fwchg:a:1.2", "health:ab", "peak_import"}
    coord._quiet_held.update({"idledrain:a": ("drain up", True), "idledrain:ab": ("drain up", True)})
    coord._forget_extras("a")                                         # the battery removed: its full-charge reminder is taken down
    assert {"health:a", "fwchg:a:1.2"}.isdisjoint(coord._quiet_sent) and {"health:ab", "peak_import"} <= coord._quiet_sent, coord._quiet_sent
    assert "idledrain:a" not in coord._quiet_held and coord._quiet_held.pop("idledrain:ab"), coord._quiet_held   # (not sent in the morning)
    await hass.async_block_till_done()
    assert "a" not in coord._idle_checked and "full_day:a" not in coord._event_state and "idle_day:a" not in coord._event_state
    assert "gauge_day:a" not in coord._event_state                    # (its drain and charge-reading messages go too)
    assert sorted(downs) == [("fullcharge:a", "", False), ("gauge:a", "", False), ("idledrain:a", "", False)], downs
    coord._forget_extras("a")                                         # (nothing raised: nothing taken down)
    await hass.async_block_till_done()
    assert len(downs) == 3, downs
    # the drain settled (no rise found the next day), or its message switched off: taken down (#447)
    coord._event_state["idle_day:a"] = "2000-01-01"
    await coord._advice_messages(now)
    assert downs[3:] == [("idledrain:a", "", False)] and "idle_day:a" not in coord._event_state, downs
    coord._event_state["idle_day:a"] = today
    save(idle_drain_notify=False)
    await coord._advice_messages(now)
    assert downs[4:] == [("idledrain:a", "", False)] and "idle_day:a" not in coord._event_state, downs
    # batteries charging from each other and a charge reading that jumped: switched off, their messages go (#448)
    coord._event_state["cross_day"], coord._event_state["gauge_day:a"] = today, today
    save(cross_charge_watch=False, gauge_watch=False)
    await coord._advice_messages(now)
    assert sorted(downs[5:]) == [("cross_charge", "", False), ("gauge:a", "", False)], downs
    assert "cross_day" not in coord._event_state and "gauge_day:a" not in coord._event_state
    await coord._advice_messages(now)                                 # (once)
    assert len(downs) == 7, downs
    coord._notify = real_notify
    print("messages :", len(sent), "sent")

    # ---- payback
    save(payback_cost=6000.0, payback_before=500.0)
    t[MONEY_SAVED] = 1000.0
    assert coord.extras_view(now, flat)["payback"]["date"] is None    # under a week of savings: no date yet
    for i in range(10):
        coord.ledger.days[(now.date() - timedelta(days=i + 1)).isoformat()] = {"charged": 5, "discharged": 5, "cost": 0.5, "value": 2.5}
    p = coord.extras_view(now, flat)["payback"]
    assert p["saved"] == 1500 and p["pct"] == 25 and p["rate_day"] == 2.0 and p["date"], p
    assert p["year"] is False
    # twelve whole months recorded: their rate, whatever the last weeks saved (#1334)
    kept, coord.month_archive.months = coord.month_archive.months, {}
    y, m = now.year, now.month
    for n in range(1, 13):
        m -= 1
        y, m = (y - 1, 12) if m == 0 else (y, m)
        coord.month_archive.months[f"{y}-{m:02d}"] = {"month": f"{y}-{m:02d}", "days": 25, "saved": 25.0 * (4 if n <= 6 else 6)}
    p = coord.extras_view(now, flat)["payback"]
    assert p["year"] is True and p["rate_day"] == 5.0, p
    coord.month_archive.months = kept
    print("payback  :", p)

    # ---- CO2 in the monthly report
    coord.carbon_log.days[f"{(now.replace(day=1) - timedelta(days=1)):%Y-%m}-15"] = 12345.0
    coord.ledger.days[f"{(now.replace(day=1) - timedelta(days=1)):%Y-%m}-15"] = {"charged": 5, "discharged": 5, "cost": 0.5, "value": 2.5}
    assert "avoided about 12.3 kg of CO2" in coord._monthly_text(now), coord._monthly_text(now)
    assert any(r.get("co2_kg") == 12.3 for r in coord.monthly_reports(now)), coord.monthly_reports(now)
    coord.carbon_log.days[f"{(now.replace(day=1) - timedelta(days=1)):%Y-%m}-15"] = -2100.0
    assert "added about 2.1 kg of CO2" in coord._monthly_text(now) and "avoided about -" not in coord._monthly_text(now), coord._monthly_text(now)
    coord.carbon_log.days[f"{(now.replace(day=1) - timedelta(days=1)):%Y-%m}-15"] = 12345.0
    save(carbon_report=False)
    assert "CO2" not in coord._monthly_text(now) and not any("co2_kg" in r for r in coord.monthly_reports(now))
    print("monthly  : CO2 in the report")

    # ---- a battery that comes and goes does not flood the phone; one that then stays away is told (#855)
    sent.clear()
    for _ in range(7):
        await coord._notify("offline:z", "Z stopped answering", True)
        await coord._notify("offline:z", "Z stopped answering", False)
    assert len(sent) == 8 and "several times today" in sent[6]["message"] and sent[7]["message"].startswith("Resolved"), sent
    await coord._notify("offline:z", "Z stopped answering", True)
    await coord._flush_quiet(now)
    assert len(sent) == 8
    await coord._flush_quiet(now + timedelta(hours=2))
    await coord._notify("offline:z", "Z stopped answering", False)
    assert [m["message"] for m in sent[8:]] == ["Z stopped answering", "Resolved: Z stopped answering"], sent[8:]

    # ---- quiet hours: held unless urgent, a problem raised and resolved meanwhile never sent, the rest sent when they end
    h = now.hour
    save(quiet_start=f"{(h - 1) % 24:02d}:00", quiet_end=f"{(h + 1) % 24:02d}:59")
    sent.clear()
    await coord._notify("peak_import", "standard-rate import", True)
    await coord._notify("base_load", "always-on load up", True)
    await coord._notify("base_load", "always-on load up", False)      # resolved before it was sent: dropped
    await coord._notify("offline:a", "A stopped answering", True)     # urgent: at once
    assert [m["message"] for m in sent] == ["A stopped answering"], sent
    assert coord.extras_view(now, flat)["quiet_held"] == 1
    await coord._flush_quiet(now)                                     # still quiet: still held
    assert len(sent) == 1
    save(quiet_start="", quiet_end="")
    await coord._flush_quiet(now)
    assert [m["message"] for m in sent] == ["A stopped answering", "standard-rate import"] and not coord._quiet_held, sent
    await coord._flush_quiet(now)                                     # nothing held: nothing more
    save(quiet_start=f"{(h - 1) % 24:02d}:00", quiet_end=f"{(h + 1) % 24:02d}:59")
    await coord._notify("peak_import", "standard-rate import", False)  # sent before, resolved while quiet: its "Resolved" is held
    assert coord._quiet_held == {"peak_import": ("standard-rate import", False)}
    save(quiet_start="", quiet_end="")
    await coord._flush_quiet(now)
    assert sent[-1]["message"] == "Resolved: standard-rate import" and "peak_import" not in coord._quiet_sent, sent
    save(quiet_start=f"{(h - 1) % 24:02d}:00", quiet_end=f"{(h + 1) % 24:02d}:59")
    n = len(sent)
    await coord._notify("base_load", "always-on load up", True)
    await coord._notify("base_load", "", False)                       # taken down with nothing to say while held: dropped
    await coord._notify("event_cheap", "Cheap rate starts at 23:30", True)   # of no use by morning: not held at all
    await coord._notify("peak_import", "standard-rate import", True)
    await coord.alert_suppressed("peak_import", True)                 # silenced while held: dropped too
    assert not coord._quiet_held, coord._quiet_held
    save(quiet_start="", quiet_end="")
    await coord._flush_quiet(now)
    assert len(sent) == n, sent[n:]                                   # nothing about either in the morning
    coord._quiet_sent.add("base_load")                                # sent, then taken down with nothing to say ...
    await coord._notify("base_load", "", False)
    save(quiet_start=f"{(h - 1) % 24:02d}:00", quiet_end=f"{(h + 1) % 24:02d}:59")
    await coord._notify("base_load", "always-on load up", True)       # ... so the next raised and resolved in quiet hours
    await coord._notify("base_load", "always-on load up", False)      # is dropped, not sent in the morning as "Resolved"
    assert "base_load" not in coord._quiet_held and "base_load" not in coord._quiet_sent, (coord._quiet_held, coord._quiet_sent)
    save(quiet_start="", quiet_end="")
    await coord.alert_suppressed("peak_import", False)
    # a message step that fails does not stop what quiet hours held being sent when they end
    coord._quiet_held = {"base_load": ("always-on load up", True)}

    def broken(*_a, **_k):
        raise RuntimeError("boom")
    pv, cv = coord.peak_import.view, coord.cross.view
    coord.peak_import.view, coord.cross.view = broken, broken
    try:
        await coord._advice_messages(now)
    except RuntimeError:
        pass
    else:
        raise AssertionError("the failure should still be raised (the cycle logs it)")
    coord.peak_import.view, coord.cross.view = pv, cv
    assert sent[-1]["message"] == "always-on load up" and not coord._quiet_held, sent[-1]
    print("quiet    : held, dropped and sent as they should be")

    # ---- judged over whole days, so found at midnight: the phone hears of it in the morning, quiet hours or not (#899)
    sent.clear()
    coord._quiet_sent.discard("base_load")
    coord_extras.MORNING_H = 24                                       # (it is night, whatever the clock of this run says)
    await coord._notify("fullcharge:a", "A has not been full for 3 days", True)
    await coord._notify("tariff_Go", "Go would have been cheaper", True)
    await coord._notify("base_load", "always-on load up", True)
    await coord._notify("base_load", "always-on load up", False)      # over before the morning: not said
    await coord._notify("offline:a", "A stopped answering", True)     # not one of those: at once
    await coord._flush_quiet(now)
    assert [m["message"] for m in sent] == ["A stopped answering"] and set(coord._quiet_held) == {"fullcharge:a", "tariff_Go"}, (sent, coord._quiet_held)
    save(quiet_start="23:59", quiet_end="00:01")                      # quiet hours over midnight say when the night ends
    assert not coord._held_now("fullcharge:a", now.replace(hour=3)) and coord._held_now("fullcharge:a", now.replace(hour=0, minute=0))
    save(quiet_start="", quiet_end="")
    coord_extras.MORNING_H = 0
    await coord._flush_quiet(now)
    assert [m["message"] for m in sent[1:]] == ["A has not been full for 3 days", "Go would have been cheaper"] and not coord._quiet_held, sent
    coord._quiet_sent -= {"fullcharge:a", "tariff_Go"}
    print("morning  : judgements over whole days held till then")

    # ---- after a restart, an alert still standing is not sent to the phone again (#400)
    from custom_components.homepower.coord_extras import ExtrasMixin, RESTORED_GRACE
    fresh = SimpleNamespace(_init_more=lambda d: None)      # (the extras of coord_more.py: tested in e2e_more)
    ExtrasMixin._init_extras(fresh, {"quiet": {"sent": ["health:a", 7]}})
    assert fresh._restored_sent == {"health:a"} == fresh._quiet_sent and fresh._restored_until is None
    coord._quiet_sent |= {"health:x", "trend:x", "pv:x:1", "capacity:x"}
    coord._restored_sent = {"health:x", "trend:x", "pv:x:1", "capacity:x"}
    n = len(sent)
    coord._quiet_held["health:x"] = ("efficiency is back to usual", False)   # its "Resolved" was still held: no longer true (#1320)
    await coord._notify("health:x", "efficiency fell", True)          # raised again after the restart: already on the phone
    assert "health:x" not in coord._quiet_held, coord._quiet_held
    assert len(sent) == n and "health:x" in coord._quiet_sent and "health:x" not in coord._restored_sent, sent[n:]
    await coord._notify("health:x", "efficiency is back to usual", False)     # ... and its Resolved still goes
    assert sent[-1]["message"] == "Resolved: efficiency is back to usual" and "health:x" not in coord._quiet_sent, sent[-1]
    await coord._notify("health:x", "efficiency fell", True)          # raised again later: sent, like any new one
    assert sent[-1]["message"] == "efficiency fell", sent[-1]
    await coord._notify("pv:x:1", "", False)                          # taken down with nothing to say: not restored any more
    assert "pv:x:1" not in coord._restored_sent
    coord._forget_extras("zz")
    assert coord._restored_sent == {"trend:x", "capacity:x"}, coord._restored_sent
    coord._quiet_sent.discard("capacity:x")                          # (gone from what was sent: no longer restored either)
    coord._forget_extras("zz")
    assert coord._restored_sent == {"trend:x"}, coord._restored_sent
    coord._quiet_held["health:gone"] = ("efficiency fell", True)      # a message held in quiet hours for a battery then removed:
    coord._forget_extras("gone")                                      # not sent in the morning
    assert "health:gone" not in coord._quiet_held, coord._quiet_held
    coord._expire_restored(now)                                       # the grace starts with the first look
    coord._expire_restored(now + RESTORED_GRACE / 2)
    assert coord._restored_sent == {"trend:x"} and "trend:x" in coord._quiet_sent
    coord._expire_restored(now + RESTORED_GRACE)                      # never raised again: it cleared while Home Assistant was down
    assert not coord._restored_sent and "trend:x" not in coord._quiet_sent
    coord._expire_restored(now + 2 * RESTORED_GRACE)                  # (nothing restored: nothing to do)
    await coord._notify("trend:x", "packs drifted", True)             # so the next time it comes, it is sent
    assert sent[-1]["message"] == "packs drifted", sent[-1]
    await coord._notify("trend:x", "packs back", False)
    print("restart  : standing alerts not sent to the phone again")

    # ---- a diverter's power following the spare solar
    calls = []
    hass.services.async_register("input_number", "set_value", lambda c: calls.append(dict(c.data)))
    hass.services.async_register("homeassistant", "turn_on", lambda c: None)
    hass.services.async_register("homeassistant", "turn_off", lambda c: None)
    hass.states.async_set("switch.immersion", "off", {})
    hass.states.async_set("input_number.diverter", "0", {"min": 0, "max": 3000, "step": 100})
    save(divert_entity="switch.immersion", divert_power_entity="input_number.diverter", divert_export_w=500, divert_min_soc=50)
    # the batteries exporting (paid export at a peak): that export is theirs, not spare solar, so the load stays off (#610)
    selling = {"a": Actual(online=True, soc=99, power_w=-2500.0)}
    await coord._divert(4700.0, selling, -2400.0); await coord._divert(4830.0, selling, -2400.0)
    await hass.async_block_till_done()
    assert not coord.diverter.on and not calls, (coord.diverter.on, calls)
    on = {"a": Actual(online=True, soc=99, power_w=0.0)}
    await coord._divert(5000.0, on, -900.0); await coord._divert(5130.0, on, -900.0)
    await hass.async_block_till_done()
    assert coord.diverter.on and calls and calls[-1] == {"entity_id": "input_number.diverter", "value": 900.0}, (coord.diverter.on, calls)
    n = len(calls)
    await coord._divert(5135.0, on, -900.0)                           # within 10 s of the last: not again
    await hass.async_block_till_done()
    assert len(calls) == n
    hass.states.async_set("input_number.diverter", "900", {"min": 0, "max": 3000, "step": 100})
    await coord._divert(5150.0, on, -20.0)                            # about balanced: no change worth sending
    await hass.async_block_till_done()
    assert len(calls) == n
    await coord._divert(5170.0, on, None)                             # no grid reading: left as it is
    await hass.async_block_till_done()
    assert len(calls) == n
    await coord._divert(5190.0, on, 300.0)                            # importing: turned down
    await hass.async_block_till_done()
    assert calls[-1]["value"] == 600.0, calls
    save(divert_cheap=True)
    cheap_was, coord._cheap_now = coord._cheap_now, True
    await coord._divert(5200.0, on, 2500.0)                           # running for the cheap rate: all it takes, though importing
    await hass.async_block_till_done()
    assert calls[-1]["value"] == 3000.0, calls
    hass.states.async_set("input_number.diverter", "3000", {"min": 0, "max": 3000, "step": 100})
    n = len(calls)
    await coord._divert(5215.0, on, 2500.0)                           # already there
    await hass.async_block_till_done()
    assert len(calls) == n, calls
    coord._cheap_now = cheap_was
    save(divert_cheap=False)
    coord.diverter.on = False
    await coord._divert_power(5300.0, False, None)                    # the load off: to the bottom of its range
    await hass.async_block_till_done()
    assert calls[-1]["value"] == 0.0, calls
    hass.states.async_set("input_number.diverter", "0", {"min": 0, "max": 3000, "step": 100})
    n = len(calls)
    await coord._divert_power(5400.0, False, None)                    # already there
    await hass.async_block_till_done()
    hass.states.async_set("input_number.diverter", "unknown", {"min": "x", "max": 3000})
    await coord._divert_power(5500.0, True, -500.0)                   # a range that does not read: left alone
    await hass.async_block_till_done()
    for bad in ({"min": "nan", "max": 3000}, {"min": 0, "max": "inf"}, {"min": 0, "max": 3000, "step": "inf"}):
        hass.states.async_set("input_number.diverter", "unknown", bad)
        await coord._divert_power(5500.0, True, -500.0)               # nan or inf in its range: left alone too (#653)
        await hass.async_block_till_done()
    hass.states.async_set("input_number.diverter", "unknown", {"min": 0, "max": 3000})
    await coord._divert_power(5570.0, True, -500.0)                   # its value unknown: from the bottom, no step
    await hass.async_block_till_done()
    assert len(calls) == n + 1 and calls[-1]["value"] == 500.0, calls
    # a number in kW (#603): 900 W spare moves a 1.0 kW setting to 1.9 kW, not to its top; on a 0.1 kW step
    hass.states.async_set("input_number.diverter", "1.0", {"min": 0, "max": 3, "step": 0.1, "unit_of_measurement": "kW"})
    await coord._divert_power(5620.0, True, -900.0)
    await hass.async_block_till_done()
    assert len(calls) == n + 2 and abs(calls[-1]["value"] - 1.9) < 1e-9, calls
    hass.states.async_set("input_number.diverter", "1.9", {"min": 0, "max": 3, "step": 0.1, "unit_of_measurement": "kW"})
    await coord._divert_power(5631.0, True, -30.0)                    # 30 W: less than its step, not sent
    hass.states.async_set("input_number.diverter", "40", {"min": 0, "max": 100, "unit_of_measurement": "%"})
    await coord._divert_power(5642.0, True, -900.0)                   # a percentage: watts cannot steer it, left alone
    await hass.async_block_till_done()
    assert len(calls) == n + 2, calls
    hass.states.async_set("input_number.diverter", "unavailable", {"min": 0, "max": 3000, "step": 100})
    n = len(calls)
    await coord._divert_power(5650.0, False, None)                    # its device offline: nothing sent to it
    await hass.async_block_till_done()
    assert len(calls) == n, calls
    hass.states.async_set("input_number.diverter", "1500", {"min": 0, "max": 3000, "step": 100})
    hass.states.async_set("number.gone", "100", {"min": 0, "max": 3000})
    save(divert_power_entity="number.gone")                           # a number whose service is not there: logged, nothing breaks
    await coord._divert_power(5700.0, True, -500.0)
    await hass.async_block_till_done()
    assert calls[-1] == {"entity_id": "input_number.diverter", "value": 0.0}, calls      # the one no longer chosen: to its lowest
    save(divert_power_entity="input_number.diverter")
    await coord._divert_power(5710.0, True, -500.0)                   # (putting number.gone back fails: logged, nothing breaks)
    hass.states.async_set("input_number.diverter", "1500", {"min": 0, "max": 3000, "step": 100})
    save(divert_power_entity="number.not_there")                      # picked but not in Home Assistant (yet): nothing sent
    n = len(calls)
    await coord._divert_power(5750.0, True, -500.0)
    await hass.async_block_till_done()
    assert len(calls) == n + 1 and calls[-1]["entity_id"] == "input_number.diverter", calls     # (only the old one put back)
    save(divert_power_entity="input_number.diverter")
    hass.states.async_set("input_number.diverter", "1500", {"min": 0, "max": 3000, "step": 100})
    save(divert_entity="")                                            # no surplus load any more: its diverter to its lowest
    await coord._divert(5800.0, on, -900.0)
    await hass.async_block_till_done()
    assert calls[-1] == {"entity_id": "input_number.diverter", "value": 0.0} and not coord.diverter.on, calls
    print("divert   : power set", [c["value"] for c in calls])

    # ---- kept over a restart (with a message held in quiet hours, and one whose "Resolved" is due)
    coord._quiet_held, coord._quiet_sent = {"base_load": ("always-on load up", True)}, {"peak_import"}
    await mgr.save_runtime()
    mgr2 = HomePowerManager(hass); await mgr2.async_load()
    assert {"cross", "full", "carbon", "voltage"} <= set(mgr2.advice_data) and mgr2.advice_data["voltage"]
    coord2 = HomePowerCoordinator(hass, entry, mgr2, *mgr2.build())
    assert coord2.voltage_log.days == coord.voltage_log.days and coord2.full_charge.last == coord.full_charge.last
    assert coord2._quiet_held == {"base_load": ("always-on load up", True)} and coord2._quiet_sent == {"peak_import"}, (coord2._quiet_held, coord2._quiet_sent)
    coord2._init_extras({"quiet": {"held": {"a": "junk", "b": ["m", 1], "c": [1, 2, 3]}, "sent": [1, "k"]}})   # damaged: what reads is kept
    assert coord2._quiet_held == {"b": ("m", True)} and coord2._quiet_sent == {"k"}
    coord2._init_extras({"quiet": {"held": [], "sent": 5}})
    assert coord2._quiet_held == {} and coord2._quiet_sent == set()
    coord2._init_extras({"quiet": "junk"})
    assert coord2._quiet_held == {} and coord2._quiet_sent == set()
    coord.set_config([], [], [])
    assert "a" not in coord.full_charge.first
    srv.close()
    print("E2E extras OK")


asyncio.run(main())
