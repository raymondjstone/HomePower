"""Finding Anker batteries (and Anker smart meters) by themselves: a quiet scan of the local network after start-up and twice a day,
and sooner when a battery has stopped answering for a while (it may have been given a new address by the router): an Anker
battery by the scan, any other reached at an IP address by looking on its network, on its port, for the same serial.

Anker devices announce themselves (mDNS _anker_power._udp: config_flow.async_step_zeroconf); this scan, the one behind
"Add battery", is run in the background as well, for any that do not (an older firmware, mDNS blocked between networks). A battery found that HomePower does not have yet is offered
in Settings > Devices & services as discovered; one it has that has moved to another address gets its new address. The
addresses HomePower already talks to are left out of the scan: an Anker battery accepts one Modbus client at a time.
Anker Smart Meter Gen 2s the scan finds are offered on the panel (Meters tab); one HomePower already reads
that has moved to another address gets its new address.
Switched off with Settings > "Find batteries automatically".
"""
from __future__ import annotations
from datetime import datetime
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

import asyncio
import logging
import time
from datetime import timedelta

from homeassistant.config_entries import SOURCE_INTEGRATION_DISCOVERY
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import discovery_flow
from homeassistant.helpers.event import async_track_time_interval

from .const import DOMAIN
from .core.found import known_hosts, match_known, misplaced, norm_serial
from .drivers import discovery
from .core.serde import ValidationError

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .manager import HomePowerManager

_LOGGER = logging.getLogger(__name__)
FIRST_SCAN_AFTER_S = 120          # after start-up has settled (and never in the middle of it)
SCAN_EVERY = timedelta(hours=12)
CHECK_EVERY = timedelta(minutes=5)    # how often a battery not answering is looked at
DOWN_SCAN_AFTER_S = 600               # a battery silent this long: looked for at another address (#536)
DOWN_SCAN_GAP_S = 3600                # at most one such scan an hour, counted from the last scan of any kind
# A battery still not found is looked for less and less often (1, 2, 4... hours, at most daily): the search connects to every
# other device on its port, and a Modbus device that takes one connection at a time may be another program's (#594).
DOWN_SCAN_MAX_GAP_S = 24 * 3600


def enabled(entry: ConfigEntry[Any]) -> bool:
    return bool(entry.options.get("auto_discover", True))


def withdraw_offers(hass: HomeAssistant, manager: HomePowerManager) -> None:
    """The batteries HomePower has now are no longer offered under Discovered: one just added in the panel may be (#1071)."""
    for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN):
        context = flow["context"]
        vendor, _, serial = str(context.get("unique_id") or "").partition("_")
        at = str((context.get("title_placeholders") or {}).get("at") or "")
        host, _, port = at.rpartition(":")
        if host and match_known(manager.devices, vendor, host, int(port), None if serial == at else serial)[0] is not None:
            hass.config_entries.flow.async_abort(flow["flow_id"])


def _now(manager: HomePowerManager, did: str, conn: dict[str, Any]) -> dict[str, Any] | None:
    """A battery's settings as they are after a wait, to put what was found into: they may have been changed meanwhile. None when
    it was removed, is being let go (#1082), or its address (`conn`: its connection before) is another one now (#1058)."""
    if manager.being_let_go(did):
        return None
    dev = manager.devices.get(did)
    here = (dev or {}).get("connection") or {}
    return dev if all(here.get(k) == conn.get(k) for k in ("host", "port")) else None


async def learn_serials(manager: HomePowerManager) -> None:
    """Anker batteries saved before serials were kept: read each one's serial over HomePower's own connection, so a later move
    to another address is recognised."""
    coord = manager.coordinator
    for a in list(getattr(coord, "adapters", []) or []):
        dev = manager.devices.get(a.config.device_id)
        conn = (dev or {}).get("connection") or {}
        if not dev or dev.get("driver") != "anker_modbus" or conn.get("serial"):
            continue
        reader = getattr(getattr(a, "driver", None), "read_serial", None)
        if reader is None:
            continue
        try:
            serial = norm_serial(await asyncio.wait_for(reader(), 10))
        except Exception:  # noqa: BLE001 - offline or busy: try again at the next scan
            continue
        if serial and (now := _now(manager, a.config.device_id, conn)) is not None:
            try:
                await manager.save_device({**now, "connection": {**now["connection"], "serial": serial}})
            except ValidationError:
                _LOGGER.debug("could not save the serial of %s", a.config.device_id, exc_info=True)


async def put_right(manager: HomePowerManager) -> list[str]:
    """Is each battery still the one at its address? The router may have given two of them each other's (#1322): known addresses are
    not scanned, so the serial is read at each, over HomePower's own connection. Those found at another's address are moved there;
    returns those whose address another battery has, and that are still to be looked for."""
    was = dict(manager.devices)
    adapters = {a.config.device_id: a for a in list(getattr(manager.coordinator, "adapters", []) or [])}
    read: dict[str, str] = {}
    for did, dev in was.items():
        conn = dev.get("connection") or {}
        if not conn.get("host") or not conn.get("serial"):
            continue
        reader = getattr(getattr(adapters.get(did), "driver", None), "read_serial", None)
        try:
            raw = await asyncio.wait_for(reader(), 10) if reader else (await asyncio.wait_for(manager.probe(dev), 15)).get("serial")
        except Exception:  # noqa: BLE001 - not answering: nothing is known of who is there
            continue
        if serial := norm_serial(raw):
            read[did] = serial
    moved, lost = misplaced(was, read)
    for did, dev in moved.items():
        if (now := _now(manager, did, was[did]["connection"])) is None:
            continue
        try:
            await manager.save_device({**now, "connection": {**now["connection"], **dev["connection"]}})
            _LOGGER.warning("%s answers at the address another battery had; its address was updated", did)
        except ValidationError:
            _LOGGER.warning("%s answers at the address another battery had, but its address could not be updated", did, exc_info=True)
    return lost


def anker_integration_hosts(hass: HomeAssistant) -> set[str]:
    """The addresses Anker's official integration is set up to read (each of its entries' ip_address)."""
    try:
        return {str(ce.data["ip_address"]) for ce in hass.config_entries.async_entries("anker_solix_official")
                if ce.data.get("ip_address")}
    except Exception:  # noqa: BLE001 - only narrows the scan
        return set()


async def scan_once(hass: HomeAssistant, entry: ConfigEntry[Any], manager: HomePowerManager,
                    silent: Iterable[str] = ()) -> list[dict[str, Any]]:
    """One scan: put right the address of a known battery that moved, and offer the new ones. Returns what was found. `silent`:
    the batteries not answering for a while, each looked for at another address by its serial (follow_moved)."""
    if not enabled(entry):
        return []
    silent = list(silent)
    await learn_serials(manager)
    await learn_device_serials(manager, silent)
    await manager.learn_meter_serials()
    silent += [did for did in await put_right(manager) if did not in silent]
    # the smart meters HomePower reads are left out by discover_anker itself; so are the devices Anker's own integration reads
    # (it holds their one Modbus connection: a probe from here could knock it off)
    skip = known_hosts(manager.devices) | anker_integration_hosts(hass)
    found = [f for f in await manager.discover_anker(skip=skip) if f.get("host") not in skip]
    for f in found:
        host, port, serial = f["host"], int(f.get("port") or 502), norm_serial(f.get("serial"))
        did, update = match_known(manager.devices, "anker", host, port, serial)
        if did is not None:
            if update is not None and not manager.being_let_go(did):
                try:
                    await manager.save_device(update)
                    _LOGGER.info("%s is now at %s:%s; its address was updated", did, host, port)
                except ValidationError:
                    _LOGGER.warning("%s moved to %s:%s but its address could not be updated", did, host, port, exc_info=True)
            continue
        discovery_flow.async_create_flow(
            hass, DOMAIN, context={"source": SOURCE_INTEGRATION_DISCOVERY},
            data={"vendor": "anker", "host": host, "port": port, "serial": serial, "model": f.get("model"), "x1": bool(f.get("x1"))})
    for did in silent:
        try:
            # (not the address of one that is silent too: two makes given each other's address both are, #1322)
            busy = known_hosts({k: d for k, d in manager.devices.items() if k == did or k not in silent})
            await follow_moved(manager, did, busy | anker_integration_hosts(hass))
        except Exception:  # noqa: BLE001 - one battery's search never stops the others'
            _LOGGER.debug("could not look for %s at another address", did, exc_info=True)
    return found


def silent_long(manager: HomePowerManager, now: float, since: dict[str, float]) -> list[str]:
    """The batteries reached at an IP address that have not answered for DOWN_SCAN_AFTER_S or more (one read through other
    entities or a cloud cannot have moved). `since` keeps when each was first seen silent (at a check): an answering battery
    leaves it, as does one no longer there."""
    devs = getattr(getattr(manager.coordinator, "_snap", None), "devices", None) or {}
    out: list[str] = []
    for did, st in devs.items():
        if getattr(st, "link", "online") == "online" or not ((manager.devices.get(did) or {}).get("connection") or {}).get("host"):
            since.pop(did, None)
        elif now - since.setdefault(did, now) >= DOWN_SCAN_AFTER_S:
            out.append(did)
    for did in set(since) - set(devs):
        since.pop(did)
    return out


async def _port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        _r, w = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, TimeoutError, asyncio.TimeoutError):
        return False
    w.close()
    return True


def _port_of(dev: dict[str, Any]) -> int:
    conn = dev.get("connection") or {}
    try:
        return int(conn.get("port") or (502 if "modbus" in str(dev.get("driver") or "") else 80))
    except (TypeError, ValueError):
        return 0


async def learn_device_serials(manager: HomePowerManager, silent: Iterable[str] = ()) -> None:
    """Batteries other than Anker's (those are learnt by learn_serials) reached at an IP address, with no serial kept: read
    once while they answer, through HomePower's own connection, so a later move of address is recognised (#536)."""
    for did, dev in list(manager.devices.items()):
        conn = dev.get("connection") or {}
        if dev.get("driver") == "anker_modbus" or not conn.get("host") or conn.get("serial") or did in silent:
            continue
        try:
            serial = norm_serial((await asyncio.wait_for(manager.probe(dev), 15)).get("serial"))
        except Exception:  # noqa: BLE001 - not answering, or its driver reads no serial: tried again at the next scan
            continue
        if serial and (now := _now(manager, did, conn)) is not None:
            try:
                await manager.save_device({**now, "connection": {**now["connection"], "serial": serial}})
            except ValidationError:
                _LOGGER.debug("could not save the serial of %s", did, exc_info=True)


async def follow_moved(manager: HomePowerManager, did: str, skip: set[str]) -> str | None:
    """A battery (not Anker's: the Anker scan follows those) that stopped answering and whose serial HomePower knows: looked for
    on its old address's network, on its own port, and moved to the address where a device with the same serial answers.
    Nothing is moved on anything less than the same serial. Returns the new address, or None (#536)."""
    dev = manager.devices.get(did) or {}
    conn = dev.get("connection") or {}
    serial, old, port = norm_serial(conn.get("serial")), str(conn.get("host") or ""), _port_of(dev)
    if dev.get("driver") == "anker_modbus" or not serial or not old or not port:
        return None
    try:
        hosts = [h for h in discovery.subnet_hosts(old, 24) if h not in skip]
    except ValueError:
        return None                         # a host name, not an address: the name follows the battery by itself
    gate = asyncio.Semaphore(64)

    async def one(h: str) -> str | None:
        async with gate:
            return h if await _port_open(h, port) else None

    for host in [h for h in await asyncio.gather(*(one(h) for h in hosts)) if h]:
        try:
            info = await asyncio.wait_for(manager.probe({**dev, "device_id": f"{did}-moved", "connection": {**conn, "host": host}}), 15)
        except Exception:  # noqa: BLE001 - another device on that port: not this battery
            continue
        if norm_serial(info.get("serial")) == serial:
            if (now := _now(manager, did, conn)) is None:
                return None
            await manager.save_device({**now, "connection": {**now["connection"], "host": host}})
            _LOGGER.info("%s is now at %s:%s; its address was updated", did, host, port)
            return host
    return None


def async_start(hass: HomeAssistant, entry: ConfigEntry[Any], manager: HomePowerManager) -> None:
    """The first scan a little after start-up, then every 12 hours, for as long as the entry is loaded; and one sooner while a
    battery is not answering, so one the router has given a new address is followed within the hour rather than at the next
    12-hourly scan (#536): after ten minutes' silence, then 1, 2, 4... hours later, at most daily, while it is not found (#594)."""
    state = {"busy": False, "last": -1e18}
    since: dict[str, float] = {}
    wait: dict[str, tuple[float, float]] = {}       # a battery looked for and not found: (not again before, the gap after that)

    async def _run(silent: Iterable[str] = ()) -> None:
        if state["busy"]:
            return                  # one scan at a time
        state["busy"], state["last"] = True, time.monotonic()
        try:
            await scan_once(hass, entry, manager, silent)
        except Exception:  # noqa: BLE001 - finding batteries is a convenience: it must never affect control
            _LOGGER.debug("the battery scan failed", exc_info=True)
        finally:
            state["busy"] = False

    async def _first() -> None:
        if not enabled(entry):
            return              # switched on later: the 12-hourly scan picks it up
        await asyncio.sleep(FIRST_SCAN_AFTER_S)
        await _run()

    @callback
    def _every(_now: datetime) -> None:
        entry.async_create_background_task(hass, _run(), "homepower battery scan")

    @callback
    def _check(_now: datetime) -> None:
        now = time.monotonic()
        silent = silent_long(manager, now, since)
        for did in [d for d in wait if d not in since]:
            wait.pop(did)                           # answering again (or gone): a later silence starts afresh
        silent = [d for d in silent if now >= wait.get(d, (0.0, 0.0))[0]]
        if enabled(entry) and silent and not state["busy"] and now - state["last"] >= DOWN_SCAN_GAP_S:
            for did in silent:
                gap = min(wait[did][1] * 2, DOWN_SCAN_MAX_GAP_S) if did in wait else DOWN_SCAN_GAP_S
                wait[did] = (now + gap, gap)
            _LOGGER.info("%s not answered for %d minutes: looking for %s at another address", ", ".join(silent) + (" has" if len(silent) == 1 else " have"),
                         DOWN_SCAN_AFTER_S // 60, "it" if len(silent) == 1 else "them")
            entry.async_create_background_task(hass, _run(silent), "homepower battery scan")

    entry.async_create_background_task(hass, _first(), "homepower battery scan")
    entry.async_on_unload(async_track_time_interval(hass, _every, SCAN_EVERY))
    entry.async_on_unload(async_track_time_interval(hass, _check, CHECK_EVERY))
