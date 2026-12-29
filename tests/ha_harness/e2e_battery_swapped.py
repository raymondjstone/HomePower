"""A battery edited while HomePower holds it (#1012): the one held until now is handed back when its commands go elsewhere, and
what was saved from it is never written to another battery."""
import _home
import asyncio
import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from custom_components.homepower.core.models import Desired, Mode


async def main():
    h = await _home.Home().start(batteries=("a", "spare"))
    mgr, coord, first, second = h.mgr, h.coord, h.fakes["a"], h.fakes["spare"]
    try:
        at_spare = dict(mgr.devices["spare"]["connection"])
        await mgr.delete_device("spare")
        raw, held = dict(mgr.devices["a"]), lambda dev: dev.hold[10064] != 0

        async def hold():
            coord.set_override(["a"], Desired(Mode.CHARGE, 900), 30)
            await coord.async_refresh()

        await hold()
        assert held(first) and "a" in mgr.forced and mgr.ecoflow_orig.get("a")
        # a change that sends the commands nowhere else: stays held
        await mgr.save_device({**raw, "name": "Attic"})
        await coord.async_refresh()
        assert held(first) and "a" in mgr.forced
        print("renamed  : stays held")

        # another battery at another address: the first handed back, the second then held with its own settings saved
        moved = {**raw, "connection": at_spare}
        await mgr.save_device(moved)
        assert not held(first), "the battery replaced was left forced"
        await coord.async_refresh()
        await coord.async_refresh()
        assert held(second) and not held(first)
        print("replaced : the old one is on its own control, the new one held")

        # the one held no longer answers (it got a new address): its saved settings go with it
        kept = dict(mgr.ecoflow_orig["a"])
        coord._snap.devices["a"].actual = type(coord._snap.devices["a"].actual)(online=False)
        coord.clear_override()
        asked = len(second.writes) if hasattr(second, "writes") else None
        await mgr._let_go(mgr.devices["a"], raw)
        assert mgr.ecoflow_orig["a"] == kept and "a" in mgr.forced and held(second)
        assert asked is None or len(second.writes) == asked
        print("moved    : its saved settings are kept")

        # read another way, or another serial number: what was saved means nothing there
        mgr.confirmed.add("a")
        await mgr._let_go(mgr.devices["a"], {**raw, "kind": "sungrow_sh", "driver": "sungrow", "connection": {"host": "10.0.0.5"}})
        assert "a" not in mgr.ecoflow_orig and "a" not in mgr.confirmed
        print("make     : another make never gets them")

        # what one was last seen at says nothing of the next: its 0 °C may be a register with no value (#1027)
        def adapter(did, kind):
            return SimpleNamespace(config=replace(coord.adapters[0].config, device_id=did, kind=kind))
        real, coord.adapters = list(coord.adapters), [adapter("a", "anker_x1"), adapter("b", "anker_x1")]
        now, coord.adapters = coord.adapters, real
        for did in ("a", "b"):
            assert not coord.zero_seen.real(did, 2.0) and coord.zero_seen.real(did, 0.0)
        coord.adapters = now
        coord._why_sig["b"] = ("auto", 0, "")
        # every alert about one battery that the code can raise goes with it (#1028)
        code = "".join(f.read_text(encoding="utf8") for f in (Path(__file__).parents[2] / "custom_components/homepower").glob("coord_alerts.py"))
        about = {k for k in re.findall(r'checks\[f"([a-z]+):\{did\}', code)}
        assert {"handback", "alarm", "pv", "health"} <= about, about
        for kind in about:
            coord.alerts._raised.add(f"{kind}:b" + (":1" if kind in ("alarm", "pv") else ""))
        coord.set_config([adapter("a", "anker_x1")], [], [])
        assert not [k for k in coord.alerts.active() if ":b" in k], coord.alerts.active()
        assert coord.zero_seen.real("a", 0.0) and not coord.zero_seen.real("b", 0.0) and "b" not in coord._why_sig
        coord.set_config([adapter("a", "sungrow_sh")], [], [])
        assert not coord.zero_seen.real("a", 0.0)
        coord.set_config(*mgr.build())
        print("cold     : the last temperature goes with the battery")

        # a restored backup with another address
        coord._snap.devices["a"].actual = type(coord._snap.devices["a"].actual)(online=True)
        got = await mgr.import_all({"homepower_export": 1, "devices": [raw]}, h.entry)
        assert not held(second) and mgr.devices["a"]["connection"]["port"] == raw["connection"]["port"], got
        print("restored : handed back first")

        # an expansion pack added (#1013): what was measured is of the smaller battery, and no loss of capacity
        now, size = mgr.devices["a"], mgr.devices["a"]["capacity_wh"]
        runs = [("2026-12-0%d" % n, float(size), kind) for n in range(1, 4) for kind in (1, -1)]
        coord.capacity.est["a"] = list(runs)
        await mgr.save_device({**now, "capacity_wh": round(size * 1.05)})
        assert coord.capacity.est["a"] == runs                     # (set to match it better: kept)
        await mgr.save_device({**now, "capacity_wh": size * 2})
        assert "a" not in coord.capacity.est
        print("bigger   : its capacity is measured again")
    finally:
        await h.stop()


asyncio.run(main())
print("battery swapped ok")
