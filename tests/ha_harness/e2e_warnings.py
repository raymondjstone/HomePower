"""Official weather warnings (#1358) against real Home Assistant: nothing asked while off; asked once an hour (every half hour with
messages on), a failed look and a restart included; Refresh at most once a minute; the home's place sent nowhere, and in no file made
for sharing; a message for a new warning, for one that changed and for one withdrawn, once each, through the phone and Pushover."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
import json
import os
import re
from datetime import datetime, timezone
from types import SimpleNamespace
from homeassistant.core import CoreState
from homeassistant.helpers import aiohttp_client, storage
from custom_components.homepower import coord_meteoalarm as CM, diagnostics, websocket_api as W
from custom_components.homepower.const import WARNINGS_KEY
from custom_components.homepower.core import meteoalarm as ma
from custom_components.homepower.core.serde import ValidationError

BOX = "51.0,-1.0 52.0,-1.0 52.0,1.0 51.0,1.0 51.0,-1.0"          # around London
CAP = "urn:oasis:names:tc:emergency:cap:1.2"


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
    CM._time = SimpleNamespace(time=lambda: clock["t"])
    hass.config.latitude, hass.config.longitude = 51.5074, -0.1278
    made, filed = [], []
    asked, answers, sent, shown = [], [], [], {}

    class Session:
        def get(self, url, timeout=None):
            asked.append(url)
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
    aiohttp_client.async_get_clientsession = lambda hass: Session()

    def iso(hours): return datetime.fromtimestamp(clock["t"] + hours * 3600, timezone.utc).isoformat()
    def warning(ident, level=2, refs="", start=2, end=9, box=BOX):
        return {"alert": {"identifier": ident, "status": "Actual", "msgType": "Update" if refs else "Alert", "sent": iso(0), "references": f"https://x/,{refs},{iso(0)}" if refs else None,
                          "info": [{"language": "en-GB", "event": "Yellow wind warning", "headline": "Windy in Little Snoring", "description": "d", "instruction": "i", "senderName": "UK Met Office", "onset": iso(start), "expires": iso(end),
                                    "web": "https://www.metoffice.gov.uk/", "parameter": [{"valueName": "awareness_level", "value": f"{level}; x"}, {"valueName": "awareness_type", "value": "1; Wind"}],
                                    "area": [{"areaDesc": "Little Snoring", "polygon": [box]}]}]}}
    def feed(*w): return Resp(200, json.dumps({"warnings": list(w)}).encode())

    async def note(call): sent.append((call.service, call.data))
    hass.services.async_register("notify", "phone", note)
    async def create(call):
        shown[call.data["notification_id"]] = call.data["message"]
        # by the time it goes out the file says so: a restart right after it does not tell again (#1455)
        made.append(1)
        kept = ((await storage.Store(hass, 1, WARNINGS_KEY).async_load()) or {}).get("told", {})
        assert {k: t["id"] for k, t in kept.items()} == {k: t.id for k, t in coord._wx_told.items()}, (kept, coord._wx_told)
        filed.append(1)
    async def dismiss(call): shown.pop(call.data["notification_id"], None)
    hass.services.async_register("persistent_notification", "create", create)
    hass.services.async_register("persistent_notification", "dismiss", dismiss)
    pushed = []
    async def pushover(message, priority=None, title="HomePower", sent_to=None): pushed.append((message, priority)); return True
    coord._pushover = pushover

    out = {}
    conn = SimpleNamespace(user=SimpleNamespace(is_admin=True), send_result=lambda i, res=None: out.update(r=("ok", res)), send_error=lambda i, c, m: out.update(r=(c, m)))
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

    async def cycle(after=0.0):
        clock["t"] += after
        await coord._refresh_warnings()
        await hass.async_block_till_done()

    # ---- off: nothing asked, no view
    await cycle()
    assert not asked and coord.view()["warnings"] is None and len(coord.view()["warn_countries"]) == 39
    await refused(coord.warnings_refresh(), "pick and save your country")

    # ---- on: the country's list read, the home found in it, its place in no request
    hass.set_state(CoreState.running)
    coord.apply_settings({"warn_country": "UK"})
    v = coord.view()["warnings"]
    assert v["received"] is None and v["status"] is None and v["next"] is None and v["manual_from"] is None and v["all"] is None and not v["outside"]
    answers[:] = [feed(warning("A"), warning("FAR", 3, box="56,-4 57,-4 57,-3"))]
    await cycle()
    v = coord.view()["warnings"]
    assert asked == ["https://feeds.meteoalarm.org/api/v1/warnings/feeds-united-kingdom"]
    assert not v["day_before"] and v["status"] == "ahead" and v["level"] == 2 and [w["id"] for w in v["warnings"]] == ["A"] and v["total"] == 2 and v["warnings"][0]["sender"] == "UK Met Office" and not v["warnings"][0]["begun"], v
    assert v["warnings"][0]["where"] == ["Little Snoring"] and v["warnings"][0]["where_more"] == 0
    json.dumps(v)
    assert not sent and not shown                                      # messages are off
    await cycle(3599)
    assert len(asked) == 1
    answers[:] = [Resp(503, b"")]
    await cycle(1)
    v = coord.warnings_view()
    assert len(asked) == 2 and "503" in v["error"] and v["status"] == "ahead" and v["received"] != v["asked"]          # the last list stands
    await refused(coord.warnings_refresh(), "less than a minute ago")
    clock["t"] += 60
    answers[:] = [Resp(200, b"<html>")]
    v = (await call("homepower/warnings/refresh"))[1]
    assert "something other than" in v["error"] and v["total"] == 2 and not v["old"], v
    assert [round(datetime.fromisoformat(v[k]).timestamp() - clock["t"]) for k in ("asked", "manual_from", "next")] == [0, 60, 3600], v
    clock["t"] += 20.5
    await refused(coord.warnings_refresh(), "try again in 40 s")
    clock["t"] -= 20.5
    answers[:] = [Resp(200, bytes(ma.MAX_BYTES + 1)), TimeoutError()]
    await cycle(3600)
    assert "too long" in coord.warnings_view()["error"]
    await cycle(3600)
    v = coord.warnings_view()
    assert v["error"] == "no answer in time" and v["old"] and v["status"] == "now", v                                   # its time has come meanwhile
    print("read      : once an hour, the last list stands after a failure")

    # ---- a restart does not ask again, nor does a busy one; every warning in the country
    n = len(asked)
    coord._init_warnings()
    await cycle()
    assert len(asked) == n and coord.warnings_view()["total"] == 2 and [w["id"] for w in coord.warnings_view()["warnings"]] == ["A"]
    coord.apply_settings({"warn_country": "UK", "warn_all": True})
    v = coord.warnings_view()
    assert [w["id"] for w in v["all"]] == ["FAR", "A"] and "description" not in v["all"][0] and v["all_more"] == 0
    hold = asyncio.Event()

    class Slow(Resp):
        async def read(self):
            await hold.wait()
            return self.body
    answers[:] = [Slow(200, json.dumps({"warnings": []}).encode())]
    clock["t"] += 3600
    job = asyncio.create_task(coord._refresh_warnings())
    while len(asked) == n:
        await asyncio.sleep(0.01)
    assert coord.warnings_view()["busy"]
    await coord._refresh_warnings()
    await refused(coord.warnings_refresh(), "already being read")
    hold.set()
    await job
    v = coord.warnings_view()
    assert len(asked) == n + 1 and v["status"] == "clear" and v["total"] == 0 and v["all"] == [] and not v["error"], v
    print("restart   : not asked again")

    # ---- messages: on, every half hour; a new one told once, on screen, on the phone and by Pushover
    on = {"warn_country": "UK", "warn_notify": True, "notify_service": "notify.phone", "pushover_on": True}
    coord.apply_settings(on)
    answers[:] = [feed(warning("A"))]
    hass.set_state(CoreState.starting)
    await cycle(1800)
    assert not sent                                                    # Home Assistant is starting: the phone's service may not be there
    hass.set_state(CoreState.running)
    match = coord._wx_match                                            # stopped while it is at work: it could not keep what it told, so it tells nothing (#1455)

    async def stopped(*a):
        await match(*a)
        coord._closing = True
    coord._wx_match = stopped
    await cycle()
    assert not sent and not shown and not coord._wx_told
    coord._closing, coord._wx_match = False, match
    # cut off just as it is noting what it tells (a reload): told all the same, and once (#1458)
    save = coord._wx_save

    async def slowly(*a):
        await asyncio.sleep(0.05)
        await save(*a)
    coord._wx_save = slowly
    job = asyncio.create_task(coord._refresh_warnings())
    await asyncio.sleep(0.02)
    job.cancel()
    assert (await asyncio.gather(job, return_exceptions=True))[0].__class__ is asyncio.CancelledError and not sent
    await hass.async_block_till_done()
    coord._wx_save = save
    assert len(sent) == 1
    await cycle()
    assert len(sent) == len(pushed) == len(shown) == 1 and sent[0][1]["message"].startswith("Yellow weather warning for wind, from") and pushed[0][1] is None, (sent, pushed, shown)
    assert "Little Snoring" in sent[0][1]["message"] and not any("Snoring" in str(e) for e in coord._snap.events) and any("Yellow weather warning" in str(e) for e in coord._snap.events)
    await cycle(10)
    shown.clear()                                                      # a restart: told of already, so not again, on screen or on the phone (#1455)
    coord._init_warnings()
    coord._restored_sent = set(coord._quiet_sent)
    await cycle(10)
    assert len(sent) == len(pushed) == 1 and not shown and not coord._restored_sent, (sent, shown)
    # updated: the same message again only for what matters, in place of the first (and not taken for the one sent before the restart)
    answers[:] = [feed(warning("B", refs="A", start=1.5, end=8.5))]
    await cycle(1800)
    assert len(sent) == 1 and coord.warnings_view()["warnings"][0]["updated"]
    answers[:] = [feed(warning("C", 3, refs="B", start=1, end=8))]
    await cycle(1800)
    assert len(sent) == len(pushed) == 2 and len(shown) == 1 and "updated: now amber, was yellow" in sent[1][1]["message"] and "updated" in next(iter(shown.values())), sent
    # withdrawn before its time: said, quietly by Pushover, and off the screen
    answers[:] = [feed()]
    await cycle(1800)
    assert len(sent) == 3 and sent[2][1]["message"].startswith("Resolved: the amber weather warning for wind") and pushed[2][1] == -1 and not shown, sent
    # one that runs its course goes without a word
    answers[:] = [feed(warning("D", start=-1, end=0.9))]
    await cycle(1800)
    assert len(sent) == 4 and len(shown) == 1
    answers[:] = [feed()]
    await cycle(1800)
    assert len(sent) == 4 and not shown and not coord._wx_told
    assert made and filed == made, (made, filed)                       # (an error in there is not seen here)
    print("messages  : new, updated, withdrawn, over")

    # ---- quiet hours hold a yellow one, not a red one; who gets them
    from datetime import timedelta
    from homeassistant.util import dt as dt_util
    quiet = {f"quiet_{k}": f"{dt_util.now() + timedelta(hours=h):%H:%M}" for k, h in (("start", -3), ("end", 3))}      # (whatever the time the test is run)
    coord.apply_settings({**on, **quiet, "warn_level": 3, "notify_routes": "weather: pushover"})
    sent.clear(), pushed.clear()
    answers[:] = [feed(warning("Y", 2), warning("O", 3), warning("R", 4, start=20, end=30))]
    await cycle(1800)
    assert len(pushed) == 1 and pushed[0][0].startswith("Red weather warning") and not sent and len(shown) == 2, pushed
    (orange,), (red,) = [[k for k, t in coord._wx_told.items() if t.level == n] for n in (3, 4)]
    assert set(coord._wx_red) == {red} and orange in coord._quiet_held
    held = dict(coord._quiet_held)
    shown.clear()
    coord._init_warnings()                                             # a restart in the quiet hours: what they hold is still held
    await cycle(10)
    assert coord._quiet_held == held and orange in held and len(pushed) == 1 and not sent and not shown, (held, coord._quiet_held, shown)
    # one the phone has, changed in the night, then a restart: the change is still told in the morning (#1368)
    answers[:] = [feed(warning("Y", 2), warning("O", 3), warning("R2", 3, refs="R", start=20, end=40))]
    await cycle(1800)
    assert red in coord._quiet_sent and "now amber, was red" in coord._quiet_held[red][0] and len(pushed) == 1, coord._quiet_held
    coord._init_warnings()
    coord._restored_sent = set(coord._quiet_sent)
    await cycle(10)
    assert "now amber, was red" in coord._quiet_held[red][0] and len(pushed) == 1 and not sent, coord._quiet_held
    # the home somewhere else: the ones for the old place go without a word
    coord.apply_settings({**on, "warn_place": "53.8, -1.55"})
    await cycle(10)
    assert len(pushed) == 1 and not shown and coord.warnings_view()["status"] == "clear" and coord.warnings_view()["typed"]
    coord.apply_settings({**on, "warn_place": "48.85, 2.35"})
    await cycle(10)
    assert coord.warnings_view()["outside"] and coord.warnings_view()["status"] is None and coord.warnings_view()["total"] == 3
    coord.apply_settings(on)
    await cycle(10)
    assert len(shown) == 3
    # switched off, and another country: taken down without a word
    sent.clear()
    coord.apply_settings({**on, "warn_notify": False})
    await cycle(10)
    assert not shown and not sent and not coord._wx_told
    coord.apply_settings(on)
    await cycle(10)
    assert len(shown) == 3
    sent.clear()
    coord.apply_settings({})
    await cycle(10)
    assert not shown and not sent and not coord._wx_told
    print("messages  : quiet hours, another place, switched off")

    # ---- a short feed: the home's warnings in full, once; one whose text cannot be read is shown all the same
    hass.config.language = "de"
    def entry_(ident, code, link): return (f'<entry><c:geocode><valueName>EMMA_ID</valueName><value>{code}</value></c:geocode><c:areaDesc>Berlin</c:areaDesc><c:event>gusts</c:event><c:sent>{iso(0)}</c:sent><c:onset>{iso(1)}</c:onset>'
        f'<c:expires>{iso(9)}</c:expires><c:message_type>Alert</c:message_type><c:status>Actual</c:status><c:identifier>{ident}</c:identifier><link type="application/cap+xml" href="{link}"/><title>Orange Wind Warning issued for Germany</title></entry>')
    def atom(*e): return Resp(200, f'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:c="{CAP}">{"".join(e)}</feed>'.encode())
    code = next(c for c in ma.find_home("DE", (52.52, 13.4)).codes if c.startswith("EMMA_ID")).split(":")[1]
    link = f"{ma.HOST}/api/v1/warnings/feeds-germany/"
    full = Resp(200, f'<alert xmlns="{CAP}"><identifier>G1</identifier><sent>{iso(0)}</sent><msgType>Alert</msgType><info><language>de-DE</language><event>Böen</event><headline>Sturm</headline><senderName>DWD</senderName><onset>{iso(1)}</onset></info></alert>'.encode())
    coord.apply_settings({"warn_country": "DE", "warn_place": "52.52, 13.4"})
    asked.clear()
    answers[:] = [atom(entry_("G1", code, link + "1"), entry_("G2", code, link + "2"), entry_("G3", "DE999", link + "3"), entry_("G4", code, "")), full, Resp(404, b"")]
    await cycle(3600)
    v = coord.warnings_view()
    assert v["day_before"] and asked == [ma.url("DE"), link + "1", link + "2"] and not v["error"] and v["regions"] == ["Stadt Berlin"], (asked, v)
    assert sorted((w["event"], w["sender"]) for w in v["warnings"]) == [("Böen", "DWD"), ("gusts", "")] and v["total"] == 4, v["warnings"]
    answers[:] = [atom(entry_("G1", code, link + "1"))]
    await cycle(3600)
    assert len(asked) == 4 and coord.warnings_view()["warnings"][0]["event"] == "Böen"                                   # not read twice
    coord.apply_settings({"warn_country": "FR", "warn_place": "52.52, 13.4"})                                          # the same place, another country: not in it
    answers[:] = [feed()]
    await cycle(3600)
    v = coord.warnings_view()
    assert v["outside"] and v["status"] is None and v["received"] and not v["regions"], v
    coord.apply_settings({"warn_country": "DE", "warn_place": "52.52, 13.4"})
    answers[:] = [atom(entry_("G1", code, link + "1"))]
    await cycle()
    assert coord.warnings_view()["regions"] == ["Stadt Berlin"]
    print("short feed: each text once")

    # ---- the country changed while its list is on its way: nothing is said for the old one (#1364)
    hold.clear()
    n = len(asked)
    coord.apply_settings({**on, "warn_country": "UK"})
    answers[:] = [Slow(200, json.dumps({"warnings": [warning("LATE", 4)]}).encode())]
    sent.clear()
    clock["t"] += 3600
    job = asyncio.create_task(coord._refresh_warnings())
    while len(asked) == n:
        await asyncio.sleep(0.01)
    coord.apply_settings({"warn_country": "DE", "warn_place": "52.52, 13.4"})
    hold.set()
    await job
    assert not sent and not shown and not coord._wx_told
    print("changed   : nothing said for the old country")

    # ---- removed while MeteoAlarm answers: the erased file does not come back
    kept = hass.config.path(".storage", CM.WARNINGS_KEY)
    hold.clear()
    n = len(asked)
    answers[:] = [Slow(200, b"<feed/>")]
    clock["t"] += 3600
    job = asyncio.create_task(coord.warnings_refresh())
    while len(asked) == n:
        await asyncio.sleep(0.01)
    assert os.path.exists(kept) and "52.52" not in open(kept, encoding="utf-8").read()
    coord._closing = True
    await coord._wx_store.async_remove()
    hold.set()
    await job
    assert not os.path.exists(kept)
    await coord._refresh_warnings()
    coord._closing = False

    # ---- a damaged file, and a view that fails, get in the way of nothing
    real = storage.Store.async_load
    async def broken(self): raise ValueError("damaged")
    storage.Store.async_load = broken
    coord._init_warnings()
    answers[:] = [atom()]
    await cycle()
    storage.Store.async_load = real
    assert coord.warnings_view()["status"] == "clear"
    coord.warnings_view = lambda: 1 / 0
    assert coord.view()["warnings"] is None
    del coord.warnings_view

    # ---- where the home is stays out of what is made for sharing
    place = "52.5204, 13.4049"
    object.__setattr__(entry, "options", {**entry.options, "warn_country": "DE", "warn_place": place})
    coord.apply_settings({"warn_country": "DE", "warn_place": place})
    answers[:] = [atom(entry_("G1", code, ""))]
    await cycle(3600)
    assert coord.warnings_view()["warnings"]
    for name, doc in (("debug file", coord.debug_bundle()), ("diagnostics", await diagnostics.async_get_config_entry_diagnostics(hass, entry))):
        text = re.sub(r":\d\d\.\d+", "", json.dumps(doc, default=str))      # (without the times: one of 52.52 seconds is no place)
        assert "52.52" not in text and "13.40" not in text and "Berlin" not in text and "Snoring" not in text, name
    print("sharing   : no place")

    # ---- the setting
    object.__setattr__(entry, "options", {"auto_discover": False})
    assert "not a latitude and longitude" in (await call("homepower/settings/save", settings={"warn_country": "UK", "warn_place": "EH14 2BN"}))[1]
    print("settings  : refused with the reason")
    assert not [k for k in coord._alert_msgs if k.startswith("event_")]           # no text of theirs is kept for ever (#1367)
    await h.stop()

asyncio.run(main())
