"""SolarEdge StorEdge / Home Battery behind a SolarEdge inverter, over the inverter's Modbus TCP (#464).

Switch Modbus TCP on in SetApp (Commissioning > Site communication > Modbus TCP, port 1502 by default on newer inverters, 502
on older ones). Unit id 1. 32-bit values (floats and counters) are sent low word first.

  Storage control: 57348 control mode (0 disabled, 1 maximise self-consumption, 2 time of use, 3 backup only, 4 remote
  control), 57349 AC charge policy (0 none, 1 always allowed, 2 fixed energy limit, 3 percent of production), 57354
  remote-control default mode, 57355-56 remote-control command timeout (s), 57357 remote-control command mode (0 off,
  1 charge from excess solar only, 2 charge from solar first, 3 charge from solar and grid, 4 maximise export, 5 discharge
  to match load, 7 maximise self-consumption), 57358-59 charge limit (float, W), 57360-61 discharge limit (float, W)
  Battery 1: 57616 model (text), 57648 serial (text), 57666 rated energy (float, Wh), 57668 / 57670 max charge / discharge
  power (float, W), 57708 average temperature (float, degC), 57716 battery power (float, W, + charging), 57718 / 57722
  lifetime discharged / charged (u64, Wh), 57730 SOH (float, %), 57732 state of energy (float, %)
  Battery 2 and 3: the same 256 and 768 registers on. Storage control steers them all together, so they are read as one
  battery: powers, energies and capacities added up, the charge level by capacity (#755)

The inverter's own solar (#997): its DC power (40100 with the power of ten in 40101: solar and battery together) with the
battery's part taken out.

Control is remote control (4): Hold = charge from excess solar only (it does not discharge), Charge = charge from solar and
grid at a charge limit (AC charging allowed), Discharge = maximise export at a discharge limit. A command runs for its timeout
and then the inverter falls back to the default mode (set to maximise self-consumption), so HomePower asks for an hour and
sends it again every half hour while it holds the battery. These are settings, so a value is written only when it changes.
Auto puts back the control mode, AC charge policy, default mode and timeout the inverter had (kept across a restart).

The registers are from SolarEdge's "Power Control" and storage Modbus notes as the solaredge-modbus-multi integration
defines them (read for the protocol only, no code taken). Not verified on hardware by HomePower: run Test control first.
"""
from __future__ import annotations
from typing import Any

import struct

from ..core.models import Actual, Desired, Mode
from ..core.reserve import Reserve, percent
from .vendor_modbus import VendorModbusDriver, pct, s16, text, u32, words32

CONTROL, POLICY, DEFAULT, TIMEOUT, COMMAND, CHARGE_LIMIT, DISCHARGE_LIMIT = 57348, 57349, 57354, 57355, 57357, 57358, 57360
RESERVED = 57352                # backup reserve (float32, %)
REMOTE = 4
CMD_EXCESS_PV, CMD_PV_AND_AC, CMD_EXPORT, CMD_SELF = 1, 3, 4, 7
TIMEOUT_S = 3600
LO = "little"
MORE = (256, 768)               # where battery 2 and 3 are, from battery 1


def f32(regs: list[int], i: int = 0) -> float | None:
    v = struct.unpack(">f", struct.pack(">I", u32(regs, i, LO)))[0]
    return round(v, 3) if v == v and abs(v) < 1e9 else None          # NaN: "not implemented"


def to_f32(value: float) -> list[int]:
    return words32(struct.unpack(">I", struct.pack(">f", float(value)))[0], LO)


def u64(regs: list[int], i: int = 0) -> int:
    return u32(regs, i, LO) | (u32(regs, i + 2, LO) << 32)


class SolarEdgeDriver(VendorModbusDriver):
    PORT = 1502
    REFRESH_S = 1800.0
    PROBE_HINT = ("Is Modbus TCP switched on in SetApp (Commissioning > Site communication > Modbus TCP), and is the port "
                  "right (1502 on newer inverters, 502 on older ones)? A battery must be connected to the inverter.")
    QUOTA_NAMES = {
        "soe": ("Battery state of energy", "%", "live"), "soh": ("Battery state of health", "%", "live"),
        "battery_power": ("Battery DC power (+ charging)", "W", "live"), "temp": ("Battery average temperature", "°C", "live"),
        "pv": ("Solar power (DC power less the battery's)", "W", "live"),
        "charged": ("Battery imported energy", "kWh", "live"), "discharged": ("Battery exported energy", "kWh", "live"),
        "control_mode": ("Storage control mode", "", "live"), "ac_policy": ("AC charge policy", "", "live"),
        "command_mode": ("Storage command mode", "", "live"), "charge_limit": ("Storage charge limit", "W", "live"),
        "discharge_limit": ("Storage discharge limit", "W", "live")}

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._units: dict[int, float] | None = None      # each battery there is: its offset -> its rated energy (Wh)

    async def _found(self) -> dict[int, float]:
        """The batteries connected, looked for once: the first always, another when it gives a rated energy."""
        if self._units is None:
            units, all_sure = {}, True
            for off in (0, *MORE):
                r, sure = await self.once(self.holding, 57666 + off, 2)
                all_sure = all_sure and sure
                wh = f32(r) if r else None
                if off == 0 or (wh is not None and wh > 0):
                    units[off] = wh or 0.0
            if not all_sure:
                return units                     # (it was busy: looked for again at the next read)
            self._units = units
        return self._units

    async def _batteries(self) -> dict[str, Any]:
        """The batteries' readings as one battery's."""
        units = await self._found()
        got = {0: await self.holding(57708, 26)}                                 # 57708 temp ... 57732-33 SOE
        for off in list(units)[1:]:
            if (r := await self.optional(self.holding, 57708 + off, 26)) is not None:
                got[off] = r

        def each(i: int) -> list[float]:
            return [v for b in got.values() if (v := f32(b, i)) is not None]
        levels = [(pct(f32(b, 24)), units[off]) for off, b in got.items()]
        size = sum(wh for _, wh in levels)
        soe = levels[0][0]
        if len(levels) > 1:
            known = [(lv, wh if size else 1.0) for lv, wh in levels if lv is not None and (wh or not size)]
            soe = round(sum(lv * wh for lv, wh in known) / sum(wh for _, wh in known), 1) if known else None
        power, soh, temp = each(8), [v for v in each(22) if v > 0], each(0)
        return {"soe": soe, "soh": min(soh) if soh else None, "battery_power": sum(power) if power else None,
                "temp": min(temp) if temp else None, "discharged": sum(u64(b, 10) for b in got.values()) / 1000,
                "charged": sum(u64(b, 14) for b in got.values()) / 1000, "all": self._units is not None and len(got) == len(units) and all(u64(b, 10) or u64(b, 14) for b in got.values())}   # (some never count, #985)

    async def _solar(self, battery_w: float | None) -> float | None:
        r = await self.optional(self.holding, 40100, 2)
        if r is None or r[0] == 0x8000 or not -6 <= s16(r[1]) <= 6 or battery_w is None:
            return None                                                         # (0x8000: SunSpec's "no value")
        return round(max(0.0, s16(r[0]) * 10.0 ** s16(r[1]) + battery_w), 1)

    async def _read(self) -> Actual:
        b = await self._batteries()
        b["pv"] = await self._solar(b["battery_power"])
        complete = b.pop("all")
        s = await self.holding(CONTROL, 14)              # 57348 ... 57361
        soe, soh = b["soe"], b["soh"]
        q: dict[str, Any] = {**b, "control_mode": s[0],
                             "ac_policy": s[1], "command_mode": s[9], "charge_limit": f32(s, 10), "discharge_limit": f32(s, 12)}
        mode: Mode = Mode.AUTO
        set_w: int | None = None
        if s[0] == REMOTE:
            if s[9] == CMD_EXCESS_PV:
                mode, set_w = Mode.HOLD, 0
            elif s[9] == CMD_PV_AND_AC:
                mode, set_w = Mode.CHARGE, int(q["charge_limit"] or 0)
            elif s[9] == CMD_EXPORT:
                mode, set_w = Mode.DISCHARGE, int(q["discharge_limit"] or 0)
        self.last_quota = q
        return Actual(online=True, soc=soe, power_w=q["battery_power"], pv_w=q["pv"], mode=mode, set_power_w=set_w, temp_c=q["temp"],
                      soh=soh if soh is not None and 0 < soh <= 100 else None, own_kwh=(q["charged"], q["discharged"]) if complete else None)

    async def _probe(self) -> dict[str, Any]:
        self._units = None                                             # (looked for again: one may have been added)
        b = await self._batteries()
        info = await self.optional(self.holding, 57616, 56)          # model, version, serial, address, rated energy, limits
        out: dict[str, Any] = {"soc": b["soe"], "power_w": b["battery_power"], "pv_w": await self._solar(b["battery_power"]),
                               "model": "SolarEdge battery"}
        if info:
            rated, mc, md = f32(info, 50) or 0.0, f32(info, 52) or 0.0, f32(info, 54) or 0.0
            for off, wh in list((await self._found()).items())[1:]:
                more = await self.optional(self.holding, 57668 + off, 4)
                rated += wh
                mc += (f32(more, 0) or 0.0) if more else 0.0
                md += (f32(more, 2) or 0.0) if more else 0.0
            out.update(model=text(info[:16]) or "SolarEdge battery", serial=text(info[32:48]),
                       capacity_wh=int(rated) if rated else None, max_charge_w=int(mc) if mc else None,
                       max_discharge_w=int(md) if md else None)
        return out

    async def reserve(self) -> Reserve | None:
        got = await self.optional(self.holding, RESERVED, 2)
        level = percent(f32(got)) if got else None
        return None if level is None else Reserve(level)

    async def set_reserve(self, level: int, on: bool | None = None) -> None:
        await self.client.write_multiple(RESERVED, to_f32(level))
        self._kept_at = float("-inf")

    async def _set(self, cur: list[int], addr: int, values: list[int]) -> None:
        """Write a setting only when it differs from what the inverter holds (they are kept in its memory)."""
        i = addr - CONTROL
        if cur[i:i + len(values)] != values:
            await self.client.write_multiple(addr, values)

    async def _command(self, desired: Desired) -> None:
        cur = await self.holding(CONTROL, 14)
        if desired.mode is Mode.AUTO:
            o = self.orig or {}
            if cur[0] == REMOTE:                                     # only ever undo remote control (HomePower's)
                for addr, key in ((POLICY, "policy"), (DEFAULT, "default")):
                    if isinstance(o.get(key), int):
                        await self._set(cur, addr, [o[key]])
                if isinstance(o.get("timeout"), int):
                    await self._set(cur, TIMEOUT, words32(o["timeout"], LO))
                back = o.get("control")
                await self._set(cur, CONTROL, [back if isinstance(back, int) and back != REMOTE else 1])
            self.remember(None)
            return
        if self.orig is None and cur[0] != REMOTE:
            self.remember({"control": cur[0], "policy": cur[1], "default": cur[6], "timeout": u32(cur, 7, LO)})
        elif self.orig and cur[0] not in (REMOTE, self.orig.get("control")):
            self.remember({**self.orig, "control": cur[0]})         # (chosen in its app meanwhile: that one goes back, #1195)
        await self._set(cur, CONTROL, [REMOTE])                     # first: the remote-control registers apply only in it
        w = self.watts(desired)
        if desired.mode is Mode.CHARGE:
            await self._set(cur, POLICY, [1])                       # AC charging allowed while HomePower charges it
            await self._set(cur, CHARGE_LIMIT, to_f32(w))
        elif desired.mode is Mode.DISCHARGE:
            await self._set(cur, DISCHARGE_LIMIT, to_f32(w))
        await self._set(cur, DEFAULT, [CMD_SELF])
        await self.client.write_multiple(TIMEOUT, words32(TIMEOUT_S, LO))     # (always: it restarts the command's clock)
        await self._set(cur, COMMAND, [{Mode.HOLD: CMD_EXCESS_PV, Mode.CHARGE: CMD_PV_AND_AC}.get(desired.mode, CMD_EXPORT)])
