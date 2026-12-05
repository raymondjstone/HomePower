"""HomePower's own updates in the panel (#281) against real Home Assistant: off by default; switched on, the releases are
read (betas only when asked for), HACS's update entity for HomePower is found in the entity registry and asked for the
exact version, a failure is said, and the restart it needs is offered."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
from types import SimpleNamespace
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import ServiceCall
from homeassistant.helpers import aiohttp_client, device_registry as dr, entity_registry as er, frame
from custom_components.homepower import coord_updates as CU
from custom_components.homepower.core.serde import ValidationError

RELEASES = [{"tag_name": "v0.3.21-beta.206", "html_url": "https://example.invalid/b206", "draft": False},
            {"tag_name": "v0.3.20", "html_url": "https://example.invalid/r20", "draft": False}]


class Resp:
    def __init__(self, status, body, headers=None): self.status, self.body, self.headers = status, body, headers or {}
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def json(self, content_type=None): return self.body


async def main():
    h = await _home.Home().start(batteries=("a",))
    hass, entry, coord = h.hass, h.entry, h.coord
    if hasattr(frame, "async_setup"):
        frame.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    hass.config_entries._entries[entry.entry_id] = entry
    for registry in (dr, er):
        if hasattr(registry, "async_setup"):
            registry.async_setup(hass)
        if hasattr(registry, "DATA_REGISTRY") and registry.DATA_REGISTRY in hass.data:
            await registry.async_get(hass).async_load()
        else:
            await registry.async_load(hass)
    ents = er.async_get(hass)

    answer = {"r": Resp(200, RELEASES)}
    asked, sent_heads = [], []

    class Session:
        def get(self, url, **kw):
            asked.append(url)
            sent_heads.append(kw.get("headers") or {})
            r = answer["r"]
            if isinstance(r, Exception):
                raise r
            return r
    real = aiohttp_client.async_get_clientsession
    aiohttp_client.async_get_clientsession = lambda hass: Session()

    # ---- off by default: nothing read, nothing shown
    await coord._refresh_updates()
    assert coord.update_view() is None and not asked and coord.view()["update"] is None
    print("off      : nothing read or shown")

    # ---- on, no HACS: the newest release is said, not installable here
    coord.apply_settings({"update_button": True})
    await coord._refresh_updates()
    assert asked == [CU.RELEASES_URL]
    await coord._refresh_updates()                                   # not again for hours
    assert len(asked) == 1
    v = coord.update_view()
    assert v["hacs"] is False and v["can_install"] is False and v["checked"] and v["installed"].startswith("v"), v
    print("no HACS  :", v["installed"], "->", v["latest"])

    # ---- HACS's update entity for HomePower (others ignored), on a beta
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("hacs", "99")}, name="Other thing")
    ents.async_get_or_create("update", "hacs", "1", suggested_object_id="other_thing", device_id=dev.id)
    hass.states.async_set("update.other_thing", "off", {"installed_version": "v1.0.0"})
    ents.async_get_or_create("sensor", "hacs", "2", suggested_object_id="homepower_sensor")                    # not an update entity
    ents.async_get_or_create("update", "other", "3", suggested_object_id="homepower_elsewhere")                 # not HACS's
    # the Marketplace's, as Home Assistant 2026.12 names it (#282)
    hp_dev = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("marketplace", "100")}, name="HomePower Battery Manager")
    ent = ents.async_get_or_create("update", "marketplace", "4", suggested_object_id="store_repo_4", device_id=hp_dev.id).entity_id
    ents.async_get_or_create("update", "hacs", "5", suggested_object_id="homepower_no_state")                   # registered, no state
    hass.states.async_set(ent, "off", {"installed_version": "v0.3.21-beta.203", "latest_version": "v0.3.20", "supported_features": 23})
    v = coord.update_view()
    assert v["hacs"] and v["installed"] == "v0.3.21-beta.203" and v["latest"] is None, v    # betas off: waits for v0.3.21
    coord.apply_settings({"update_button": True, "update_betas": True})
    v = coord.view()["update"]
    assert v["latest"] == {"version": "v0.3.21-beta.206", "url": "https://example.invalid/b206", "beta": True} and v["can_install"], v
    print("betas    :", v["installed"], "->", v["latest"]["version"])

    # ---- installing: the exact version asked of HACS; then the restart it needs
    calls = []

    async def install(call: ServiceCall):
        calls.append(dict(call.data))
        if hass.data.get("fail_install"):
            raise RuntimeError("download failed")
    hass.services.async_register("update", "install", install)
    for bad, why in (("v0.3.20", "not the update on offer"),):
        try:
            await coord.install_update(bad)
            raise AssertionError("installed a version not on offer")
        except ValidationError as err:
            assert why in str(err), err
    hass.data["fail_install"] = True
    try:
        await coord.install_update("v0.3.21-beta.206")
        raise AssertionError("a failed install not said")
    except ValidationError as err:
        assert "download failed" in str(err) and coord._upd_installing == "", err
    hass.data["fail_install"] = False
    coord._upd_installing = "v0.3.21-beta.206"
    try:
        await coord.install_update("v0.3.21-beta.206")
        raise AssertionError("two installs at once")
    except ValidationError as err:
        assert "already" in str(err)
    coord._upd_installing = ""
    r = await coord.install_update("v0.3.21-beta.206")
    assert calls[-1] == {"entity_id": ent, "version": "v0.3.21-beta.206"} and r["restart"] == "v0.3.21-beta.206", (calls, r)
    assert any("installed through HACS" in str(e) for e in coord.view()["events"]), coord.view()["events"][-3:]
    coord._upd_restart = ""
    print("install  : exact version asked, restart offered")

    # ---- HACS without SPECIFIC_VERSION: only when its own latest is the one offered (then no version is passed)
    hass.states.async_set(ent, "off", {"installed_version": "v0.3.21-beta.203", "latest_version": "v0.3.20", "supported_features": 1})
    assert coord.update_view()["can_install"] is False
    try:
        await coord.install_update("v0.3.21-beta.206")
        raise AssertionError("installed what HACS cannot be asked for")
    except ValidationError as err:
        assert "install it from HACS" in str(err)
    hass.states.async_set(ent, "on", {"installed_version": "v0.3.21-beta.203", "latest_version": "v0.3.21-beta.206", "supported_features": 1})
    await coord.install_update("v0.3.21-beta.206")
    assert calls[-1] == {"entity_id": ent}, calls

    # ---- a bad installed version: the manifest's is used; the websocket command
    hass.states.async_set(ent, "off", {"installed_version": "main", "supported_features": 23})
    import custom_components.homepower as HP
    assert coord.update_view()["installed"] == f"v{HP.VERSION}"
    was_version, HP.VERSION = HP.VERSION, "0.3.21b206"                # the manifest as CI writes a beta's (#283)
    v = coord.update_view()
    assert v["installed"] == "v0.3.21b206" and v["latest"] is None, v  # that beta is not offered as an update
    HP.VERSION = was_version
    from custom_components.homepower import websocket_api as H
    out = {}
    conn = SimpleNamespace(user=SimpleNamespace(is_admin=True), send_result=lambda i, r=None: out.update(r=("ok", r)),
                           send_error=lambda i, c, m: out.update(r=("err", m)), async_handle_exception=lambda m, e: out.update(r=("exc", e)))
    H.ws_update_install(hass, conn, {"id": 1, "type": "homepower/update/install", "version": "v9.9.9"})
    for _ in range(100):
        if "r" in out:
            break
        await asyncio.sleep(0.02)
    assert out["r"][0] == "err" and "not the update on offer" in out["r"][1], out
    print("websocket: a version not on offer refused")

    # ---- the release list failing, or not a list: said, kept trying
    for bad, why in ((Resp(403, {}), "403"), (Resp(200, {"message": "x"}), "not a list"), (OSError(), "OSError")):
        answer["r"], coord._upd_at = bad, -1e18
        await coord._refresh_updates()
        v = coord.update_view()
        assert why in v["error"] and not v["checked"], v
    answer["r"], coord._upd_at = Resp(200, RELEASES), -1e18
    await coord._refresh_updates()
    assert coord.update_view()["error"] == ""
    coord._upd_busy, coord._upd_at = True, -1e18
    n = len(asked)
    await coord._refresh_updates()
    assert len(asked) == n                                           # one look at a time
    coord._upd_busy = False

    # ---- opening the panel looks again once the last look is a quarter of an hour old (#284)
    from custom_components.homepower import websocket_api as H2
    import time as _t
    coord._upd_at, n = _t.monotonic(), len(asked)                    # just looked
    got = {}
    gconn = SimpleNamespace(user=SimpleNamespace(is_admin=True), send_result=lambda i, r=None: got.update(r=r), send_error=lambda i, c, m: got.update(e=m))
    H2.ws_get(hass, gconn, {"id": 2, "type": "homepower/get"})
    await hass.async_block_till_done()
    assert len(asked) == n and "r" in got, (len(asked), n, {k: str(v)[:300] for k, v in got.items()})   # looked a moment ago: not again
    coord._upd_at -= 15 * 60 + 1                                     # the default: a quarter of an hour
    H2.ws_get(hass, gconn, {"id": 3, "type": "homepower/get"})
    await hass.async_block_till_done()
    assert len(asked) == n + 1, asked
    print("open     : looked again after 15 minutes")

    # ---- every minute if set (#284), asking "only if changed": an unchanged list keeps what was found
    coord.apply_settings({"update_button": True, "update_betas": True, "update_check_min": 1})
    answer["r"], coord._upd_at = Resp(200, RELEASES, {"ETag": 'W/"abc"'}), -1e18
    await coord._refresh_updates()
    coord._upd_at -= 30
    n = len(asked)
    await coord._refresh_updates()
    assert len(asked) == n                                           # half a minute: not yet
    coord._upd_at -= 31
    answer["r"] = Resp(304, None)
    await coord._refresh_updates()
    assert len(asked) == n + 1 and sent_heads[-1].get("If-None-Match") == 'W/"abc"', sent_heads[-1]
    assert coord._releases == RELEASES and coord.update_view()["error"] == ""        # unchanged: the list found before stands
    answer["r"] = Resp(200, RELEASES)
    print("interval : every minute, unchanged lists free")

    # ---- switched off: not offered, and an install refused; on again, it looks at once (#284)
    coord.apply_settings({})
    assert coord.update_view() is None
    await coord._refresh_updates()
    coord.apply_settings({"update_button": True})
    n = len(asked)
    await coord._refresh_updates()
    assert len(asked) == n + 1                                       # switched on again: looked at once
    coord.apply_settings({})
    try:
        await coord.install_update("v0.3.21-beta.206")
        raise AssertionError("installed with updates off")
    except ValidationError as err:
        assert "not offered" in str(err)
    coord.update_view, saved = (lambda: (_ for _ in ()).throw(RuntimeError("x"))), coord.update_view
    assert coord.view()["update"] is None                            # a failing view never breaks the live view
    coord.update_view = saved
    print("failures : said; off refuses")

    aiohttp_client.async_get_clientsession = real
    await h.stop()
    print("E2E updates OK")


asyncio.run(main())
