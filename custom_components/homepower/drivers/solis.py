"""Zonneplan Nexus (a Solis S6-EH3P10K-H-ZP) and other Solis hybrids, over the inverter's own Modbus TCP (#467).

The Zonneplan control dongle has to be removed so HomePower is the only one steering the inverter; that also takes the
battery out of Zonneplan's own trading. Port 502, unit id 1.

  Input registers (FC04): 33133 battery voltage (0.1 V), 33134 battery current (0.1 A), 33135 its direction (0 charging,
  1 discharging), 33139 SOC (%), 33140 SOH (%), 33149-50 battery power (i32, W: a
  magnitude on some firmware, signed on others, so the direction is always 33135's, #989),
  33057-58 the inverter's solar power (u32, W, #997); a second battery: 34278 its SOC, 34368-69 its power (W), 34291 its direction,
  34275 its voltage (#998); 33300 the meters' arrangement (high byte: 1 grid, 2 load, 3 grid and a solar inverter), 33302 meter 2's
  voltage (0.1 V), 33314-15 its power (i32, W, + producing): another inverter's solar (#1002);
  33079-80 the inverter's active power (i32, W), 34350 / 34351 the battery's coldest / hottest cell (i16, 0.1 degC)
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
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

import time

from ..core.models import Actual, Desired, Mode
from .vendor_modbus import VendorModbusDriver, coldest, pct, s16, s32, u32

FORCE_NONE, FORCE_CHARGE, FORCE_DISCHARGE = 0, 1, 2
STEP_W = 10
GRID_AND_PV = 3
LOOK_AGAIN_S = 300.0            # a second battery or meter that has never been there

T = TypeVar("T")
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
        "min_cell_temp": ("Battery min cell temperature", "°C", "live"),
        "pv": ("Total PV power", "W", "live"), "pv_meter": ("Meter 2 power (a solar inverter)", "W", "live"), "soc_1": ("Battery SOC", "%", "live"), "soc_2": ("Battery 2 SOC", "%", "live"),
        "battery_2_power": ("Battery 2 power (+ charging)", "W", "live"),
        "force_mode": ("RC force mode", "", "live"), "set_charge": ("Force charge power", "W", "live"),
        "set_discharge": ("Force discharge power", "W", "live")}

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._look_at: dict[str, float] = {}         # what was not there -> when to look for it again

    async def _if_there(self, what: str, read: Callable[[], Awaitable[T | None]]) -> T | None:
        """Something most inverters do not have: until it has been seen, asked for every few minutes only (#1003)."""
        now = time.monotonic()
        if now < self._look_at.get(what, now):
            return None
        got = await read()
        if got is not None:
            self._look_at[what] = float("-inf")
        elif self._look_at.get(what) != float("-inf"):
            self._look_at[what] = now + LOOK_AGAIN_S
        return got

    async def _second(self) -> tuple[float, float | None] | None:
        """The second battery's charge level and power (+ charging); None when there is none."""
        a = await self.optional(self.inputs, 34275, 17)                 # 34275 voltage, 34278 SOC, 34291 direction
        if a is None or not a[0] or (soc := pct(float(a[3]))) is None or not soc:
            return None                                                 # (no battery there: no voltage, or no level)
        p = await self.optional(self.inputs, 34368, 2)
        if p is None or a[16] not in (0, 1):
            return soc, None
        return soc, float(abs(s32(p)) * (1 if a[16] == 0 else -1))

    async def _other_solar(self) -> float | None:
        """What a solar inverter on the Solis's second meter makes (W); None when it is not set up with one."""
        m = await self.optional(self.inputs, 33300, 16)
        if m is None or m[0] >> 8 != GRID_AND_PV or not m[2]:
            return None
        return float(max(0, s32(m[14:16])))                             # (at night its own standby use, a few W the other way)

    async def _read(self) -> Actual:
        b = await self.inputs(33133, 18)                # 33133-33150: the power and its direction from the same moment (#1003)
        p = b[16:]
        act = await self.optional(self.inputs, 33079, 2)
        temp = await self.optional(self.inputs, 34350, 2)
        force = (await self.holding(43135, 2))          # 43135 force mode, 43136 charge power
        dis = (await self.holding(43129, 1))[0]
        direction = b[2]
        mag = abs(s32(p))
        power = float(mag) if direction == 0 else -float(mag) if direction == 1 else None
        soc, soh = pct(float(b[6])), b[7]
        q: dict[str, Any] = {"battery_voltage": b[0] / 10, "battery_current": s16(b[1]) / 10,
                             "direction": {0: "charging", 1: "discharging"}.get(direction, direction), "soc": soc, "soh": soh,
                             "battery_power": mag, "force_mode": {0: "none", 1: "charge", 2: "discharge"}.get(force[0], force[0]),
                             "set_charge": force[1] * STEP_W, "set_discharge": dis * STEP_W}
        pv = await self.optional(self.inputs, 33057, 2)
        if pv is not None:
            q["pv"] = u32(pv)
        ext = await self._if_there("meter 2", self._other_solar)
        if ext is not None:
            q["pv_meter"] = ext
        two = await self._if_there("battery 2", self._second)
        if two is not None:
            q.update(soc_1=soc, soc_2=two[0], battery_2_power=two[1])
            soc = q["soc"] = two[0] if soc is None else round((soc + two[0]) / 2, 1)
            power = None if power is None or two[1] is None else power + two[1]
        if act is not None:
            q["active_power"] = s32(act)
        if temp is not None:
            q["min_cell_temp"], q["internal_temp"] = s16(temp[0]) / 10, s16(temp[1]) / 10
        if force[0] == FORCE_CHARGE:
            mode, set_w = Mode.CHARGE, q["set_charge"]
        elif force[0] == FORCE_DISCHARGE:
            mode, set_w = Mode.DISCHARGE, q["set_discharge"]
        else:
            mode, set_w = Mode.AUTO, None
        self.last_quota = q
        return Actual(online=True, soc=soc, power_w=power, pv_w=None if pv is None else float(u32(pv)), pv_ext_w=ext, mode=mode, set_power_w=set_w, inner_temp_c=q.get("internal_temp"),
                      temp_c=coldest(q.get("min_cell_temp"), q.get("internal_temp")),
                      soh=float(soh) if 0 < soh <= 100 else None)

    async def _probe(self) -> dict[str, Any]:
        a = await self._read()
        return {"soc": a.soc, "power_w": a.power_w, "pv_w": a.pv_w, "model": "Solis hybrid"}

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
