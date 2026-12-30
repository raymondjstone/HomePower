"""A battery through another integration's entities that shows a new mode only at its next refresh, as Solis Modbus does (#562):
Test control waits for it, the discharge power goes to its own set point, and a force that ended by itself is sent again."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
import types

import custom_components.homepower.coordinator as C
from custom_components.homepower.core.models import Desired, Mode

MODE, CHG, DIS = "select.rc_force", "number.rc_charge", "number.rc_discharge"
NONE, CHARGE, DISCHARGE = "None", "Force Charge", "Force Discharge"


class Inverter:
    """The set points show at once; the select shows what was chosen only `lag` seconds later."""
    def __init__(self, hass, lag):
        self.hass, self.lag, self.now, self.due, self.sent = hass, lag, 0.0, [], []
        hass.states.async_set("sensor.soc", "50")
        hass.states.async_set("sensor.power", "0", {"unit_of_measurement": "W"})
        for e in (CHG, DIS):
            hass.states.async_set(e, "1500", {"unit_of_measurement": "W"})
        self.show(NONE)
        hass.services.async_register("number", "set_value", self.number)
        hass.services.async_register("select", "select_option", self.select)

    def show(self, option):
        self.hass.states.async_set(MODE, option, {"options": [NONE, CHARGE, DISCHARGE]})

    async def number(self, call):
        self.sent.append((call.data["entity_id"], call.data["value"]))
        self.hass.states.async_set(call.data["entity_id"], str(call.data["value"]), {"unit_of_measurement": "W"})

    async def select(self, call):
        self.sent.append((MODE, call.data["option"]))
        self.due.append((self.now + self.lag, call.data["option"]))

    async def sleep(self, s):
        self.now += s
        for t, option in [d for d in self.due if d[0] <= self.now]:
            self.show(option)
        self.due = [d for d in self.due if d[0] > self.now]


async def main():
    h = await _home.Home().start(batteries=())
    mgr, coord = h.mgr, h.coord
    real = C.asyncio
    try:
        inv = Inverter(h.hass, 30)
        await mgr.save_device({"device_id": "solis", "name": "Solis", "kind": "custom", "capacity_wh": 10000, "max_charge_w": 5000,
                               "max_discharge_w": 5000, "min_soc": 10, "control_enabled": True,
                               "entities": {"soc": "sensor.soc", "power": "sensor.power", "mode": MODE, "set_power": CHG, "set_power_discharge": DIS},
                               "mode_map": {"auto": NONE, "charge": CHARGE, "discharge": DISCHARGE, "hold": NONE}})
        await coord.async_refresh()
        assert coord.diagnostics()["solis"]["actual_mode"] == "auto / hold", coord.diagnostics()["solis"]
        C.asyncio = types.SimpleNamespace(**{**vars(real), "sleep": inv.sleep})
        res = await coord.test_control("solis")
        assert res["ok"], res
        assert inv.now >= 60 and (MODE, CHARGE) in inv.sent and inv.sent[-1] == (MODE, NONE), (inv.now, inv.sent)
        # one that never shows it still fails, in a bounded time
        inv.lag, inv.now, inv.due = 1e9, 0.0, []
        res = await coord.test_control("solis")
        assert not res["ok"] and inv.now < 120, (inv.now, res)
        # and one that never goes back to its own control is not called handed back
        inv.lag, inv.now, inv.due = 0, 0.0, []
        ad = next(a for a in coord.adapters if a.config.device_id == "solis")
        send = ad.apply

        async def no_auto(want):
            if want.mode is not Mode.AUTO:
                await send(want)
        ad.apply = no_auto
        res = await coord.test_control("solis")
        ad.apply = send
        assert [s["ok"] for s in res["steps"] if not s.get("info")][-2:] == [True, False], res
        C.asyncio = real

        # in normal control: the discharge power goes to its own set point; a force that timed out is sent again
        inv.show(NONE); inv.sent.clear()
        coord.set_override(["solis"], Desired(Mode.DISCHARGE, 900), 30)
        await coord._async_update_data()
        assert inv.sent == [(DIS, 900), (MODE, DISCHARGE)], inv.sent
        inv.show(DISCHARGE); inv.sent.clear()
        await coord._async_update_data()
        assert not inv.sent, inv.sent
        inv.show(NONE)
        coord._snap.devices["solis"].last_apply = None
        await coord._async_update_data()
        assert (MODE, DISCHARGE) in inv.sent, inv.sent

        # unavailable when safe mode is switched on: not taken as handed back, and handed back when it is there again (#829)
        inv.show(DISCHARGE)
        await coord._async_update_data()
        assert "solis" in mgr.forced
        for e in (MODE, "sensor.soc"):
            h.hass.states.async_set(e, "unavailable")
        await mgr.set_safe(True)
        assert "solis" in mgr.forced
        await coord._async_update_data()
        h.hass.states.async_set("sensor.soc", "50"); inv.show(DISCHARGE); inv.sent.clear()
        coord._snap.devices["solis"].last_apply = None
        await coord._async_update_data()
        assert (MODE, NONE) in inv.sent, inv.sent
        inv.show(NONE)
        await coord._async_update_data()
        assert "solis" not in mgr.forced
        await mgr.set_safe(False)
        await mgr.set_paused(False)
        coord.clear_override()

        # no Hold, and a charge it is neither charged nor discharged at in a test: said, nothing sent (#565)
        await mgr.save_device({"device_id": "solis", "name": "Solis", "kind": "custom", "capacity_wh": 10000, "max_charge_w": 5000,
                               "max_discharge_w": 5000, "min_soc": 95, "control_enabled": True,
                               "entities": {"soc": "sensor.soc", "power": "sensor.power", "mode": MODE, "set_power": CHG, "set_power_discharge": DIS},
                               "mode_map": {"auto": NONE, "charge": CHARGE, "discharge": DISCHARGE}})
        h.hass.states.async_set("sensor.soc", "97")
        await coord.async_refresh()
        inv.sent.clear()
        res = await coord.test_control("solis")
        assert not res["ok"] and res["steps"][-1]["name"] == "something to try" and "no Hold" in res["steps"][-1]["detail"] and not inv.sent, res
        assert "solis" not in coord.testing

        # one that can only be read (EcoFlow through EcoFlow-Cloud): said, whatever is allowed, and nothing sent (#944)
        await mgr.save_device({"device_id": "delta", "name": "Delta", "kind": "ecoflow_cloud_delta_pro_3", "capacity_wh": 4000, "max_charge_w": 2000,
                               "max_discharge_w": 2000, "control_enabled": True, "entities": {"soc": "sensor.soc"}})
        await mgr.save_schedule({"id": "all", "start": "00:00", "end": "23:59", "mode": "discharge", "device_ids": []})
        seen = coord.preview_view(24)["segments"]          # (left alone, so not in the plan either, #945)
        assert not seen["delta"] and seen["solis"], seen
        # nothing said of it asks for control to be turned on: it has none (#952)
        await mgr.save_device({**mgr.devices["delta"], "control_enabled": False})
        told = coord.view()
        assert told["devices"]["delta"]["report"] is None and "only be read" in told["devices"]["delta"]["why"], told["devices"]["delta"]
        assert mgr.warnings_for("schedule", {"mode": "hold", "device_ids": ["delta"]}) == ["Delta can only be read: HomePower cannot send it anything, so this does nothing to it."]
        await mgr.save_schedule({"id": "mine", "start": "00:00", "end": "23:59", "mode": "hold", "device_ids": ["delta"]})
        idle = next(x for x in coord.view()["setup"] if x["key"] == "idle_schedule:mine")
        assert "only be read" in idle["detail"], idle
        await mgr.delete_schedule("mine")
        await mgr.save_schedule({"id": "gone", "start": "00:00", "end": "23:59", "mode": "charge", "device_ids": [], "presence": "away"})
        now_on = {k: v["active_schedules"] for k, v in coord.view()["devices"].items()}      # (at home: the away one is not on)
        assert now_on["delta"] == [] and now_on["solis"] == ["all"], now_on
        assert coord.view()["devices"]["delta"]["skips"] == ["all", "gone"] and "all" not in coord.view()["devices"]["solis"]["skips"]      # (#953)
        await mgr.set_away(True)
        assert coord.view()["devices"]["solis"]["active_schedules"] == ["all", "gone"]
        await mgr.set_away(False)
        await mgr.delete_schedule("all")
        await mgr.delete_schedule("gone")
        res = await coord.test_control("delta")
        assert not res["ok"] and len(res["steps"]) == 1 and "read only" in res["steps"][0]["detail"] and not inv.sent, res
        # the form's Minimum SOC box left empty: 10 %, not 0 (#1133)
        await mgr.save_device({**mgr.devices["solis"], "min_soc": ""})
        assert mgr.devices["solis"]["min_soc"] == 10, mgr.devices["solis"]
    finally:
        C.asyncio = real
        await h.stop()
    print("ENTITY BATTERY LAG OK")


asyncio.run(main())
