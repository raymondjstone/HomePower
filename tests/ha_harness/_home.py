"""A running HomePower with one or more simulated Anker batteries, for the checks that look at one behaviour at a time."""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
import asyncio, tempfile
from types import SimpleNamespace
import conftest  # noqa: F401
import _harness  # noqa: F401
from test_drivers import FakeAnker
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from custom_components.homepower.manager import HomePowerManager
from custom_components.homepower.coordinator import HomePowerCoordinator


def load_entity_names(platform, domain: str) -> None:
    """Give a hand-made EntityPlatform the entity names from translations/en.json, as Home Assistant's loader does for a real
    one (it cannot find the integration here: the config folder is a temporary one). Entities are named from these, not from
    the code, so without them every battery sensor would be called just "HomePower A"."""
    import json

    path = os.path.join(ROOT, "custom_components", "homepower", "translations", "en.json")
    with open(path, encoding="utf-8") as f:
        names = json.load(f)["entity"].get(domain, {})
    flat = {f"component.homepower.entity.{domain}.{key}.name": v["name"] for key, v in names.items()}
    target = getattr(platform, "platform_data", None) or platform      # where the release in use keeps them
    target.platform_translations = target.object_id_platform_translations = flat


def new_entry(options=None):
    # auto_discover off unless a script asks for it: the background battery scan must never reach the real network from a test
    return ConfigEntry(data={}, disabled_by=None, discovery_keys={}, domain="homepower", entry_id="e1", minor_version=1,
                       options={"auto_discover": False, **(options or {})}, pref_disable_new_entities=False, pref_disable_polling=False, source="user",
                       subentries_data=[], title="HomePower", unique_id="homepower", version=1)


class Body:
    """A made-up answer's body in pieces, as aiohttp gives it: `content = property(_home.Body)` on one that has read()."""
    def __init__(self, resp): self.resp = resp

    async def iter_chunked(self, n):
        raw = await self.resp.read()
        for i in range(0, len(raw), n):
            yield raw[i:i + n]


class Home:
    async def start(self, batteries=("a",), kind="anker_e5000_pro", control=True, options=None):
        dt_util.set_default_time_zone(dt_util.get_time_zone("Europe/London"))
        tmp = tempfile.mkdtemp()
        self.hass = hass = HomeAssistant(tmp)
        hass.config.config_dir = tmp
        self.entry = entry = new_entry(options)
        self.mgr = mgr = HomePowerManager(hass)
        await mgr.async_load()
        self.coord = coord = HomePowerCoordinator(hass, entry, mgr, *mgr.build())
        mgr.coordinator = coord
        _harness.attach(hass, entry, mgr)
        hass.config_entries = SimpleNamespace(
            async_get_known_entry=lambda i: entry, async_entries=lambda d=None: [entry], async_wait_initialized=lambda: asyncio.sleep(0),
            async_update_entry=lambda e, options=None, **kw: coord.apply_settings(options) or True)
        self.fakes, self.servers = {}, []
        for did in batteries:
            fake = FakeAnker()
            srv = await asyncio.start_server(fake.handle, "127.0.0.1", 0)
            self.servers.append(srv)
            self.fakes[did] = fake
            await mgr.save_device({"device_id": did, "name": did.upper(), "kind": kind, "control_enabled": control,
                                   "connection": {"host": "127.0.0.1", "port": srv.sockets[0].getsockname()[1]}})
        await coord.async_refresh()
        return self

    async def stop(self):
        await self.coord.async_close()
        for srv in self.servers:
            srv.close()
