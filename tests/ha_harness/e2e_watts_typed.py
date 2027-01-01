"""Kilowatts typed in a box that takes watts (#1015): refused by every way of saving them, and nothing saved."""
import _home
import asyncio

from custom_components.homepower.core.serde import ValidationError
from custom_components.homepower.options_flow import HomePowerOptionsFlow


async def refused(job) -> str:
    try:
        await job
    except ValidationError as err:
        return str(err)
    raise AssertionError("it was saved")


async def main():
    h = await _home.Home().start()
    mgr = h.mgr
    try:
        raw = dict(mgr.devices["a"])
        assert "2.4 kW enter 2400" in await refused(mgr.save_device({**raw, "max_charge_w": 2.4}))
        assert mgr.devices["a"] == raw
        night = {"id": "n", "device_ids": ["a"], "start": "01:00", "end": "05:00", "mode": "charge", "power_w": 3}
        assert "3 kW enter 3000" in await refused(mgr.save_schedule(night))
        goal = {"id": "g", "device_ids": ["a"], "target_soc": 90, "by": "07:00", "max_power_w": 5}
        assert "5 kW enter 5000" in await refused(mgr.save_goal(goal))
        assert not mgr.schedules and not mgr.goals
        assert "12 kW enter 12000" in await refused(mgr.save_scene({"name": "Guests", "settings": {"import_limit_w": 12}}))
        assert "Guests" not in mgr.scenes
        await mgr.save_scene({"name": "Guests", "settings": "none"})             # (no limits in it)
        mgr.schedules["n"] = night                                   # one saved before the check: may still be edited
        await mgr.save_schedule({**night, "end": "06:00"})
        assert mgr.schedules["n"]["end"] == "06:00"
        print("saved    : refused for a battery, a schedule and a goal")

        flow = HomePowerOptionsFlow()
        flow.hass, flow.handler = h.hass, "e1"
        got = await flow.async_step_settings({"import_limit_w": 15})
        assert got["errors"] == {"base": "invalid"} and got["step_id"] == "settings" and "15 kW enter 15000" in got["description_placeholders"]["error"], got
        print("Configure: refused")
    finally:
        await h.stop()


asyncio.run(main())
print("watts typed ok")
