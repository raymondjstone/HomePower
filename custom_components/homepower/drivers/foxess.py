"""FoxESS hybrid inverters over the inverter's own LAN Modbus TCP (#459).

Port 502, unit id 247 (FoxESS's default on the LAN port). The register map differs by model family (the "model" setting):

  family   models                         SOC     battery power (+ discharging)   remote-control active power
  h1       H1 G1 / G2, AC1, KH (LAN)      31024   31022 (i16, W)                  44002 (i16, W)
  h3       H3 (not the Kuara H3)          31038   31036 (i16, W)                  44002-03 (i32, W)

  Both: between those two the battery's temperature (31023 / 31037, i16, 0.1 degC, #991), 44000 remote enable (1 on, 0 off), 44001 its timeout (s: the inverter goes back to its own work mode when it runs
  out). The active power is the inverter's AC side: + gives power out, - takes it in (charging).

The inverter's own solar (W, #997): 31002 and 31005 (i16, strings 1 and 2), or on the H1 G2 and newer KH 39279 on (i32, high
word first; up to four strings; the G2 leaves the high word of a small negative number at 0, so the low word alone is read).
An older KH's strings 3 and 4 are not read.

Remote control is written timeout and power first, enable last; HomePower asks for a 5-minute timeout and sends it again every
minute while it holds the battery, so if Home Assistant stops the inverter is back on its own within minutes. Auto switches
remote control off. The power being the AC side's, the solar is put on top of what the battery is asked for, and worked out again
every few seconds while there is sun (vendor_modbus.ac_side, #1001). On Hold the solar covers the house first (its use: 31016, or
31029-31 per phase on the H3, i16, W) and only the surplus charges the battery.

The remote-control registers and the per-model addresses are from the foxess_modbus integration (nathanmarlor, read for the
protocol only, no code taken). The H3-Pro and H3 Smart use another map and are not covered yet: add them through the
foxess_modbus integration's entities (Add battery > Anything else). Not verified on hardware by HomePower: run Test control
first.
"""
from __future__ import annotations
from typing import Any

from ..core.models import Actual, Desired, Mode
from .vendor_modbus import SUN_REFRESH_S, SUN_W, VendorModbusDriver, ac_side, pct, s16, s32, words32

FAMILIES = {"h1": "H1 / AC1 / KH", "h3": "H3"}
ENABLE, TIMEOUT, POWER = 44000, 44001, 44002
TIMEOUT_S = 300


class FoxEssDriver(VendorModbusDriver):
    UNIT = 247
    REFRESH_S = 60.0
    RESERVE = (41011, 1, 10, 100, 1)    # "Min SoC (On Grid)": what is kept for a power cut
    PROBE_HINT = ("Is this the inverter's LAN address (Modbus TCP, port 502, unit id 247), and is the right model family "
                  "chosen? Remote control needs current inverter firmware.")
    QUOTA_NAMES = {
        "soc": ("Battery SoC", "%", "live"), "battery_power": ("Battery discharge (+) / charge (-) power", "W", "live"),
        "temp": ("Battery temp", "°C", "live"), "pv": ("PV power", "W", "live"),
        "remote_enable": ("Remote control", "", "live"), "remote_timeout": ("Remote control timeout", "s", "live"),
        "remote_power": ("Remote control active power (+ out)", "W", "live")}

    @property
    def family(self) -> str:
        f = str(self.conn.get("model") or "h1")
        return f if f in FAMILIES else "h1"

    async def _flow(self) -> tuple[float | None, int, float]:
        base = 31022 if self.family == "h1" else 31036
        r = await self.holding(base, 3)                    # battery power, its temperature, SOC
        return pct(float(r[2])), s16(r[0]), s16(r[1]) / 10

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._sent: tuple[int, Mode, int] | None = None     # the AC power last sent, and what it was for

    async def _house(self) -> float | None:
        r = await (self.optional(self.holding, 31029, 3) if self.family == "h3" else self.optional(self.holding, 31016, 1))
        return None if r is None else float(sum(s16(v) for v in r))

    async def _solar(self) -> float | None:
        if self.family == "h1" and (r := await self.optional(self.holding, 39279, 4)) is not None:
            r = r + (await self.optional(self.holding, 39283, 4) or [])
            return float(sum(max(0, s16(v)) for v in r[1::2]))
        r = await self.optional(self.holding, 31002, 4)
        return None if r is None else float(max(0, s16(r[0])) + max(0, s16(r[3])))

    async def _read(self) -> Actual:
        soc, bat, temp = await self._flow()
        pv = await self._solar()
        rc = await self.optional(self.holding, ENABLE, 4 if self.family == "h3" else 3)
        q: dict[str, Any] = {"soc": soc, "battery_power": bat, "temp": temp, "pv": pv}
        mode: Mode | None = None
        set_w: int | None = None
        if rc is not None:
            ap = s16(rc[2]) if self.family == "h1" else s32(rc, 2)
            q.update(remote_enable="on" if rc[0] == 1 else "off", remote_timeout=rc[1], remote_power=ap)
            if rc[0] != 1:
                mode = Mode.AUTO
            elif self._sent is not None and ap == self._sent[0]:
                mode, set_w = self._sent[1:]
            else:
                mode, set_w = (Mode.HOLD, 0) if ap == 0 else ((Mode.DISCHARGE if ap > 0 else Mode.CHARGE), abs(ap))
        self.last_quota = q
        return Actual(online=True, soc=soc, power_w=-float(bat), pv_w=pv, mode=mode, set_power_w=set_w, temp_c=temp)

    async def _probe(self) -> dict[str, Any]:
        soc, bat, _ = await self._flow()
        return {"soc": soc, "power_w": -bat, "pv_w": await self._solar(), "model": f"FoxESS {FAMILIES[self.family]}"}

    async def _command(self, desired: Desired) -> None:
        w = self.client.write_multiple
        if desired.mode is Mode.AUTO:
            await w(ENABLE, [0])
            self._sent = None
            return
        watts = self.watts(desired, 32000)
        soc, _bat, _temp = await self._flow()                # (the solar and the house's use as they are now)
        pv = await self._solar()
        house = await self._house() if desired.mode is Mode.HOLD else None
        ap = max(-32000, min(32000, ac_side(desired.mode, watts, pv, house, soc)))
        self.REFRESH_S = SUN_REFRESH_S if (pv or 0.0) >= SUN_W else type(self).REFRESH_S
        await w(TIMEOUT, [TIMEOUT_S])
        await w(POWER, [ap & 0xFFFF] if self.family == "h1" else words32(ap))
        await w(ENABLE, [1])
        self._sent = (ap, desired.mode, 0 if desired.mode is Mode.HOLD else watts)
