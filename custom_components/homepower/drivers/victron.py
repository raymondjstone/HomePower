"""Victron GX with ESS: readings and control over the GX device's Modbus TCP (#463).

Switch Modbus TCP on in the GX (Settings > Services > Modbus TCP). Port 502. Two unit ids: the system (100) and the
Multi / Quattro (VE.Bus: 227 on most GX devices; Settings > Services > Modbus TCP > Available services lists it).

  System (unit 100): 843 battery SOC (%), 842 battery power (i16, W, + charging), 820-822 grid L1-L3 (i16, W, + import),
  817-819 AC consumption L1-L3 (W, the whole house: the loads on the Multi's input and on its output), 808-810 PV on the AC
  output L1-L3 (W), 811-813 PV on the grid side L1-L3 (W), 850 DC (MPPT) PV power (W)
  Settings (unit 100): 2902 ESS mode (1 with phase compensation, 2 without, 3 external control)
  VE.Bus: 37 / 40 / 41 ESS power setpoint L1 / L2 / L3 (i16, W: + taken in on AC-in, - fed back), 38 disable charge,
  39 disable feed-in, 23-25 AC output power L1-L3 (i16, 10 W: what its output gives, - when solar there gives more)

Control uses ESS external control (mode 3): HomePower sets the Multi's AC-in power so that the battery charges or discharges
as asked: setpoint = wanted battery power (+ charging) + what its AC output gives (23-25) - the MPPTs. What is wired on the
grid side of the Multi, loads or solar, never goes through it and is not in the sum (#753). It is worked out again every few seconds while HomePower may write (not while paused), and the Multi drops a setpoint it is not sent again within a minute or so, which is
also the safety net if Home Assistant stops. Auto puts back the ESS mode the system had (kept across a restart).

Needs the ESS assistant on the Multi. The registers are from Victron's published Modbus TCP register list (CCGX-Modbus-TCP)
and its ESS mode 2 and 3 document. Not verified on hardware by HomePower: run Test control first.
"""
from __future__ import annotations
from typing import Any

from ..core.models import Actual, Desired, Mode
from .modbus import ModbusTcpClient
from .vendor_modbus import VendorModbusDriver, pct, s16

ESS_MODE = 2902
EXTERNAL = 3
SETPOINTS = (37, 40, 41)


class VictronDriver(VendorModbusDriver):
    UNIT = 100
    REFRESH_S = 9.0
    RESERVE = (2901, 10, 0, 100, 5)     # ESS "Minimum SOC (unless grid fails)"
    RESERVE_MANY = False
    PROBE_HINT = "Is Modbus TCP switched on in the GX device (Settings > Services > Modbus TCP), and is the unit id 100?"
    QUOTA_NAMES = {
        "soc": ("Battery state of charge", "%", "live"), "battery_power": ("Battery power (+ charging)", "W", "live"),
        "grid": ("Grid (+ import)", "W", "live"), "consumption": ("AC consumption", "W", "live"),
        "pv_ac": ("PV on AC output", "W", "live"), "pv_grid": ("PV on AC input", "W", "live"),
        "pv_dc": ("PV DC-coupled", "W", "live"), "ess_mode": ("ESS mode", "", "live"),
        "setpoint": ("ESS power setpoint (AC-in, total)", "W", "live")}

    def __init__(self, config: Any, client: ModbusTcpClient | None = None, vebus: ModbusTcpClient | None = None,
                 **kw: Any) -> None:
        super().__init__(config, client, **kw)
        c = self.conn
        self.vebus = vebus or ModbusTcpClient(c["host"], int(c.get("port") or self.PORT), int(c.get("vebus_unit") or 227))
        self.phases = 3 if str(c.get("phases")) == "3" else 1
        self._setpoint: int | None = None

    async def close(self) -> None:
        await self.vebus.close()
        await super().close()

    async def _system(self) -> dict[str, Any]:
        r = await self.holding(808, 3)                   # PV on the AC output L1-L3
        c = await self.holding(817, 6)                   # consumption L1-L3, grid L1-L3
        b = await self.holding(842, 2)                   # battery power, SOC
        dc = await self.optional(self.holding, 850, 1)
        pg = await self.optional(self.holding, 811, 3)   # PV on the grid side L1-L3
        return {"pv_ac": sum(r), "pv_grid": sum(pg) if pg else 0, "consumption": sum(c[:3]), "grid": sum(s16(v) for v in c[3:6]),
                "battery_power": s16(b[0]), "soc": pct(float(b[1])), "pv_dc": dc[0] if dc else 0}

    async def _read(self) -> Actual:
        q = await self._system()
        ess = (await self.holding(ESS_MODE, 1))[0]
        q["ess_mode"] = ess
        if self._setpoint is not None:
            q["setpoint"] = self._setpoint
        held = self._held
        mode: Mode | None
        set_w: int | None
        if ess != EXTERNAL:
            mode, set_w = Mode.AUTO, None
        elif held is None:
            # external control left over: HomePower's own (it saved the ESS mode: a restart while held) reads as Hold, so it
            # is handed back; another tool's is unknown
            mode, set_w = (Mode.HOLD, 0) if self.orig else (None, None)
        else:
            mode, set_w = held.mode, (0 if held.mode is Mode.HOLD else self.watts(held))
        self.last_quota = q
        return Actual(online=True, soc=q["soc"], power_w=float(q["battery_power"]), grid_w=float(q["grid"]),
                      # (PV inverters on the AC side do not charge the battery directly: another inverter's solar, #996)
                      pv_w=float(q["pv_dc"]), pv_ext_w=float(q["pv_ac"] + q["pv_grid"]), load_w=float(q["consumption"]), mode=mode, set_power_w=set_w)

    async def _probe(self) -> dict[str, Any]:
        q = await self._system()
        await self.holding(ESS_MODE, 1)
        return {"soc": q["soc"], "power_w": q["battery_power"], "grid_w": q["grid"], "pv_w": q["pv_ac"] + q["pv_grid"] + q["pv_dc"],
                "load_w": q["consumption"], "model": "Victron ESS (GX)"}

    async def _command(self, desired: Desired) -> None:
        if desired.mode is Mode.AUTO:
            prev = (self.orig or {}).get("ess_mode")
            for reg in SETPOINTS[:self.phases]:
                await self.vebus.write_register(reg, 0)
            if isinstance(prev, int) and prev != EXTERNAL:
                await self.client.write_register(ESS_MODE, prev)
            elif (await self.holding(ESS_MODE, 1))[0] == EXTERNAL:
                await self.client.write_register(ESS_MODE, 1)           # external control, its own mode unknown
            # (otherwise the ESS mode is the user's own, never changed by HomePower: it is left as it is)
            self._setpoint = None
            self.remember(None)
            return
        ess = (await self.holding(ESS_MODE, 1))[0]
        if ess not in (EXTERNAL, (self.orig or {}).get("ess_mode")):              # (the last one chosen in its app, #1195)
            self.remember({"ess_mode": ess})
        q = await self._system()
        battery = self.watts(desired) * (1 if desired.mode is Mode.CHARGE else -1)
        out = await self.optional(self.vebus.read_holding, 23, 3)
        # (a Multi that does not say what its output gives: every load taken as being on it)
        through = sum(s16(v) for v in out[:self.phases]) * 10 if out else q["consumption"] - q["pv_ac"]
        total = int(battery + through - q["pv_dc"])
        each = int(total / self.phases)
        for reg in SETPOINTS[:self.phases]:
            await self.vebus.write_register(reg, each & 0xFFFF)
        if ess != EXTERNAL:
            await self.client.write_register(ESS_MODE, EXTERNAL)
        self._setpoint = each * self.phases
