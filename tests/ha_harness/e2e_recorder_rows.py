"""How often the sensors write a state, each one a row in Home Assistant's database (#765): lifetime totals and a solar input's
voltage and current once a minute at most, everything else as it changes; a total going back, or a reading that comes or goes,
at once."""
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
    finally:
        S.time = real
        await h.stop()
    print("RECORDER ROWS OK")


asyncio.run(main())
