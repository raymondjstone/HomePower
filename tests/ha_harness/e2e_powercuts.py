"""Power cuts the network operator lists (#886) against real Home Assistant: nothing asked while off; asked once an hour, a failed
look and a restart included; Refresh at most once a minute; every page of a paged list or none; the postcode sent nowhere, and in no
file made for sharing."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
import json
from datetime import datetime
from types import SimpleNamespace
from homeassistant.helpers import aiohttp_client
from custom_components.homepower import coord_powercuts as CP, diagnostics, websocket_api as W
from custom_components.homepower.core import powercuts as pc
from custom_components.homepower.core.serde import ValidationError

HOME = "EH14 2BN"


def sp(*rows): return json.dumps({"returnValue": list(rows)}).encode()
def row(ref, places, **kw): return {"incidentReference": ref, "postcodeList": places, "status": "Live Power Cut", "createdDate": "2026-12-26 12:02:39", **kw}


class Resp:
    def __init__(self, status, body): self.status, self.body = status, body
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def read(self): return self.body
    content = property(_home.Body)


async def refused(job, words):
    try:
        await job
    except ValidationError as err:
        assert words in str(err), err
        return
    raise AssertionError(f"not refused: {words}")


async def main():
    h = await _home.Home().start()
    hass, coord, entry = h.hass, h.coord, h.entry
    clock = {"t": 1_800_000_000.0}
    CP._time = SimpleNamespace(time=lambda: clock["t"])
    asked, answers = [], []

    class Session:
        def request(self, method, url, data=None, headers=None, timeout=None):
            asked.append((method, url, data, headers))
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
    aiohttp_client.async_get_clientsession = lambda hass: Session()

    out = {}
    conn = SimpleNamespace(user=SimpleNamespace(is_admin=True), send_result=lambda i, res=None: out.update(r=("ok", res)),
                           send_error=lambda i, c, m: out.update(r=(c, m)))
    hass.data.setdefault("websocket_api", {})
    W.async_register(hass)

    async def call(type_, **kw):
        handler, schema = hass.data["websocket_api"][type_]
        msg = {"id": 1, "type": type_, **kw}
        out.clear()
        handler(hass, conn, msg if schema is False else schema(msg))
        while "r" not in out:
            await asyncio.sleep(0.01)
        return out["r"]

    # ---- off without both: nothing asked, no view
    for cfg in ({}, {"dno": "SP"}, {"dno_postcode": HOME}):
        coord.apply_settings(cfg)
        await coord._refresh_powercuts()
        assert not asked and coord.view()["powercuts"] is None
        await refused(coord.powercuts_refresh(), "save your network operator")
    assert set(coord.view()["dnos"]) == set(pc.DNOS)

    # ---- on: every page read, the postcode in none of the requests
    coord.apply_settings({"dno": "SP", "dno_postcode": HOME})
    v = coord.view()["powercuts"]
    assert v["received"] is None and v["asked"] is None and v["status"] is None and v["manual_from"] is None and v["next"] is None
    answers[:] = [Resp(200, sp(row("A", "EH14 2BN, EH14 2BP"), row("B", "EH14 2BP"))), Resp(200, sp(row("C", "G1 1AA"))), Resp(200, sp())]
    await coord._refresh_powercuts()
    assert len(asked) == 3 and all(m == "POST" and hd["User-Agent"].startswith("Postman") for m, _, _, hd in asked)
    assert [json.loads(json.loads(d)["params"]["paramsJson"])["pageNumber"] for _, _, d, _ in asked] == [1, 2, 3]
    assert "2BN" not in repr(asked)
    v = coord.view()["powercuts"]
    assert v["status"] == "cut" and [c["ref"] for c in v["cuts"]] == ["A"] and [c["ref"] for c in v["near"]] == ["B"] and v["total"] == 3 and not v["old"], v
    assert "postcodes" not in v["cuts"][0] and v["cuts"][0]["reported"].startswith("2026-12-26T12:02")
    json.dumps(v)
    print("read      :", v["status"], v["received"], "next", v["next"])

    # ---- not again within the hour by itself, nor within a minute with the button
    clock["t"] += 59
    await coord._refresh_powercuts()
    await refused(coord.powercuts_refresh(), "less than a minute ago")
    assert len(asked) == 3
    clock["t"] += 1
    answers[:] = [Resp(503, b"")]
    r = await call("homepower/powercuts/refresh")
    v = r[1]
    assert len(asked) == 4 and "503" in v["error"] and v["status"] == "cut" and v["received"] != v["asked"], v       # the last list stands
    assert [round(datetime.fromisoformat(v[k]).timestamp() - clock["t"]) for k in ("asked", "manual_from", "next")] == [0, 60, 3600], v
    clock["t"] += 20.5
    await refused(coord.powercuts_refresh(), "try again in 40 s")
    clock["t"] -= 20.5
    clock["t"] += 3599
    await coord._refresh_powercuts()
    assert len(asked) == 4                                             # a failed look counts too
    clock["t"] += 1
    answers[:] = [Resp(200, sp(row("A", HOME))), TimeoutError()]
    await coord._refresh_powercuts()
    v = coord.powercuts_view()
    assert len(asked) == 6 and v["error"] == "no answer in time" and v["total"] == 3, v          # half a list is no list
    clock["t"] += 3600
    answers[:] = [Resp(200, bytes(pc.MAX_BYTES + 1))]
    await coord._refresh_powercuts()
    assert "too long to read" in coord.powercuts_view()["error"] and coord.powercuts_view()["total"] == 3
    clock["t"] += 60
    answers[:] = [Resp(200, b"<html>")]
    await coord._refresh_powercuts(manual=True)
    v = coord.powercuts_view()
    assert "something other than" in v["error"] and not v["old"], v
    clock["t"] += 3600
    answers[:] = [Resp(200, sp(row("A", HOME)))] * (pc.MAX_PAGES + 1)
    before = len(asked)
    await coord._refresh_powercuts()
    assert len(asked) - before == pc.MAX_PAGES
    assert "does not end" in coord.powercuts_view()["error"] and coord.powercuts_view()["old"]
    print("failures  : the last list stands, the reason said")

    # ---- a restart does not ask again; another operator is asked at once, but not by the button within the minute
    n = len(asked)
    coord._init_powercuts()
    await coord._refresh_powercuts()
    assert len(asked) == n and coord.powercuts_view()["total"] == 3
    coord.apply_settings({"dno": "NPG", "dno_postcode": HOME})
    await refused(coord.powercuts_refresh(), "less than a minute")
    hold = asyncio.Event()

    class Slow(Resp):
        async def read(self):
            await hold.wait()
            return self.body
    answers[:] = [Slow(200, b"[]")]
    job = asyncio.create_task(coord._refresh_powercuts())
    while len(asked) == n:
        await asyncio.sleep(0.01)
    assert coord.powercuts_view()["busy"]
    await coord._refresh_powercuts()                                   # a cycle meanwhile: not asked twice
    await refused(coord.powercuts_refresh(), "already being read")
    hold.set()
    await job
    v = coord.powercuts_view()
    assert len(asked) == n + 1 and asked[-1][0] == "GET" and v["status"] == "clear" and v["total"] == 0 and not v["error"], v
    print("operators : each asked on its own hour")

    # ---- HomePower removed while the operator still answers the button: the erased file does not come back (#894)
    import os
    kept = hass.config.path(".storage", CP.POWERCUTS_KEY)
    clock["t"] += 3600
    hold.clear()
    n = len(asked)
    answers[:] = [Slow(200, b"[]")]
    job = asyncio.create_task(coord.powercuts_refresh())
    while len(asked) == n:
        await asyncio.sleep(0.01)
    assert os.path.exists(kept)
    coord._closing = True
    await coord._pc_store.async_remove()
    hold.set()
    await job
    assert not os.path.exists(kept)
    coord._closing = False

    # ---- a damaged file, and a view that fails, get in the way of nothing
    from homeassistant.helpers import storage
    real = storage.Store.async_load
    async def broken(self): raise ValueError("damaged")
    storage.Store.async_load = broken
    coord._init_powercuts()
    answers[:] = [Resp(200, json.dumps([{"Reference": "R", "Postcode": HOME, "NatureOfOutage": "Planned", "Reason": "at EH14 2BN"}]).encode())]
    await coord._refresh_powercuts()
    storage.Store.async_load = real
    assert coord.powercuts_view()["status"] == "planned"
    coord.powercuts_view, keep = (lambda: 1 / 0), coord.powercuts_view
    assert coord.view()["powercuts"] is None
    del coord.powercuts_view
    assert keep()["status"] == "planned"

    # ---- planned work given as a day only is shown as that day
    coord.apply_settings({"dno": "ENW", "dno_postcode": HOME})
    answers[:] = [Resp(200, json.dumps({"Items": [{"faultNumber": "WR 1", "faultType": "Planned Work", "date": "2026-12-29T00:00:00", "AffectedPostcodes": f" {HOME}"}]}).encode())]
    await coord._refresh_powercuts()
    v = coord.powercuts_view()
    assert v["status"] == "planned" and v["cuts"][0]["start"] == "2026-12-29", v
    assert "includeFuturePlanned=true" in asked[-1][1]
    coord.apply_settings({"dno": "NPG", "dno_postcode": HOME})

    # ---- every cut the operator lists (#887): with a postcode, and without one
    clock["t"] += 3600
    n = len(asked)
    coord.apply_settings({"dno": "SP", "dno_postcode": HOME, "dno_all": True})
    answers[:] = [Resp(200, sp(row("P", "G1 1AA", isPlanned=True), row("A", "eh142bn"), row("F", "KY1 1AA, KY2"))), Resp(200, sp())]
    await coord._refresh_powercuts()
    v = coord.powercuts_view()
    assert [c["ref"] for c in v["cuts"]] == ["A"] and [c["ref"] for c in v["all"]] == ["A", "F", "P"] and v["all"][1]["areas"] == ["KY1", "KY2"], v
    assert coord.powercuts_view()["all"] is v["all"]                   # made once for each list
    coord.apply_settings({"dno": "SP", "dno_all": True})
    v = coord.view()["powercuts"]
    assert v["status"] is None and v["cuts"] == v["near"] == [] and len(v["all"]) == v["total"] == 3 and len(asked) == n + 2, v
    # ---- one part of the operator's area (#1366): the list kept to it, a cut for the home's own postcode shown all the same
    assert v["part"] == "" and set(coord.view()["dno_parts"]) == set(pc.PARTS)
    coord.apply_settings({"dno": "SP", "dno_all": True, "dno_part": "SPM"})
    assert coord.powercuts_view()["all"] == [] and coord.powercuts_view()["total"] == 0 and coord.powercuts_view()["part"] == pc.PARTS["SPM"].name
    coord.apply_settings({"dno": "SP", "dno_postcode": HOME, "dno_all": True, "dno_part": "SPM"})
    v = coord.powercuts_view()
    assert [c["ref"] for c in v["cuts"]] == ["A"] and v["all"] == [] and v["status"] == "cut", v
    coord.apply_settings({"dno": "SP", "dno_postcode": HOME, "dno_all": True, "dno_part": "SPD"})
    assert len(coord.powercuts_view()["all"]) == 3 and len(asked) == n + 2             # the list is not asked for again
    print("part      : one network of the operator's two")
    coord.apply_settings({"dno": "SP", "dno_postcode": HOME, "dno_part": "SPD"})
    assert coord.powercuts_view()["all"] is None and coord.powercuts_view()["total"] == 3 and coord.powercuts_view()["part"] == pc.PARTS["SPD"].name
    coord.apply_settings({"dno": "SP", "dno_postcode": HOME, "dno_part": "SPM"})       # the list itself is not shown: counted there all the same (#1428)
    assert coord.powercuts_view()["all"] is None and coord.powercuts_view()["total"] == 0 and coord.powercuts_view()["status"] == "cut"
    coord.apply_settings({"dno": "NPG", "dno_postcode": HOME, "dno_all": True})

    # ---- the map (#1430): every cut, those the tab shows marked; km from the home, which is Home Assistant's own when that fits the postcode
    hass.config.latitude, hass.config.longitude = 55.92, -3.28
    coord.apply_settings({"dno": "SP", "dno_postcode": HOME, "dno_part": "SPD"})
    n = len(asked)
    got = (await call("homepower/powercuts/map"))[1]
    assert [(c["ref"], c["listed"], c["rough"]) for c in got["cuts"]] == [("A", True, True), ("F", False, True), ("P", False, True)] and got["home"], got["cuts"]
    a, f, p = got["cuts"]
    assert a["sectors"] == ["EH14 2"] and max(map(abs, a["at"])) < 6 and f["at"][1] > 15 and p["at"][0] < -50 and "postcodes" not in a
    assert f["sectors"][0] == "KY1 1" and len(f["sectors"]) > 3 and set(got["shapes"]) == {s for c in got["cuts"] for s in c["sectors"]}
    assert all(len(r) % 2 == 0 and len(r) >= 6 for s in got["shapes"].values() for r in s) and got["outline"]["coast"] and len(asked) == n
    json.dumps(got)
    placed, drawn = coord._pc_placed, coord._pc_outline
    assert "at" not in got and not coord.view()["powercuts"]["satellite"]
    coord.settings.map_satellite = True                                      # the satellite picture (#1459): only then does it say where it is
    assert (await coord.powercuts_map())["at"] == (55.92, -3.28) and coord.view()["powercuts"]["satellite"]
    coord.settings.map_satellite = False
    await coord.powercuts_map()
    assert coord._pc_placed is placed and coord._pc_outline is drawn        # made once for each list
    hass.config.latitude, hass.config.longitude = 51.5, -0.1                 # the postcode of another home: that one is in the middle
    near = (await coord.powercuts_map())["cuts"][0]["at"]
    assert max(map(abs, near)) < 1, near
    coord.apply_settings({"dno": "SP", "dno_all": True, "dno_part": "SPM"})
    hass.config.latitude, hass.config.longitude = 48.9, 2.35                 # no postcode, and a home elsewhere: none on the map
    got = await coord.powercuts_map()
    assert not got["home"] and not any(c["listed"] for c in got["cuts"]) and abs(sum(c["at"][0] for c in got["cuts"])) < 5
    coord._pc["SP"]["cuts"], keep_cuts = [pc._cut("X", False, "")], coord._pc["SP"]["cuts"]
    coord._pc_placed = None
    got = await coord.powercuts_map()
    assert got["cuts"][0]["at"] is None and got["shapes"] == {} and got["cuts"][0]["sectors"] == []      # a cut with no place at all
    coord._pc["SP"]["cuts"], coord._pc_placed = keep_cuts, None
    coord.apply_settings({"dno": "SSEN", "dno_postcode": HOME})
    assert await coord.powercuts_map() is None                               # nothing received yet
    coord.apply_settings({})
    assert await coord.powercuts_map() is None
    coord.apply_settings({"dno": "NPG", "dno_postcode": HOME, "dno_all": True})
    print("map       : each cut's place and postcode sectors")

    # ---- where the home is stays out of what is made for sharing
    entry_options = {**entry.options, "dno": "NPG", "dno_postcode": HOME}
    object.__setattr__(entry, "options", entry_options)
    from custom_components.homepower.runtime import HomePowerData
    rd = getattr(entry, "runtime_data", None)
    assert isinstance(rd, HomePowerData)
    for name, doc in (("debug file", coord.debug_bundle()), ("diagnostics", await diagnostics.async_get_config_entry_diagnostics(hass, entry))):
        text = json.dumps(doc, default=str)
        assert HOME not in text and "EH142BN" not in text, name
    assert diagnostics._view({"powercuts": None, "warnings": None, "events": []}) == {"powercuts": None, "warnings": None}
    print("sharing   : no postcode")

    # ---- the setting: an operator without a postcode refused, also when the postcode was emptied before it
    object.__setattr__(entry, "options", {"auto_discover": False})
    assert "needs your postcode" in (await call("homepower/settings/save", settings={"dno": "SP"}))[1]
    object.__setattr__(entry, "options", {"auto_discover": False, "dno": "SP", "dno_all": True})
    assert "needs your postcode" in (await call("homepower/settings/save", settings={"dno_all": False}))[1]
    object.__setattr__(entry, "options", {"auto_discover": False, "dno": "SSEN", "dno_all": True, "dno_part": "SHEPD"})
    assert "another network operator" in (await call("homepower/settings/save", settings={"dno": "SP", "dno_part": "SEPD"}))[1]
    assert "another network operator" in (await call("homepower/settings/save", settings={"dno_part": "SPD"}))[1]
    for left in ({}, {"dno_part": "SHEPD"}):                            # another operator, the part left as it was (the form sends both): it goes
        got = await call("homepower/settings/save", settings={"dno": "UKPN", "dno_all": True, **left})
        assert got[0] == "ok" and got[1]["dno_part"] == "", got
        object.__setattr__(entry, "options", {"auto_discover": False, "dno": "SSEN", "dno_all": True, "dno_part": "SHEPD"})
    got = await call("homepower/settings/save", settings={"dno": "SSEN", "dno_part": "SHEPD"})
    assert got[0] == "ok" and got[1]["dno_part"] == "SHEPD", got
    # an older version, which knows nothing of parts, was used to pick another operator: the form can still be saved as it is
    object.__setattr__(entry, "options", {"auto_discover": False, "dno": "SP", "dno_all": True, "dno_part": "SHEPD"})
    got = await call("homepower/settings/save", settings={"dno": "SP", "dno_all": True, "dno_part": "SHEPD"})
    assert got[0] == "ok" and got[1]["dno_part"] == "", got
    object.__setattr__(entry, "options", {"auto_discover": False, "dno": "SSEN", "dno_all": True, "dno_part": "SHEPD"})
    assert "Isle of Man" in (await call("homepower/settings/save", settings={"dno": "SP", "dno_postcode": "IM1 1AA"}))[1]
    print("settings  : refused with the reason")
    await h.stop()

asyncio.run(main())
