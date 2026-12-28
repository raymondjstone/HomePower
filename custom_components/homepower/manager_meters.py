"""Smart meters: their readers, adding, testing and removing them, the ones found by themselves, and following one
that moves to another address.

Part of HomePowerManager (manager.py), kept in its own file so each file has one concern: the methods run on
the manager itself and use its state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import logging

from .core.found import known_hosts
from .core.meters import anker_meter_kind, meter_from_dict, solar_only
from .core.serde import ValidationError

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .coordinator import HomePowerCoordinator

_LOGGER = logging.getLogger(__name__.rsplit(".", 1)[0] + ".manager")   # the manager's own logger


class MetersMixin:
    if TYPE_CHECKING:    # used here but defined on the class this is mixed into: declared for the type checker only
        check_not_a_socket: Any
        _remove_socket_entities: Any
        sockets: dict[str, dict[str, Any]]
        _apply: Any
        _forget_suppressed: Any
        _meter_srcs: dict[str, tuple[dict[str, Any], Any]]
        _adapters: dict[str, tuple[dict[str, Any], Any]]
        coordinator: HomePowerCoordinator | None
        devices: dict[str, dict[str, Any]]
        discover_anker: Any
        found_meters: dict[str, dict[str, Any]]
        hass: HomeAssistant
        meters: dict[str, dict[str, Any]]

    def _x1_driver(self, device_id: str) -> Any:
        """The X1 battery's driver now (an X1's meter is read through it), or None when that battery is not here."""
        d = self.devices.get(device_id)
        if not d or d.get("kind") != "anker_x1":
            return None
        cached = self._adapters.get(device_id)
        return getattr(cached[1], "driver", None) if cached else None

    def _check_x1_meter(self, m: dict[str, Any]) -> None:
        """An X1's meter: its battery must be an X1 HomePower has, and one meter per X1 (the same readings twice would be
        counted twice)."""
        did = str((m.get("connection") or {}).get("battery") or "")
        if m.get("kind") != "anker_x1_meter":
            return
        if (self.devices.get(did) or {}).get("kind") != "anker_x1":
            raise ValidationError("pick one of your Anker X1 batteries: this meter is read through it")
        if any(o.get("kind") == "anker_x1_meter" and (o.get("connection") or {}).get("battery") == did and o["meter_id"] != m["meter_id"]
               for o in self.meters.values()):
            raise ValidationError("that X1's meter is already here")

    def _check_meter_not_twice(self, m: dict[str, Any]) -> None:
        from .core.meters import same_meter

        if m["meter_id"] not in self.meters and (name := same_meter(m, self.meters)) is not None:
            raise ValidationError(f"HomePower already reads this as {name}: added twice, it would be counted twice")

    @staticmethod
    def _same_address(a: dict[str, Any], b: dict[str, Any]) -> bool:
        ca, cb = a.get("connection") or {}, b.get("connection") or {}
        return bool(ca) and all(ca.get(k) == cb.get(k) for k in ("host", "port", "unit_id"))

    def build_meters(self) -> list[tuple[dict[str, Any], Any]]:
        """The smart meters with their readers; a meter whose settings did not change keeps its reader (and connection).
        One whose other settings changed (what each part measures, its name, the serial learnt) keeps its connection: a
        meter that takes one Modbus client would refuse a second one opened before the first is closed."""
        from .meter_sources import AnkerMeterSource, make_source

        out: list[tuple[dict[str, Any], Any]] = []
        keep: dict[str, tuple[dict[str, Any], Any]] = {}
        handed: set[int] = set()            # readers whose connection went to their replacement: not closed
        for raw in self.meters.values():
            m = meter_from_dict(raw)         # a fresh copy: every stored meter was checked when it was loaded or saved
            cached = self._meter_srcs.get(m["meter_id"])
            if cached and cached[0] == m:
                src = cached[1]
            else:
                src = make_source(self.hass, m, self._x1_driver)
                if (cached and isinstance(src, AnkerMeterSource) and isinstance(cached[1], AnkerMeterSource)
                        and self._same_address(cached[0], m)):
                    src.client = cached[1].client
                    handed.add(id(cached[1]))
            keep[m["meter_id"]] = (m, src)
            out.append((m, src))
        for mid, (_, old) in self._meter_srcs.items():
            if keep.get(mid, (None, None))[1] is not old and id(old) not in handed:
                self.hass.async_create_task(old.close())
        self._meter_srcs = keep
        return out

    @staticmethod
    def public_meter(m: dict[str, Any]) -> dict[str, Any]:
        """A meter for the panel: a password (OpenDTU's admin one) is never sent to the browser."""
        conn = m.get("connection") or {}
        return {**m, "connection": {**conn, "password": "", "secret_saved": True}} if conn.get("password") else m

    def public_meters(self) -> list[dict[str, Any]]:
        return [self.public_meter(m) for m in self.meters.values()]

    async def save_meter(self, raw: dict[str, Any], new: bool = False) -> dict[str, Any]:
        raw = self._meter_with_saved_secret(raw)
        m = meter_from_dict(raw)
        if new and m["meter_id"] in self.meters:
            raise ValidationError("A meter with that name already exists. Give this one a different name.")
        self._check_x1_meter(m)
        self._check_meter_not_twice(m)
        had = {c.get("entity") for c in (self.meters.get(m["meter_id"]) or {}).get("channels", [])}     # only a newly picked one
        old = self.meters.get(m["meter_id"])
        if old is not None and old != m and self.coordinator is not None:
            # an output limit HomePower lowered goes back first, through the meter as it was (#498; never raises)
            await self.coordinator.release_curtail(m["meter_id"])
            if self.meters.get(m["meter_id"]) is not old:
                return m                # saved again, or deleted, meanwhile: the last thing asked counts (#1082)
        self.check_not_a_socket([c.get("entity") for c in m.get("channels", []) if c.get("entity") not in had],
                                "a solar inverter's reading" if solar_only(m) else "a smart meter's reading")
        gone = self._circuit_ids()
        self.meters[m["meter_id"]] = m
        self._drop_circuits(gone - self._circuit_ids())
        await self._apply()
        return m

    def _meter_with_saved_secret(self, raw: Any) -> Any:
        """When editing, a blank password keeps the one already stored (the panel never has it), at the same address."""
        if not isinstance(raw, dict) or not isinstance(raw.get("connection"), dict):
            return raw
        conn = {k: v for k, v in raw["connection"].items() if k != "secret_saved"}
        old = (self.meters.get(str(raw.get("meter_id") or "")) or {}).get("connection") or {}
        if not conn.get("password") and old.get("password") and old.get("host") == conn.get("host"):
            conn["password"] = old["password"]
        return {**raw, "connection": conn}

    def _circuit_ids(self) -> set[str]:
        from .core.meters import circuit_sockets

        return {c["socket_id"] for c in circuit_sockets(list(self.meters.values()))}

    def _drop_circuits(self, gone: set[str]) -> None:
        """The energy sensors of circuits no longer measured (core/meters.circuit_sockets; their figures go in coord_sockets),
        unless a socket added by hand has that id."""
        for sid in gone - set(self.sockets):
            self._remove_socket_entities(sid)

    async def delete_meter(self, meter_id: str) -> None:
        if meter_id not in self.meters:
            raise ValidationError("unknown meter")
        if self.coordinator is not None:                 # an output limit HomePower lowered goes back first (#498; never raises)
            await self.coordinator.release_curtail(meter_id)
        gone = self._circuit_ids()
        self.meters.pop(meter_id, None)             # (deleted twice at once: gone already)
        self._drop_circuits(gone - self._circuit_ids())
        self._forget_suppressed(meter_id)
        self._remove_meter_entities(meter_id)
        if self.coordinator is not None:                 # its energy totals: a new meter with the same name starts from zero
            from .core.meters import meter_energy_keys, meter_house_key
            for key in (*meter_energy_keys(meter_id), meter_house_key(meter_id)):
                self.coordinator.meter.forget(key)
            for key in [k for k in self.coordinator.meter.totals if k.startswith(f"mcount:{meter_id}:")]:
                self.coordinator.meter.totals.pop(key)            # its last counter readings
        await self._apply()

    async def probe_meter(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Read a meter once with the given settings (the form's Test button); never changes anything."""
        from .meter_sources import (AnkerMeterSource, Ez1MeterSource, OpenDtuMeterSource, X1MeterSource, ZendureSolarSource, make_source,
                                    reading_view)

        m = meter_from_dict(self._meter_with_saved_secret(raw))
        cached = self._meter_srcs.get(m["meter_id"])
        live = cached is not None and cached[0]["kind"] == m["kind"] and self._same_address(cached[0], m)
        src = make_source(self.hass, m, self._x1_driver)
        if live and cached is not None and isinstance(src, AnkerMeterSource) and isinstance(cached[1], AnkerMeterSource):
            src.client = cached[1].client           # a meter may take one Modbus client: reuse the connection the loop has
        try:
            if isinstance(src, (Ez1MeterSource, OpenDtuMeterSource, ZendureSolarSource)):
                return reading_view(m, await src.probe())                          # a real answer, even at night
            return reading_view(m, await (src.read(force=True) if isinstance(src, X1MeterSource) else src.read()))   # an X1's: now
        finally:
            if not live:
                await src.close()

    def shelly_meters(self) -> list[dict[str, Any]]:
        from .meter_sources import shelly_devices

        return shelly_devices(self.hass)

    def _remove_meter_entities(self, meter_id: str) -> None:
        """Drop the sensors and the Home Assistant device of a removed meter."""
        from homeassistant.helpers import device_registry as dr
        from homeassistant.helpers import entity_registry as er

        from .entity import METER_SENSOR_SUFFIXES, find_device, meter_identifier, meter_unique_id

        c = self.coordinator
        if c is None:
            return
        try:  # cosmetic clean-up: it must never stop a meter being removed
            reg, eid = er.async_get(self.hass), cast("ConfigEntry[Any]", c.config_entry).entry_id
            mine = {meter_unique_id(eid, meter_id, s, solar) for s in METER_SENSOR_SUFFIXES for solar in (False, True)}
            for ent in list(er.async_entries_for_config_entry(reg, eid)):
                if ent.unique_id in mine:
                    reg.async_remove(ent.entity_id)
            devices = dr.async_get(self.hass)
            for solar in (False, True):            # a smart meter's device, or a solar-only inverter's
                if device := find_device(devices, meter_identifier(eid, meter_id, solar), eid):
                    devices.async_remove_device(device.id)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("could not remove the entities of meter %s", meter_id, exc_info=True)

    def meter_hosts(self) -> set[str]:
        """Addresses of the smart meters HomePower reads over Modbus: a scan leaves them alone (one client at a time)."""
        return {str(m["connection"]["host"]) for m in self.meters.values() if (m.get("connection") or {}).get("host")}

    async def meter_announced(self, host: str, port: int, serial: str | None, model: str | None) -> None:
        """An Anker smart meter announced itself on the network (mDNS): offered on the Meters tab like one the scan found,
        and one HomePower reads that has moved gets its new address."""
        if host in self.meter_hosts():
            return
        found = {"host": host, "port": port, "meter": True, "kind": anker_meter_kind(serial), "model": model, "serial": serial,
                 "announced": True}
        for h in [h for h, f in self.found_meters.items() if serial and f.get("serial") == serial and h != host]:
            self.found_meters.pop(h)                       # the same meter, announced again from a new address
        self.found_meters[host] = found
        await self._move_meters([found])

    async def zendure_solar_announced(self, host: str, port: int, mac: str | None, serial: str | None) -> bool:
        """A Zendure SolarFlow announced itself (mDNS): is it one HomePower reads as plug-in solar (#503)? Known by its MAC
        address (from the name it announces) or its serial (learnt from its readings): one that has moved gets its new
        address; one at its saved address not yet known by its MAC learns it. Another device now at that address is not it."""
        from .core.meters import KINDS

        hit = changed = False
        mac, serial = (mac or "").upper() or None, (serial or "").upper() or None
        for m in self.meters.values():
            if (KINDS.get(str(m.get("kind"))) or {}).get("driver") != "zendure_solar":
                continue
            conn = m.get("connection") or {}
            here = (conn.get("host"), int(conn.get("port") or 80)) == (host, int(port))
            saved_sn = str(conn.get("serial") or "").upper()
            same = bool((mac and conn.get("mac") == mac) or (serial and saved_sn == serial))
            other = bool((mac and conn.get("mac") and conn.get("mac") != mac) or (serial and saved_sn and saved_sn != serial))
            if not same and not (here and not other):
                continue
            hit = True
            new = {**conn, **({"mac": mac} if mac and not conn.get("mac") else {})}
            if not here:
                new.update(host=host, port=int(port))
                _LOGGER.info("solar inverter %s is now at %s; its address was updated", m.get("name"), host)
            if new != conn:
                m["connection"], changed = new, True
        if changed:
            await self._apply()
        return hit

    async def _move_meters(self, found: list[dict[str, Any]]) -> None:
        moved = False
        for f in found:
            sn = str(f.get("serial") or "").upper()
            for m in self.meters.values():
                conn = m.get("connection") or {}
                where = (f["host"], int(f.get("port") or 502))
                if sn and str(conn.get("serial") or "").upper() == sn and (conn.get("host"), int(conn.get("port") or 502)) != where:
                    m["connection"] = {**conn, "host": f["host"], "port": int(f.get("port") or 502)}
                    _LOGGER.info("smart meter %s is now at %s; its address was updated", m["name"], f["host"])
                    moved = True
        if moved:
            await self._apply()

    async def learn_meter_serials(self) -> None:
        """An Anker meter (or a SolarFlow read as plug-in solar, #503) saved without its serial gets it from its last reading, so a
        later move of address is recognised."""
        from .core.meters import KINDS

        c, changed = self.coordinator, False
        for mid, m in self.meters.items():
            conn = m.get("connection")
            r = c.meter_readings.get(mid) if c else None
            if (KINDS.get(str(m.get("kind"))) or {}).get("driver") not in ("anker_meter", "zendure_solar"):
                continue          # (an EZ1's or OpenDTU's serial is not kept: learning it would save its settings for nothing)
            if conn is not None and not conn.get("serial") and r is not None and r.online and r.info.get("serial"):
                conn["serial"] = str(r.info["serial"])[:64]
                changed = True
        if changed:
            await self._apply()

    async def found_meter_list(self, scan: bool = False) -> list[dict[str, Any]]:
        """Meters found by themselves that HomePower does not read yet, ready to add: Shelly meters and meters of Anker's
        and EcoFlow's integrations in Home Assistant, and Anker smart meters on the network (scanned now if asked)."""
        from .core.meters import KINDS, merge_found
        from .meter_sources import integration_meter_list

        if scan:
            await self.discover_anker(skip=known_hosts(self.devices))
        found: list[dict[str, Any]] = []
        for f in self.found_meters.values():
            kind = str(f.get("kind")) if f.get("kind") in KINDS else "anker_smart_meter_gen2"
            found.append({"kind": kind, "name": f.get("model") or KINDS[kind]["label"],
                          "source": f"found on your network at {f['host']}",
                          "connection": {"host": f["host"], "port": int(f.get("port") or 502), **({"serial": f["serial"]} if f.get("serial") else {})},
                          "channels": [{"key": c["key"], "label": c["label"], "role": c["role"]} for c in KINDS[kind]["channels"]]})
        for d in self.devices.values():           # each X1's own meter, read through the X1
            if d.get("kind") == "anker_x1":
                found.append({"kind": "anker_x1_meter", "name": f"{d.get('name') or d['device_id']} meter", "source": f"wired to the X1 {d.get('name') or d['device_id']}",
                              "connection": {"battery": d["device_id"]},
                              "channels": [{"key": c["key"], "label": c["label"], "role": c["role"]} for c in KINDS["anker_x1_meter"]["channels"]]})
        for d in self.shelly_meters():
            found.append({"kind": "shelly", "name": d["name"], "source": "Shelly integration", "ha_device": d["device_id"], "channels": d["channels"]})
        return merge_found(found, integration_meter_list(self.hass), list(self.meters.values()))
