"""Huawei SUN2000 inverter with LUNA2000 batteries, over the inverter's Modbus TCP (#458).

  * Port 502 (the inverter itself, or through an SDongle / EMMA), unit id 1 by default (a dongle or EMMA may hand out another).
  * Holding registers (FC03) only; every write is FC16, even for one register.
  * The inverter drops a request sent within about 1.5 s of connecting and takes one request at a time: the connection waits
    1.5 s after opening and is kept open.

  37000 battery state (0 offline, 1 standby, 2 running, 3 fault, 4 sleep), 37001-02 battery power (i32, W, + charging),
  37004 SOC (0.1 %), 37022 battery temperature (i16, 0.1 degC), 37046 / 37048 max charge / discharge power now (u32, W),
  37066 / 37068 lifetime charged / discharged (u32, 0.01 kWh), 37113-14 grid meter power (i32, W, + feeding the grid),
  37758 rated capacity (u32, Wh). 37000-37068 are the first battery unit's alone; both units together (an inverter takes two
  LUNA2000 stacks): 37760 SOC (0.1 %), 37762 state, 37765-66 power (i32, W, + charging), used where the inverter answers
  them (#755), and the second unit's own lifetime charged / discharged (37753 / 37755, u32, 0.01 kWh), added to the first's. The total
  of both (37780 / 37782) can be nonsense (419,309 kWh where the units had 7,938, #988): only where the second's is not answered. 32064 input (solar) power (i32, W), 30000 model (text, 15), 30015 serial (text, 10)

  Control is the battery's forcible charge / discharge: power first (47247 charge or 47249 discharge, u32 W), then the
  period (47083, minutes) and "by time" (47246 = 0), and the mode last (47100: 0 stop, 1 charge, 2 discharge), so the mode
  never acts on half-written values. A forcible command runs for its period and then the inverter returns to its own working
  mode: HomePower asks for 10 minutes and sends it again every few minutes while it holds the battery. Auto = stop.

A forcible command is a ceiling, not a request: while it runs the inverter produces what it was told and curtails the rest of
the solar. Hold is a forcible charge at 0 W, so while held the battery does not take the solar either.

The registers are from Huawei's SUN2000 Modbus interface definitions as the huawei-solar library and Omnibattery's notes
describe them (read for the protocol only, no code taken). Not verified on hardware by HomePower: run Test control first.
"""
from __future__ import annotations
from typing import Any

from ..core.models import Actual, Desired, Mode
from .vendor_modbus import VendorModbusDriver, pct, s16, s32, text, u32, words32

FORCE_STOP, FORCE_CHARGE, FORCE_DISCHARGE = 0, 1, 2
PERIOD_MIN = 10
STATES = {0: "offline", 1: "standby", 2: "running", 3: "fault", 4: "sleep"}


class HuaweiDriver(VendorModbusDriver):
    RESERVE = (47102, 10, 0, 100, 1)    # "Backup power SOC"
    SETTLE_S = 1.5
    REFRESH_S = 240.0
    PROBE_HINT = ("Is Modbus TCP switched on for the inverter (FusionSolar app > Settings > Communication configuration > "
                  "Dongle parameter settings > Modbus TCP: Enable (unrestricted)), and is the unit id right (1 on the inverter, "
                  "often another through an SDongle or EMMA)?")
    QUOTA_NAMES = {
        "state": ("Battery running status", "", "live"), "battery_power": ("Battery charge/discharge power", "W", "live"),
        "soc": ("Battery state of capacity", "%", "live"), "temp": ("Battery temperature", "°C", "live"),
        "max_charge": ("Battery maximum charge power", "W", "info"), "max_discharge": ("Battery maximum discharge power", "W", "info"),
        "charged": ("Battery total charge", "kWh", "live"), "discharged": ("Battery total discharge", "kWh", "live"),
        "grid": ("Power meter active power (+ export)", "W", "live"), "pv": ("Input power", "W", "live"),
        "force_mode": ("Forcible charge/discharge", "", "live")}

    async def _read(self) -> Actual:
        # what has to add up is read one straight after the other (#1004), what hardly changes after it
        live = await self.holding(37000, 5)
        both = await self.optional(self.holding, 37760, 7)
        pv = await self.holding(32064, 2)
        meter = await self.optional(self.holding, 37113, 2)
        temp = await self.holding(37022, 1)
        lim = await self.holding(37046, 4)
        tot = await self.holding(37066, 4)
        force = await self.holding(47100, 1)
        power = (await self.holding(47247, 4)) if force[0] in (FORCE_CHARGE, FORCE_DISCHARGE) else None
        if both is not None and both[2] != 0:                    # both units together (state 0: none of it is there)
            live = [both[2], both[5], both[6], live[3], both[0]]
            second = await self.optional(self.holding, 37753, 4)
            if second is not None:
                tot = [*words32(u32(tot) + u32(second)), *words32(u32(tot, 2) + u32(second, 2))]
            else:
                tot = await self.optional(self.holding, 37780, 4) or tot
        soc = pct(live[4] / 10)
        q: dict[str, Any] = {"state": STATES.get(live[0], live[0]), "battery_power": s32(live, 1), "soc": soc,
                             "temp": s16(temp[0]) / 10, "max_charge": u32(lim), "max_discharge": u32(lim, 2),
                             "charged": u32(tot) / 100, "discharged": u32(tot, 2) / 100, "pv": s32(pv),
                             "force_mode": {0: "stop", 1: "charge", 2: "discharge"}.get(force[0], force[0])}
        grid = None
        if meter is not None:
            q["grid"] = s32(meter)
            grid = -q["grid"]
        mode: Mode = Mode.AUTO
        set_w: int | None = None
        if power is not None:
            set_w = u32(power) if force[0] == FORCE_CHARGE else u32(power, 2)
            mode = Mode.HOLD if set_w == 0 else Mode.CHARGE if force[0] == FORCE_CHARGE else Mode.DISCHARGE
        self.last_quota = q
        return Actual(online=True, soc=soc, power_w=q["battery_power"], pv_w=q["pv"], grid_w=grid, mode=mode,
                      set_power_w=set_w, temp_c=q["temp"], own_kwh=(q["charged"], q["discharged"]),
                      avail_charge_w=q["max_charge"], avail_discharge_w=q["max_discharge"], status=str(q["state"]))

    async def _probe(self) -> dict[str, Any]:
        live = await self.holding(37000, 5)
        both = await self.optional(self.holding, 37760, 7)
        if both is not None and both[2] != 0:
            live = [both[2], both[5], both[6], live[3], both[0]]
        lim = await self.holding(37046, 4)
        cap = await self.optional(self.holding, 37758, 2)
        model = await self.optional(self.holding, 30000, 25)
        return {"soc": pct(live[4] / 10), "power_w": s32(live, 1), "model": (text(model[:15]) if model else None) or "SUN2000",
                "serial": text(model[15:25]) if model else None, "capacity_wh": u32(cap) if cap else None,
                "max_charge_w": u32(lim) or None, "max_discharge_w": u32(lim, 2) or None}

    async def _command(self, desired: Desired) -> None:
        w = self.client.write_multiple
        if desired.mode is Mode.AUTO:
            await w(47100, [FORCE_STOP])                                   # stop first, then tidy up
            await w(47249, words32(0))
            await w(47083, [0])
            return
        watts = self.watts(desired)
        charge = desired.mode in (Mode.CHARGE, Mode.HOLD)
        await w(47247 if charge else 47249, words32(watts))
        await w(47083, [PERIOD_MIN])
        await w(47246, [0])                                                # by time
        await w(47100, [FORCE_CHARGE if charge else FORCE_DISCHARGE])
