"""EcoFlow STREAM 5000 / STREAM AC 5000 over the device's own local Modbus TCP ("third-party control").

The register map comes from EcoFlow's official Home Assistant integration (EcoFlow-oasis-official/ha-EcoFlow-official, MIT);
how to switch it on comes from the EcoFlow app: STREAM system > Energy management > Device integration > Third-party control
> Modbus TCP (off by default). Unlike the cloud API this gives a real power setpoint, readings every few seconds and no rate
limit, so Charge and Discharge can be set in watts.

  * Addresses: register offset + 40001 on the wire (0x206 is read at 40519), unit id 1, port 502, words high first.
  * The device wants a keep-alive write (0x25F) at least once a minute; without it the device stops following us.
  * Control point 0x1610: 0 = the device's own energy management, 1 = we set the battery's power (0x1611, signed, watts).

Not verified on hardware: which sign 0x1611 uses. EcoFlow reports battery power as + charging, so the same is assumed here;
the connection option "reverse_sign" flips the set point only, if the Test control result shows the battery moving the
opposite way. The battery's power reading keeps its own sign: it is what Test control judges the direction by, and what
zero-import and the savings use, so flipping it too would turn every reading round and make the test flip-flop.
"""
from __future__ import annotations
from collections.abc import Callable
from typing import Any, cast

import logging
import struct
import time

from ..core.models import Actual, Desired, DeviceConfig, Mode
from .modbus import ModbusError, ModbusTcpClient, describe_failure, known_down, to_text

_LOGGER = logging.getLogger(__name__)

ADDRESS_OFFSET = 40001
REG_SERIAL, REG_FIRMWARE = 0x0003, 0x000B
REG_FLOW = 0x0206                 # consumption, grid, PV, battery power (float x2 each), then SOC
FLOW_COUNT = 9
REG_MAX_OUT, REG_MAX_IN, REG_CAPACITY = 0x0221, 0x0223, 0x0227
REG_SOC_LOW = 0x2200
REG_HEARTBEAT = 0x025F
REG_CONTROL_POINT, REG_BATTERY_TARGET = 0x1610, 0x1611
POINT_NONE, POINT_BATTERY = 0, 1
HEARTBEAT_EVERY_S = 20.0
MODELS = {"ES21": "STREAM 5000", "ES22": "STREAM AC 5000"}


def _float(a: int, b: int) -> float:
    return cast(float, struct.unpack(">f", struct.pack(">HH", a & 0xFFFF, b & 0xFFFF))[0])


def _signed16(v: int) -> int:
    return v - 0x10000 if v & 0x8000 else v


def _clean(x: float | None) -> float | None:
    return x if x is not None and x == x and abs(x) < 1e7 else None   # NaN / absurd values read as "unknown"


class EcoFlowModbusDriver:
    def __init__(self, config: DeviceConfig, client: ModbusTcpClient | None = None, orig: dict[str, Any] | None = None,
                 on_orig: Callable[[dict[str, Any] | None], None] | None = None) -> None:
        self.config = config
        c = config.extra["connection"]
        self.client = client or ModbusTcpClient(c["host"], int(c.get("port", 502)), int(c.get("unit_id", 1)))
        self.sign = -1 if c.get("reverse_sign") else 1     # the set point's sign only (see above)
        self.last_quota: dict[str, Any] = {}
        self.last_error: str | None = None
        self._beat = 0.0
        self._on_orig = on_orig                       # called when the remembered point changes, so it survives a restart or an edit
        p = orig.get("prev") if isinstance(orig, dict) else None
        self._prev_val: tuple[int, int | None] | None = (
            (int(p[0]), None if p[1] is None else int(p[1]))
            if isinstance(p, (list, tuple)) and len(p) == 2 and isinstance(p[0], int) and (p[1] is None or isinstance(p[1], int)) else None)

    @property
    def _prev(self) -> tuple[int, int | None] | None:
        """A control point someone else had set (point, its target), put back on Auto."""
        return self._prev_val

    @_prev.setter
    def _prev(self, value: tuple[int, int | None] | None) -> None:
        self._prev_val = value
        if self._on_orig is not None:
            try:
                self._on_orig({"prev": list(value)} if value is not None else None)
            except Exception:  # noqa: BLE001 - failing to save must never stop a command
                _LOGGER.debug("could not save the original control point", exc_info=True)

    async def close(self) -> None:
        await self.client.close()

    # ------------------------------------------------------------------ helpers
    async def _read(self, offset: int, count: int) -> list[int]:
        return await self.client.read_holding(offset + ADDRESS_OFFSET, count)

    async def _write(self, offset: int, value: int) -> None:
        await self.client.write_register(offset + ADDRESS_OFFSET, value)

    async def _heartbeat(self, force: bool = False, strict: bool = False) -> None:
        """Keep-alive. When reading, a refused write (e.g. the app gave HomePower read-only access) must not make a readable
        battery look offline; when about to control, it must stop the command."""
        now = time.monotonic()
        if force or now - self._beat >= HEARTBEAT_EVERY_S:
            try:
                await self._write(REG_HEARTBEAT, 1)
            except ModbusError as err:
                if strict or err.code is None:
                    raise
                _LOGGER.debug("%s: keep-alive refused: %s", self.config.device_id, err)
            self._beat = now

    # ------------------------------------------------------------------ read
    async def read(self) -> Actual:
        try:
            await self._heartbeat()
            flow = await self._read(REG_FLOW, FLOW_COUNT)
        except ModbusError as err:
            self.last_error = describe_failure(err)
            _LOGGER.debug("%s read failed: %s", self.config.device_id, err)
            return Actual(online=False, gone=known_down(err))
        self.last_error = None
        load, grid, pv, batt = (_clean(_float(flow[i], flow[i + 1])) for i in (0, 2, 4, 6))
        soc = float(flow[8]) if flow[8] <= 100 else None
        mode, set_w = Mode.AUTO, None
        try:
            point, target = await self._read(REG_CONTROL_POINT, 2)
            if point == POINT_BATTERY:                       # we are setting the battery's power
                t = _signed16(target) * self.sign
                mode = Mode.HOLD if t == 0 else Mode.CHARGE if t > 0 else Mode.DISCHARGE
                set_w = abs(t)
        except ModbusError as err:
            if err.code is None:                             # the link dropped mid-cycle: do not guess a mode, report offline
                self.last_error = describe_failure(err)
                return Actual(online=False, gone=known_down(err))
            # the device refused this block (an exception reply): the control registers are optional for reading
        self.last_quota = {"consumption_w": load, "grid_w": grid, "pv_w": pv, "battery_w": batt, "soc": soc}
        return Actual(online=True, soc=soc, power_w=batt, mode=mode, set_power_w=set_w,
                      grid_w=grid, pv_w=pv, load_w=load)

    async def probe(self) -> dict[str, Any]:
        try:
            flow = await self._read(REG_FLOW, FLOW_COUNT)
        except ModbusError as err:
            raise ModbusError(f"{describe_failure(err)}. Is Modbus TCP switched on in the EcoFlow app (STREAM system > Energy management > "
                              "Third-party control)? It is off by default.") from err
        load, grid, pv, batt = (_clean(_float(flow[i], flow[i + 1])) for i in (0, 2, 4, 6))
        info: dict[str, Any] = {"soc": float(flow[8]) if flow[8] <= 100 else None, "power_w": batt,
                      "grid_w": grid, "pv_w": pv, "load_w": load, "mode": None, "model": None, "serial": None, "firmware": None,
                      "capacity_wh": None, "max_charge_w": None, "max_discharge_w": None, "min_soc": None, "control": True}
        for key, offset, count, fn in (
                ("serial", REG_SERIAL, 8, lambda r: to_text(r) or None),
                ("capacity_wh", REG_CAPACITY, 2, lambda r: int((r[0] << 16) | r[1]) or None),
                ("max_discharge_w", REG_MAX_OUT, 2, lambda r: int((r[0] << 16) | r[1]) or None),
                ("max_charge_w", REG_MAX_IN, 2, lambda r: int((r[0] << 16) | r[1]) or None),
                ("min_soc", REG_SOC_LOW, 1, lambda r: int(r[0]) if r[0] <= 100 else None),
                ("firmware", REG_FIRMWARE, 2, lambda r: ".".join(str(b) for b in struct.pack(">I", (r[0] << 16) | r[1])))):
            try:
                info[key] = fn(await self._read(offset, count))
            except ModbusError:
                pass                                          # not every unit answers every register
        sn = (info["serial"] or "").upper()
        info["model"] = next((m for p, m in MODELS.items() if sn.startswith(p)), None)
        return info

    # ------------------------------------------------------------------ write
    async def keepalive(self) -> None:
        await self._heartbeat(force=True)

    async def apply(self, desired: Desired) -> None:
        caps = self.config.caps
        try:
            block: list[int | None] = list(await self._read(REG_CONTROL_POINT, 5))          # control point, then the four target powers
        except ModbusError as err:
            if err.code is None:
                raise
            block = cast("list[int | None]", await self._read(REG_CONTROL_POINT, 2)) + [None, None, None]     # the other targets: read one by one if needed
        point = cast(int, block[0])             # always read: only the target powers may be missing
        if desired.mode is not Mode.AUTO or point == POINT_BATTERY:
            try:
                await self._heartbeat(force=True, strict=True)
            except ModbusError as err:
                if err.code is not None:
                    raise ModbusError(f"{describe_failure(err)}. The battery refused control: in the EcoFlow app, Third-party control must allow "
                                      "read/write access (not read-only).", code=err.code) from err
                raise
        if desired.mode is Mode.AUTO:
            if point == POINT_BATTERY:                            # only ever undo our own control point
                prev = self._prev                                     # forgotten only after the writes succeed, so a retry still has it
                if prev is not None and prev[0] not in (POINT_NONE, POINT_BATTERY):
                    if prev[1] is not None:                           # its target, if it could be read (otherwise left as it is)
                        await self._write(REG_BATTERY_TARGET + (prev[0] - 1), prev[1])    # put back the point someone else had set
                    await self._write(REG_CONTROL_POINT, prev[0])
                else:
                    await self._write(REG_BATTERY_TARGET, 0)
                    await self._write(REG_CONTROL_POINT, POINT_NONE)   # back to the device's own energy management
            if self._prev is not None:      # (also when the battery had left our point by itself: never put back later, #697)
                self._prev = None
            return
        if desired.mode is Mode.HOLD:
            watts = 0
        elif desired.mode in (Mode.CHARGE, Mode.DISCHARGE):
            limit = caps.max_charge_w if desired.mode is Mode.CHARGE else caps.max_discharge_w
            watts = int(max(0, min(desired.power_w if desired.power_w is not None else limit, limit, 32000)))
        else:
            raise ValueError(f"cannot {desired.mode.value}")
        signed = (watts if desired.mode is Mode.CHARGE else -watts) * self.sign
        await self._write(REG_BATTERY_TARGET, signed & 0xFFFF)         # target first, so taking control never uses a stale one
        if point != POINT_BATTERY:
            if point == POINT_NONE:
                if self._prev is not None:                # remembered from an earlier takeover: nothing to put back this time (#697)
                    self._prev = None
            else:
                target = block[point] if 0 < point < 5 else None
                if target is None and 0 < point < 5:
                    try:
                        target = (await self._read(REG_CONTROL_POINT + point, 1))[0]
                    except ModbusError as err:
                        if err.code is None:
                            raise
                        target = None                     # unreadable: hand the point back without rewriting its target (never with 0)
                self._prev = (point, target)              # another tool had a different point set: hand it back on Auto
            await self._write(REG_CONTROL_POINT, POINT_BATTERY)
