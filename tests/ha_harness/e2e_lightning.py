"""Recent lightning (#1429) against real Home Assistant: nothing asked while off; each satellite picture read once, one that fails asked
for again; a message when it is closer than the distance, from the satellite only and never from Blitzortung's strikes; a restart, quiet
hours, another home; the home's place in no request and in nothing made for sharing."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
import io
import json
import os
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from PIL import Image
from homeassistant.core import CoreState
from homeassistant.helpers import aiohttp_client, storage
from homeassistant.util import dt as dt_util
from custom_components.homepower import coord_lightning as CL, diagnostics, websocket_api as W
from custom_components.homepower.const import LIGHTNING_KEY
from custom_components.homepower.core import lightning as lt

HOME = (55.9533, -3.1883)
START = 1_800_000_000 // 300 * 300


class Resp:
    def __init__(self, status, body, headers=None): self.status, self.body, self.headers = status, body, headers or {}
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def read(self): return self.body
    content = property(_home.Body)


async def main():
    h = await _home.Home().start()
    hass, coord, entry = h.hass, h.coord, h.entry
    clock = {"t": float(START + 700)}
    CL._time = SimpleNamespace(time=lambda: clock["t"])
    hass.config.latitude, hass.config.longitude = HOME
    made, filed = [], []
    asked, storms, fail, sent, shown = [], {}, [], [], {}

    def newest(): return (clock["t"] - 600) // 300 * 300           # the service has each picture 10 minutes after it starts

    class Session:
        def get(self, url, timeout=None):
            asked.append(url)
            if fail:
                bad = fail.pop(0)
                if isinstance(bad, Exception):
                    raise bad
                if bad is not None:
                    return bad
            if "GetCapabilities" in url:
                return Resp(200, f'<Dimension name="time" units="ISO8601">2025-05-30T15:00:00.000Z/{datetime.fromtimestamp(newest(), timezone.utc):%Y-%m-%dT%H:%M:%S}.000Z/PT5M</Dimension>'.encode())
            west, south, east, north = map(int, re.search(r"bbox=([-\d,]+)", url)[1].split(","))
            at = datetime.fromisoformat(url.split("time=")[1]).timestamp()
            img = Image.new("RGBA", ((east - west) * 50, (north - south) * 50), (0, 0, 0, 0))
            for km in storms.get(at, []):                           # so far north of the home
                img.putpixel((int((HOME[1] - west) * 50), int((north - HOME[0] - km / 111.2) * 50)), (254, 249, 189, 255))
            out = io.BytesIO()
            img.save(out, "PNG")
            return Resp(200, out.getvalue())
    aiohttp_client.async_get_clientsession = lambda hass: Session()

    async def note(call): sent.append(call.data["message"])
    hass.services.async_register("notify", "phone", note)
    async def create(call):
        shown[call.data["notification_id"]] = call.data["message"]
        made.append(1)
        kept = (await storage.Store(hass, 1, LIGHTNING_KEY).async_load())["told"]      # (by the time it goes out the file says so, #1455)
        assert kept["last"] == coord._lt_told.last, kept
        filed.append(1)
    async def dismiss(call): shown.pop(call.data["notification_id"], None)
    hass.services.async_register("persistent_notification", "create", create)
    hass.services.async_register("persistent_notification", "dismiss", dismiss)
    out = {}
    conn = SimpleNamespace(user=SimpleNamespace(is_admin=True), send_result=lambda i, res=None: out.update(r=res), send_error=lambda i, c, m: out.update(r=m))
    hass.data.setdefault("websocket_api", {})
    W.async_register(hass)

    async def map_(**kw):
        handler, schema = hass.data["websocket_api"]["homepower/lightning/map"]
        out.clear()
        handler(hass, conn, schema({"id": 1, "type": "homepower/lightning/map", **kw}))
        while "r" not in out:
            await asyncio.sleep(0.01)
        return out["r"]

    async def cycle(after=0.0):
        clock["t"] += after
        await coord._refresh_lightning()
        await hass.async_block_till_done()

    # ---- off: nothing asked, nothing shown
    hass.set_state(CoreState.running)
    await cycle()
    await cycle()
    assert not asked and coord.view()["lightning"] is None and await map_() == {"flashes": [], "strikes": []}
    print("off       : nothing asked")

    # ---- on: the last half hour read once, then each new picture as it comes
    coord.apply_settings({"lightning": True})
    assert coord.lightning_view()["old"] and coord.lightning_view()["until"] is None
    storms[newest() - 300] = [20, 120]
    await cycle()
    v = coord.view()["lightning"]
    assert len(asked) == 7 and v["near"]["km"] in (19, 20, 21) and v["near"]["wind"] == 0 and not v["old"] and not v["error"] and v["seen"], v
    assert datetime.fromisoformat(v["until"]).timestamp() == newest() + 300
    assert all("55.9" not in u and "3.18" not in u and "bbox=-10,50,5,60" in u for u in asked[1:])                      # whole squares: not where the home is
    await cycle(10)
    assert len(asked) == 7 and not sent and not shown                # messages are off
    await cycle(newest() + 900 - clock["t"] - 1)
    assert len(asked) == 7
    await cycle(1)
    assert len(asked) == 9
    m = await map_(outline=True)
    assert len(m["flashes"]) == 2 and abs(m["flashes"][0][0]) < 5 and {round(f[1], -1) for f in m["flashes"]} == {20, 120} and m["outline"]["coast"], m["flashes"]
    # the satellite picture (#1459): only with it on does the map say where it is, and the tab asks again
    rev = coord.lightning_view()["rev"]
    assert "at" not in m
    coord.settings.map_satellite = True
    at = (await map_())["at"]
    assert at == coord._lt_at() and coord.lightning_view()["rev"] != rev and str(at[0]) not in json.dumps(coord.view()["lightning"])
    coord.settings.map_satellite = False
    assert "outline" not in await map_() and coord._lt_outline[1] is m["outline"] and (await map_(outline=True))["outline"] is m["outline"]
    print("read      : each picture once, by whole squares")

    # ---- a failure: said, asked for again, and no picture passed over
    fail[:] = [None, Resp(503, b"")]
    storms[newest() + 300] = [90]
    await cycle(300)
    assert "503" in coord.lightning_view()["error"] and coord._lt_last == newest() - 300
    fail[:] = [None, Resp(200, b"x", headers={"Warning": "99 Nearest value used: time=2027"})]
    await cycle(60)
    assert "another time" in coord.lightning_view()["error"]
    fail[:] = [Resp(200, bytes(lt.MAX_BYTES + 1))]
    await cycle(120)
    assert "too long" in coord.lightning_view()["error"]
    fail[:] = [TimeoutError()]
    await cycle(300)
    assert coord.lightning_view()["error"] == "no answer in time"
    await cycle(600)
    v = coord.lightning_view()
    assert not v["error"] and coord._lt_last == newest() and [s.at for s in coord._lt_slots] == [coord._lt_slots[0].at + 300 * n for n in range(len(coord._lt_slots))], v
    await cycle(8000)
    assert all(s.at > clock["t"] - 7600 for s in coord._lt_slots) and coord.lightning_view()["near"] is None
    print("failures  : asked again, none missed")

    # ---- Blitzortung's strikes are shown, and are never a message
    on = {"lightning": True, "lightning_notify": True, "lightning_km": 30, "notify_service": "notify.phone"}
    coord.apply_settings(on)
    strike = {"latitude": 55.96, "longitude": -3.19, "publication_date": dt_util.utc_from_timestamp(clock["t"] - 30)}
    hass.states.async_set("geo_location.lightning_strike_a", "1", {**strike, "source": "blitzortung"})
    hass.states.async_set("geo_location.quake", "1", {**strike, "latitude": HOME[0] + 0.5, "source": "usgs_earthquakes_feed"})
    for _ in range(4):
        await cycle(300)
    v = coord.lightning_view()
    assert v["strikes"] == 1 and v["strike"]["km"] == 1 and len((await map_())["strikes"]) == 1 and v["near"] is None, v
    assert not sent and not shown and coord._lt_told is None
    hass.states.async_remove("geo_location.lightning_strike_a")
    print("blitz     : shown, never told")

    # ---- the satellite's: told once, again when much closer, and when over
    async def picture(*km, n=1):
        for _ in range(n):
            await cycle(newest() + 900 - clock["t"] - 1)
            storms[newest() + 300] = list(km)
            await cycle(1)
    await picture(45)
    assert not sent
    hass.set_state(CoreState.starting)
    await picture(25)
    assert not sent                                                  # (the phone's service may not be there yet)
    hass.set_state(CoreState.running)
    read = coord._lt_load                                            # stopped while it is at work: it could not keep what it told, so it tells nothing (#1455)

    async def stopped():
        await read()
        coord._closing = True
    coord._lt_load = stopped
    await cycle(10)
    assert not sent and not shown and coord._lt_told is None
    coord._closing, coord._lt_load = False, read
    # cut off just as it is noting what it tells (a reload): told all the same, and once (#1458)
    save = coord._lt_set_told

    async def slowly(*a):
        await asyncio.sleep(0.05)
        await save(*a)
    coord._lt_set_told = slowly
    job = asyncio.create_task(coord._refresh_lightning())
    await asyncio.sleep(0.02)
    job.cancel()
    assert (await asyncio.gather(job, return_exceptions=True))[0].__class__ is asyncio.CancelledError and not sent
    await hass.async_block_till_done()
    coord._lt_set_told = save
    assert len(sent) == 1
    await cycle(10)
    assert len(sent) == 1 and "to the north of your home" in sent[0] and list(shown.values()) == sent, sent
    assert any("Lightning seen within 30 km" in str(e) for e in coord._snap.events) and not any("north of" in str(e) for e in coord._snap.events)
    was = coord._lt_told.last
    await picture(22)
    assert len(sent) == 1 and coord._lt_told.last > was              # (nothing to say, but it goes on: the half hour without any counts from now)
    # a restart: neither on screen nor on the phone again (#1455)
    shown.clear()
    coord._init_lightning()
    coord._restored_sent = set(coord._quiet_sent)
    await cycle(10)
    assert not shown and len(sent) == 1 and lt.KEY in coord._quiet_sent, (shown, sent)
    await picture(6)
    assert len(sent) == 2 and "has come closer" in sent[1] and len(shown) == 1
    await picture(n=6)
    assert len(sent) == 3 and sent[2].startswith("Resolved: no lightning has been seen within 30 km") and not shown and coord._lt_told is None, sent
    assert made and filed == made, (made, filed)                       # (an error in there is not seen here)
    print("messages  : near, closer, over, a restart")

    # ---- quiet hours hold it, over a restart too; no pictures for hours: taken down without a word
    sent.clear()
    quiet = {f"quiet_{k}": f"{dt_util.now() + timedelta(hours=x):%H:%M}" for k, x in (("start", -3), ("end", 3))}
    coord.apply_settings({**on, **quiet})
    await picture(10)
    assert not sent and len(shown) == 1 and lt.KEY in coord._quiet_held
    coord._init_lightning()
    await cycle(10)
    assert not sent and lt.KEY in coord._quiet_held
    fail[:] = [OSError("down")] * 40
    for _ in range(14):
        await cycle(600)
    assert not shown and not sent and lt.KEY not in coord._quiet_held and coord._lt_told is None and coord.lightning_view()["old"]
    fail.clear()
    print("quiet     : held; unknown for hours: taken down")

    # ---- messages off, another home, one the satellite does not see, switched off: taken down without a word
    coord.apply_settings(on)
    await cycle(700)
    for change in ({"lightning_notify": False}, {"home": (50.1, 8.7)}, {"home": (40.7, -74.0)}, {"lightning": False}):
        hass.config.latitude, hass.config.longitude = HOME
        coord.apply_settings(on)
        await cycle(10)
        await picture(10)
        assert len(shown) == 1, change
        place = coord.lightning_view()["place"]
        hass.config.latitude, hass.config.longitude = change.get("home", HOME)
        coord.apply_settings({**on, **{k: x for k, x in change.items() if k != "home"}})
        sent.clear()
        n = len(asked)
        await cycle(10)
        assert not shown and not sent and coord._lt_told is None, change
        if change.get("home"):
            assert coord.lightning_view()["place"] != place and coord.lightning_view()["seen"] == (change["home"][0] > 45) == (len(asked) > n)
    hass.config.latitude, hass.config.longitude = HOME
    assert not coord._lt_slots
    print("changes   : taken down")

    # ---- removed while the service answers: the erased file does not come back; a busy one is left alone
    coord.apply_settings(on)
    await cycle(10)
    await picture(10)
    kept = hass.config.path(".storage", CL.LIGHTNING_KEY)
    assert os.path.exists(kept) and "55.9" not in open(kept, encoding="utf-8").read()
    coord._lt_busy = True
    n = len(asked)
    await cycle(3000)
    assert len(asked) == n
    coord._lt_busy, coord._closing = False, True
    await coord._lt_store.async_remove()
    await coord._lt_set_told(None)
    await cycle(3000)
    assert not os.path.exists(kept) and len(asked) == n
    coord._closing = False

    # ---- a damaged file, and a view that fails, get in the way of nothing
    real = storage.Store.async_load
    async def broken(self): raise ValueError("damaged")
    storage.Store.async_load = broken
    coord._init_lightning()
    await cycle()
    storage.Store.async_load = real
    assert coord.lightning_view()["until"]
    coord.lightning_view = lambda: 1 / 0
    assert coord.view()["lightning"] is None
    del coord.lightning_view

    # ---- where the home is stays out of what is made for sharing
    object.__setattr__(entry, "options", {**entry.options, **on})
    for name, doc in (("debug file", coord.debug_bundle()), ("diagnostics", await diagnostics.async_get_config_entry_diagnostics(hass, entry)), ("view", coord.lightning_view())):
        text = json.dumps(doc, default=str)
        assert "55.95" not in text and "-3.18" not in text, name
    print("sharing   : no place")
    await h.stop()

asyncio.run(main())
