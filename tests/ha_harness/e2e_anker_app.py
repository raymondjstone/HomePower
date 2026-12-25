"""The Anker app's schedules on the Plan screen (#554) in real Home Assistant, against a fake Anker cloud: nothing offered
without an Anker battery, the login refused and accepted, the live view the panel gets, Refresh, the half-hourly read and
its failures, a login refused later (not tried again), the token kept, a restart reading again without a new login,
diagnostics without the account or site names, the schedule changed and its mode switched (#613), and removal."""
import _home  # noqa: F401 - sets up the paths first
import asyncio, json, time
from types import SimpleNamespace
from custom_components.homepower import diagnostics, manager_anker, websocket_api as H
from custom_components.homepower.core import anker_app as app
from custom_components.homepower.drivers import anker_cloud as A
from custom_components.homepower.manager import HomePowerManager

RANGES = [{"charging_type": 1, "start_time": "00:00", "end_time": "07:30", "power": 1550}, {"charging_type": 0, "start_time": "07:30", "end_time": "24:00", "power": 0}]
PLAN = {"mode_type": 3, "custom_rate_plan_info": {"custom_data_list": [{"week": [0, 1, 2, 3, 4, 5, 6], "ranges": RANGES}]}}
SITE_LIST = {"site_list": [
    {"site_id": "s1", "site_name": "Garage", "site_device_list": [{"device_model": "AE103", "device_sn": "AE103SN0000000012"}]},
    {"site_id": "s2", "site_name": "Cabin", "site_device_list": [{"device_model": "AE103", "device_sn": "AE103SN9999999999"}]},
    {"site_id": "s3", "site_name": "Charger", "site_device_list": []}]}
STATE = {"password": "right", "fail": None, "sites": SITE_LIST, "plan": PLAN, "save_fails": None}
ASKED = []


async def f_post(self, path, body, bare=False):
    ASKED.append(path)
    if STATE["fail"] is not None:
        raise STATE["fail"]
    if path == "passport/login":
        if self.password != STATE["password"]:
            raise app.AnkerAuthError("Anker refused the email address or password")
        return {"auth_token": f"tok{len(ASKED)}", "user_id": "u", "token_expires_at": time.time() + 30 * 86400}
    if path == app.SITES:
        return STATE["sites"]
    if path == app.SET_EMS_MODE:
        if STATE["save_fails"]:
            raise STATE["save_fails"]
        STATE["plan"] = {**PLAN, "mode_type": body["mode_type"], "custom_rate_plan_info": body["custom_rate_plan_info"]}
        return {}
    if body["identifier_id"] == "s3":
        raise app.AnkerNoPlan("Anker's cloud answered 400")
    return STATE["plan"]


A.AnkerCloud._post = f_post


async def main():
    from homeassistant.helpers import aiohttp_client
    aiohttp_client.async_get_clientsession = lambda hass: SimpleNamespace()
    h = await _home.Home().start(batteries=())
    hass, entry, mgr, coord = h.hass, h.entry, h.mgr, h.coord
    entry.runtime_data.coordinator = coord
    hass.data.setdefault("websocket_api", {})
    H.async_register(hass)
    cmds, out = hass.data["websocket_api"], {}

    class Conn:
        user = SimpleNamespace(is_admin=True)
        def send_result(self, i, result=None): out["r"] = ("ok", json.loads(json.dumps(result)))
        def send_error(self, i, code, msg): out["r"] = ("err", code, msg)
        def async_handle_exception(self, msg, err): out["r"] = ("exc", repr(err))
    conn = Conn()

    async def call(type_, **kw):
        handler, schema = cmds[type_]
        out.pop("r", None)
        msg = {"id": 1, "type": type_, **kw}
        handler(hass, conn, msg if schema is False else schema(msg))
        for _ in range(500):
            if "r" in out:
                break
            await asyncio.sleep(0.02)
        return out.get("r")

    async def ticked():
        mgr.anker._tick()
        for _ in range(200):
            await asyncio.sleep(0.01)
            if not mgr.anker._lock.locked():
                break

    # ---- no Anker battery: nothing offered. One, and no login: the offer, its region from the home's country
    assert mgr.anker is None and coord.view()["anker_app"] is None
    mgr.devices["e5000"] = {"device_id": "e5000", "name": "E5000", "kind": "anker_e5000_pro", "driver": "anker_modbus",
                            "connection": {"host": "192.0.2.9", "serial": "AE103SN000000001"}}
    v = coord.view()["anker_app"]
    assert v["login"] is False and v["server"] == "eu" and v["batteries"] == {} and not ASKED
    hass.config.country = "US"
    assert mgr.anker_view()["server"] == "com"
    hass.config.country = "GB"
    assert "no Anker login" in (await call("homepower/anker/week", key="e5000", was=[], week=[]))[2]
    assert "no Anker login" in (await call("homepower/anker/refresh"))[2] and "no Anker login" in (await call("homepower/anker/remove"))[2]

    # ---- refused: nothing typed, a wrong password, an account with no system
    assert "enter the email address" in (await call("homepower/anker/save", username=" ", password="x"))[2]
    assert "enter the email address" in (await call("homepower/anker/save", username="me@example.com"))[2]
    assert "refused the email" in (await call("homepower/anker/save", username="me@example.com", password="wrong"))[2]
    STATE["sites"] = {"site_list": []}
    assert "no system" in (await call("homepower/anker/save", username="me@example.com", password="right"))[2]
    STATE["sites"] = SITE_LIST
    assert mgr.anker is None and "anker" not in mgr.ihd_conf
    print("refused  : nothing typed, a wrong password, an empty account; nothing kept")

    # ---- saved: shown at once, with one login; the battery matched (Modbus gives 16 of its serial's 17 characters)
    ASKED.clear()
    r = await call("homepower/anker/save", username=" me@example.com ", password="right")
    assert r[0] == "ok" and ASKED.count("passport/login") == 1, r
    v = r[1]
    assert v["login"] and v["username"] == "me@example.com" and v["error"] == "" and v["read_at"]
    b = v["batteries"]["e5000"]
    assert b["custom"] and b["model"] == "Solarbank 4 E5000 Pro" and b["week"][0]["slots"][0] == {
        "start": "00:00", "end": "07:30", "mode": "charge", "power_w": 1550, "soc": None} and 2 <= len(b["segments"]) <= 4
    assert [o["site_name"] for o in v["others"]] == ["Cabin"]                  # (not in HomePower; the charger has no schedule)
    assert "right" not in json.dumps(coord.view()) and mgr.ihd_conf["anker"]["auth"]["token"].startswith("tok")
    print("saved    : one login, the E5000 matched, the other site listed by its name")

    # ---- diagnostics: no account, password, token or site name
    d = json.dumps(await diagnostics.async_get_config_entry_diagnostics(hass, entry), default=str)
    assert "anker_app" in d and not any(x in d for x in ("me@example.com", "Cabin", "Garage", "tok"))

    # ---- Refresh: read again, but not twice in ten seconds; the timer waits half an hour
    reader, told = mgr.anker, []
    reader.changed = lambda: told.append(1)
    n = len(ASKED)
    await call("homepower/anker/refresh")
    await ticked()
    assert len(ASKED) == n
    STATE["plan"] = {**PLAN, "mode_type": 1}
    reader._read -= 60
    v = (await call("homepower/anker/refresh"))[1]
    assert v["batteries"]["e5000"]["mode"] == "self" and not v["batteries"]["e5000"]["segments"] and told and len(ASKED) > n
    assert time.monotonic() + app.POLL_S - 60 < reader._next <= time.monotonic() + app.POLL_S
    # changed in the app, then read by the timer once it is due
    STATE["plan"], reader._next, reader._read = PLAN, 0, -1e18
    await ticked()
    assert mgr.anker_view()["batteries"]["e5000"]["custom"]
    print("refresh  : reads again; the app's change is picked up by the timer too")

    # ---- a failure: said, the schedules read before kept, tried again in five minutes
    for _ in range(2):                                                          # (the same one twice: logged once)
        STATE["fail"], reader._read = app.AnkerError("no answer from Anker's cloud"), -1e18
        v = (await call("homepower/anker/refresh"))[1]
    assert v["error"] == "no answer from Anker's cloud" and v["batteries"]["e5000"]["custom"] and not v["auth_failed"]
    assert time.monotonic() + app.FIRST_RETRY_S < reader._next <= time.monotonic() + app.RETRY_S
    STATE["fail"], reader._read = None, -1e18
    assert (await call("homepower/anker/refresh"))[1]["error"] == ""

    # ---- the schedule changed from the Schedules tab: saved in the cloud, shown at once; the battery's own limits kept to;
    # the E5000 Pro switched to self-consumption and back
    def week(key="e5000", a="00:00", b="06:00", w=1200, kind="charge", was=None, **kw):
        return {"key": key, "was": app.week_view(app.solarbank_plan(STATE["plan"])) if was is None else was, "week": [{"days": [0, 1, 2, 3, 4, 5, 6], "slots": [
            {"start": a, "end": b, "mode": kind, "power_w": w, "soc": None}, {"start": b, "end": "00:00", "mode": "idle", "power_w": 0, "soc": None}]}], **kw}
    mgr.devices["e5000"].update(max_charge_w=2000, max_discharge_w=900)
    v = mgr.anker_view()
    assert v["batteries"]["e5000"]["editable"] and v["batteries"]["e5000"]["key"] == "e5000" and v["others"][0]["key"] == "#1" and v["batteries"]["e5000"]["rates"] == []
    told.clear()
    assert "from 1 to 2000 W" in (await call("homepower/anker/week", **week(w=2001)))[2] and app.SET_EMS_MODE not in ASKED and told
    r = await call("homepower/anker/week", **week())
    assert r[0] == "ok" and [(s["start"], s["end"], s["power_w"]) for s in r[1]["batteries"]["e5000"]["week"][0]["slots"]] == [("00:00", "06:00", 1200), ("06:00", "24:00", 0)], r
    assert mgr.ihd_conf["anker"]["last"]["sites"][0]["plan"]["days"][0][0][1] == 360, "kept over a restart"
    assert "changed in the Anker app" in (await call("homepower/anker/week", **week(was=[])))[2]                  # (it is no longer as it was shown)
    assert "from 1 to 900 W" in (await call("homepower/anker/week", **week(kind="discharge")))[2]
    r = await call("homepower/anker/week", **week(mode="self"))
    assert r[0] == "ok" and r[1]["batteries"]["e5000"]["mode"] == "self" and r[1]["batteries"]["e5000"]["editable"] and STATE["plan"]["mode_type"] == 1
    r = await call("homepower/anker/week", **week(mode="custom"))
    assert r[0] == "ok" and r[1]["batteries"]["e5000"]["custom"] and STATE["plan"]["mode_type"] == 3
    # Settings > Anker app: the battery's own answer listened for (#637); no way to listen here, so saved as without it
    assert app.MQTT_INFO not in ASKED
    coord.apply_settings({**coord.config_entry.options, "anker_battery_check": True})
    r = await call("homepower/anker/week", **week(b="05:30"))
    assert r[0] == "ok" and app.MQTT_INFO in ASKED and ASKED.index(app.MQTT_INFO) < len(ASKED) - 1 - ASKED[::-1].index(app.SET_EMS_MODE), ASKED[-4:]
    coord.apply_settings({**coord.config_entry.options, "anker_battery_check": False})
    try:                                                                            # only those two modes: refused by the schema
        await call("homepower/anker/week", **week(mode="smart"))
        raise AssertionError("smart mode taken")
    except Exception as err:  # noqa: BLE001 - voluptuous or probatio, by Home Assistant's version
        assert "mode" in str(err), err
    STATE["plan"] = PLAN
    assert (await call("homepower/anker/week", **week(key="#1", w=app.SLOT_MAX_W)))[0] == "ok"                # a battery not in HomePower
    STATE["plan"] = PLAN
    for key in ("#0", "#9", "#x", "nope"):
        assert "not in the Anker account" in (await call("homepower/anker/week", **week(key=key)))[2], key
    assert "only be changed in the Anker app" in (await call("homepower/anker/week", **week(key="#2")))[2]
    STATE["save_fails"] = app.AnkerError("no answer from Anker's cloud")
    assert "no answer" in (await call("homepower/anker/week", **week()))[2] and mgr.anker_view()["error"] and reader._next < 0 and not reader.auth_failed
    STATE["save_fails"] = app.AnkerAuthError("refused")
    for _ in range(2):                                                              # (the second: not tried with a login refused)
        n = ASKED.count(app.SET_EMS_MODE)
        assert "refused" in (await call("homepower/anker/week", **week()))[2] and reader.auth_failed
    assert ASKED.count(app.SET_EMS_MODE) == n
    STATE["save_fails"], reader.auth_failed = None, False
    try:
        await reader.write("gone", week(), {})
        raise AssertionError("a site no longer there")
    except ValueError as err:
        assert "no longer in the Anker account" in str(err)
    # an X1's reserve for power cuts (#788): only Anker's cloud has it
    asked, at = [], reader.sites[0]

    async def set_x1_reserve(site, level):
        asked.append((site.site_id, level))
        if STATE["save_fails"]:
            raise STATE["save_fails"]
        site.reserve = level
    reader.client.set_x1_reserve = set_x1_reserve
    await reader.write_reserve(at.site_id, 35)
    assert at.reserve == 35 and mgr.ihd_conf["anker"]["last"]["sites"][0]["reserve"] == 35 and asked == [(at.site_id, 35)]
    for err, why in ((app.AnkerError("no answer"), "no answer"), (app.AnkerAuthError("refused"), "refused"), (None, "refused")):     # (the last: not tried)
        STATE["save_fails"] = err
        try:
            await reader.write_reserve(at.site_id, 40)
            raise AssertionError("not refused")
        except ValueError as e:
            assert why in str(e), e
    assert len(asked) == 3
    reader.auth_failed = False
    try:
        await reader.write_reserve("gone", 40)
        raise AssertionError("a site no longer there")
    except ValueError as e:
        assert "no longer in the Anker account" in str(e)
    del reader.client.set_x1_reserve
    # a Solarbank's, with its switch and its own limits (#791)
    async def set_solarbank_reserve(site, level, on, limits):
        asked.append((site.site_id, level, on, limits))
    reader.client.set_solarbank_reserve = set_solarbank_reserve
    await reader.write_reserve(at.site_id, 30, False, (100, 5))
    assert asked[-1] == (at.site_id, 30, False, (100, 5))
    del reader.client.set_solarbank_reserve
    assert (await call("homepower/anker/refresh"))[1]["error"] == ""
    print("change   : a week saved and shown, the mode switched and back; what it cannot be, and a failure, said")

    # ---- the token refused later and the password changed: said, and never tried again by itself
    STATE["password"], reader.client.auth, reader._read, reader._next = "new", {}, -1e18, 0
    await ticked()
    v, n = mgr.anker_view(), len(ASKED)
    assert v["auth_failed"] and "refused the email" in v["error"]
    await ticked()
    await call("homepower/anker/refresh")
    assert len(ASKED) == n
    assert "refused the email" in (await call("homepower/anker/save", username="me@example.com"))[2]      # (the one kept: still refused)
    assert (await call("homepower/anker/save", username="me@example.com", password="new"))[0] == "ok"
    assert reader._stopped and mgr.anker is not reader and not mgr.anker.auth_failed
    reader.stop()                                                               # (stopped already)
    print("failures : an outage keeps what was read; a refused login is asked for, not retried")

    # ---- the token renewed while running is saved
    mgr.anker.client.auth, mgr.anker._read = {}, -1e18
    await call("homepower/anker/refresh")
    await hass.async_block_till_done()
    kept = (await mgr._store.async_load())["ihd"]["anker"]["auth"]["token"]
    assert kept == mgr.anker.client.auth["token"]

    # ---- a restart: loaded again at once, with the token kept (no new login)
    again = HomePowerManager(hass)
    await again.async_load()
    assert again.anker_view()["login"] and again.anker_view()["read_at"] is None       # (not read yet)
    # the first read fails (still starting): the last schedules are shown, and it is tried again in 2 minutes, then every 5 (#557)
    STATE["fail"] = app.AnkerError("could not reach Anker's cloud")
    for wait in (app.FIRST_RETRY_S, app.RETRY_S):
        if wait == app.FIRST_RETRY_S:
            again.start_ihd("anker")
            v = again.anker_view()
            assert v["batteries"]["e5000"]["custom"] and v["read_at"], "shown before anything is read"
        else:
            again.anker._next = 0
            again.anker._tick()
        await asyncio.sleep(0.1)
        v = again.anker_view()
        assert v["error"] and v["read_at"] and v["batteries"]["e5000"]["segments"] and not v["auth_failed"]
        assert wait - 10 < again.anker._next - time.monotonic() <= wait, wait
    STATE["fail"], before = None, again.anker.read_at
    again.anker._next = 0
    again.anker._tick()
    await asyncio.sleep(0.1)
    assert again.anker_view()["error"] == "" and again.anker.read_at > before
    await hass.async_block_till_done()
    assert (await again._store.async_load())["ihd"]["anker"]["last"]["at"] == again.anker.read_at.isoformat()
    again.stop_ihd("anker")
    assert "Garage" not in json.dumps(await diagnostics.async_get_config_entry_diagnostics(hass, entry), default=str)
    again.ihd_conf["anker"]["last"] = "damaged"
    ASKED.clear()
    again.start_ihd("anker")
    for _ in range(200):
        await asyncio.sleep(0.01)
        if again.anker.read_at:
            break
    assert again.anker.read_at and "passport/login" not in ASKED and ASKED[0] == app.SITES
    again.stop_ihd("anker")
    again.anker = None
    print("restart  : read at once with the token kept")

    # ---- settings damaged on disk: the European server, no token
    c = manager_anker._client(hass, {"username": "u", "password": "p", "server": "moon", "auth": "x"}, lambda a: None)
    assert c.base == app.SERVERS["eu"] and c.auth == {} and c.country == "GB"
    hass.config.country = None
    assert manager_anker._client(hass, {"username": "u", "password": "p", "server": "com"}, lambda a: None).country == "US"
    hass.config.country = "GB"

    # ---- removed
    v = (await call("homepower/anker/remove"))[1]
    assert v["login"] is False and mgr.anker is None and "anker" not in mgr.ihd_conf
    mgr.devices.pop("e5000")
    assert mgr.anker_view() is None
    # damaged in storage: no login, and a region of the wrong sort is the usual one; neither stops HomePower starting
    mgr.ihd_conf["anker"] = {"username": "u", "password": [1]}
    assert mgr._anker_conf() is None
    assert manager_anker._client(hass, {"username": "u", "password": "p", "server": [1]}, print).base == app.SERVERS["eu"]
    mgr.ihd_conf.pop("anker")
    print("removed  : the login is gone; with no Anker battery nothing is offered")
    print("ALL OK")


asyncio.run(main())
