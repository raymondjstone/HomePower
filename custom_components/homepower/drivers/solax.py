"""SolaX hybrid inverters (X1 / X3 Hybrid Gen4 and later) over Modbus TCP: the inverter's LAN port or a Modbus-capable
Pocket WiFi / LAN dongle (#461).

Port 502, unit id 1. 32-bit values are sent low word first.

  Input: 0x1C battery SOC (%), 0x16 battery power (i16, W, + charging), 0x18 battery temperature (i16, degC), 0x0A / 0x0B
  PV1 / PV2 power (W), 0x46-47 feed-in power (i32, W, + exporting)
  Gen5 and Gen6 (told by the serial at holding 0x00, #990) can have more: PV3 at 0x124, a second battery's power at 0x129, its
  charge at 0x12D and temperature at 0x131, and both batteries' charge at 0x3C (protocol 100 and later, holding 0x82) or 0x12E.
  X3-Aelio (Gen5, serial 8021...): PV4, PV5 and PV6 at 0x2E to 0x30 (#1203). Gen6: PV4 at 0x2E, or before protocol 100 PV3 at 0x2C and PV4 at 0x30
  Remote control ("VPP" mode 1, power control; Gen4 and later): one FC16 write at 0x7C of mode (1), target set type (1 =
  set), active power (i32, W: + charging, - discharging, on the inverter's AC side), reactive power (i32, 0), duration (s),
  target SOC, target energy (u32), charge/discharge power (i32), timeout (s). Mode 0 (all zeros) ends it.

The command lasts DURATION_S and then the inverter goes back to its own work mode by itself: HomePower sends it again every
minute while it holds the battery, and every few seconds while there is sun: the active power is the AC side's, so the solar is
put on top of what the battery is asked for (vendor_modbus.ac_side, #1001). On Hold the solar covers the house first (known where
its grid meter reads something) and only the surplus charges the battery.
Gen2 / Gen3 inverters have no remote control: monitor them, or use Add battery > Anything else with the integration's work
mode.

The registers are from SolaX's Modbus document and the homeassistant-solax-modbus integration (wills106) that implements it
(read for the protocol only, no code taken). Not verified on hardware by HomePower: run Test control first.
"""
from __future__ import annotations
from typing import Any

from ..core.models import Actual, Desired, Mode
from .vendor_modbus import SUN_REFRESH_S, SUN_W, VendorModbusDriver, ac_side, pct, s16, s32, text, words32

RC = 0x7C
DURATION_S = 180
LO = "little"
TOP_W = 60000                                                 # the largest (X3-Aelio); the battery's own limits come first
GEN5 = ("H53", "H55", "H56", "H58", "H35", "P35", "H3B", "8021")      # X1-IES, X3-IES, X3-Ultra, X3-Aelio
AELIO = "8021"
GEN6 = ("10M", "10K")                                         # X1-VAST, X3-Hybrid-G4 Pro


class SolaxDriver(VendorModbusDriver):
    REFRESH_S = 60.0
    PROBE_HINT = "Is this the inverter's LAN address (or a Modbus-capable dongle's), with Modbus TCP on port 502?"
    QUOTA_NAMES = {
        "soc": ("Battery capacity", "%", "live"), "battery_power": ("Battery power charge", "W", "live"),
        "temp": ("Battery temperature", "°C", "live"), "pv1": ("PV power 1", "W", "live"), "pv2": ("PV power 2", "W", "live"),
        "pv3": ("PV power 3", "W", "live"), "pv4": ("PV power 4", "W", "live"),
        "pv5": ("PV power 5", "W", "live"), "pv6": ("PV power 6", "W", "live"),
        "soc_1": ("Battery 1 capacity", "%", "live"), "soc_2": ("Battery 2 capacity", "%", "live"),
        "battery_2_power": ("Battery 2 power charge", "W", "live"), "temp_2": ("Battery 2 temperature", "°C", "live"),
        "feedin": ("Measured power (+ export)", "W", "live")}

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._sent: tuple[Mode, int] | None = None     # remote control does not read back: what HomePower last sent
        self._gen: int | None = None                    # 5 or 6; 0: an earlier one (None: not asked yet)
        self._protocol = 0
        self._aelio = False
        self._metered = False                           # its grid meter has read something: there is one

    async def _more(self, q: dict[str, Any]) -> None:
        """The solar inputs after the second and the second battery, which only Gen5 and Gen6 have, added to the readings."""
        if self._gen is None:
            sn = await self.optional(self.holding, 0x00, 7)
            if sn is None:
                return                                       # (not answered: asked again at the next read)
            name = text(sn) or ""
            gen = 5 if name.startswith(GEN5) else 6 if name.startswith(GEN6) else 0
            self._aelio = name.startswith(AELIO)
            if gen:
                ver, sure = await self.once(self.holding, 0x82, 1)
                if not sure:
                    return
                self._protocol = ver[0] if ver else 0
            self._gen = gen
        if not self._gen or (x := await self.optional(self.inputs, 0x124, 14)) is None:        # 0x124 ... 0x131
            return
        q["pv3"], new = x[0], self._protocol >= 100
        if self._gen == 6 and (pv := await self.optional(self.inputs, 0x2C, 5)) is not None:
            q["pv3"], q["pv4"] = (x[0], pv[2]) if new else (pv[0], pv[4])
        if self._aelio and (pv := await self.optional(self.inputs, 0x2E, 3)) is not None:
            q.update(pv4=pv[0], pv5=pv[1], pv6=pv[2])
        if not 0 < x[9] <= 100:
            return                                                                             # no second battery
        both = await self.optional(self.inputs, 0x3C, 1) if new else [x[10]]
        q.update(soc_1=q["soc"], soc_2=float(x[9]), battery_2_power=s16(x[5]), temp_2=s16(x[13]))
        known = [v for v in (q["soc"], q["soc_2"]) if v]                                       # (0: it is not there)
        q["soc"] = pct(float(both[0])) if both and 0 < both[0] <= 100 else min(known)

    async def _read(self) -> Actual:
        r = await self.inputs(0x0A, 2)
        b = await self.inputs(0x16, 7)                 # 0x16 battery power ... 0x1C SOC
        f = await self.inputs(0x46, 2)
        soc = pct(float(b[6]))
        q: dict[str, Any] = {"soc": soc, "battery_power": s16(b[0]), "temp": s16(b[2]), "pv1": r[0], "pv2": r[1],
                             "feedin": s32(f, 0, LO)}
        await self._more(q)
        self.last_quota = q
        mode, set_w = (self._sent if self._sent else (Mode.AUTO, None))
        return Actual(online=True, soc=q["soc"], power_w=float(q["battery_power"] + q.get("battery_2_power", 0)), grid_w=-q["feedin"],
                      pv_w=float(sum(q.get(f"pv{n}", 0) for n in range(1, 7))),
                      mode=mode, set_power_w=set_w, temp_c=float(min(q["temp"], q.get("temp_2", q["temp"]))))

    async def _probe(self) -> dict[str, Any]:
        self._gen = None                               # (asked again: another inverter may be there now)
        a = await self._read()
        return {"soc": a.soc, "power_w": a.power_w, "model": "SolaX Hybrid"}

    def _stop_at(self, desired: Desired) -> int:
        return desired.target_soc or 100

    async def _command(self, desired: Desired) -> None:
        if desired.mode is Mode.AUTO:
            await self.client.write_multiple(RC, [0] * 13)
            self._sent = None
            return
        w = self.watts(desired, TOP_W)
        now = await self._read()                       # (the solar and the house's use as they are now)
        self._metered = self._metered or bool(now.grid_w)
        house = (now.pv_w or 0.0) - (now.power_w or 0.0) + (now.grid_w or 0.0) if self._metered else None
        ap = -max(-TOP_W, min(TOP_W, ac_side(desired.mode, w, now.pv_w, house, now.soc)))
        self.REFRESH_S = SUN_REFRESH_S if (now.pv_w or 0.0) >= SUN_W else type(self).REFRESH_S
        block = [1, 1, *words32(ap, LO), *words32(0, LO), DURATION_S, self._stop_at(desired), *words32(0, LO),
                 *words32(0, LO), 0]
        await self.client.write_multiple(RC, block)
        self._sent = (desired.mode, 0 if desired.mode is Mode.HOLD else w)
