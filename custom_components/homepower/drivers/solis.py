"""Zonneplan Nexus (a Solis S6-EH3P10K-H-ZP) and other Solis hybrids, over the inverter's own Modbus TCP (#467).

The Zonneplan control dongle has to be removed so HomePower is the only one steering the inverter; that also takes the
battery out of Zonneplan's own trading. Port 502, unit id 1.

  Input registers (FC04): 33133 battery voltage (0.1 V), 33134 battery current (0.1 A), 33135 its direction (0 charging,
  1 discharging), 33139 SOC (%), 33140 SOH (%), 33149-50 battery power (u32, W, a magnitude: the sign is 33135's),
  33079-80 the inverter's active power (i32, W), 34351 battery's hottest cell (i16, 0.1 degC)
  Holding registers: 43135 remote-control force mode (0 none, 1 charge, 2 discharge), 43136 force charge power and 43129
  force discharge power (10 W a step), 43282 its timeout (minutes, 1-30)

Control enables the force mode first, then writes the power and a finite timeout (as Pho3niX90/solis_modbus does). The
force mode ends by itself when the timeout runs out: HomePower asks for 5 minutes and sends it again every minute while it
holds the battery. Auto leaves force mode (0). There is no Hold: a force at 0 W is no force (the inverter follows its own
mode again), so this battery offers Auto, Charge and Discharge.

The registers are from Pho3niX90/solis_modbus and Omnibattery's notes (read for the protocol only, no code taken). Not
verified on hardware by HomePower: run Test control first.
"""
from __future__ import annotations
from typing import Any

from ..core.models import Actual, Desired, Mode
from .vendor_modbus import VendorModbusDriver, pct, s16, s32, u32

FORCE_NONE, FORCE_CHARGE, FORCE_DISCHARGE = 0, 1, 2
STEP_W = 10
TIMEOUT_MIN = 5
TOP_W = 60000                       # above any Solis hybrid (they go to 50 kW); the battery's own limits come first


class SolisDriver(VendorModbusDriver):
    REFRESH_S = 60.0
    PROBE_HINT = ("Is this the inverter's address with Modbus TCP on port 502? On a Zonneplan Nexus the Zonneplan control "
                  "dongle must be removed first, so HomePower is the only controller.")
    QUOTA_NAMES = {
        "battery_voltage": ("Battery voltage", "V", "live"), "battery_current": ("Battery current", "A", "live"),
        "direction": ("Battery current direction", "", "live"), "soc": ("Battery SOC", "%", "live"),
        "soh": ("Battery SOH", "%", "live"), "battery_power": ("Battery power", "W", "live"),
        "active_power": ("Active power", "W", "live"), "internal_temp": ("Battery max cell temperature", "°C", "live"),
        "force_mode": ("RC force mode", "", "live"), "set_charge": ("Force charge power", "W", "live"),
        "set_discharge": ("Force discharge power", "W", "live")}

    async def _read(self) -> Actual:
        b = await self.inputs(33133, 8)                 # 33133-33140
        p = await self.inputs(33149, 2)
        act = await self.optional(self.inputs, 33079, 2)
        temp = await self.optional(self.inputs, 34351, 1)
        force = (await self.holding(43135, 2))          # 43135 force mode, 43136 charge power
        dis = (await self.holding(43129, 1))[0]
        direction = b[2]
        mag = u32(p)
        power = float(mag) if direction == 0 else -float(mag) if direction == 1 else None
        soc, soh = pct(float(b[6])), b[7]
        q: dict[str, Any] = {"battery_voltage": b[0] / 10, "battery_current": s16(b[1]) / 10,
                             "direction": {0: "charging", 1: "discharging"}.get(direction, direction), "soc": soc, "soh": soh,
                             "battery_power": mag, "force_mode": {0: "none", 1: "charge", 2: "discharge"}.get(force[0], force[0]),
                             "set_charge": force[1] * STEP_W, "set_discharge": dis * STEP_W}
        if act is not None:
            q["active_power"] = s32(act)
        if temp is not None:
            q["internal_temp"] = s16(temp[0]) / 10
        if force[0] == FORCE_CHARGE:
            mode, set_w = Mode.CHARGE, q["set_charge"]
        elif force[0] == FORCE_DISCHARGE:
            mode, set_w = Mode.DISCHARGE, q["set_discharge"]
        else:
            mode, set_w = Mode.AUTO, None
        self.last_quota = q
        return Actual(online=True, soc=soc, power_w=power, mode=mode, set_power_w=set_w, temp_c=q.get("internal_temp"),
                      soh=float(soh) if 0 < soh <= 100 else None)

    async def _probe(self) -> dict[str, Any]:
        b = await self.inputs(33133, 8)
        p = await self.inputs(33149, 2)
        mag = u32(p)
        return {"soc": pct(float(b[6])), "power_w": mag if b[2] == 0 else -mag if b[2] == 1 else None,
                "model": "Solis hybrid"}

    async def _command(self, desired: Desired) -> None:
        w = self.client.write_register
        if desired.mode is Mode.AUTO:
            await w(43135, FORCE_NONE)
            return
        steps = self.watts(desired, TOP_W) // STEP_W
        charge = desired.mode is Mode.CHARGE
        await w(43135, FORCE_CHARGE if charge else FORCE_DISCHARGE)        # force mode first, as solis_modbus does
        await w(43136 if charge else 43129, steps)
        await w(43282, TIMEOUT_MIN)
