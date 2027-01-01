"""Config flow: one click to add. All settings, batteries and schedules live in the HomePower panel."""
from __future__ import annotations
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from homeassistant import config_entries

from homeassistant.core import callback

from ._schema import vol
from .const import DOMAIN
from .core.found import (ECOFLOW_LOCAL_KIND, ZENDURE_KIND, anker_kinds, discovered_name, is_zendure_meter, known_hosts, match_known,
                         new_device_id, norm_serial, zendure_announced)
from .core.meters import ANKER_METER_CODES, anker_product_code
from .core.serde import ValidationError, fill_from_probe
from .core.settings import currency_symbol
from .options_flow import HomePowerOptionsFlow, _dropdown, _num, _readings, again
from .runtime import running_manager

if TYPE_CHECKING:
    from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
    from homeassistant.helpers.typing import DiscoveryInfoType


class HomePowerConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry[Any]) -> HomePowerOptionsFlow:
        return HomePowerOptionsFlow()

    def __init__(self) -> None:
        self._found: dict[str, Any] = {}          # the battery a discovery offers: vendor, host, port, serial, model (, x1)
        self._raw: dict[str, Any] = {}            # the battery being added
        self._info: dict[str, Any] = {}           # what it reported when probed

    def _home(self) -> config_entries.ConfigEntry[Any] | None:
        """HomePower's own entry, if it is set up (an ignored discovery is not one)."""
        return next(iter(self._async_current_entries(include_ignore=False)), None)

    def _money(self) -> dict[str, Any]:
        """The currency symbol a new installation starts with: the home's own, once Home Assistant has been told its country (its
        currency is the euro until then), else HomePower's £ (#1111)."""
        home = self.hass.config
        return {"currency": currency_symbol(home.currency)} if home.country else {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        # One HomePower per Home Assistant. (Not the manifest's single_config_entry: that would also stop every discovered
        # battery being offered once HomePower is set up, since each one arrives as a config flow of its own.)
        if self._home() is not None:
            return self.async_abort(reason="single_instance_allowed")
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(title="HomePower", data=self._money())
        return self.async_show_form(step_id="user")

    # ---- a battery found on the network: EcoFlow (_ecoflow._tcp), Anker (_anker_power._udp, with its serial and part
    # number, as Anker's own integration finds it) and Zendure SolarFlows (_zendure._tcp, its zenSDK local API, named
    # Zendure-<model>-<MAC>) announce themselves; HomePower's own scan finds Anker ones too
    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> config_entries.ConfigFlowResult:
        props = discovery_info.properties or {}
        if str(getattr(discovery_info, "type", "") or "").startswith("_zendure."):
            model, mac = zendure_announced(str(getattr(discovery_info, "name", "") or ""))
            if is_zendure_meter(model):
                return self.async_abort(reason="not_a_battery")
            home = self._home()
            if home is not None and not home.options.get("auto_discover", True):
                return self.async_abort(reason="discovery_off")       # (nothing offered, nothing moved: as for the others)
            # read as plug-in solar already (a SolarFlow with no pack): followed to its new address if it moved (#503)
            mgr = running_manager(self.hass)
            if mgr is not None and await mgr.zendure_solar_announced(str(discovery_info.host), int(discovery_info.port or 80), mac,
                                                                     norm_serial(props.get("sn"))):
                return self.async_abort(reason="solar_known")
            # its MAC address tells it apart: in its name every time it announces itself (a serial in its announcement only
            # when there is no MAC, so a battery known by one is not taken for a new one when an announcement has both)
            return await self._discovered({"vendor": "zendure", "host": str(discovery_info.host), "port": int(discovery_info.port or 80),
                                           "serial": mac or norm_serial(props.get("sn")), "kind": ZENDURE_KIND,
                                           "model": f"Zendure {model}" if model else None})
        if str(getattr(discovery_info, "type", "") or "").startswith("_anker_power."):
            serial = norm_serial(props.get("sn"))
            if anker_product_code(serial) in ANKER_METER_CODES:          # an Anker smart meter: offered on the Meters tab
                return await self._anker_meter_announced(str(discovery_info.host), serial, str(props.get("pn") or "").strip() or None)
            # an address HomePower already talks to, whose serial matches no battery: the same battery, its announced serial
            # written differently from the one it reports over Modbus (the scan, which reads that, catches a real swap)
            mgr = running_manager(self.hass)
            if mgr is not None and str(discovery_info.host) in known_hosts(mgr.devices) \
                    and match_known(mgr.devices, "anker", str(discovery_info.host), 502, serial)[0] is None:
                return self.async_abort(reason="battery_known")
            # its Modbus TCP service is on 502 (the announced port is Anker's own protocol)
            return await self._discovered({"vendor": "anker", "host": str(discovery_info.host), "port": 502, "serial": serial,
                                           "model": str(props.get("pn") or "").strip() or None})
        return await self._discovered({
            "vendor": "ecoflow", "host": str(discovery_info.host), "port": int(discovery_info.port or 502),
            "serial": norm_serial(props.get("serial")), "model": (str(props.get("model") or "").strip() or None)})

    async def _anker_meter_announced(self, host: str, serial: str | None, model: str | None) -> config_entries.ConfigFlowResult:
        """An Anker smart meter announced itself: one HomePower reads gets its new address if it moved; a new one is offered
        on the Meters tab (Found). No flow is shown: a meter is added there, where what each clamp measures is chosen."""
        home, mgr = self._home(), running_manager(self.hass)
        if mgr is None or (home is not None and not home.options.get("auto_discover", True)):
            return self.async_abort(reason="meter_found")
        await mgr.meter_announced(host, 502, serial, model)
        return self.async_abort(reason="meter_found")

    async def async_step_integration_discovery(self, discovery_info: DiscoveryInfoType) -> config_entries.ConfigFlowResult:
        return await self._discovered(dict(discovery_info))

    async def _discovered(self, found: dict[str, Any]) -> config_entries.ConfigFlowResult:
        vendor, host, port, serial = found["vendor"], found["host"], int(found.get("port") or 502), norm_serial(found.get("serial"))
        uid, at = f"{vendor}_{serial}" if serial else f"{vendor}_{host}:{port}", f"{host}:{port}"
        for flow in self._async_in_progress(include_uninitialized=True, match_context={"unique_id": uid}):
            # already waiting to be added, but found at another address: this one takes its place (#1070)
            if (flow["context"].get("title_placeholders") or {}).get("at", at) != at:
                self.hass.config_entries.flow.async_abort(flow["flow_id"])
        await self.async_set_unique_id(uid)
        self._abort_if_unique_id_configured()         # the user chose Ignore for this battery before
        home = self._home()
        if home is not None and not home.options.get("auto_discover", True):
            return self.async_abort(reason="discovery_off")
        mgr = running_manager(self.hass)
        if mgr is not None:
            did, update = match_known(mgr.devices, vendor, host, port, serial)
            if did is not None:
                if update is not None and not mgr.being_let_go(did):        # the same battery at a new address (or now with its serial): put it right
                    try:
                        await mgr.save_device(update)
                    except ValidationError:
                        pass
                return self.async_abort(reason="battery_known")
        self._found = {**found, "port": port, "serial": serial}
        self.context["title_placeholders"] = {"name": discovered_name(vendor, found.get("model"), serial), "at": at}
        return await self.async_step_discovery_confirm()

    def _kind_field(self) -> dict[Any, Any]:
        if self._found["vendor"] != "anker":
            return {}
        kinds, start = anker_kinds(bool(self._found.get("x1")), self._found.get("serial"))
        key = vol.Required("kind", default=start) if start else vol.Required("kind")
        return {key: _dropdown(kinds)}

    async def async_step_discovery_confirm(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        found, errors, detail = self._found, {}, ""
        home, mgr = self._home(), running_manager(self.hass)
        if home is not None and mgr is None:
            return self.async_abort(reason="not_loaded")
        if user_input is not None:
            conn = {"host": found["host"], "port": found["port"], **({"serial": found["serial"]} if found.get("serial") else {})}
            self._raw = {"name": str(user_input["name"]).strip() or discovered_name(found["vendor"], found.get("model"), found.get("serial")),
                         "kind": user_input.get("kind") or found.get("kind") or ECOFLOW_LOCAL_KIND, "connection": conn,
                         "control_enabled": bool(user_input.get("control_enabled", False))}
            if mgr is None:
                # HomePower is not set up yet: set it up, with this battery added as soon as it runs
                await self.async_set_unique_id(DOMAIN, raise_on_progress=False)
                return self.async_create_entry(title="HomePower", data={"discovered": [self._raw], **self._money()})
            try:
                self._info = await mgr.probe({"kind": self._raw["kind"], "connection": conn})
            except ValidationError as err:
                errors, detail = {"base": "cannot_connect_battery"}, str(err)
            else:
                return await self.async_step_discovery_details()
        fields = {vol.Required("name", default=discovered_name(found["vendor"], found.get("model"), found.get("serial"))): str,
                  **self._kind_field(), vol.Optional("control_enabled", default=False): bool}
        return self.async_show_form(
            step_id="discovery_confirm", errors=errors, data_schema=vol.Schema(fields),
            description_placeholders={"name": discovered_name(found["vendor"], found.get("model"), found.get("serial")),
                                      "host": f"{found['host']}:{found['port']}", "error": detail})

    async def async_step_discovery_details(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Only what the battery did not report itself (usually nothing)."""
        missing = [k for k in ("capacity_wh", "max_charge_w", "max_discharge_w") if not self._info.get(k)]
        selectors = {"capacity_wh": _num(100, 200000, "Wh", 10), "max_charge_w": _num(0, 50000, "W", 50), "max_discharge_w": _num(0, 50000, "W", 50)}

        def form() -> config_entries.ConfigFlowResult:
            return self.async_show_form(step_id="discovery_details", data_schema=vol.Schema({vol.Required(k): selectors[k] for k in missing}),
                                        description_placeholders={"readings": _readings(self._info) or "connected"})

        if user_input is None and missing:
            return form()
        raw = fill_from_probe({**self._raw, **{k: (user_input or {})[k] for k in missing if k in (user_input or {})}}, self._info)
        raw.setdefault("min_soc", 10)
        mgr = running_manager(self.hass)
        if mgr is None:
            return self.async_abort(reason="not_loaded")
        try:
            await mgr.save_device({**raw, "device_id": new_device_id(raw["name"], mgr.devices)}, new=True)
        except ValidationError as err:
            return again(form(), user_input or {}, err)
        return self.async_abort(reason="battery_added", description_placeholders={"name": raw["name"]})

    # ---- EcoFlow refused the account keys: take new ones, for every EcoFlow battery on that account
    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> config_entries.ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        mgr = running_manager(self.hass)
        if mgr is None:
            return self.async_abort(reason="not_loaded")
        cloud = [d for d in mgr.devices.values() if d.get("driver") == "ecoflow_stream"]
        errors, detail = {}, ""
        if user_input is not None:
            keys = {k: str(user_input[k]).strip() for k in ("access_key", "secret_key")}
            # each region the batteries are in: the account whose keys these are may not be the first battery's
            mine, answered = [], False
            for region in dict.fromkeys((d.get("connection") or {}).get("region", "eu") for d in cloud) or ["eu"]:
                try:
                    found = {d["sn"] for d in await mgr.discover_ecoflow(region, keys["access_key"], keys["secret_key"])}
                except ValidationError as err:
                    detail = str(err)
                    continue
                answered = True
                mine += [d for d in cloud if (c := d.get("connection") or {}).get("sn") in found and c.get("region", "eu") == region]
            try:
                for dev in [now for d in mine if (now := mgr.devices.get(d["device_id"]))]:       # (as they are after the wait, #1058)
                    await mgr.save_device({**dev, "connection": {**dev["connection"], **keys}})
                if mine:
                    return self.async_abort(reason="reauth_successful")
                errors = {"base": "no_match" if answered else "cannot_connect"}
            except ValidationError as err:
                errors, detail = {"base": "cannot_connect"}, str(err)
        return self.async_show_form(
            step_id="reauth_confirm", errors=errors, description_placeholders={"error": detail},
            data_schema=vol.Schema({vol.Required("access_key"): str, vol.Required("secret_key"): str}))
