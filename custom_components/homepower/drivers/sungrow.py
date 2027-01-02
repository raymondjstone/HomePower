"""Sungrow SH hybrid inverters (SH-RS, SH-RT, SH-T) over Modbus TCP: the inverter's LAN port, or a WiNet-S dongle (#460).

Port 502, unit id 1. Addresses below are the ones sent (the document's register number less one); 32-bit values are sent
low word first. A WiNet-S takes few connections at a time and needs current firmware for Modbus: the connection is kept open.

  Input: 13019 battery voltage (0.1 V), 13021 battery power (W, for models that refuse 5213: no direction up to October
  2024's firmware, i16 + charging since; the direction from 13000's bits 0x02 charging and 0x04 discharging), 5634 / 5635 the most the battery takes / gives now (A), 13022 SOC (0.1 %, of the
  window between its lowest and highest charge set in the inverter: 0 is that lowest, not empty), 13023 SOH (0.1 %), 13024 battery temperature (i16, 0.1 degC), 5213-14 battery power (i32, W,
  + discharging), 13009-10 export power (i32, W, + exporting), 13007-08 load power (i32, W), 5016-17 total DC (solar) power
  (u32, W), 5627 rated battery power of the inverter (0.1 kW; a forced power above it is refused), 13040-41 / 13026-27 lifetime battery charge / discharge (u32, 0.1 kWh), 4989-98 serial (text), 4999 device type
  Holding: 13049 EMS mode (0 self-consumption, 2 forced, 3 external EMS), 13050 forced command (0xAA charge, 0xBB discharge,
  0xCC stop), 13051 forced power (W), 13074 backup mode (0xAA on; the
  reserve at 13099 is kept back only then), 33046 / 33047 battery max charge / discharge power (10 W a step)

Charge / Discharge set the power and command first, then forced mode; Hold is forced mode with Stop (the battery stands
still, the solar goes to the house and the grid). Auto puts back the EMS mode the inverter had before HomePower changed it
(self-consumption if it never knew and the inverter is forced; an EMS mode HomePower never changed is left alone), kept
across a restart.

A signed 32-bit value it does not have now (battery power while the inverter restarts, load and export with its meter
disconnected) reads 0x7FFFFFFF: unknown, not 2 GW (#754).

The registers are from Sungrow's Modbus document as mkaiser's Sungrow SHx Modbus package defines them (read for the protocol
only, no code taken). Check which of your model's registers answer in Diagnostics; not verified on hardware by HomePower.
"""
from __future__ import annotations
from typing import Any

from dataclasses import replace

from ..core.models import Actual, Desired, Mode
from ..core.reserve import Reserve
from .vendor_modbus import VendorModbusDriver, pct, s16, s32, text, u32

EMS_SELF, EMS_FORCED = 0, 2
CMD_CHARGE, CMD_DISCHARGE, CMD_STOP = 0xAA, 0xBB, 0xCC
LO = "little"
NO_VALUE = 0x7FFFFFFF


def _i32(regs: list[int], at: int = 0) -> int | None:
    v = s32(regs, at, LO)
    return None if v == NO_VALUE else v


class SungrowDriver(VendorModbusDriver):
    RESERVE = (13099, 1, 0, 100, 1)     # "Battery Reserved SoC for Backup"
    RESERVE_MANY = False
    PROBE_HINT = ("Is this the inverter's LAN address or its WiNet-S dongle's (Modbus TCP, port 502, unit id 1)? A WiNet-S "
                  "needs current firmware for Modbus.")
    QUOTA_NAMES = {
        "soc": ("Battery level", "%", "live"), "soh": ("Battery state of health", "%", "live"),
        "temp": ("Battery temperature", "°C", "live"), "battery_power": ("Battery power (+ discharging)", "W", "live"),
        "export": ("Export power", "W", "live"), "load": ("Load power", "W", "live"), "dc": ("Total DC power", "W", "live"),
        "charged": ("Total battery charge", "kWh", "live"), "discharged": ("Total battery discharge", "kWh", "live"),
        "ems_mode": ("EMS mode selection", "", "live"), "command": ("Battery forced charge discharge cmd", "", "live"),
        "forced_power": ("Battery forced charge discharge power", "W", "live"),
        "bms_max_charge": ("BMS max. charging current", "A", "live"), "bms_max_discharge": ("BMS max. discharging current", "A", "live")}

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._rated: int | None = None              # the most a forced charge or discharge takes (W; 0: it does not say)

    async def _read(self) -> Actual:
        head = await self.inputs(13019, 6)                  # voltage, current, power without a direction, SOC, SOH, temperature
        volts, b = head[0] / 10, head[3:]
        bp = await self.optional(self.inputs, 5213, 2)
        flow = await self.inputs(13007, 4)                 # 13007-08 load, 13009-10 export
        dc = await self.inputs(5016, 2)
        chg = await self.inputs(13040, 2)
        dis = await self.inputs(13026, 2)
        ctl = await self.holding(13049, 3)
        bms = await self.optional(self.inputs, 5634, 2)
        soc = pct(b[0] / 10)
        q: dict[str, Any] = {"soc": soc, "soh": b[1] / 10, "temp": s16(b[2]) / 10, "load": _i32(flow),
                             "export": _i32(flow, 2), "dc": u32(dc, 0, LO), "charged": u32(chg, 0, LO) / 10,
                             "discharged": u32(dis, 0, LO) / 10, "ems_mode": ctl[0],
                             "command": {CMD_CHARGE: "charge", CMD_DISCHARGE: "discharge", CMD_STOP: "stop"}.get(ctl[1], ctl[1]),
                             "forced_power": ctl[2]}
        power = None
        if bp is not None:
            q["battery_power"] = _i32(bp)
            power = None if q["battery_power"] is None else -float(q["battery_power"])
        elif head[2] != 0xFFFF:                                                                 # refused by some SH-RS (#987)
            raw, flags = s16(head[2]), await self.optional(self.inputs, 13000, 1)
            way = {0x02: 1, 0x04: -1}.get(flags[0] & 0x06, 0) if flags else 0
            if raw < 0:                                     # newer firmware gives it signed, + charging (#1202)
                way = -1
            if way or (flags and not raw):
                power = float(way * abs(raw))
                q["battery_power"] = -power
        # what the battery's management allows at this moment, in whole hundreds of watts (its voltage never stands still)
        can: list[int | None] = [None, None]
        if bms is not None and 0 < volts <= 1000:
            q["bms_max_charge"], q["bms_max_discharge"] = bms
            can = [int(a * volts // 100 * 100) if 0 < a < 1000 else None for a in bms]
        if ctl[0] != EMS_FORCED:
            mode, set_w = Mode.AUTO, None
        elif ctl[1] in (CMD_CHARGE, CMD_DISCHARGE) and ctl[2]:
            mode, set_w = (Mode.CHARGE if ctl[1] == CMD_CHARGE else Mode.DISCHARGE), ctl[2]
        else:
            mode, set_w = Mode.HOLD, 0
        self.last_quota = q
        return Actual(online=True, soc=soc, power_w=power, grid_w=None if q["export"] is None else -q["export"], pv_w=q["dc"], load_w=q["load"], mode=mode,
                      set_power_w=set_w, temp_c=q["temp"], soh=q["soh"] if 0 < q["soh"] <= 100 else None,
                      own_kwh=(q["charged"], q["discharged"]), avail_charge_w=can[0] or None, avail_discharge_w=can[1] or None)

    async def _probe(self) -> dict[str, Any]:
        b = await self.inputs(13022, 1)
        sn = await self.optional(self.inputs, 4989, 10)
        lim = await self.optional(self.holding, 33046, 2)
        return {"soc": pct(b[0] / 10), "model": "Sungrow SH", "serial": text(sn) if sn else None,
                "max_charge_w": lim[0] * 10 if lim and lim[0] else None, "max_discharge_w": lim[1] * 10 if lim and lim[1] else None}

    async def reserve(self) -> Reserve | None:
        got = await super().reserve()
        mode = await self.optional(self.holding, 13074, 1) if got is not None else None
        if got is not None and mode is not None and mode[0] == 0x55:
            return replace(got, note="The inverter's backup mode is off: it keeps this charge back only while that is on.")
        return got

    def _keeps(self, r: Reserve) -> int:
        return 0 if r.note else super()._keeps(r)            # (its backup mode is off: nothing is kept back)

    async def _command(self, desired: Desired) -> None:
        w = self.client.write_register
        if desired.mode is Mode.AUTO:
            prev = (self.orig or {}).get("ems")
            back = (prev if isinstance(prev, int) and prev != EMS_FORCED
                    else EMS_SELF if (await self.holding(13049, 1))[0] == EMS_FORCED else None)
            if back is not None:                                 # (an EMS mode HomePower never changed is left as it is)
                await w(13050, CMD_STOP)
                await w(13049, back)
            self.remember(None)
            return
        ems = (await self.holding(13049, 1))[0]
        if ems not in (EMS_FORCED, (self.orig or {}).get("ems")):
            self.remember({"ems": ems})                          # its own EMS mode, put back on Auto: the last one chosen (#1195)
        cmd = CMD_CHARGE if desired.mode is Mode.CHARGE else CMD_DISCHARGE if desired.mode is Mode.DISCHARGE else CMD_STOP
        if self._rated is None:
            got, sure = await self.once(self.inputs, 5627, 1)
            if sure:
                self._rated = got[0] * 100 if got and got[0] != 0xFFFF else 0
        await w(13051, self.watts(desired, self._rated or 65000))
        await w(13050, cmd)
        await w(13049, EMS_FORCED)
