"""Marstek Venus over Modbus TCP (#455): natively over Ethernet on the Venus E v3, A and D; the Venus E v1/v2 (and C)
through an RS485-to-TCP bridge (an Elfin-EW11, or a LilyGo board running ESPHome's Modbus bridge).

Port 502, unit id 1. The register map differs by version (the "model" connection setting):

  version   SOC                  battery power (+ charging)   AC power (+ giving power out)
  e_v12     32104 (%)            32102-03 (i32, W)            32202-03 (i32, W)
  e_v3      34002 (0.1 %)        30001 (i16, W)               30006 (i16, W)     (the E Max too, by a scan of one: marstek_venus_modbus #315)
  a, d      32104 (%)            30001 (i16, W)               30006 (i16, W)

  All: 33000 / 33002 lifetime charged / discharged (32-bit, 0.01 kWh), 35000 internal temperature (its electronics, 0.1 degC), 35010 / 35011
  hottest / coldest cell (0.1 degC; whole degrees on e_v12), 31000 device name (text, 10), 32105 rated energy (Wh)
  Control: 42000 RS485 control (0x55AA on, 0x55BB off: a command word, a plain 0/1 is refused), 42010 force mode (0 none,
  1 charge, 2 discharge), 42020 / 42021 charge / discharge power (W). Powers first, the force mode last.

Auto switches RS485 control off, so the battery goes back to the mode chosen in the Marstek app. An E v3 does not always take
that (it reads on again some seconds later, marstek_venus_modbus #294), and would stand still; writing the work mode (43000: 0
manual, 1 self-consumption, 2 trade / AI) always ends the control. So when it is told again, the mode it reads is written back
too (#1211): not at once, as it may read AI Optimization as self-consumption. Hold keeps RS485 control
with no force mode (the battery stands still).

The maps are from the ViperRNMC/marstek_venus_modbus and Omnibattery integrations (read for the protocol only, no code
taken); where they differ (the E v3's SOC register) ViperRNMC's is used. Not verified on hardware by HomePower: run Test
control first.
"""
from __future__ import annotations
import time
from typing import Any

from ..core.models import Actual, Desired, Mode
from .vendor_modbus import VendorModbusDriver, coldest, pct, s16, s32, text, u32

RS485_ON, RS485_OFF = 0x55AA, 0x55BB
FORCE_NONE, FORCE_CHARGE, FORCE_DISCHARGE = 0, 1, 2
WORK_MODES = (0, 1, 2)
CLUNG_S, LET_GO_TRIES = 600.0, 3             # still under control this soon after being let go: told again, this often at most
TOP_W = 2500
VERSIONS = {"e_v12": "Venus E v1/v2 (and C)", "e_v3": "Venus E v3", "a": "Venus A", "d": "Venus D"}


class MarstekDriver(VendorModbusDriver):
    PROBE_HINT = ("Is this the battery's address (Venus E v3, A and D: its own Ethernet port; Venus E v1/v2: the RS485-to-TCP "
                  "bridge's), and is the right model chosen? The register map differs by version.")
    QUOTA_NAMES = {
        "soc": ("Battery SOC", "%", "live"), "battery_power": ("Battery power (+ charging)", "W", "live"),
        "ac_power": ("AC power (+ out)", "W", "live"), "internal_temp": ("Internal temperature", "°C", "live"),
        "max_cell_temp": ("Max cell temperature", "°C", "live"), "min_cell_temp": ("Min cell temperature", "°C", "live"),
        "charged": ("Total charging energy", "kWh", "live"), "discharged": ("Total discharging energy", "kWh", "live"),
        "rs485_control": ("RS485 control mode", "", "live"), "force_mode": ("Forcible charge/discharge", "", "live"),
        "set_charge": ("Forcible charge power", "W", "live"), "set_discharge": ("Forcible discharge power", "W", "live")}

    _let_go = 0                           # so many times in a row told to go back to its own mode

    def clung(self) -> bool:
        """Told to go back to its own mode a moment ago, and under control again (standing still) by its last reading?"""
        return (0 < self._let_go < LET_GO_TRIES and time.monotonic() - self._sent_at < CLUNG_S
                and self.last_quota.get("rs485_control") == "on" and self.last_quota.get("force_mode") == "none")

    @property
    def version(self) -> str:
        v = str(self.conn.get("model") or "e_v3")
        return v if v in VERSIONS else "e_v3"

    async def _flow(self) -> tuple[float | None, int, int]:
        """(SOC, battery power + charging, AC power + out) for this version."""
        v = self.version
        if v == "e_v12":
            soc = pct(float((await self.holding(32104, 1))[0]))
            return soc, s32(await self.holding(32102, 2)), s32(await self.holding(32202, 2))
        soc = pct((await self.holding(34002, 1))[0] / 10) if v == "e_v3" else pct(float((await self.holding(32104, 1))[0]))
        return soc, s16((await self.holding(30001, 1))[0]), s16((await self.holding(30006, 1))[0])

    async def _read(self) -> Actual:
        soc, bat, ac = await self._flow()
        energy = await self.holding(33000, 4)
        temp = await self.optional(self.holding, 35000, 1)
        cells = await self.optional(self.holding, 35010, 2)
        rs = (await self.holding(42000, 1))[0]
        force = (await self.holding(42010, 1))[0]
        powers = await self.holding(42020, 2)
        q: dict[str, Any] = {"soc": soc, "battery_power": bat, "ac_power": ac, "charged": u32(energy) / 100,
                             "discharged": u32(energy, 2) / 100, "rs485_control": "on" if rs == RS485_ON else "off",
                             "force_mode": {0: "none", 1: "charge", 2: "discharge"}.get(force, force),
                             "set_charge": powers[0], "set_discharge": powers[1]}
        if temp is not None:
            q["internal_temp"] = s16(temp[0]) / 10
        if cells is not None and any(cells):
            scale = 1 if self.version == "e_v12" else 10
            q["max_cell_temp"], q["min_cell_temp"] = s16(cells[0]) / scale, s16(cells[1]) / scale
        if rs != RS485_ON:
            mode, set_w = Mode.AUTO, None
        elif force == FORCE_CHARGE and powers[0]:
            mode, set_w = Mode.CHARGE, powers[0]
        elif force == FORCE_DISCHARGE and powers[1]:
            mode, set_w = Mode.DISCHARGE, powers[1]
        else:
            mode, set_w = Mode.HOLD, 0
        self.last_quota = q
        return Actual(online=True, soc=soc, power_w=bat, ac_w=ac, mode=mode, set_power_w=set_w, inner_temp_c=q.get("internal_temp"),
                      temp_c=coldest(q.get("min_cell_temp"), q.get("max_cell_temp", q.get("internal_temp"))),
                      own_kwh=(q["charged"], q["discharged"]))

    async def _probe(self) -> dict[str, Any]:
        soc, bat, ac = await self._flow()
        name = await self.optional(self.holding, 31000, 10)
        energy = await self.optional(self.holding, 32105, 1)
        return {"soc": soc, "power_w": bat, "ac_w": ac, "model": f"Marstek {VERSIONS[self.version]}",
                "serial": text(name) if name else None, "capacity_wh": energy[0] if energy else None,
                "max_charge_w": TOP_W, "max_discharge_w": TOP_W}

    async def _command(self, desired: Desired) -> None:
        w = self.client.write_register
        if desired.mode is Mode.AUTO:
            await w(42010, FORCE_NONE)
            await w(42000, RS485_OFF)                                     # back to the mode chosen in the Marstek app
            self._let_go += 1
            own = await self.optional(self.holding, 43000, 1) if self._let_go > 1 else None
            if own and own[0] in WORK_MODES:
                await w(43000, own[0])                                    # it did not let go when told so before
            return
        self._let_go = 0
        watts = self.watts(desired, TOP_W)
        await w(42000, RS485_ON)
        await w(42021, watts if desired.mode is Mode.DISCHARGE else 0)
        await w(42020, watts if desired.mode is Mode.CHARGE else 0)
        await w(42010, FORCE_CHARGE if desired.mode is Mode.CHARGE else FORCE_DISCHARGE if desired.mode is Mode.DISCHARGE else FORCE_NONE)
