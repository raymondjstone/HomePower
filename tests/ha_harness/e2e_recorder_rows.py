"""How often the sensors write a state, each one a row in Home Assistant's database (#765): lifetime totals and a solar input's
voltage and current once a minute at most, everything else as it changes; a total going back, or a reading that comes or goes,
at once. A target when what it says changes, not its attributes' charge and power (#767). With the setting, a power once it has
moved far enough, or after a minute (#768)."""
import asyncio
from dataclasses import replace

import _home  # noqa: F401 - the paths, and the simulated batteries
from custom_components.homepower import sensor as S


async def main():
    h = await _home.Home().start()
    c, clock = h.coord, [1000.0]
    real, S.time = S.time, type("T", (), {"monotonic": staticmethod(lambda: clock[0])})
    try:
        def watched(ent):
            """The entity with its writes recorded instead of sent to Home Assistant."""
            wrote = []
            ent.async_write_ha_state = lambda: wrote.append(ent.native_value if ent.available else "unavailable")
            return ent, wrote

        def cycle(ent, seconds=10):
            clock[0] += seconds
            ent._handle_coordinator_update()

        total, wrote = watched(S.EnergyTotal(c, h.entry, "grid_in", "grid_energy_imported"))
        for i in range(360):                                   # an hour of 10 s cycles, a watt-hour or so each
            c.meter.totals["grid_in"] = 5 + i * 0.002
            cycle(total)
        assert len(wrote) == 60 and wrote == sorted(wrote), len(wrote)
        assert 5 + 359 * 0.002 - wrote[-1] < 0.013             # never more than a minute behind
        c.meter.totals["grid_in"] = 0.5                        # a restored backup: gone back
        cycle(total)
        assert wrote[-1] == 0.5 and len(wrote) == 61
        ok, c.last_update_success = c.last_update_success, False
        cycle(total)
        assert wrote[-1] == "unavailable" and len(wrote) == 62
        cycle(total)
        assert len(wrote) == 62
        c.last_update_success = ok
        cycle(total)
        assert wrote[-1] == 0.5 and len(wrote) == 63
        print("total    : 60 rows an hour instead of 360; going back, unavailable and back at once")

        money, wrote = watched(S.MoneyTotal(c, h.entry, S.MONEY_SAVED, "savings_total"))
        for i in range(12):                                    # charging from the grid: savings fall for hours, each cycle
            c.meter.totals[S.MONEY_SAVED] = 9 - i * 0.001
            cycle(money)
        assert len(wrote) == 2, wrote
        print("money    : a falling total is no reset")

        strings = {k: watched(S.PvString(c, h.entry, "a", "A", 0, k)) for k in ("voltage", "current", "power")}
        shown = [c.shown_actuals()["a"]]
        for ent, _w in strings.values():
            ent._actual = lambda: shown[0]
        for i in range(12):
            shown[0] = replace(shown[0], pv_strings=((400.0 + i, 5.0),))
            for ent, _w in strings.values():
                cycle(ent, 0)
            clock[0] += 10
        assert {k: len(w) for k, (_e, w) in strings.items()} == {"voltage": 2, "current": 2, "power": 12}
        shown[0] = replace(shown[0], pv_strings=())                                 # no longer read: said at once
        cycle(strings["voltage"][0], 0)
        assert strings["voltage"][1][-1] is None
        print("solar    : an input's voltage and current each minute, its power as it changes")

        target, wrote = watched(S.BatteryTarget(c, h.entry, "a", "A"))
        view = {"a": {"decision": "auto", "mode": "auto", "online": True, "power_w": 0, "soc": 50}}
        c.devices_view = lambda now=None, only=None: view
        for i in range(12):
            view["a"].update(power_w=i, soc=50 + i / 10)
            cycle(target)
        assert len(wrote) == 2, wrote
        view["a"].update(override={"mode": "charge"})          # what it is told to do changes: at once
        cycle(target)
        assert len(wrote) == 3
        print("target   : at once when the decision changes, each minute for the charge level and power")

        power, wrote = watched(S.BatteryDevicePower(c, h.entry, "a", "A"))
        whole, card = watched(S.HomeBattery(c, h.entry))
        whole._fig = lambda: {"soc": 50.0, "power_w": view["a"]["power_w"]}

        def at(w, seconds=10):
            power._actual = lambda: replace(shown[0], power_w=w, online=True)
            view["a"]["power_w"] = w
            cycle(power, seconds)
            whole._handle_coordinator_update()
        for w in (500, 501, 502, 503):
            at(w)
        assert len(wrote) == len(card) == 4, (wrote, card)     # the setting off: every change, as ever
        c.apply_settings({**c.raw_settings, "power_step_w": 20} if hasattr(c, "raw_settings") else {"power_step_w": 20})
        assert c.settings.power_step_w == 20
        wrote.clear(); card.clear()
        for w in (510, 519, 505, 530, 545, 0, 5, 0):
            at(w)
        assert wrote == [510, 530, 0, 5, 0] and len(card) == 5, (wrote, card)      # 20 W on from the last one written; from and to 0
        for w in (3, 4, 5, 6, 7, 8, 9):
            at(w)
        assert wrote[5:] == [3, 9] and len(card) == 7, (wrote, card)               # and within a minute whatever it moved
        at(None)
        at(None)
        assert wrote[7:8] == [None] and len(card) == 8, (wrote, card)
        print("setting  : a power by 20 W steps, starting and stopping at once, the rest within a minute; off: every change")
    finally:
        S.time = real
        await h.stop()
    print("RECORDER ROWS OK")


asyncio.run(main())
