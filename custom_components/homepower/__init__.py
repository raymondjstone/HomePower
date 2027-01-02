"""HomePower: central battery scheduling for Anker SOLIX and EcoFlow STREAM systems."""
from __future__ import annotations
from datetime import datetime
from typing import Any

import logging
import json
import os
import threading
import zlib
from inspect import signature
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity_registry import EVENT_ENTITY_REGISTRY_UPDATED
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from datetime import timedelta

from . import autodiscover, services
from .const import DOMAIN, LIGHTNING_KEY, POWERCUTS_KEY, SIGNAL_UPDATE, STORAGE_KEY, STORAGE_VERSION, WARNINGS_KEY
from .coordinator import HomePowerCoordinator
from .core.found import new_device_id
from .entity import battery_ids, prepare_devices
from .manager import HomePowerManager
from .runtime import HomePowerConfigEntry, HomePowerData

_LOGGER = logging.getLogger(__name__)
PANEL_URL = "homepower"
STATIC_URL = "/homepower_static"
# The one place the version lives is manifest.json; it is also the cache-buster for the panel and card scripts.
VERSION = json.loads((Path(__file__).parent / "manifest.json").read_text(encoding="utf8")).get("version", "0")


def _asset_tag() -> str:
    """Cache-buster for the panel and card scripts: the version plus a hash of the files, so a beta that keeps the same
    version number still makes browsers fetch the new script."""
    import hashlib

    h = hashlib.sha1()
    for path in sorted((Path(__file__).parent / "frontend").rglob("*.js")):   # the panel's files and its translations (i18n/)
        try:
            h.update(path.read_bytes())
        except OSError:
            pass
    return f"{VERSION}-{h.hexdigest()[:8]}"


ASSET_TAG = _asset_tag()


def _compress_assets(folder: Path) -> None:
    """A .gz beside each of the page's scripts: Home Assistant's web server sends it instead to a browser that takes it, about a
    third of the size (#1104). One left from other files would be sent in their place, so each is checked, and removed when it
    cannot be made again."""
    import gzip

    for path in folder.rglob("*.js"):
        packed, tmp = path.with_name(path.name + ".gz"), path.with_name(path.name + ".gz.tmp")
        try:
            raw = path.read_bytes()
            try:
                if gzip.decompress(packed.read_bytes()) == raw:
                    continue
            except (OSError, EOFError, zlib.error):          # none yet, or a damaged one
                pass
            tmp.write_bytes(gzip.compress(raw, 9, mtime=0))
            tmp.replace(packed)
        except OSError:                                      # a folder that cannot be written: sent as they are
            for left in (packed, tmp):
                try:
                    left.unlink(missing_ok=True)
                except OSError:
                    pass
PLATFORMS = ["binary_sensor", "calendar", "sensor", "switch"]


CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)     # set up from the UI only, nothing in configuration.yaml


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """HomePower's actions are registered here, once, so they exist even while the integration is not loaded (they then
    say so instead of doing nothing)."""
    services.async_register(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HomePowerConfigEntry) -> bool:
    domain_data = hass.data.setdefault(DOMAIN, {})          # domain-wide only: whether the panel's API is registered

    # The control loop must not depend on the UI: the panel, its API and its static files are
    # best effort, so a missing/failed frontend never stops batteries being scheduled.
    await _async_setup_ui_api(hass, domain_data)

    manager = HomePowerManager(hass)
    await manager.async_load()
    if manager.kept_settings and not entry.options:         # removed and added again: its settings come back too (#1098)
        hass.config_entries.async_update_entry(entry, options=manager.kept_settings)
    elif entry.data.get("currency") and not entry.options:  # a new installation: its home's own currency (#1111)
        hass.config_entries.async_update_entry(entry, options={"currency": entry.data["currency"]})
    adapters, schedules, goals = manager.build()
    coordinator = HomePowerCoordinator(hass, entry, manager, adapters, schedules, goals)
    coordinator.set_meters(manager.build_meters())
    coordinator.set_sockets(manager.build_sockets())
    from homeassistant.util import dt as dt_util

    coordinator.profile.with_ports(coordinator.socket_log.days, {s["socket_id"] for s in coordinator.sockets if s.get("parent") and not s.get("feeds_battery")},
                                   coordinator.usage.days, dt_util.now().strftime("%Y-%m-%d"))
    await coordinator.glow_local.async_start(hass)                  # a Glow display's live readings, if it publishes over MQTT
    entry.async_on_unload(coordinator.glow_local.stop)
    manager.coordinator = coordinator
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    entry.async_on_unload(coordinator.stop_listening)      # the phone-notification buttons: gone when this setup is

    # If HA shuts down while a battery is being forced, hand it back (best effort; the
    # persisted flag makes the next start retry if this does not complete).
    async def _on_stop(_event: Event) -> None:
        await coordinator.release_all(closing=True)

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _on_stop))
    entry.async_on_unload(hass.bus.async_listen(EVENT_ENTITY_REGISTRY_UPDATED, manager.on_entity_registry))      # a renamed entity (#778)

    try:
        await coordinator.async_config_entry_first_refresh()
    except BaseException:
        coordinator.stop_listening()
        await manager.async_close()     # Home Assistant retries setup: don't leave battery connections open meanwhile
        raise
    entry.runtime_data = HomePowerData(manager, coordinator)
    try:            # a sample warranty line for each battery that has never had one (its devices exist now): never a failed start
        await manager.seed_warranty()
    except Exception:  # noqa: BLE001
        _LOGGER.debug("warranty samples not written", exc_info=True)

    # The panel's live feed follows this signal rather than one coordinator, so it keeps working after a reload. The token
    # marks the cycle: every open panel page is sent the one view, built once (websocket_api.ws_subscribe)
    @callback
    def _cycle_done() -> None:
        async_dispatcher_send(hass, SIGNAL_UPDATE, object())

    entry.async_on_unload(coordinator.async_add_listener(_cycle_done))
    prepare_devices(hass, entry, manager.devices, manager.meters)
    if manager.lost and not manager.devices:
        await _say_lost(hass)
    manager.start_ihd()                                   # the IHD tab's Glow account, if there is a login
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    await _add_discovered(hass, entry, manager)
    autodiscover.async_start(hass, entry, manager)        # Anker batteries found on the network (Settings: find automatically)

    # A daily safety copy of batteries, schedules, goals, scenes and settings (no secrets), newest 7 kept.
    async def _backup(_now: datetime | None = None) -> None:
        await _backup_now(hass, manager, entry)

    entry.async_on_unload(async_track_time_interval(hass, _backup, timedelta(days=1)))
    # A restart more often than daily would otherwise mean no copy is ever written: make today's now if it is missing.
    entry.async_create_background_task(hass, _backup_if_missing(hass, manager, entry), "homepower start-up backup")
    if coordinator.settings.voice:          # Settings > Voice (#292): its intents are registered again after each start
        entry.async_create_background_task(hass, coordinator._apply_voice(), "homepower voice")

    await _async_register_panel(hass)
    return True


async def _add_discovered(hass: HomeAssistant, entry: HomePowerConfigEntry, manager: HomePowerManager) -> None:
    """A battery found and confirmed before HomePower was set up (the discovery set HomePower up with it): add it now that
    HomePower runs, then forget it, so it is added once. If it cannot be added, say so; it can be added by hand."""
    pending = entry.data.get("discovered")
    if not pending:
        return
    hass.config_entries.async_update_entry(entry, data={k: v for k, v in entry.data.items() if k != "discovered"})
    for raw in pending if isinstance(pending, list) else [pending]:
        try:
            await manager.save_device({**raw, "device_id": raw.get("device_id") or new_device_id(raw.get("name"), manager.devices)}, new=True)
        except Exception as err:  # noqa: BLE001 - one battery that will not save must not stop HomePower starting
            _LOGGER.warning("the battery found on the network could not be added: %s", err)
            from homeassistant.components import persistent_notification

            persistent_notification.async_create(
                hass, f"HomePower could not add {raw.get('name') or 'the battery'} it found ({err}). Add it in HomePower > Inverters > Add battery.",
                title="HomePower", notification_id="homepower_discovered")


BACKUPS_KEPT = 7


async def _backup_if_missing(hass: HomeAssistant, manager: HomePowerManager, entry: ConfigEntry) -> None:
    await _backup_now(hass, manager, entry, only_if_missing=True)


async def _backup_now(hass: HomeAssistant, manager: HomePowerManager, entry: ConfigEntry, only_if_missing: bool = False) -> None:
    from homeassistant.components import persistent_notification
    from homeassistant.util import dt as dt_util

    folder = hass.config.path("homepower_backups")
    day = dt_util.now().date().isoformat()          # Home Assistant's date, not the operating system's (a UTC container)
    try:
        # everything that touches the disk runs in the executor, the check for today's copy included
        await hass.async_add_executor_job(_write_backup, folder, manager.export_all(dict(entry.options)), day, only_if_missing, True)
        persistent_notification.async_dismiss(hass, "homepower_backup")
    except Exception as err:  # noqa: BLE001 - a failed safety copy must never affect control
        _LOGGER.warning("could not write the HomePower backup copy", exc_info=True)
        _notify(hass, "backup", "HomePower could not write its daily safety copy (the homepower_backups folder in the Home Assistant config folder): "
                f"{err or type(err).__name__}. Control goes on as normal. Check that there is room on the disk; it is tried again every day.")


BACKUP_LOCK = threading.Lock()        # one copy is written at a time: the daily one and Back up now share the day's file (#1030)


def _write_backup(folder: str, data: dict[str, Any], day: str | None = None, only_if_missing: bool = False,
                  automatic: bool = False) -> None:
    with BACKUP_LOCK:
        if automatic and not data.get("devices") and _last_with_batteries(Path(folder)) is not None:
            return              # its batteries were lost (or removed): a daily copy of that must not push out the good ones (#1090)
        _write_backup_file(folder, data, day, only_if_missing)


def _last_with_batteries(folder: Path) -> str | None:
    """The date (YYYY-MM-DD) of the newest daily copy with a battery in it; None without one."""
    for p in sorted(backup_files(folder), reverse=True):
        try:
            if json.loads(p.read_text(encoding="utf8")).get("devices"):
                return p.stem.removeprefix("homepower-")
        except (OSError, ValueError, AttributeError):
            continue             # a damaged copy: the one before it
    return None


async def _say_lost(hass: HomeAssistant) -> None:
    """HomePower starts with nothing saved while its daily copies have batteries: where to get them back (#1090). (A first start
    has no copies, and removing HomePower deletes them.)"""
    from datetime import date

    day = await hass.async_add_executor_job(_last_with_batteries, Path(hass.config.path("homepower_backups")))
    if day is None:
        return
    _LOGGER.warning("nothing was saved for HomePower, though it was set up before: its file was damaged or lost")
    _notify(hass, "lost", f"HomePower's saved batteries, schedules and goals could not be found: the file was damaged or lost, "
            f"so nothing is controlled now. It has a copy from {date.fromisoformat(day):%d-%m-%Y}: in HomePower, open Settings > System > "
            "Backup & restore and press Restore beside it. Until then a battery that HomePower had charging or held may stay that way: its own app shows it.")


def _write_backup_file(folder: str, data: dict[str, Any], day: str | None, only_if_missing: bool) -> None:
    """Write the copy for `day` (Home Assistant's date; the system date if not given) and delete the oldest beyond the
    newest BACKUPS_KEPT. With only_if_missing, a copy already made that day is left as it is."""
    from datetime import date

    d = Path(folder)
    day = day or date.today().isoformat()
    target = d / f"homepower-{day}.json"
    if only_if_missing and target.exists():
        return
    d.mkdir(parents=True, exist_ok=True)
    # written to a temporary file and then swapped in, so a crash mid-write never leaves today's copy cut short
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf8")
    os.replace(tmp, target)
    for old in sorted(backup_files(d))[:-BACKUPS_KEPT]:      # only HomePower's own dated copies: a file put there by hand is never deleted
        old.unlink(missing_ok=True)


def backup_files(folder: Path) -> list[Path]:
    """HomePower's own daily copies (homepower-YYYY-MM-DD.json) in the backup folder: the ones it lists, keeps and restores."""
    import re

    return [p for p in folder.glob("homepower-*.json") if re.fullmatch(r"homepower-\d{4}-\d\d-\d\d\.json", p.name)]


def _notify(hass: HomeAssistant, key: str, message: str) -> None:
    try:
        from homeassistant.components import persistent_notification

        persistent_notification.async_create(hass, message, title="HomePower", notification_id=f"homepower_{key}")
    except Exception:  # noqa: BLE001
        _LOGGER.debug("could not create notification", exc_info=True)


async def _async_setup_ui_api(hass: HomeAssistant, domain_data: dict[str, Any]) -> None:
    if domain_data.get("ui_api"):
        return
    try:
        from homeassistant.components.http import StaticPathConfig

        from . import websocket_api

        websocket_api.async_register(hass)
        await hass.async_add_executor_job(_compress_assets, Path(__file__).parent / "frontend")
        # Cached by the browser: every URL carries ASSET_TAG (the version and a hash of the files), so a changed file gets a
        # new URL. Without caching, each visit to the sidebar panel re-fetched all its files before showing anything.
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), cache_headers=True)]
        )
        # The Lovelace cards and the Home Power dashboard's strategy, offered to every page Home Assistant serves from now on.
        # Here, before the first battery read (which can take a while after a restart), not with the sidebar panel: a page
        # loaded in between never got this file, and the Home Power dashboard failed to load (#691).
        from homeassistant.components import frontend

        frontend.add_extra_js_url(hass, f"{STATIC_URL}/homepower-card.js?v={ASSET_TAG}")
        domain_data["ui_api"] = True
    except Exception as err:  # noqa: BLE001 - UI is optional
        _LOGGER.warning("HomePower UI API unavailable; scheduling still works", exc_info=True)
        _notify(hass, "ui_api", f"HomePower's panel API could not start: {err!r}. Use Settings > Devices & Services > "
                "HomePower > Configure to add batteries and schedules.")


async def _async_register_panel(hass: HomeAssistant) -> None:
    try:
        from homeassistant.components import frontend, panel_custom

        if PANEL_URL in hass.data.get(frontend.DATA_PANELS, {}):
            # still there from before a reload (it is left in place, see _remove_panel): taking it down and putting it back
            # would send whoever has HomePower open to the default dashboard
            return
        frontend.async_remove_panel(hass, PANEL_URL, warn_if_unknown=False)  # clear stale registration
        # the page keeps clear of a phone's status bar itself (#1078): newer Home Assistant versions are told, older ones leave it
        own: dict[str, Any] = {"handle_safe_area": True} if "handle_safe_area" in signature(panel_custom.async_register_panel).parameters else {}
        await panel_custom.async_register_panel(
            hass,
            webcomponent_name="homepower-panel",
            frontend_url_path=PANEL_URL,
            module_url=f"{STATIC_URL}/homepower-panel.js?v={ASSET_TAG}",
            sidebar_title="Home Power",
            sidebar_icon="mdi:home-battery",
            require_admin=True,
            config={},
            **own,
        )
        _LOGGER.info("HomePower panel registered at /%s", PANEL_URL)
    except Exception as err:  # noqa: BLE001 - UI is optional
        _LOGGER.warning("HomePower sidebar panel could not be registered", exc_info=True)
        _notify(hass, "panel", f"HomePower's sidebar panel could not be registered: {err!r}. Use Settings > Devices & "
                "Services > HomePower > Configure to add batteries and schedules.")


async def async_remove_config_entry_device(hass: HomeAssistant, entry: HomePowerConfigEntry, device: dr.DeviceEntry) -> bool:
    """May the user delete this device in Home Assistant? Only one left over from a battery HomePower no longer has."""
    rd = getattr(entry, "runtime_data", None)
    return isinstance(rd, HomePowerData) and not device.identifiers & battery_ids(entry.entry_id, rd.manager.devices, rd.manager.meters)


async def async_unload_entry(hass: HomeAssistant, entry: HomePowerConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        rd = getattr(entry, "runtime_data", None)
        mgr, coord = (rd.manager, rd.coordinator) if isinstance(rd, HomePowerData) else (None, None)
        if coord:
            coord.stop_listening()
            from .voice import forget_intents
            forget_intents(hass)            # (the sentences file stays: the setting is still on for the next start)
            # Reloaded, disabled or removed: nothing will be steering the batteries, so hand back any we are forcing.
            try:
                await coord.release_all(closing=True)
            except Exception:  # noqa: BLE001 - unloading must still finish
                _LOGGER.warning("could not hand the batteries back while unloading", exc_info=True)
        if mgr:
            await mgr.async_close()
        if getattr(entry, "disabled_by", None) is not None:
            _remove_panel(hass)          # (a reload leaves it: see _async_register_panel; deleted: async_remove_entry)
    return ok


def _remove_panel(hass: HomeAssistant) -> None:
    """HomePower turned off or deleted: its sidebar panel and Lovelace card go. Not on a reload (saving some settings
    reloads HomePower): the panel stays, so whoever has it open stays in it. The Repairs and notifications it raised go too:
    nothing would clear them any more (#804, #1066)."""
    from .coord_base import clear_notifications, clear_repairs
    clear_repairs(hass)
    clear_notifications(hass)
    try:
        from homeassistant.components import frontend

        frontend.async_remove_panel(hass, PANEL_URL, warn_if_unknown=False)
        frontend.remove_extra_js_url(hass, f"{STATIC_URL}/homepower-card.js?v={ASSET_TAG}")
    except Exception:  # noqa: BLE001
        pass


async def _release_x1_limits_on_remove(hass: HomeAssistant) -> None:
    """HomePower is gone for good: take the import/export limits it wrote into any Anker X1 back off, putting back what was
    there before (an installer's limit, or off). On a restart or reload they stay, so they still hold while HA is down."""
    import asyncio

    from .coord_base import tell_limits_left, x1_limits_keep, x1_limits_take

    mgr = HomePowerManager(hass)
    await mgr.async_load()
    state = mgr.event_state
    if not any(k.startswith("x1lim:") for k in state):
        return
    from .core.serde import device_from_dict
    from .drivers.anker import AnkerModbusDriver
    from .drivers.modbus import ModbusError

    drivers = []                        # only the X1s with limits of HomePower's: nothing else is connected to
    for d in mgr.devices.values():
        if d.get("driver") == "anker_modbus" and any(k.startswith(f"x1lim:{d.get('device_id')}:") for k in state):
            try:
                drivers.append(AnkerModbusDriver(device_from_dict(d)))
            except Exception:  # noqa: BLE001 - a damaged row is skipped
                _LOGGER.debug("could not build %s", d.get("device_id"), exc_info=True)
    try:
        for drv in drivers:
            did = drv.config.device_id
            mine, orig = x1_limits_take(state, did)
            try:
                if not (await asyncio.wait_for(drv.read(), 15)).online:     # also learns the 32-bit word order the limits need
                    raise ConnectionError("the battery did not answer")
                changed = await asyncio.wait_for(drv.set_grid_limits(None, None, mine, orig), 30)
                if mine:                                    # still in place: e.g. the word order could not be learned
                    raise RuntimeError("its limits could not be written")
                _LOGGER.info("HomePower removed: %s: %s", did, ", ".join(changed) or "its own limits were already gone")
            except Exception as err:  # noqa: BLE001 - best effort: removal must finish with the battery unreachable
                expected = isinstance(err, (ConnectionError, RuntimeError, OSError, asyncio.TimeoutError, ModbusError))
                _LOGGER.warning("HomePower removed, but the import/export limits it wrote into %s could not be taken off (%s): "
                                "check them in the Anker app", did, err or type(err).__name__, exc_info=not expected)
                tell_limits_left(hass, did, drv.config.name)
            finally:
                x1_limits_keep(state, did, mine, orig)      # whatever is still HomePower's stays recorded
    finally:
        for drv in drivers:
            try:
                await drv.close()
            except Exception:  # noqa: BLE001
                pass
    raw = await mgr._store.async_load() or {}                       # only the limit flags change: everything else is saved as it was
    raw["event_state"] = {k: v for k, v in state.items() if v}
    await mgr._store.async_save(raw)                                # what is still HomePower's (if anything) is still known


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """HomePower was deleted. Its batteries, schedules, history and settings are kept (so adding it again restores everything)
    unless the user ticked 'erase everything when HomePower is removed' in Settings. Any X1 limits it wrote are taken off."""
    _remove_panel(hass)
    try:
        await _release_x1_limits_on_remove(hass)
    except Exception:  # noqa: BLE001 - removal must always finish
        _LOGGER.warning("could not check for X1 limits HomePower wrote", exc_info=True)
    from .voice import remove_sentences
    await remove_sentences(hass)        # Settings > Voice (#292): nothing would answer its sentences any more
    try:
        await _tell_still_held(hass)
    except Exception:  # noqa: BLE001 - removal must always finish
        _LOGGER.debug("could not look for batteries still held", exc_info=True)
    if not entry.options.get("erase_on_remove"):
        try:
            await _keep_settings(hass, entry)
        except Exception:  # noqa: BLE001 - removal must always finish
            _LOGGER.warning("could not keep HomePower's settings for when it is added again", exc_info=True)
        _LOGGER.info("HomePower removed; its saved batteries, schedules and history were kept")
        return
    from homeassistant.helpers.storage import Store

    await Store(hass, STORAGE_VERSION, STORAGE_KEY).async_remove()
    await Store(hass, STORAGE_VERSION, POWERCUTS_KEY).async_remove()
    await Store(hass, STORAGE_VERSION, WARNINGS_KEY).async_remove()
    await Store(hass, STORAGE_VERSION, LIGHTNING_KEY).async_remove()
    try:
        await hass.async_add_executor_job(_erase_backups, hass.config.path("homepower_backups"))
    except Exception:  # noqa: BLE001 - removal must always finish
        _LOGGER.warning("could not delete HomePower's daily backup copies", exc_info=True)
    _LOGGER.info("HomePower removed; its saved batteries, keys, schedules, history and backup copies were erased")


async def _tell_still_held(hass: HomeAssistant) -> None:
    """Batteries the unload could not hand back (not answering): nothing tries again once HomePower is gone (#1100)."""
    from homeassistant.helpers.storage import Store

    from .coord_base import tell_still_held

    store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
    raw = await store.async_load() or {}
    held = set(raw.get("forced") or [])
    if names := [str(d.get("name") or d["device_id"]) for d in raw.get("devices") or [] if d.get("device_id") in held]:
        tell_still_held(hass, names)


async def _keep_settings(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Home Assistant deletes the settings with the entry: kept beside the batteries, for the next time it is added (#1098)."""
    from homeassistant.helpers.storage import Store

    store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
    if entry.options and (raw := await store.async_load()):
        await store.async_save({**raw, "kept_settings": dict(entry.options)})


def _erase_backups(folder: str) -> None:
    """'Erase everything' covers the daily copies too: only HomePower's own files, and the folder if that leaves it empty."""
    d = Path(folder)
    if not d.is_dir():
        return
    for p in backup_files(d):
        p.unlink(missing_ok=True)
    if not any(d.iterdir()):
        d.rmdir()


async def _options_updated(hass: HomeAssistant, entry: HomePowerConfigEntry) -> None:
    """Settings changed in the panel: apply in place, no reload (keeps live subscriptions)."""
    rd = getattr(entry, "runtime_data", None)
    coordinator = rd.coordinator if isinstance(rd, HomePowerData) else None
    if coordinator:
        coordinator.apply_settings({**entry.data, **entry.options})
        coordinator.async_update_listeners()       # an optional feature's entities at once: a refresh soon after another waits (#1284)
        await coordinator.async_request_refresh()
