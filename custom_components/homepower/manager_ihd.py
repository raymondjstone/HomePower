"""The IHD tab's accounts (in-home displays and the smart-meter data behind them): keeping the Hildebrand Glow login,
starting its account (ihd_glow.py), and taking over from the separate Hildebrand Glow (DCC) integration so the same
sensors (same entity ids, so the Energy dashboard's history carries on) come from HomePower instead.

Part of HomePowerManager (manager.py)."""
from __future__ import annotations
from typing import TYPE_CHECKING, Any

import logging
from datetime import timedelta

from .core import ihd
from .core.address import tidy
from .core.serde import ValidationError
from .drivers.glow_api import GlowApiClient, GlowAuthError, GlowConnectionError, GlowError

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import HomePowerCoordinator
    from .ihd_glow import GlowAccount
    from .ihd_homewizard import HomeWizardMeters
    from .ihd_n3rgy import N3rgyAccount
    from .ihd_octopus import OctopusAccount
    from .ihd_geo import GeoAccount
    from .ihd_tibber import TibberPulse

_LOGGER = logging.getLogger(__name__)
GLOW_DOMAIN = "hildebrandglow_dcc"
GLOW_UID = "glow_"            # HomePower's Glow sensors' unique ids: this before the Glow integration's own
HW_UID = "hw_"                # a HomeWizard P1 meter's sensors: "hw_<serial>_<what>"
OCTO_UID = "octo_"            # an Octopus Home Mini meter's sensors: "octo_<device id>_<what>"
N3RGY_UID = "n3rgy_"          # n3rgy's sensors: "n3rgy_<fuel>_<what>"
TIBBER_UID = "tibber_"        # a Tibber Pulse's sensors: "tibber_<bridge>_<what>"
GEO_UID = "geo_"              # a geo display's sensors: "geo_<supply>_<what>"
PAIR_WAIT_S = 60              # how long the panel waits for the P1 meter's button to be pressed
PAIR_EVERY_S = 2.0
# the readers with a login or address kept (manager attributes): the IHD tab's, and the Anker and EcoFlow apps' schedules
# (manager_anker.py, manager_ecoflow_app.py)
READERS = ("geo", "tibber", "n3rgy", "octopus", "homewizard", "glow", "anker", "ecoflow_app")


class IhdMixin:
    if TYPE_CHECKING:
        hass: HomeAssistant
        coordinator: HomePowerCoordinator | None
        ihd_conf: dict[str, Any]
        glow: GlowAccount | None
        homewizard: HomeWizardMeters | None
        octopus: OctopusAccount | None
        n3rgy: N3rgyAccount | None
        tibber: TibberPulse | None
        geo: GeoAccount | None
        ihd_gen: int

        async def _save(self) -> None: ...

        def _anker_conf(self) -> dict[str, Any] | None: ...

        def _ecoflow_app_conf(self) -> dict[str, Any] | None: ...

    def start_ihd(self, only: str | None = None) -> None:
        """Start the readers set up on the IHD tab (the Glow account, the HomeWizard P1 meters, a Tibber Pulse, geo, an
        Octopus account, n3rgy). only: (re)start just that one (one of READERS), the others left running (#242)."""
        for name in READERS if only is None else (only,):
            self._stop_reader(name)
            self._start_reader(name)

    def stop_ihd(self, only: str | None = None) -> None:
        for name in READERS if only is None else (only,):
            self._stop_reader(name)

    def _start_reader(self, name: str) -> None:
        from .ihd_geo import GeoAccount
        from .ihd_glow import GlowAccount
        from .ihd_homewizard import HomeWizardMeters
        from .ihd_n3rgy import N3rgyAccount
        from .ihd_octopus import OctopusAccount
        from .ihd_tibber import TibberPulse
        from .manager_anker import AnkerSchedules
        from .manager_ecoflow_app import EcoFlowAppSchedules

        coord = self.coordinator
        reader: Any = None
        if name == "glow":
            conf = self.ihd_conf.get("glow")
            if isinstance(conf, dict) and conf.get("username") and conf.get("password"):
                reader = GlowAccount(self.hass, conf)
                if coord is not None:
                    coord.glow_local.listener = reader.on_mqtt     # the display's MQTT feed (gas too) comes through glow_local
        elif name == "homewizard":
            hws = self._hw_confs()
            reader = HomeWizardMeters(self.hass, hws) if hws else None
        else:
            conf_of = {"geo": (self._geo_conf, GeoAccount), "tibber": (self._tibber_conf, TibberPulse),
                       "n3rgy": (self._n3_conf, N3rgyAccount), "octopus": (self._octo_conf, OctopusAccount),
                       "anker": (self._anker_conf, AnkerSchedules), "ecoflow_app": (self._ecoflow_app_conf, EcoFlowAppSchedules)}
            get_conf, cls = conf_of[name]
            conf = get_conf()
            reader = cls(self.hass, conf) if conf is not None else None
            if name in ("anker", "ecoflow_app") and reader is not None:
                reader.keep = self._save
        setattr(self, name, reader)
        if reader is not None:
            if coord is not None:
                reader.changed = coord.async_update_listeners
            reader.start()

    def _stop_reader(self, name: str) -> None:
        reader = getattr(self, name, None)
        if reader is not None:
            reader.stop()
            if name == "glow" and self.coordinator is not None:
                self.coordinator.glow_local.listener = None
        setattr(self, name, None)

    def _entry_id(self) -> str:
        assert self.coordinator is not None and self.coordinator.config_entry is not None
        return self.coordinator.config_entry.entry_id

    def ihd_view(self) -> dict[str, Any]:
        glow = self.glow.view() if self.glow is not None else None
        hw_running = getattr(self, "homewizard", None)
        hws = hw_running.view() if hw_running is not None else [
            {"id": c["serial"], "name": c.get("name") or "P1 meter", "host": c.get("host", ""), "api": "v2" if c.get("token") else "v1",
             "online": False, "error": "", "reading": None} for c in self._hw_confs()]
        octo_running, oc = getattr(self, "octopus", None), self._octo_conf()
        octo = octo_running.view() if octo_running is not None else None if oc is None else \
            {"account": oc["account"], "error": "", "auth_failed": False, "gas_meters": 0, "meters": []}
        n3_running = getattr(self, "n3rgy", None)
        n3v = n3_running.view() if n3_running is not None else None if self._n3_conf() is None else \
            {"error": "", "auth_failed": False, "read": False, "fuels": {}}
        return {"glow": glow, "glow_integration": self._glow_integration(), "homewizard": hws, "octopus": octo, "n3rgy": n3v,
                "tibber": self._tibber_view(), "geo": self._geo_view()}

    # --- geo (its cloud, with the app's login) ----------------------------------------------------------------------

    def _geo_conf(self) -> dict[str, Any] | None:
        got = self.ihd_conf.get("geo")
        return got if isinstance(got, dict) and got.get("username") and got.get("password") and got.get("system_id") else None

    def _geo_view(self) -> dict[str, Any] | None:
        running: GeoAccount | None = getattr(self, "geo", None)
        conf = self._geo_conf()
        if running is not None:
            return running.view()
        return None if conf is None else {"username": conf["username"], "system": conf.get("name", ""), "online": False,
                                          "error": "", "auth_failed": False, "supplies": {}}

    async def save_geo(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Read a geo display through geo's cloud with the app's login (an empty password keeps the kept one): its first
        system with devices, checked by reading it."""
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        from .core import geo
        from .drivers.geo_api import GeoClient

        username = str(raw.get("username") or "").strip()
        old = self._geo_conf()
        password = str(raw.get("password") or "") or (old["password"] if old and old["username"] == username else "")
        if not username or not password:
            raise ValidationError("enter the email address and password of your geo app login")
        client = GeoClient(async_get_clientsession(self.hass), username, password)
        try:
            found = geo.systems(await client.systems())
            if not found:
                raise ValidationError("that geo login has no display with a meter on it")
            geo.periodic(await client.periodic(found[0][0]), geo.GeoReading())
        except geo.GeoError as err:
            raise ValidationError(str(err)) from err
        self.ihd_conf["geo"] = {"username": username, "password": password, "system_id": found[0][0], "name": found[0][1]}
        await self._save()
        self.start_ihd("geo")
        return self.ihd_view()

    async def remove_geo(self) -> dict[str, Any]:
        """Stop reading geo and remove its sensors and devices (their history stays in Home Assistant)."""
        if self._geo_conf() is None:
            raise ValidationError("no geo login is kept")
        self.ihd_conf.pop("geo", None)
        await self._save()
        self.start_ihd("geo")
        self._remove_own(GEO_UID)
        return self.ihd_view()

    # --- Tibber Pulse (its bridge, on the home network) ------------------------------------------------------------

    def _tibber_conf(self) -> dict[str, Any] | None:
        got = self.ihd_conf.get("tibber")
        return got if isinstance(got, dict) and got.get("host") and got.get("password") else None

    def _tibber_view(self) -> dict[str, Any] | None:
        running: TibberPulse | None = getattr(self, "tibber", None)
        conf = self._tibber_conf()
        if running is not None:
            return running.view()
        return None if conf is None else {"host": conf["host"], "node": int(conf.get("node") or 1), "online": False,
                                          "error": "", "auth_failed": False, "reading": None}

    async def save_tibber(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Read a Tibber Pulse through its bridge: its address, the password printed on it (empty keeps the kept one) and
        the Pulse's node number (1 unless the bridge has more than one); checked by reading a frame."""
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        from .core import homewizard as hw
        from .core import tibber as tb
        from .drivers.tibber_api import TibberBridgeClient

        host = tidy(str(raw.get("host") or ""))
        if not hw.valid_host(host):
            raise ValidationError("enter the bridge's IP address or host name")
        old = self._tibber_conf()
        password = str(raw.get("password") or "").strip() or (old["password"] if old else "")
        if not tb.valid_password(password):
            raise ValidationError("enter the password printed on the bridge (like AD56-54BA)")
        node = int(raw.get("node") or 1)
        if not 1 <= node <= 25:
            raise ValidationError("the node number is 1 to 25")
        try:
            tb.reading(tb.sml_values(await TibberBridgeClient(async_get_clientsession(self.hass), host, password, node).frame()))
        except tb.TibberError as err:
            raise ValidationError(str(err)) from err
        self.ihd_conf["tibber"] = {"host": host, "password": password, "node": node}
        await self._save()
        self.start_ihd("tibber")
        if old is not None and (old["host"], int(old.get("node") or 1)) != (host, node):
            self._remove_own(TIBBER_UID)                  # (another bridge or node: its sensors start again)
        return self.ihd_view()

    async def remove_tibber(self) -> dict[str, Any]:
        """Stop reading the Tibber Pulse and remove its sensors and device (their history stays in Home Assistant)."""
        if self._tibber_conf() is None:
            raise ValidationError("no Tibber Pulse is set up")
        self.ihd_conf.pop("tibber", None)
        await self._save()
        self.start_ihd("tibber")
        self._remove_own(TIBBER_UID)
        return self.ihd_view()

    # --- n3rgy ----------------------------------------------------------------------------------------------------

    def _n3_conf(self) -> dict[str, Any] | None:
        got = self.ihd_conf.get("n3rgy")
        return got if isinstance(got, dict) and got.get("mac") else None

    async def save_n3rgy(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Read the home's DCC data through n3rgy, keyed by the in-home display's MAC address (checked by reading its
        electricity and gas): the fuels n3rgy has are kept."""
        from homeassistant.helpers.aiohttp_client import async_get_clientsession
        from homeassistant.util import dt as dt_util

        from .core import n3rgy as n3
        from .drivers.n3rgy_api import N3rgyClient

        mac = n3.clean_mac(str(raw.get("mac") or ""))
        if mac is None:
            raise ValidationError("enter the in-home display's MAC address (16 letters and digits, as its settings show it)")
        client = N3rgyClient(async_get_clientsession(self.hass), mac)
        today = dt_util.utcnow().date()
        fuels = []
        try:
            for fuel in n3.FUELS:
                got = await client.consumption(fuel, today - timedelta(days=n3.DAYS_BACK), today + timedelta(days=1))
                if got is not None:
                    n3.values(got)
                    fuels.append(fuel)
        except n3.N3Error as err:
            raise ValidationError(str(err)) from err
        if not fuels:
            raise ValidationError("n3rgy has no meter data for that display")
        self.ihd_conf["n3rgy"] = {"mac": mac, "fuels": fuels}
        await self._save()
        self.start_ihd("n3rgy")
        for fuel in n3.FUELS:
            if fuel not in fuels:
                self._remove_own(f"{N3RGY_UID}{fuel}_", f"{N3RGY_UID}{fuel}")
        return self.ihd_view()

    async def remove_n3rgy(self) -> dict[str, Any]:
        """Stop reading n3rgy and remove its sensors and devices (their history stays in Home Assistant)."""
        if self._n3_conf() is None:
            raise ValidationError("n3rgy is not set up")
        self.ihd_conf.pop("n3rgy", None)
        await self._save()
        self.start_ihd("n3rgy")
        self._remove_own(N3RGY_UID)
        return self.ihd_view()

    # --- Octopus Home Mini ----------------------------------------------------------------------------------------

    def _octo_conf(self) -> dict[str, Any] | None:
        got = self.ihd_conf.get("octopus")
        return got if isinstance(got, dict) and got.get("account") and got.get("key") else None

    async def save_octopus(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Add (or change) the Octopus account whose Home Mini is read: its number and API key, checked by listing its
        meters. An empty key keeps the one kept."""
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        from .core import octopus as octo
        from .drivers.octopus_api import OctopusClient

        number = str(raw.get("account") or "").strip().upper()
        key = str(raw.get("key") or "").strip()
        old = self._octo_conf()
        if not key and old is not None:
            key = old["key"]
        if not octo.valid_account(number):
            raise ValidationError("enter the account number as Octopus shows it (A- and 8 letters or digits)")
        if not octo.valid_key(key):
            raise ValidationError("enter the API key from your Octopus account's developer settings (it starts sk_live_)")
        try:
            found, gas = octo.meters(await OctopusClient(async_get_clientsession(self.hass), key).account(number))
        except octo.OctoError as err:
            raise ValidationError(str(err)) from err
        if not found:
            raise ValidationError("that account has no smart electricity meter for a Home Mini to read")
        self.ihd_conf["octopus"] = {"account": number, "key": key, "gas_meters": gas,
                                    "meters": [{"device_id": m.device_id, "mpan": m.mpan, "serial": m.serial} for m in found]}
        await self._save()
        self.start_ihd("octopus")
        gone = {m["device_id"] for m in (old or {}).get("meters") or []} - {m.device_id for m in found}
        for did in sorted(gone):
            self._remove_own(f"{OCTO_UID}{did}_", f"{OCTO_UID}{did}")
        return self.ihd_view()

    async def remove_octopus(self) -> dict[str, Any]:
        """Forget the Octopus account and remove its sensors and devices (their history stays in Home Assistant)."""
        if self._octo_conf() is None:
            raise ValidationError("no Octopus account is kept")
        self.ihd_conf.pop("octopus", None)
        await self._save()
        self.start_ihd("octopus")
        self._remove_own(OCTO_UID)
        return self.ihd_view()


    # --- HomeWizard Wi-Fi P1 meters -------------------------------------------------------------------------------

    def _hw_confs(self) -> list[dict[str, Any]]:
        got = self.ihd_conf.get("homewizard")
        return [c for c in got if isinstance(c, dict) and c.get("serial") and c.get("host")] if isinstance(got, list) else []

    async def _hw_store(self, conf: dict[str, Any]) -> dict[str, Any]:
        """Keep one meter's settings (replacing the one with its serial) and read the meters again."""
        self.ihd_conf["homewizard"] = [c for c in self._hw_confs() if c["serial"] != conf["serial"]] + [conf]
        await self._save()
        self.start_ihd("homewizard")
        return self.ihd_view()

    def _hw_name(self, raw: dict[str, Any], info: dict[str, str]) -> str:
        name = str(raw.get("name") or "").strip()[:60]
        return name or info.get("product_name") or "P1 meter"

    @staticmethod
    def _hw_host(raw: dict[str, Any]) -> str:
        from .core import homewizard as hw

        host = tidy(str(raw.get("host") or ""))
        if not hw.valid_host(host):
            raise ValidationError("enter the P1 meter's IP address or host name (as the HomeWizard app shows it)")
        return host

    async def _hw_probe(self, host: str, token: str | None) -> dict[str, str]:
        """What the meter says it is, and that it gives readings. Only the P1 meter is read so far."""
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        from .core import homewizard as hw
        from .drivers.homewizard_api import HomeWizardClient, tls_context

        tls = await self.hass.async_add_executor_job(tls_context) if token else None
        client = HomeWizardClient(async_get_clientsession(self.hass), host, token, tls)
        try:
            info = hw.device_info(await client.info())
            if info["product_type"] != hw.P1_TYPE:
                raise ValidationError(f"that is a HomeWizard {info['product_name'] or info['product_type']}: only the Wi-Fi P1 meter is read so far")
            hw.parse(await client.measurement())
        except hw.HwError as err:
            raise ValidationError(str(err)) from err
        return info

    async def save_homewizard(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Add (or change the name or address of) a P1 meter read over API v1 (Local API switched on in the HomeWizard app).
        One already paired keeps its token: it is checked with it."""
        host = self._hw_host(raw)
        old = next((c for c in self._hw_confs() if c["serial"] == raw.get("id")), None) if raw.get("id") else None
        token = old.get("token") if old else None
        info = await self._hw_probe(host, token)
        if old is not None and info["serial"] != old["serial"]:
            raise ValidationError("a different P1 meter answers at that address")
        return await self._hw_store({"serial": info["serial"], "host": host, "name": self._hw_name(raw, info), "token": token or "",
                                     "product_name": info["product_name"], "firmware": info["firmware_version"]})

    async def pair_homewizard(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Pair a P1 meter over API v2: asks for a token until its button is pressed (PAIR_WAIT_S at most)."""
        import asyncio
        import time

        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        from .core import homewizard as hw
        from .drivers.homewizard_api import HomeWizardClient, HwPairWaiting, tls_context

        host = self._hw_host(raw)
        tls = await self.hass.async_add_executor_job(tls_context)
        client = HomeWizardClient(async_get_clientsession(self.hass), host, None, tls)
        until = time.monotonic() + PAIR_WAIT_S
        while True:
            try:
                token = await client.pair()
                break
            except HwPairWaiting as err:
                if time.monotonic() >= until:
                    raise ValidationError("the button on the P1 meter was not pressed in time: try again") from err
                await asyncio.sleep(PAIR_EVERY_S)
            except hw.HwError as err:
                raise ValidationError(f"{err} (pairing needs the meter's API v2: a recent firmware)") from err
        info = await self._hw_probe(host, token)
        return await self._hw_store({"serial": info["serial"], "host": host, "name": self._hw_name(raw, info), "token": token,
                                     "product_name": info["product_name"], "firmware": info["firmware_version"]})

    async def remove_homewizard(self, mid: str) -> dict[str, Any]:
        """Forget a P1 meter and remove its sensors and device (their history stays in Home Assistant)."""
        if not any(c["serial"] == mid for c in self._hw_confs()):
            raise ValidationError("no such P1 meter")
        self.ihd_conf["homewizard"] = [c for c in self._hw_confs() if c["serial"] != mid]
        await self._save()
        self.start_ihd("homewizard")
        self._remove_own(f"{HW_UID}{mid}_", f"{HW_UID}{mid}")
        return self.ihd_view()

    def _remove_own(self, uid_prefix: str, device_id: str | None = None) -> None:
        """HomePower's own sensors whose unique ids start so, and its devices (by identifier: the prefix, or exactly
        device_id), are removed; their lists start again."""
        from homeassistant.helpers import device_registry as dr
        from homeassistant.helpers import entity_registry as er

        from .const import DOMAIN

        reg = er.async_get(self.hass)
        for e in list(reg.entities.values()):
            if e.platform == DOMAIN and str(e.unique_id).startswith(uid_prefix):
                reg.async_remove(e.entity_id)
        devices = dr.async_get(self.hass)
        for d in dr.async_entries_for_config_entry(devices, self._entry_id()) if self.coordinator is not None else []:
            if any(dom == DOMAIN and (str(i) == device_id if device_id else str(i).startswith(uid_prefix)) for dom, i in d.identifiers):
                devices.async_remove_device(d.id)
        self.ihd_gen = getattr(self, "ihd_gen", 0) + 1         # the sensors' lists start again: one added again is made anew
        if self.coordinator is not None:
            self.coordinator.async_update_listeners()

    def _glow_integration(self) -> dict[str, Any] | None:
        """The separate Hildebrand Glow (DCC) integration, if it is set up: what taking over from it would move."""
        try:
            entries = [e for e in self.hass.config_entries.async_entries(GLOW_DOMAIN) if not e.disabled_by]
            return {"title": entries[0].title, "entities": len(self._glow_entities())} if entries else None
        except Exception:  # noqa: BLE001 - only an offer shown in the panel
            _LOGGER.debug("could not look for the Hildebrand Glow (DCC) integration", exc_info=True)
            return None

    def _glow_entities(self) -> list[Any]:
        from homeassistant.helpers import entity_registry as er

        return [e for e in er.async_get(self.hass).entities.values() if e.platform == GLOW_DOMAIN and e.unique_id]

    async def _check_login(self, username: str, password: str) -> None:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        try:
            await GlowApiClient(async_get_clientsession(self.hass), username, password).authenticate()
        except GlowAuthError as err:
            raise ValidationError("Hildebrand refused that email address and password (the Bright app's login)") from err
        except GlowConnectionError as err:        # (its own words already say it: "could not reach Hildebrand: ...")
            raise ValidationError(str(err)) from err
        except GlowError as err:
            raise ValidationError(f"could not reach Hildebrand: {err}") from err

    async def save_glow(self, raw: dict[str, Any]) -> dict[str, Any]:
        """The Glow login (the Bright app's) and whether to use the display's MQTT feed. An empty password keeps the kept one."""
        got = self.ihd_conf.get("glow")
        old: dict[str, Any] = got if isinstance(got, dict) else {}
        username = str(raw.get("username") or "").strip()
        password = str(raw.get("password") or "") or (old.get("password", "") if username.lower() == str(old.get("username", "")).lower() else "")
        prefix = str(raw.get("prefix") or "").strip().strip("/")
        if not username or not password:
            raise ValidationError("enter the email address and password of your Bright app account")
        if prefix and not ihd.valid_prefix(prefix):
            raise ValidationError("the MQTT topic prefix may not hold + or #")
        await self._check_login(username, password)
        self.ihd_conf["glow"] = {**old, "username": username, "password": password, "mqtt": bool(raw.get("mqtt")), "prefix": prefix}
        await self._save()
        if old and bool(old.get("mqtt")) != bool(raw.get("mqtt")) and self.coordinator is not None:
            # the sensors come from elsewhere (the display's feed or the API): HomePower is reloaded to make them so
            self.stop_ihd()
            self.hass.config_entries.async_schedule_reload(self._entry_id())
        else:
            self.start_ihd("glow")
        return self.ihd_view()

    async def remove_glow(self) -> dict[str, Any]:
        """Forget the login and remove HomePower's Glow sensors (their history stays in Home Assistant)."""
        self.stop_ihd("glow")
        self.ihd_conf.pop("glow", None)
        await self._save()                # (the other readers read on)
        self._remove_own(GLOW_UID)
        return self.ihd_view()

    async def glow_action(self, what: str) -> dict[str, Any]:
        if what not in ("catchup", "clear_cache"):
            raise ValidationError("unknown action")
        if self.glow is None:
            raise ValidationError("no Glow account is set up")
        try:
            return await self.glow.action(what)
        except GlowError as err:
            raise ValidationError(str(err)) from err

    async def glow_takeover(self) -> dict[str, Any]:
        """Take over from the Hildebrand Glow (DCC) integration: its login (and MQTT choice) is kept here, the integration
        is disabled (not deleted: it can be turned back on), its sensors' registry entries are moved to HomePower, and
        HomePower makes the same sensors under them: the same entity ids and settings, so dashboards, automations and the
        Energy dashboard's history carry on. HomePower is reloaded to make them."""
        from homeassistant.config_entries import ConfigEntryDisabler
        from homeassistant.helpers import entity_registry as er

        from .const import DOMAIN

        entries = [e for e in self.hass.config_entries.async_entries(GLOW_DOMAIN) if not e.disabled_by]
        if not entries:
            raise ValidationError("the Hildebrand Glow (DCC) integration is not set up")
        src = entries[0]
        username, password = str(src.data.get("username") or ""), str(src.data.get("password") or "")
        if not username or not password:
            raise ValidationError("the Hildebrand Glow (DCC) integration has no login to take over")
        await self._check_login(username, password)
        moved = {f"{GLOW_UID}{e.unique_id}": e.entity_id for e in self._glow_entities() if e.config_entry_id == src.entry_id}
        await self.hass.config_entries.async_set_disabled_by(src.entry_id, ConfigEntryDisabler.USER)
        reg = er.async_get(self.hass)
        for e in list(reg.entities.values()):      # HomePower's own made before (both were running): the old ids win
            if e.platform == DOMAIN and e.unique_id in moved and e.entity_id != moved[e.unique_id]:
                reg.async_remove(e.entity_id)
                # Home Assistant would give it its old id back when it is made again: forgotten, so the Glow one is used
                getattr(reg, "deleted_entities", {}).pop((e.domain, DOMAIN, e.unique_id), None)
        for e in self._glow_entities():
            if e.config_entry_id == src.entry_id:
                self._move_entity(reg, e.entity_id, f"{GLOW_UID}{e.unique_id}")
        self.ihd_conf["glow"] = {"username": username, "password": password, "mqtt": bool(src.options.get("mqtt_enabled")),
                                 "prefix": str(src.options.get("mqtt_topic_prefix") or ""), "entity_ids": moved}
        await self._save()
        coord = self.coordinator
        if coord is not None:
            self.hass.config_entries.async_schedule_reload(self._entry_id())
        _LOGGER.info("HomePower took over %d sensors from the Hildebrand Glow (DCC) integration", len(moved))
        return {"moved": len(moved)}

    def _move_entity(self, reg: Any, entity_id: str, unique_id: str) -> None:
        """One of the Glow integration's registry entries, moved to HomePower rather than removed, so what the user set
        on it (name, icon, area, display unit, hidden or disabled) stays. (Turning the integration off marked it disabled
        by its config entry: Home Assistant takes that off when it moves to HomePower's.) Removed instead if it cannot be
        moved (still loaded): HomePower then makes it anew, same id."""
        from .const import DOMAIN

        try:
            reg.async_update_entity_platform(entity_id, DOMAIN, new_config_entry_id=self._entry_id(), new_unique_id=unique_id,
                                             new_device_id=None)
        except ValueError:
            _LOGGER.debug("could not move %s to HomePower: removed, made anew", entity_id, exc_info=True)
            reg.async_remove(entity_id)
