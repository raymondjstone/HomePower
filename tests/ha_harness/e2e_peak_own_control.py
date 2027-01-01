"""Peak shaving with a battery that takes no order to discharge (#1383): held to save its charge, it is let go while the house is over its
import limit, and a hob going on and off there does not send it a command each time."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
import time
import custom_components.homepower.manager as M
from custom_components.homepower.core.models import Actual, Mode
from custom_components.homepower.core.serde import device_from_dict, device_to_dict

M.async_get_clientsession = lambda hass: None        # no real network: the stand-in below takes the driver's place


class Cloud:
    """A battery that is told to hold or left to itself, and then gives the house up to 3 kW."""

    def __init__(self):
        self.mode, self.gives, self.sent = Mode.AUTO, 0, []

    async def read(self):
        return Actual(online=True, soc=60, power_w=-self.gives, mode=self.mode)

    async def apply(self, want):
        self.sent.append(want.mode)
        self.mode = want.mode

    async def close(self):
        pass


async def main():
    h = await _home.Home().start(batteries=())
    mgr, coord, hass = h.mgr, h.coord, h.hass
    mono, ahead = time.monotonic, 0.0
    bat = Cloud()

    async def cycle(use, seconds=10):
        nonlocal ahead
        ahead += seconds
        bat.gives = min(3000, use) if bat.mode is Mode.AUTO else 0
        hass.states.async_set("sensor.grid", str(use - bat.gives), {"unit_of_measurement": "W", "device_class": "power"}, force_update=True)
        await coord._async_update_data()
        return bat.mode
    try:
        time.monotonic = lambda: mono() + ahead
        mgr.devices["b"] = device_to_dict(device_from_dict({
            "device_id": "b", "name": "Cloud battery", "kind": "ecoflow_stream_ultra_x", "control_enabled": True, "capacity_wh": 5000, "max_charge_w": 3000,
            "max_discharge_w": 3000, "min_soc": 10, "connection": {"sn": "SN01", "access_key": "a", "secret_key": "b", "region": "eu"}}))
        coord.set_config(*mgr.build())
        mgr.confirmed.add("b")
        coord.adapters[0].driver = bat
        assert Mode.DISCHARGE not in coord.adapters[0].config.caps.supported_modes
        coord.apply_settings({"grid_import_entity": "sensor.grid", "peak_shaving": True, "import_limit_w": 4000, "save_for_peak": True, "cooldown_s": 30,
                              "price_peak": .3, "price_offpeak": .1, "offpeak_start": "00:00", "offpeak_end": "23:59", "offpeak_auto": False})
        for _ in range(4):
            await cycle(2000)
        assert bat.mode is Mode.HOLD, (bat.sent, coord._snap.devices["b"].reason)
        bat.sent.clear()
        for k in range(60):                                  # ten minutes of a hob: 20 s on, 20 s off
            await cycle(5000 if k % 4 < 2 else 2000)
        assert bat.sent == [Mode.AUTO], bat.sent
        assert await cycle(2000, 300) is Mode.AUTO and await cycle(2000, 290) is Mode.HOLD, bat.sent          # ten minutes after it was last needed
        assert bat.sent == [Mode.AUTO, Mode.HOLD], bat.sent
    finally:
        time.monotonic = mono
        await h.stop()
    print("PEAK SHAVING ON ITS OWN CONTROL OK")


asyncio.run(main())
