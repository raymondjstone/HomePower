"""Websocket API used by the HomePower sidebar panel."""
from __future__ import annotations

import logging
import weakref
from collections.abc import Awaitable, Callable, Coroutine
from typing import TYPE_CHECKING, Any

from homeassistant.components import websocket_api
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from ._schema import vol
from .autodiscover import withdraw_offers
from .const import DOMAIN, SIGNAL_UPDATE
from .core.address import without_unseen
from .core.meters import catalogue as meter_catalogue, circuit_sockets
from .core.profiles import catalogue
from .core.serde import ValidationError, check_watts
from .core.settings import DEFAULTS, SettingsError, clean
from .runtime import running_manager
from .drivers.local_http import err_words

_LOGGER = logging.getLogger(__name__)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .coordinator import HomePowerCoordinator
    from .manager import HomePowerManager

# what a command below returns: the result sent back to the panel
type _Command = Callable[[HomeAssistant, dict[str, Any]], Awaitable[Any]]


def _mgr(hass: HomeAssistant) -> HomePowerManager:
    mgr = running_manager(hass)
    if mgr is None:
        raise ValidationError("HomePower is still starting; try again in a moment")
    return mgr


def _coord(hass: HomeAssistant) -> HomePowerCoordinator:
    c = _mgr(hass).coordinator
    if c is None:
        raise ValidationError("HomePower is still starting; try again in a moment")
    return c


def _entry(hass: HomeAssistant) -> ConfigEntry[Any] | None:
    entries = hass.config_entries.async_entries(DOMAIN)
    return entries[0] if entries else None


SECRET_SETTINGS = ("pushover_user", "pushover_token")     # shown to the panel only as MASK (#294)


def _settings(entry: ConfigEntry[Any], secrets: bool = False) -> dict[str, Any]:
    from .core.pushover import MASK
    cfg = {**entry.data, **entry.options}
    out = {k: cfg.get(k, d) for k, d in DEFAULTS.items()}
    if not secrets:
        out.update({k: MASK for k in SECRET_SETTINGS if out.get(k)})
    return out


def _config_tag(mgr: HomePowerManager, entry: ConfigEntry[Any] | None) -> str:
    """Changes whenever the configuration does: a page left open then fetches it again (#780). Says nothing of what is in it."""
    import hashlib

    rows = (mgr.devices, mgr.schedules, mgr.goals, mgr.meters, mgr.sockets, mgr.scenes, _settings(entry) if entry else None,
            mgr.entity_ids())        # (a sensor renamed, or a new battery's just made: #1089)
    return hashlib.sha256(repr(rows).encode()).hexdigest()[:12]


def _payload(hass: HomeAssistant) -> dict[str, Any]:
    from . import ASSET_TAG, VERSION               # here, not at the top: __init__ imports this module

    mgr, entry = _mgr(hass), _entry(hass)
    return {
        # asset_tag: which panel files this server serves; a page still running older ones reloads itself (homepower-panel.js)
        "versions": {"homepower": VERSION, "home_assistant": HA_VERSION, "asset_tag": ASSET_TAG},
        "config_tag": _config_tag(mgr, entry),
        "devices": mgr.public_devices(),
        "schedules": list(mgr.schedules.values()),
        "goals": list(mgr.goals.values()),
        "settings": _settings(entry) if entry else {},
        "catalogue": catalogue(),
        "meters": mgr.public_meters(), "meter_catalogue": meter_catalogue(),
        "sockets": list(mgr.sockets.values()),
        # the meters' circuit channels, shown as sockets (read-only: edited on the Meters tab)
        "meter_circuits": [c for c in circuit_sockets(list(mgr.meters.values())) if c["socket_id"] not in mgr.sockets],
        "paused": mgr.paused, "safe": mgr.safe, "backup": mgr.backup, "away": mgr.away, "scenes": list(mgr.scenes.values()),
        "entity_ids": mgr.entity_ids(),
        "live": mgr.coordinator.view() if mgr.coordinator else {"devices": {}, "events": []},
    }


@callback
def async_register(hass: HomeAssistant) -> None:
    for cmd in (ws_get, ws_subscribe, ws_save_device, ws_delete_device, ws_reorder_devices, ws_scan_registers, ws_read_registers, ws_register_notes, ws_whatif, ws_savings, ws_backups, ws_backup_now, ws_restore_backup, ws_compare_tariffs, ws_solar_forecast,
                ws_save_schedule, ws_delete_schedule, ws_save_settings, ws_pause,
                ws_override, ws_clear_override,
                ws_discover_anker, ws_discover_ecoflow, ws_probe, ws_control, ws_confirm, ws_safe, ws_debug, ws_scan_ports,
                ws_save_goal, ws_delete_goal, ws_trial_start, ws_trial_stop, ws_appliance_plan, ws_appliance_cancel, ws_flag, ws_preview, ws_diagnostics, ws_test, ws_device_details, ws_reserves, ws_set_reserve, ws_device_setting,
                ws_save_scene, ws_delete_scene, ws_apply_scene, ws_export, ws_export_setup, ws_import, ws_hardware_report, ws_hw_report_answer, ws_suppress_alert, ws_dismiss_setup, ws_update_install, ws_pushover_test, ws_pushover_sounds,
                ws_save_meter, ws_delete_meter, ws_probe_meter, ws_shelly_meters, ws_found_meters,
                ws_save_socket, ws_delete_socket, ws_socket_candidates,
                ws_ihd, ws_glow_save, ws_glow_remove, ws_glow_action, ws_glow_takeover, ws_hw_save, ws_hw_pair, ws_hw_remove, ws_octo_save, ws_octo_remove, ws_n3_save, ws_n3_remove, ws_tibber_save, ws_tibber_remove, ws_geo_save, ws_geo_remove,
                ws_anker_save, ws_anker_refresh, ws_anker_week, ws_anker_remove, ws_ecoflow_app_save, ws_ecoflow_app_refresh, ws_ecoflow_app_remove,
                ws_ecoflow_app_task, ws_powercuts_refresh, ws_warnings_refresh, ws_lightning_map, ws_powercuts_map):
        websocket_api.async_register_command(hass, cmd)


@websocket_api.websocket_command({vol.Required("type"): "homepower/get"})
@websocket_api.require_admin
@callback
def ws_get(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    try:
        payload = _payload(hass)
    except ValidationError as err:   # e.g. still starting
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"], payload)
    # the panel opened: HomePower's releases looked at again unless that was within Settings > check every (shown with the
    # next push, #284). Not while the control loop is still starting: the answer above was already sent, so a second one
    # (an error for the same request) must not follow it
    if (mgr := running_manager(hass)) is not None and mgr.coordinator is not None:
        hass.async_create_task(mgr.coordinator._refresh_updates(), "homepower update check")


# the live view last built for a cycle's push, (cycle token, coordinator, view): the pages open at once share it (#605); a
# page's first push (cycle None) is built for it
_VIEW: dict[str, tuple[object, Callable[[], Any], dict[str, Any], dict[str, bytes]]] = {}


def _packed(view: dict[str, Any], into: dict[str, bytes]) -> dict[str, bytes]:
    """Each part of the live view as JSON (worked out once for all the pages open), to tell which parts changed since the last
    update. The parts themselves cannot be compared: some are HomePower's own lists, changed in place."""
    if not into:
        from homeassistant.helpers.json import json_bytes

        try:
            into.update({k: json_bytes(v) for k, v in view.items()})
        except (TypeError, ValueError):          # something JSON has no form for: whole views, as Home Assistant sends them
            return {}
    return into


@websocket_api.websocket_command({vol.Required("type"): "homepower/subscribe", vol.Optional("changes", default=False): bool})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Push the live view whenever the control loop finishes a cycle. With `changes` (a page that asks for them): the whole view
    first, then only the parts that changed ({"changed": {...}, "gone": [...]}), well under half of it (#873)."""
    sent: dict[str, bytes] = {}

    @callback
    def push(cycle: object = None) -> None:
        # Looked up every time: after the integration is reloaded there is a new control loop to follow.
        mgr = running_manager(hass)
        coord = mgr.coordinator if mgr else None
        if coord:
            last = _VIEW.get("last")
            if cycle is not None and last is not None and last[0] is cycle and last[1]() is coord:
                view, packed = last[2], last[3]           # another page open on the same cycle: the view already built (#605)
            else:
                try:
                    view = coord.view()
                    view["config_tag"] = _config_tag(coord.manager, _entry(hass))
                except Exception:  # noqa: BLE001 - never let a drawing bug escape into Home Assistant's dispatcher every cycle
                    coord._log_failure("live view", "could not build the panel's live view")
                    return
                packed = {}
                if cycle is not None:
                    _VIEW["last"] = (cycle, weakref.ref(coord), view, packed)     # (not keeping an unloaded one alive)
            from . import ASSET_TAG
            # Home Assistant subscribes a page again after a restart: the first push tells a page with older panel files
            view["asset_tag"] = ASSET_TAG
            event = view
            if msg.get("changes"):
                now = _packed(view, packed)
                if sent and now:
                    event = {"changed": {k: view[k] for k, v in now.items() if sent.get(k) != v}, "gone": [k for k in sent if k not in now]}
                sent.clear()
                sent.update(now)
            connection.send_message(websocket_api.event_message(msg["id"], event))

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(hass, SIGNAL_UPDATE, push)
    connection.send_result(msg["id"])
    push()


def _guard(fn: _Command) -> Callable[[HomeAssistant, websocket_api.ActiveConnection, dict[str, Any]], Coroutine[Any, Any, None]]:
    async def wrapper(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
        try:
            result = await fn(hass, without_unseen(msg))
        except ValidationError as err:
            connection.send_error(msg["id"], "invalid", str(err))
            return
        connection.send_result(msg["id"], result)

    return wrapper


@websocket_api.websocket_command(
    {vol.Required("type"): "homepower/device/save", vol.Required("device"): dict, vol.Optional("new", default=False): bool}
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_save_device(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    d = await _mgr(hass).save_device(msg["device"], new=msg["new"])
    try:
        withdraw_offers(hass, _mgr(hass))
    except Exception:  # noqa: BLE001 - the battery is saved: a card left under Discovered does not make that an error
        _LOGGER.debug("could not take a battery's offer back", exc_info=True)
    return _mgr(hass).public_device(d)         # (its secret key or password never goes back to the browser, #699)


@websocket_api.websocket_command(
    {vol.Required("type"): "homepower/meter/save", vol.Required("meter"): dict, vol.Optional("new", default=False): bool}
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_save_meter(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    m = await _mgr(hass).save_meter(msg["meter"], new=msg["new"])
    return _mgr(hass).public_meter(m)          # (an OpenDTU's admin password never goes back to the browser)


@websocket_api.websocket_command(
    {vol.Required("type"): "homepower/socket/save", vol.Required("socket"): dict, vol.Optional("new", default=False): bool}
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_save_socket(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).save_socket(msg["socket"], new=msg["new"])


@websocket_api.websocket_command({vol.Required("type"): "homepower/socket/delete", vol.Required("socket_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_delete_socket(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    await _mgr(hass).delete_socket(msg["socket_id"])
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_ihd(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """The IHD tab: the Glow account (no password) and whether the Hildebrand Glow (DCC) integration could be taken over."""
    return _mgr(hass).ihd_view()


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/glow/save", vol.Required("username"): str,
                                  vol.Optional("password", default=""): str, vol.Optional("mqtt", default=False): bool,
                                  vol.Optional("prefix", default=""): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_glow_save(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).save_glow({k: msg[k] for k in ("username", "password", "mqtt", "prefix")})


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/glow/remove"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_glow_remove(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).remove_glow()


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/glow/action", vol.Required("action"): vol.In(["catchup", "clear_cache"])})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_glow_action(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).glow_action(msg["action"])


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/glow/takeover"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_glow_takeover(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).glow_takeover()


_HW_FIELDS = {vol.Required("host"): vol.All(str, vol.Length(max=255)), vol.Optional("name", default=""): vol.All(str, vol.Length(max=60)),
              vol.Optional("meter_id", default=""): vol.All(str, vol.Length(max=32))}


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/homewizard/save", **_HW_FIELDS})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_hw_save(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """A HomeWizard P1 meter read over its Local API (v1), or one already added renamed or moved."""
    return await _mgr(hass).save_homewizard({"host": msg["host"], "name": msg["name"], "id": msg["meter_id"]})


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/homewizard/pair", **_HW_FIELDS})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_hw_pair(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """A HomeWizard P1 meter paired over API v2: answers once its button is pressed (a minute at most)."""
    return await _mgr(hass).pair_homewizard({k: msg[k] for k in ("host", "name")})


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/homewizard/remove", vol.Required("meter_id"): vol.All(str, vol.Length(max=32))})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_hw_remove(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).remove_homewizard(msg["meter_id"])


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/octopus/save", vol.Required("account"): vol.All(str, vol.Length(max=20)),
                                  vol.Optional("key", default=""): vol.All(str, vol.Length(max=80))})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_octo_save(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """The Octopus account whose Home Mini is read (an empty key keeps the one kept)."""
    return await _mgr(hass).save_octopus({"account": msg["account"], "key": msg["key"]})


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/octopus/remove"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_octo_remove(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).remove_octopus()


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/n3rgy/save", vol.Required("mac"): vol.All(str, vol.Length(max=40))})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_n3_save(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Read the home's DCC data through n3rgy, keyed by the in-home display's MAC address."""
    return await _mgr(hass).save_n3rgy({"mac": msg["mac"]})


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/n3rgy/remove"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_n3_remove(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).remove_n3rgy()


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/tibber/save", vol.Required("host"): vol.All(str, vol.Length(max=255)),
                                  vol.Optional("password", default=""): vol.All(str, vol.Length(max=20)),
                                  vol.Optional("node", default=1): vol.All(int, vol.Range(min=1, max=25))})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_tibber_save(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """A Tibber Pulse read through its bridge (an empty password keeps the kept one)."""
    return await _mgr(hass).save_tibber({k: msg[k] for k in ("host", "password", "node")})


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/tibber/remove"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_tibber_remove(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).remove_tibber()


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/geo/save", vol.Required("username"): vol.All(str, vol.Length(max=254)),
                                  vol.Optional("password", default=""): vol.All(str, vol.Length(max=200))})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_geo_save(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """A geo display read through geo's cloud (an empty password keeps the kept one)."""
    return await _mgr(hass).save_geo({"username": msg["username"], "password": msg["password"]})


@websocket_api.websocket_command({vol.Required("type"): "homepower/ihd/geo/remove"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_geo_remove(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).remove_geo()


@websocket_api.websocket_command({vol.Required("type"): "homepower/socket/candidates"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_socket_candidates(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Power and energy sensors that could be a socket (not used for anything else), smart plugs' first."""
    return {"sensors": _mgr(hass).socket_candidates()}


@websocket_api.websocket_command({vol.Required("type"): "homepower/meter/delete", vol.Required("meter_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_delete_meter(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    await _mgr(hass).delete_meter(msg["meter_id"])
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/meter/probe", vol.Required("meter"): dict})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_probe_meter(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).probe_meter(msg["meter"])


@websocket_api.websocket_command({vol.Required("type"): "homepower/meter/shelly"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_shelly_meters(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return {"devices": _mgr(hass).shelly_meters()}


@websocket_api.websocket_command({vol.Required("type"): "homepower/meter/found", vol.Optional("scan", default=False): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_found_meters(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Meters found by themselves, not added yet. scan: also look on the network for Anker smart meters (a few seconds)."""
    return {"found": await _mgr(hass).found_meter_list(scan=msg["scan"])}


@websocket_api.websocket_command(
    {vol.Required("type"): "homepower/device/reorder", vol.Required("device_ids"): [str]}
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_reorder_devices(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    await _mgr(hass).reorder_devices(msg["device_ids"])
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/device/scan", vol.Required("device_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_scan_registers(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).scan_registers(msg["device_id"])


@websocket_api.websocket_command({vol.Required("type"): "homepower/device/registers", vol.Required("device_id"): str,
                                  vol.Required("addresses"): vol.All([vol.All(int, vol.Range(min=0, max=65535))], vol.Length(min=1, max=64)),
                                  vol.Optional("names", default=False): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_read_registers(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).read_registers(msg["device_id"], msg["addresses"], msg["names"])


@websocket_api.websocket_command({vol.Required("type"): "homepower/device/details", vol.Required("device_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_device_details(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).device_details(msg["device_id"])


@websocket_api.websocket_command({vol.Required("type"): "homepower/device/setting", vol.Required("device_id"): str, vol.Required("key"): vol.All(str, vol.Length(max=40)),
                                  vol.Required("value"): vol.Any(bool, int, float, vol.All(str, vol.Length(max=40)))})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_device_setting(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).set_device_setting(msg["device_id"], msg["key"], msg["value"])


@websocket_api.websocket_command({vol.Required("type"): "homepower/reserves"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_reserves(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return {"reserves": await _mgr(hass).reserves()}


@websocket_api.websocket_command({vol.Required("type"): "homepower/device/reserve", vol.Required("device_id"): str,
                                  vol.Optional("level"): vol.All(int, vol.Range(min=0, max=100)), vol.Optional("on"): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_set_reserve(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).set_reserve(msg["device_id"], msg.get("level"), msg.get("on"))


@websocket_api.websocket_command({vol.Required("type"): "homepower/device/register_notes", vol.Required("device_id"): str,
                                  vol.Optional("address"): vol.All(int, vol.Range(min=0, max=65535)), vol.Optional("label"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_register_notes(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).register_note(msg["device_id"], msg.get("address"), msg.get("label"))


_PCT = vol.All(vol.Coerce(float), vol.Range(min=0, max=100))
_SCENARIO = {vol.Required("reserve"): _PCT, vol.Required("cheap"): _PCT,
             # (#363) more battery and more solar: kWh added, and the solar as a share of what was recorded
             vol.Optional("add_kwh", default=0): vol.All(vol.Coerce(float), vol.Range(min=0, max=500)),
             vol.Optional("solar_pct", default=100): vol.All(vol.Coerce(float), vol.Range(min=0, max=1000))}


@websocket_api.websocket_command({vol.Required("type"): "homepower/whatif", vol.Optional("days", default=30): vol.All(int, vol.Range(min=3, max=200)),
                                  vol.Required("base"): _SCENARIO, vol.Required("alt"): _SCENARIO})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_whatif(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    c = _coord(hass)
    try:
        return c.whatif(msg["days"], *({"reserve_pct": x["reserve"], "cheap_pct": x["cheap"], "extra_kwh": x["add_kwh"], "solar_pct": x["solar_pct"]}
                                        for x in (msg["base"], msg["alt"])))
    except ValueError as err:
        raise ValidationError(str(err)) from err


@websocket_api.websocket_command({vol.Required("type"): "homepower/savings"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_savings(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    c = _coord(hass)
    try:
        return await c.savings()
    except ValueError as err:
        raise ValidationError(str(err)) from err


@websocket_api.websocket_command({vol.Required("type"): "homepower/backups"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_backups(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return {"backups": await _mgr(hass).list_backups()}


@websocket_api.websocket_command({vol.Required("type"): "homepower/backups/now"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_backup_now(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    from . import _write_backup

    entry = _entry(hass)
    mgr = _mgr(hass)
    from homeassistant.util import dt as dt_util
    try:
        await hass.async_add_executor_job(_write_backup, mgr._backup_dir(), mgr.export_all(dict(entry.options) if entry else {}),
                                          dt_util.now().date().isoformat())
    except OSError as err:          # full, read-only...: in words, not "Unknown error" (#1030)
        raise ValidationError(f"the copy could not be written: {err.strerror or 'the disk refused it'}") from err
    return {"backups": await mgr.list_backups()}


@websocket_api.websocket_command({vol.Required("type"): "homepower/backups/restore", vol.Required("name"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_restore_backup(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).restore_backup(msg["name"], _entry(hass))


@websocket_api.websocket_command(
    {vol.Required("type"): "homepower/device/delete", vol.Required("device_id"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_delete_device(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    await _mgr(hass).delete_device(msg["device_id"])
    return {}


@websocket_api.websocket_command(
    {vol.Required("type"): "homepower/schedule/save", vol.Required("schedule"): dict, vol.Optional("new", default=False): bool,
     vol.Optional("was", default=""): str}      # (its name before, when it is renamed)
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_save_schedule(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    mgr = _mgr(hass)
    if msg["new"] and str(msg["schedule"].get("id") or "").strip() in mgr.schedules:     # added (or renamed to) a name in use
        raise ValidationError("A schedule with that name already exists.")
    saved = await mgr.save_schedule(msg["schedule"], msg["was"])
    return {**saved, "warnings": mgr.warnings_for("schedule", saved)}


@websocket_api.websocket_command(
    {vol.Required("type"): "homepower/schedule/delete", vol.Required("schedule_id"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_delete_schedule(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    await _mgr(hass).delete_schedule(msg["schedule_id"])
    return {}


@websocket_api.websocket_command(
    {vol.Required("type"): "homepower/settings/save", vol.Required("settings"): dict}
)
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_save_settings(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    entry = _entry(hass)
    if entry is None:              # removed while the panel was open: say so rather than fail with an internal error
        raise ValidationError("HomePower is still starting; try again in a moment")
    from .core.powercuts import part_of
    from .core.pushover import MASK
    # a secret sent back as the panel was shown it (MASK) is left as saved; an empty box clears it
    raw = {k: v for k, v in msg["settings"].items() if not (k in SECRET_SETTINGS and v == MASK)}
    was = str(entry.options.get("dno_part") or "")
    if was and raw.get("dno_part", was) == was and not part_of(was, str(raw.get("dno", entry.options.get("dno")) or "")):
        raw["dno_part"] = ""        # another operator, the part of the area left as it was: it goes with the old one (#1366)
    try:
        new = clean(raw, entry.options.get("currency") or "")
        for pair in (("offpeak_start", "offpeak_end"), ("quiet_start", "quiet_end"), ("dno", "dno_postcode", "dno_all", "dno_part")):
            if any(k in new for k in pair):   # one end saved alone is read with the other end already saved (a window of one end does nothing)
                clean({k: new[k] if k in new else entry.options.get(k) or "" for k in pair})
    except SettingsError as err:
        raise ValidationError(str(err)) from err
    check_watts(raw, dict(entry.options))
    if (mgr := running_manager(hass)) is not None:
        # a warranty or bad-data line for a battery there is no such name for would be saved and then silently do nothing
        from .core.baddata import parse as parse_bad
        from .core.baddata import same_name, who_is
        from .core.warranty import parse as parse_warranty
        names = {k: str(d.get("name") or "") for k, d in mgr.devices.items()}
        for key, label, read in (("warranty", "warranty", parse_warranty), ("bad_data", "bad data", parse_bad)):
            # (a name already saved, for a battery since removed, is left alone: Insights says it is not there, and the
            # other settings saved with it must not be refused for it)
            try:
                kept = {t.who.lower() for t in read(str(entry.options.get(key) or ""))}
            except ValueError:
                kept = set()
            if new.get(key) and (miss := [t.who for t in read(new[key]) if who_is(t.who, names) is None and t.who.lower() not in kept]):
                twins = [k for k, v in names.items() if same_name(v, miss[0])]
                if len(twins) > 1:
                    raise ValidationError(f"{label}: {len(twins)} batteries are called '{miss[0][:60]}': start the line with its id ({', '.join(twins)})")
                have = ", ".join(str(d.get("name") or k) for k, d in mgr.devices.items()) or "none yet"
                raise ValidationError(f"{label}: no battery is called '{miss[0][:60]}' (yours: {have[:300]})")
        if new.get("warranty"):
            # one line a battery: Insights shows one set of terms for each, so a second line would quietly replace the first
            seen: dict[str, str] = {}
            for t in parse_warranty(new["warranty"]):
                if (did := who_is(t.who, names)) is not None and did in seen:
                    raise ValidationError(f"warranty: '{seen[did][:60]}' and '{t.who[:60]}' are both {names[did] or did}: put its "
                                          "terms on one line")
                if did is not None:
                    seen[did] = t.who
        # a newly picked grid sensor may not be one a socket measures
        mgr.check_not_a_socket([new.get(k) for k in ("grid_import_entity", "grid_export_entity") if new.get(k) != entry.options.get(k)],
                               "the grid reading")
    # The options update listener applies these in place (no reload).
    hass.config_entries.async_update_entry(entry, options={**entry.options, **new})
    return new


@websocket_api.websocket_command({vol.Required("type"): "homepower/pause", vol.Required("paused"): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_pause(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    await _mgr(hass).set_paused(msg["paused"])
    return {"paused": msg["paused"]}


@websocket_api.websocket_command({
    vol.Required("type"): "homepower/override",
    vol.Required("device_ids"): [str],
    vol.Required("mode"): vol.In(["auto", "charge", "discharge", "hold"]),
    vol.Optional("power_w"): vol.Any(None, vol.All(vol.Coerce(int), vol.Range(min=0, max=50000))),
    vol.Optional("target_soc"): vol.Any(None, vol.All(vol.Coerce(int), vol.Range(min=0, max=100))),
    vol.Required("minutes"): vol.All(vol.Coerce(int), vol.Range(min=1, max=1440)),
})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_override(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    from .core.models import Desired, Mode

    coord = _coord(hass)
    try:
        coord.set_override(msg["device_ids"] or None,
                           Desired(Mode(msg["mode"]), msg.get("power_w"), msg.get("target_soc")), msg["minutes"])
    except ValueError as err:
        raise ValidationError(str(err)) from err
    await coord.async_request_refresh()
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/override/clear", vol.Required("device_ids"): [str]})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_clear_override(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    coord = _coord(hass)
    coord.clear_override(msg["device_ids"] or None)
    await coord.async_request_refresh()
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/discover/anker"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_discover_anker(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Scan the local network for Anker batteries that have Modbus TCP switched on."""
    return {"found": await _mgr(hass).discover_anker()}


@websocket_api.websocket_command({
    vol.Required("type"): "homepower/discover/ecoflow",
    vol.Required("region"): str, vol.Required("access_key"): str, vol.Required("secret_key"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_discover_ecoflow(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return {"devices": await _mgr(hass).discover_ecoflow(msg["region"], msg["access_key"], msg["secret_key"])}


@websocket_api.websocket_command({vol.Required("type"): "homepower/probe", vol.Required("device"): dict})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_probe(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Read the battery once (no writes) so the user can see it works before saving."""
    return await _mgr(hass).probe(msg["device"])


@websocket_api.websocket_command({
    vol.Required("type"): "homepower/device/control",
    vol.Required("device_id"): str, vol.Required("enabled"): bool,
})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_control(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Allow / stop HomePower sending commands to one battery (monitor-only when off)."""
    mgr = _mgr(hass)
    dev = mgr.devices.get(msg["device_id"])
    if dev is None:
        raise ValidationError("unknown battery")
    await mgr.save_device({**dev, "control_enabled": msg["enabled"]})
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/scan_ports", vol.Required("host"): vol.All(str, vol.Length(min=1, max=253)),
                                  vol.Optional("wide", default=False): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_scan_ports(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Which well-known ports a device on the local network is listening on (read-only: connects and listens, sends nothing)."""
    from .drivers.portscan import scan, scan_wide

    try:
        return await (scan_wide if msg["wide"] else scan)(msg["host"])
    except ValueError as err:
        raise ValidationError(str(err)) from err


@websocket_api.websocket_command({vol.Required("type"): "homepower/safe", vol.Required("enabled"): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_safe(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Safe mode: hand every battery back and stop sending commands (or leave it)."""
    await _mgr(hass).set_safe(msg["enabled"])
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/debug"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_debug(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Everything useful for a bug report in one file: readings, command results, plan against actual, recent events."""
    c = _coord(hass)
    return c.debug_bundle()


@websocket_api.websocket_command({vol.Required("type"): "homepower/hardware_report"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_hardware_report(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """How each battery really responded to control (model, firmware, test and command results), to share: no names, keys,
    serial numbers or addresses."""
    return _coord(hass).hardware_report()


@websocket_api.websocket_command({vol.Required("type"): "homepower/hardware_report/answer", vol.Required("kinds"): [str],
                                  vol.Optional("never", default=False): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_hw_report_answer(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """The hardware-report prompt answered (shared, or not now for these types; never: not again)."""
    await _mgr(hass).hw_report_answered(msg["kinds"], msg["never"])
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/alert/suppress", vol.Required("key"): str,
                                  vol.Optional("suppressed", default=True): bool,
                                  vol.Optional("hours"): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=24 * 366))})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_suppress_alert(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Silence one alert (for that battery or meter only), or bring it back."""
    await _mgr(hass).suppress_alert(msg["key"], msg["suppressed"], msg.get("hours"))
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/update/install", vol.Required("version"): vol.All(str, vol.Length(max=40))})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_update_install(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Install the update on offer through HACS (#281); Home Assistant restarts afterwards (the panel asks)."""
    return await _coord(hass).install_update(msg["version"])


@websocket_api.websocket_command({vol.Required("type"): "homepower/powercuts/refresh"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_powercuts_refresh(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Read the network operator's list of power cuts now (#886): refused within a minute of the last time."""
    return await _coord(hass).powercuts_refresh()


@websocket_api.websocket_command({vol.Required("type"): "homepower/powercuts/map"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_powercuts_map(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """The operator's cuts as the Power cuts tab's map shows them (#1430)."""
    return await _coord(hass).powercuts_map()


@websocket_api.websocket_command({vol.Required("type"): "homepower/warnings/refresh"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_warnings_refresh(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Read the country's weather warnings now (#1358): refused within a minute of the last time."""
    return await _coord(hass).warnings_refresh()


@websocket_api.websocket_command({vol.Required("type"): "homepower/lightning/map", vol.Optional("outline", default=False): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_lightning_map(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """What the Lightning tab's map shows (#1429), with the coast, borders and towns around the home when asked for."""
    return await _coord(hass).lightning_map(msg["outline"])


@websocket_api.websocket_command({vol.Required("type"): "homepower/pushover/test"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_pushover_test(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Send one test message to Pushover (#294), through its integration or with the saved keys."""
    try:
        return await _coord(hass).pushover_test()
    except Exception as err:  # noqa: BLE001 - a timeout or refused connection is said in the panel, like Pushover's own refusals
        raise ValidationError(err_words(err)) from err


@websocket_api.websocket_command({vol.Required("type"): "homepower/pushover/sounds"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_pushover_sounds(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """The Pushover sounds to pick from (#294)."""
    return {"sounds": await _coord(hass).pushover_sounds(), "service": _coord(hass).pushover_service()}


@websocket_api.websocket_command({vol.Required("type"): "homepower/setup/dismiss", vol.Required("key"): vol.All(str, vol.Length(max=200)),
                                  vol.Optional("dismissed", default=True): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_dismiss_setup(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Hide a setup-check item from Overview (the user does not want to fix it), or show it again."""
    await _mgr(hass).dismiss_setup(msg["key"], msg["dismissed"])
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/device/confirm", vol.Required("device_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_confirm(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Allow the first real command to a battery whose control has not been tested yet."""
    await _mgr(hass).confirm_first_command(msg["device_id"])
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/goal/save", vol.Required("goal"): dict, vol.Optional("new", default=False): bool,
                                  vol.Optional("was", default=""): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_save_goal(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    mgr = _mgr(hass)
    if msg["new"] and str(msg["goal"].get("id") or "").strip() in mgr.goals:
        raise ValidationError("A goal with that name already exists.")
    saved = await mgr.save_goal(msg["goal"], msg["was"])
    return {**saved, "warnings": mgr.warnings_for("goal", saved)}


@websocket_api.websocket_command({vol.Required("type"): "homepower/goal/delete", vol.Required("goal_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_delete_goal(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    await _mgr(hass).delete_goal(msg["goal_id"])
    return {}


@websocket_api.websocket_command({
    vol.Required("type"): "homepower/flag", vol.Required("flag"): vol.In(["backup", "away"]), vol.Required("enabled"): bool,
})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_flag(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    mgr = _mgr(hass)
    await (mgr.set_backup if msg["flag"] == "backup" else mgr.set_away)(msg["enabled"])
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/preview", vol.Optional("hours", default=24): vol.All(int, vol.Range(min=1, max=72))})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_preview(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return _coord(hass).preview_view(msg["hours"])


@websocket_api.websocket_command({vol.Required("type"): "homepower/anker/save", vol.Required("username"): vol.All(str, vol.Length(max=120)),
                                  vol.Optional("password", default=""): vol.All(str, vol.Length(max=200)),
                                  vol.Optional("server", default="eu"): vol.In(["eu", "com"])})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_anker_save(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """The Anker app's login, whose schedules the Schedules tab shows (an empty password keeps the one kept) (#554)."""
    return await _mgr(hass).save_anker({k: msg[k] for k in ("username", "password", "server")})


@websocket_api.websocket_command({vol.Required("type"): "homepower/anker/refresh"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_anker_refresh(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).refresh_anker()


_HM = vol.All(str, vol.Length(max=5))
_ANKER_SLOT = {vol.Required("start"): _HM, vol.Required("end"): _HM, vol.Required("mode"): vol.All(str, vol.Length(max=12)),
               vol.Optional("power_w"): vol.Any(None, int), vol.Optional("soc"): vol.Any(None, int)}
_ANKER_WEEK = vol.All([{vol.Required("days"): vol.All([vol.All(int, vol.Range(min=0, max=6))], vol.Length(max=7)),
                        vol.Required("slots"): vol.All([_ANKER_SLOT], vol.Length(max=30))}], vol.Length(max=7))


@websocket_api.websocket_command({vol.Required("type"): "homepower/anker/week", vol.Required("key"): vol.All(str, vol.Length(max=80)),
                                  vol.Required("was"): _ANKER_WEEK, vol.Required("week"): _ANKER_WEEK,
                                  vol.Optional("mode"): vol.Any(None, "custom", "self")})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_anker_week(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Replace the Anker app's schedule on an E5000 Pro or an X1: its slots, their days, and the E5000 Pro's mode (#613)."""
    return await _mgr(hass).set_anker_week({k: msg.get(k) for k in ("key", "was", "week", "mode")})


@websocket_api.websocket_command({vol.Required("type"): "homepower/anker/remove"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_anker_remove(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).remove_anker()


@websocket_api.websocket_command({vol.Required("type"): "homepower/ecoflow_app/save", vol.Required("username"): vol.All(str, vol.Length(max=120)),
                                  vol.Optional("password", default=""): vol.All(str, vol.Length(max=200))})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_ecoflow_app_save(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """The EcoFlow app's login, whose schedules the Schedules tab shows and changes (an empty password keeps the one kept) (#558)."""
    return await _mgr(hass).save_ecoflow_app({k: msg[k] for k in ("username", "password")})


@websocket_api.websocket_command({vol.Required("type"): "homepower/ecoflow_app/refresh"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_ecoflow_app_refresh(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).refresh_ecoflow_app()


@websocket_api.websocket_command({vol.Required("type"): "homepower/ecoflow_app/remove"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_ecoflow_app_remove(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).remove_ecoflow_app()


@websocket_api.websocket_command({vol.Required("type"): "homepower/ecoflow_app/task", vol.Required("key"): vol.All(str, vol.Length(max=80)),
                                  vol.Required("index"): vol.All(int, vol.Range(min=0, max=255)), vol.Required("enabled"): bool,
                                  vol.Required("start"): vol.All(str, vol.Length(max=5)), vol.Required("end"): vol.All(str, vol.Length(max=5)),
                                  vol.Optional("soc"): vol.Any(None, int), vol.Optional("limit_w"): vol.Any(None, int)})    # (ranges: checked in words (#563))
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_ecoflow_app_task(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Change one task of the EcoFlow app's schedule on a battery (checked first: tasks must not overlap) (#558)."""
    return await _mgr(hass).set_ecoflow_task({k: msg.get(k) for k in ("key", "index", "enabled", "start", "end", "soc", "limit_w")})


@websocket_api.websocket_command({vol.Required("type"): "homepower/diagnostics"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_diagnostics(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    c = _coord(hass)
    return c.scrub({"devices": c.diagnostics(), "events": [list(e) for e in list(c._snap.events)[-100:]],
                    "alerts": sorted(c.alerts.active()), "notes": c.last_result.notes,
                    # each in words (which battery or meter, and what), as the list of silenced ones shows them
                    "alert_labels": [c.alert_label(k) for k in sorted(c.alerts.active())],
                    "decisions": list(reversed(c.why))[:40]})


@websocket_api.websocket_command({vol.Required("type"): "homepower/solar_forecast",
                                  vol.Optional("days", default=30): vol.All(int, vol.Range(min=7, max=120)),
                                  vol.Optional("day"): vol.All(str, vol.Match(r"^\d{4}-\d\d-\d\d$"))})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_solar_forecast(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return _coord(hass).solar_comparison(msg["days"], msg.get("day"))


@websocket_api.websocket_command({vol.Required("type"): "homepower/tariffs/compare", vol.Optional("days", default=30): vol.All(int, vol.Range(min=1, max=90))})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_compare_tariffs(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    try:
        return _coord(hass).tariff_comparison(msg["days"])
    except ValueError as err:          # the tariffs typed in Settings (e.g. one saved before a check was added): say what is wrong
        raise ValidationError(str(err)) from err


@websocket_api.websocket_command({vol.Required("type"): "homepower/device/test", vol.Required("device_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_test(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _coord(hass).test_control(msg["device_id"])


@websocket_api.websocket_command({vol.Required("type"): "homepower/trial/start", vol.Required("device_id"): str,
                                  vol.Optional("days", default=7): vol.All(int, vol.Range(min=1, max=14))})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_trial_start(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Guided first control: switch control on and walk the battery through the steps, then a watched trial (core/trial.py)."""
    try:
        return await _coord(hass).start_trial(msg["device_id"], msg["days"])
    except ValueError as err:
        raise ValidationError(str(err)) from err


@websocket_api.websocket_command({vol.Required("type"): "homepower/trial/stop", vol.Required("device_id"): str,
                                  vol.Optional("keep", default=False): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_trial_stop(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """End a running trial: keep control, or hand the battery back and switch control off."""
    try:
        await _coord(hass).stop_trial(msg["device_id"], msg["keep"])
    except ValueError as err:
        raise ValidationError(str(err)) from err
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/appliance/plan", vol.Required("entity_id"): vol.All(str, vol.Length(max=255)),
                                  vol.Required("minutes"): int, vol.Required("by"): vol.All(str, vol.Length(max=8)),
                                  vol.Optional("switch_off", default=True): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_appliance_plan(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """Run an appliance at the cheapest time before a deadline (core/appliance.py)."""
    try:
        return await _coord(hass).plan_appliance(msg["entity_id"], msg["minutes"], msg["by"], msg["switch_off"])
    except ValueError as err:
        raise ValidationError(str(err)) from err


# (run_id, not id: that is the message's own number, which Home Assistant's client puts over whatever was there: #1091)
@websocket_api.websocket_command({vol.Required("type"): "homepower/appliance/cancel", vol.Required("run_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_appliance_cancel(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    try:
        await _coord(hass).cancel_appliance(msg["run_id"])
    except ValueError as err:
        raise ValidationError(str(err)) from err
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/scene/save", vol.Required("scene"): dict,
                                  vol.Optional("new", default=False): bool, vol.Optional("was", default=""): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_save_scene(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    mgr = _mgr(hass)
    if msg["new"] and str(msg["scene"].get("name") or "").strip() in mgr.scenes:     # added (or renamed to) a name in use
        raise ValidationError("A scene with that name already exists.")
    return await mgr.save_scene(msg["scene"], msg["was"])


@websocket_api.websocket_command({vol.Required("type"): "homepower/scene/delete", vol.Required("name"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_delete_scene(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    await _mgr(hass).delete_scene(msg["name"])
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/scene/apply", vol.Required("name"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_apply_scene(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    await _mgr(hass).apply_scene(msg["name"])
    return {}


@websocket_api.websocket_command({vol.Required("type"): "homepower/export", vol.Optional("include_secrets"): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_export(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    entry = _entry(hass)
    return _mgr(hass).export_all(_settings(entry, secrets=True) if entry else {}, bool(msg.get("include_secrets")))


@websocket_api.websocket_command({vol.Required("type"): "homepower/export_setup"})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_export_setup(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    """A setup copy for another Home Assistant (#420): no keys, addresses or serial numbers."""
    entry = _entry(hass)
    return _mgr(hass).export_setup(_settings(entry, secrets=False) if entry else {})


@websocket_api.websocket_command({vol.Required("type"): "homepower/import", vol.Required("data"): dict})
@websocket_api.require_admin
@websocket_api.async_response
@_guard
async def ws_import(hass: HomeAssistant, msg: dict[str, Any]) -> Any:
    return await _mgr(hass).import_all(msg["data"], _entry(hass))
