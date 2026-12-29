"""The Hildebrand Glowmarkt API client (drivers/glow_api.py) against a fake server (fake_glow.py): logging in, renewing the
token, a token revoked early, every call's answer, and answers that are not what was asked for."""
import asyncio
import time
from datetime import datetime, timedelta, timezone

import aiohttp
import pytest
from hp.drivers import glow_api as G

from fake_glow import EC, EX, E, FakeGlow, GC

UTC = timezone.utc


def run(fn):
    async def go():
        fake = await FakeGlow().start()
        old = G.BASE_URL
        G.BASE_URL = fake.url
        try:
            async with aiohttp.ClientSession() as s:
                await fn(fake, s)
        finally:
            G.BASE_URL = old
            await fake.stop()
    asyncio.run(go())


def test_login_and_every_call():
    async def t(fake, s):
        bad = G.GlowApiClient(s, "me@example.com", "wrong")
        with pytest.raises(G.GlowAuthError):
            await bad.authenticate()
        c = G.GlowApiClient(s, fake.username, fake.password)
        homes = await c.get_virtual_entities()
        assert [h.id for h in homes] == ["ve1"]
        res = await c.get_resources("ve1")
        assert [r.id for r in res] == [E, EC, EX, "g-use", GC] and res[3].active is False
        r = await c.get_readings(E, datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC), "P1D")
        assert [v for _, v in r] == [7.5, 0.25]
        fake.readings[E] = [[0, 7.5], [1, float("nan")], [2, float("inf")]]          # never summed into a nan day total
        r = await c.get_readings(E, datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC), "P1D")
        assert [v for _, v in r] == [7.5]
        assert await c.catchup(E) == {"valid": True} and await c.clear_cache(E) == {"valid": True}
        rates = await c.get_tariff(E)
        assert rates.rate == 24.5 and rates.standing_charge == 60.1
        hist = await c.get_tariff_list(EC)
        assert [h.name for h in hist] == ["Bad date", "Old", "Fixed"] and hist[1].rate == 20.0 and hist[1].standing_charge == 55
        cur = await c.get_current(E)
        assert cur.value == 951 and cur.units == "W"
        reg = await c.get_meter_read(E)
        assert reg.value == 6613405 and reg.units == "Wh"
        assert (await c.get_last_time(E)).tzinfo is not None and (await c.get_first_time(E)).year == 2020
        devs = await c.get_devices()
        assert [d.id for d in devs] == ["disp1", "meter1"] and devs[0].hardware_ids == {"MAC": "AA"} and devs[1].hardware_ids is None
        assert (await c.get_device_for_resource(E)).hardware_id == f"SER-{E}"
        assert await c.get_device_for_resource(EX) is None
        pts = await c.get_meter_points()
        assert [(p.mpxn, p.kind, p.is_verified) for p in pts] == [("1100", "mpan", True), ("2200", "mprn", False)]
        assert pts[0].valid_until.year == 2027 and pts[1].valid_until is None
        assert [e.get("DeviceType") for e in await c.get_meter_point_inventory("1100")] == ["GSME", "CHF"]
        assert await c.get_meter_point_resources("1100") == [E] and await c.get_meter_point_resources("2200") == []
        assert (await c.get_device_last_seen("disp1")).tzinfo is not None and await c.get_device_last_seen("meter1") is None
        assert fake.count("auth") == 2           # logged in once (and the refused try): every call after used the token
    run(t)


def test_odd_answers():
    async def t(fake, s):
        c = G.GlowApiClient(s, fake.username, fake.password)
        fake.homes, fake.resources = {"not": "a list"}, {"ve1": "x"}
        assert await c.get_virtual_entities() == [] and await c.get_resources("ve1") == []
        fake.tariff = {"data": [{"currentRates": {"rate": None}, "plan": "x"}]}
        assert await c.get_tariff(E) is None
        fake.tariff = {"data": [{"plan": [{"planDetail": [{"rate": "nan"}]}, "x"]}]}
        assert await c.get_tariff(E) is None
        fake.tariff = {"data": []}
        assert await c.get_tariff(E) is None
        fake.tariff = {"data": [{"currentRates": {"rate": "12.5"}}]}
        assert (await c.get_tariff(E)).rate == 12.5
        fake.tariff_list = []
        assert await c.get_tariff_list(EC) == []
        fake.power, fake.power_units = [[1, None]], 7
        assert await c.get_current(E) is None
        fake.power = []
        assert await c.get_current(E) is None
        fake.power = [[int(time.time()), 2]]
        assert (await c.get_current(E)).units is None
        fake.last_seen = 0
        assert await c.get_device_last_seen("disp1") is None
        fake.points = "x"
        assert await c.get_meter_points() == []
        fake.status["device/meter-point/9/inventory"] = 200
        fake.status.pop("device/meter-point/9/inventory")
        fake.junk.add("resource/e-use/catchup")
        with pytest.raises(G.GlowApiError):
            await c.catchup(E)
        fake.status["resource/e-use/current"] = 404
        with pytest.raises(G.GlowApiError) as err:
            await c.get_current(E)
        assert err.value.status == 404
        assert G._parse_single_reading({"data": [[0, float("nan")]]}) is None          # (JSON's NaN: no reading, #678)
        assert G._parse_single_reading({"data": [[0, "inf"]]}) is None and G._parse_single_reading({"data": [[0, 1.5]]}).value == 1.5
        assert G._parse_single_reading({"data": [[float("inf"), 1.0]]}) is None and G._parse_single_reading({"data": [["x", 1.0]]}) is None
        assert G._stamp(1e20) is None and G._stamp(float("nan")) is None and G._stamp(True) is None and G._stamp(0).year == 1970
        assert G._parse_single_reading("x") is None and G._parse_iso_datetime(5) is None and G._parse_iso_datetime("soon") is None
        assert G._parse_iso_datetime("2026-01-01T00:00:00").tzinfo == UTC and G._as_float(float("inf")) is None
        assert G._parse_iso_datetime("2026-07-01T01:00:00+01:00") == G._parse_iso_datetime("2026-07-01T00:00:00Z")      # (its own offset kept)
        assert G._parse_tariff({"plan": [{"planDetail": "x"}]}) is None
    run(t)


def test_inventory_and_timestamps_missing():
    async def t(fake, s):
        c = G.GlowApiClient(s, fake.username, fake.password)
        orig = fake._answer

        def answer(path, req):
            if path.endswith("/inventory"):
                return {"valid": False}
            if path.endswith("/last-time"):
                return {"data": {"lastTs": None}}
            return orig(path, req)
        fake._answer = answer
        assert await c.get_meter_point_inventory("1100") == [] and await c.get_last_time(E) is None
    run(t)


def test_token_renewal_revocation_and_failures():
    async def t(fake, s):
        c = G.GlowApiClient(s, fake.username, fake.password)
        fake.exp = int(time.time()) + 3600          # an hour left: inside the margin, renewed with newToken
        await c.get_virtual_entities()
        await c.get_virtual_entities()
        assert fake.count("auth/newToken") >= 1 and fake.count("auth") == 1
        fake.refresh_ok = False                     # renewal refused: logs in again with the password
        await c.get_virtual_entities()
        assert fake.count("auth") == 2
        fake.exp = 0                                # no exp given: a week assumed
        c._token_expiry = datetime.now(UTC) - timedelta(seconds=1)
        await c.get_virtual_entities()
        assert c._token_expiry > datetime.now(UTC) + timedelta(days=6)
        fake.revoke_next = True                     # turned down before its time: logged in again once
        assert [h.id for h in await c.get_virtual_entities()] == ["ve1"]
        fake.status["auth"] = 500
        c2 = G.GlowApiClient(s, fake.username, fake.password)
        with pytest.raises(G.GlowApiError):
            await c2.authenticate()
        fake.status.pop("auth")
        fake.junk.add("auth")
        with pytest.raises(G.GlowApiError):
            await c2.authenticate()
        fake.junk.discard("auth")
        orig = fake._token
        fake._token = lambda: {"valid": False}
        with pytest.raises(G.GlowAuthError):
            await c2.authenticate()
        fake._token = orig
        # renewal answers that are not a token, or not JSON: logged in again with the password
        c3 = G.GlowApiClient(s, fake.username, fake.password)
        fake.exp, fake.refresh_ok = int(time.time()) + 60, True
        await c3.authenticate()
        fake.junk.add("auth/newToken")
        assert await c3._refresh_token() is False
        fake.junk.discard("auth/newToken")
        fake.status["auth/newToken"] = 500
        assert await c3._refresh_token() is False
        fake.status.pop("auth/newToken")
        fake.refresh_ok = False
        assert await c3._refresh_token() is False
        c3._token = None
        assert await c3._refresh_token() is False
    run(t)


def test_unreachable_and_slow():
    async def t(fake, s):
        old = G.REQUEST_TIMEOUT
        G.REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=0.3)
        try:
            c = G.GlowApiClient(s, fake.username, fake.password)
            fake.hang.add("auth")
            with pytest.raises(G.GlowTimeoutError):
                await c.authenticate()
            fake.hang.discard("auth")
            await c.authenticate()
            fake.hang.add("virtualentity")
            with pytest.raises(G.GlowTimeoutError):
                await c.get_virtual_entities()
            fake.hang.add("auth/newToken")
            assert await c._refresh_token() is False
        finally:
            G.REQUEST_TIMEOUT = old
        class Down:                                          # nothing listening (a refused connection: quicker than a real one)
            def _fail(self, *a, **kw):
                raise aiohttp.ClientConnectionError("refused")
            post = get = request = _fail
        c = G.GlowApiClient(Down(), fake.username, fake.password)
        with pytest.raises(G.GlowConnectionError):
            await c.authenticate()
        c._token, c._token_expiry = "tok", datetime.now(UTC) + timedelta(days=7)
        with pytest.raises(G.GlowConnectionError):
            await c.get_virtual_entities()
        assert await c._refresh_token() is False
    run(t)


def test_error_messages_do_not_name_the_accounts_ids():
    from hp.drivers.glow_api import plain
    assert plain("device/98884330-aaaa-4f56-a125-c636fdaa2c2b/status") == "device/<id>/status"
    assert plain("glow/C4DEE2AABBCC/SENSOR/electricitymeter") == "glow/<id>/SENSOR/electricitymeter" and plain("virtualentity") == "virtualentity"
