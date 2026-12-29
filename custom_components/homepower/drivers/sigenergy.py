"""Sigenergy SigenStor / Sigen hybrid inverters with Sigen batteries, over the inverter's own Modbus TCP (#482).

Switch the Modbus TCP server on in the Sigen app (or ask the installer); port 502. HomePower talks to the PLANT (unit id 247),
which stands for every inverter and battery of the system. Read-only registers are input registers (FC04), settings holding
registers (FC03 / FC16); 32- and 64-bit values are high word first. Powers given in kW with a gain of 1000 are watts as read.

  30003 EMS work mode (0 maximum self-consumption, 1 AI, 2 time of use, 5 full feed-in, 6 VPP, 7 remote EMS, 9 custom)
  30005 grid sensor active power (s32, W, + import)            30014 ESS SOC (0.1 %)
  30035 PV power (s32, W)                                       30037 ESS power (s32, W, + charging)
  30047 / 30049 ESS available max charge / discharge (u32, W)  30051 plant running state (0 standby, 1 running, 2 fault...)
  30068 / 30070 ESS rated charge / discharge power (u32, W)    30083 ESS rated energy (u32, 0.01 kWh)
  30087 ESS SOH (0.1 %)                                         30200 / 30204 total ESS charged / discharged (u64, 0.01 kWh)
  30194 another maker's inverter's power, as the system's own sensor measures it (s32, W, #995)
  40029 remote EMS enable (0 / 1)                               40031 remote EMS control mode (0 PCS remote control,
        1 standby, 2 maximum self-consumption, 3 command charging grid first, 4 command charging PV first,
        5 command discharging PV first, 6 command discharging ESS first)
  40032 / 40034 ESS max charging / discharging limit (u32, W)

Charge is "command charging, grid first" at the charge limit asked, Discharge "command discharging, ESS first" at the
discharge limit asked, Hold is standby. Auto puts back remote EMS, its control mode and both limits as they were (kept
across a restart), so the system's own EMS mode applies again.

The registers are from Sigenergy's Modbus protocol as the Sigenergy Local Modbus integration (TypQxQ, MIT) defines them,
read for the protocol only. Not verified on hardware by HomePower: run Test control first.
"""
from __future__ import annotations
from typing import Any

from ..core.models import Actual, Desired, Mode
from .vendor_modbus import VendorModbusDriver, pct, s32, u32, words32

ENABLE, CONTROL, CHARGE_LIMIT, DISCHARGE_LIMIT = 40029, 40031, 40032, 40034
REMOTE_EMS = 7
STANDBY, SELF, CHARGE_GRID, CHARGE_PV, DISCHARGE_PV, DISCHARGE_ESS = 1, 2, 3, 4, 5, 6
EMS = {0: "maximum self-consumption", 1: "AI mode", 2: "time of use", 5: "full feed-in to grid", 6: "VPP scheduling",
       7: "remote EMS", 9: "custom"}
CONTROL_NAMES = {0: "PCS remote control", 1: "standby", 2: "maximum self-consumption", 3: "command charging (grid first)",
                 4: "command charging (PV first)", 5: "command discharging (PV first)", 6: "command discharging (ESS first)"}
STATES = {0: "standby", 1: "running", 2: "fault", 3: "shutdown", 7: "environmental abnormality"}


def u64(regs: list[int], i: int = 0) -> int:
    return (u32(regs, i) << 32) | u32(regs, i + 2)


class SigenergyDriver(VendorModbusDriver):
    UNIT = 247
    RESERVE = (40046, 10, 0, 100, 1)    # "[ESS]Backup SOC"
    PROBE_HINT = ("Is the Modbus TCP server switched on for the Sigenergy system (Sigen app, or ask the installer), on port 502 "
                  "with the plant's unit id 247?")
    QUOTA_NAMES = {
        "ems_work_mode": ("EMS work mode", "", "live"), "grid_power": ("Grid sensor active power (+ import)", "W", "live"),
        "soc": ("Battery state of charge", "%", "live"), "pv_power": ("PV power", "W", "live"),
        "third_party_pv": ("Third party inverter active power", "W", "live"),
        "ess_power": ("ESS power (+ charging)", "W", "live"), "avail_charge": ("ESS available max charging power", "W", "live"),
        "avail_discharge": ("ESS available max discharging power", "W", "live"), "state": ("Plant running state", "", "live"),
        "soh": ("Battery state of health", "%", "live"), "charged": ("Total charged energy of the ESS", "kWh", "live"),
        "discharged": ("Total discharged energy of the ESS", "kWh", "live"), "remote_ems": ("Remote EMS", "", "live"),
        "remote_control_mode": ("Remote EMS control mode", "", "live"), "charge_limit": ("ESS max charging limit", "W", "live"),
        "discharge_limit": ("ESS max discharging limit", "W", "live")}

    async def _read(self) -> Actual:
        a = await self.inputs(30003, 12)               # 30003 EMS mode ... 30014 SOC
        b = await self.inputs(30035, 17)               # 30035 PV ... 30051 running state
        soh = await self.optional(self.inputs, 30087, 1)
        tot = await self.optional(self.inputs, 30200, 8)
        other = await self.optional(self.inputs, 30194, 2)
        ctl = await self.holding(ENABLE, 7)            # 40029 enable, 40030, 40031 control mode, 40032-35 limits
        soc = pct(a[11] / 10)
        q: dict[str, Any] = {"ems_work_mode": EMS.get(a[0], a[0]), "grid_power": s32(a, 2), "soc": soc, "pv_power": s32(b),
                             "ess_power": s32(b, 2), "avail_charge": u32(b, 12), "avail_discharge": u32(b, 14),
                             "state": STATES.get(b[16], b[16]), "remote_ems": "on" if ctl[0] == 1 else "off",
                             "remote_control_mode": CONTROL_NAMES.get(ctl[2], ctl[2]), "charge_limit": u32(ctl, 3),
                             "discharge_limit": u32(ctl, 5)}
        if soh is not None:
            q["soh"] = soh[0] / 10
        if other is not None:
            q["third_party_pv"] = s32(other)
        if tot is not None:
            q.update(charged=u64(tot) / 100, discharged=u64(tot, 4) / 100)
        mode: Mode | None
        set_w: int | None = None
        if a[0] != REMOTE_EMS or ctl[0] != 1:
            mode = Mode.AUTO
        elif ctl[2] in (CHARGE_GRID, CHARGE_PV):
            mode, set_w = Mode.CHARGE, q["charge_limit"]
        elif ctl[2] in (DISCHARGE_PV, DISCHARGE_ESS):
            mode, set_w = Mode.DISCHARGE, q["discharge_limit"]
        elif ctl[2] == STANDBY:
            mode, set_w = Mode.HOLD, 0
        else:
            mode = None                                # remote EMS in a mode HomePower does not use (another tool's)
        self.last_quota = q
        soh_v = q.get("soh")
        return Actual(online=True, soc=soc, power_w=float(q["ess_power"]), grid_w=float(q["grid_power"]),
                      pv_w=float(q["pv_power"]), pv_ext_w=max(0.0, float(s32(other))) if other is not None else None,
                      mode=mode, set_power_w=set_w, status=str(q["state"]),
                      soh=soh_v if soh_v is not None and 0 < soh_v <= 100 else None,
                      own_kwh=(q["charged"], q["discharged"]) if "charged" in q else None,
                      avail_charge_w=q["avail_charge"], avail_discharge_w=q["avail_discharge"])

    async def _probe(self) -> dict[str, Any]:
        a = await self.inputs(30003, 12)
        b = await self.inputs(30035, 4)
        rated = await self.optional(self.inputs, 30068, 4)
        cap = await self.optional(self.inputs, 30083, 2)
        return {"soc": pct(a[11] / 10), "power_w": s32(b, 2), "grid_w": s32(a, 2), "pv_w": s32(b), "model": "Sigenergy SigenStor",
                "capacity_wh": u32(cap) * 10 if cap and u32(cap) else None,
                "max_charge_w": u32(rated) if rated and u32(rated) else None,
                "max_discharge_w": u32(rated, 2) if rated and u32(rated, 2) else None}

    async def _command(self, desired: Desired) -> None:
        w = self.client.write_multiple
        cur = await self.holding(ENABLE, 7)
        if desired.mode is Mode.AUTO:
            o = self.orig or {}
            if isinstance(o.get("charge_limit"), int):
                await w(CHARGE_LIMIT, words32(o["charge_limit"]))
            if isinstance(o.get("discharge_limit"), int):
                await w(DISCHARGE_LIMIT, words32(o["discharge_limit"]))
            if isinstance(o.get("control"), int):
                await w(CONTROL, [o["control"]])
            back = o.get("enable")
            if cur[0] == 1 or self.orig:
                await w(ENABLE, [back if back in (0, 1) else 0])       # (never left in remote EMS by HomePower)
            self.remember(None)
            return
        if self.orig is None:
            self.remember({"enable": cur[0], "control": cur[2], "charge_limit": u32(cur, 3), "discharge_limit": u32(cur, 5)})
        watts = self.watts(desired)
        if desired.mode is Mode.CHARGE:
            await w(CHARGE_LIMIT, words32(watts))
            control = CHARGE_GRID
        elif desired.mode is Mode.DISCHARGE:
            await w(DISCHARGE_LIMIT, words32(watts))
            control = DISCHARGE_ESS
        else:
            control = STANDBY
        if cur[0] != 1:
            await w(ENABLE, [1])                                       # remote EMS first: the control mode applies in it
        await w(CONTROL, [control])
