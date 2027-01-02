"""Peak shaving with a battery that takes no order to discharge (#1383): held to save its charge, it is let go while the house is over its
import limit, and a hob going on and off there does not send it a command each time. As the zero-import one it is sent none at all (#1411). Nor does the hob where it
is to charge and has room under the limit only between the hob's turns (#1388). A charging power lowered only a little for the limit is
sent at once (#1402). One that is told its watts, and keeps each in a settings
memory that wears, is charged with less at once, and once that has come often, with more again only after ten minutes (#1390)."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
import time

from homeassistant.util import dt as dt_util
import custom_components.homepower.coordinator as C
import custom_components.homepower.manager as M
from custom_components.homepower.core.models import Actual, Desired, Mode
from custom_components.homepower.core.serde import device_from_dict, device_to_dict

M.async_get_clientsession = lambda hass: None        # no real network: the stand-in below takes the driver's place


class Cloud:
    """A battery that is told to hold or left to itself, and then gives the house up to 3 kW."""

    def __init__(self):
        self.mode, self.gives, self.sent, self.watts, self.powers = Mode.AUTO, 0, [], 0, []

    async def read(self):
        return Actual(online=True, soc=60, power_w=-self.gives, mode=self.mode, set_power_w=self.watts or None)

    async def apply(self, want):
        self.sent.append(want.mode)
        self.mode, self.watts = want.mode, want.power_w or 0
        self.powers.append(self.watts)

    async def close(self):
        pass


async def main():
    h = await _home.Home().start(batteries=())
    mgr, coord, hass = h.mgr, h.coord, h.hass
    mono, ahead = time.monotonic, 0.0
    bat = Cloud()

    async def cycle(use, seconds=10):
        """The house uses this much more than its sun gives."""
        nonlocal ahead
        ahead += seconds
        bat.gives = max(-3000, min(3000, use)) if bat.mode is Mode.AUTO else -(bat.watts or 3000) if bat.mode is Mode.CHARGE else 0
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
        for k in range(20):
            await cycle(5000 if k % 4 < 2 else 2000)
        assert len(bat.sent) > 8 and bat.mode is Mode.HOLD, bat.sent         # most of the day's commands are left: held again at once
        coord.budget._n["b"] = (dt_util.now().strftime("%Y-%m-%d"), 125)
        bat.sent.clear()
        for k in range(60):                                  # ten minutes of a hob: 20 s on, 20 s off
            await cycle(5000 if k % 4 < 2 else 2000)
        assert bat.sent == [Mode.AUTO], bat.sent
        day, sent = dt_util.now().strftime("%Y-%m-%d"), coord.budget.used("b", dt_util.now().strftime("%Y-%m-%d"))
        await mgr.save_runtime()
        again = M.HomePowerManager(hass)                     # after a restart: the day's commands are still counted (#1393)
        await again.async_load()
        assert sent >= 125 and C.HomePowerCoordinator(hass, coord.config_entry, again, *again.build()).budget.used("b", day) == sent, (sent, again.budget_data)
        assert await cycle(2000, 300) is Mode.AUTO and await cycle(2000, 290) is Mode.HOLD, bat.sent          # ten minutes after it was last needed
        assert bat.sent == [Mode.AUTO, Mode.HOLD], bat.sent

        # the zero-import battery: it takes no power, so it is left to its own control, which stores the sun and runs the hob (#1411)
        coord.apply_settings({"grid_import_entity": "sensor.grid", "zero_import_device": "b", "cooldown_s": 30})
        for _ in range(3):
            await cycle(1000, 700)
        bat.sent.clear()
        for k in range(20):
            assert await cycle(1500 if k % 4 < 2 else -1500) is Mode.AUTO
        assert bat.sent == [] and any("takes no power setting" in str(c) for c in coord.setup_check()), bat.sent

        # charged by a schedule near the import limit: stopped for the hob twice, it stays held for ten minutes (#1388)
        coord.apply_settings({"grid_import_entity": "sensor.grid", "import_limit_w": 6000, "cooldown_s": 30})
        await mgr.save_schedule({"id": "n", "name": "n", "device_ids": ["b"], "start": "00:00", "end": "23:59", "mode": "charge", "power_w": 3000, "target_soc": 100})
        coord.set_config(*mgr.build())
        coord.adapters[0].driver = bat
        for _ in range(3):
            await cycle(500, 700)
        assert bat.mode is Mode.CHARGE, bat.sent
        bat.sent.clear()
        for k in range(50):
            await cycle(3500 if k % 4 < 2 else 500)
        assert bat.sent == [Mode.HOLD, Mode.CHARGE, Mode.HOLD], bat.sent
        assert "leave no room" in coord._snap.devices["b"].reason, coord._snap.devices["b"].reason
        for _ in range(3):
            await cycle(500, 300)
        assert bat.mode is Mode.CHARGE, bat.sent
        # with peak shaving, and a hob that takes the house itself over the limit: let go for it, and neither charged nor let go each time (#1414)
        coord.apply_settings({"grid_import_entity": "sensor.grid", "import_limit_w": 4000, "peak_shaving": True, "cooldown_s": 30})
        coord.budget._n["b"] = (dt_util.now().strftime("%Y-%m-%d"), 125)
        bat.sent.clear()
        for k in range(50):
            await cycle(5000 if k % 4 < 2 else 500)
        assert bat.sent == [Mode.AUTO], bat.sent
        for _ in range(3):
            await cycle(500, 300)
        assert bat.mode is Mode.CHARGE, bat.sent

        # told its watts: a Sunsynk, and another make
        told = {}
        for kind in ("sunsynk_hybrid", "victron_gx_ess"):
            mgr.devices["b"] = device_to_dict(device_from_dict({
                "device_id": "b", "name": "Hybrid", "kind": kind, "control_enabled": True, "capacity_wh": 5000, "max_charge_w": 3000, "max_discharge_w": 3000,
                "min_soc": 10, "connection": {"host": "127.0.0.1", "port": 1}}))
            bat.mode, bat.watts, bat.sent = Mode.AUTO, 0, []
            coord.set_config(*mgr.build())
            coord.adapters[0].driver = bat
            coord.apply_settings({"grid_import_entity": "sensor.grid", "import_limit_w": 4000, "cooldown_s": 30})
            for _ in range(3):
                await cycle(500, 700)
            bat.sent.clear()
            powers = bat.powers = []
            for k in range(80):
                await cycle(3300 if k % 4 < 2 else 500)
            told[kind] = list(powers)
            for _ in range(70):
                await cycle(500)
            assert bat.watts == 3000, (kind, bat.watts)
            for use in [3300] * 3 + [500] * 12:
                await cycle(use)
            assert bat.watts == (700 if kind == "sunsynk_hybrid" else 3000), (kind, bat.watts)
            coord.set_override(["b"], Desired(Mode.CHARGE, 2500), 30)
            for _ in range(5):
                await cycle(500)
            assert bat.watts == 2500, (kind, bat.watts)                 # by hand: within the minute, without the wait of ten
            coord.clear_override()
            # a little less waits for the cooldown, and is lowered once, not at every cycle until then: more is given at once after it
            coord._lowered_at = {}
            coord.apply_settings({"grid_import_entity": "sensor.grid", "import_limit_w": 4000, "cooldown_s": 120})
            for asked, n in ((1500, 2), (1450, 14), (2500, 2)):
                await mgr.save_schedule({"id": "n", "name": "n", "device_ids": ["b"], "start": "00:00", "end": "23:59", "mode": "charge", "power_w": asked, "target_soc": 100})
                coord.set_config(*mgr.build())
                coord.adapters[0].driver = bat
                for _ in range(n):
                    await cycle(500)
            assert bat.watts > 2400 and len(coord._lowered_at["b"]) == 2, (kind, bat.watts, coord._lowered_at)
            await mgr.save_schedule({"id": "n", "name": "n", "device_ids": ["b"], "start": "00:00", "end": "23:59", "mode": "charge", "power_w": 3000, "target_soc": 100})
            coord.set_config(*mgr.build())
            coord.adapters[0].driver = bat
            coord.apply_settings({"grid_import_entity": "sensor.grid", "import_limit_w": 4000, "cooldown_s": 30})
            if kind == "sunsynk_hybrid":
                continue
            # the house uses a little more: 200 W less is sent in the same cycle, not after the cooldown; and back up without hurry (#1402)
            coord.apply_settings({"grid_import_entity": "sensor.grid", "import_limit_w": 4000, "cooldown_s": 300})
            for _ in range(70):
                await cycle(1000)
            had = bat.watts
            assert had > 2800, (kind, had)
            await cycle(4000 - had + 200)
            assert bat.watts == had - 200, (kind, had, bat.watts)
            for _ in range(5):
                await cycle(1000)
            assert bat.watts == had - 200, (kind, had, bat.watts)
        assert sum(a > b for a, b in zip(told["sunsynk_hybrid"], told["sunsynk_hybrid"][1:])) == 6 and len(told["victron_gx_ess"]) > 2 * len(told["sunsynk_hybrid"]), told
    finally:
        time.monotonic = mono
        await h.stop()
    print("PEAK SHAVING ON ITS OWN CONTROL OK")


asyncio.run(main())
