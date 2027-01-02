"""Sunsynk hybrid inverters (and the Deye hybrids they are built on) over Modbus TCP, through a gateway on the inverter's
RS485 port (an Elfin-EW11, mbusd, a USR-TCP232...) (#468).

Port 502 on most gateways, unit id 1. Holding registers (FC03); writes FC16. The single-phase and the three-phase
(low-voltage) hybrids use different maps; register 0 says which (the "model" setting can force one). High-voltage
three-phase models use a third map and are refused.

  single-phase  three-phase
  184           588           battery SOC (%)
  190           590           battery power (i16, W, + discharging)
  183           587           battery voltage (0.01 V)
  182           586           battery temperature (0.1 degC, + 100 offset)
  -             589, 593, 595 a second battery's SOC (%), voltage (0.01 V: 0 where there is none) and power (larger models, #1190)
  169           625           power at the inverter's grid port (i16, W, + import)
  172           619           power at the external clamp, at the house's supply (i16, W, + import): the grid figure where there is one (#999)
  178           653           load power (i16, W)
  175           -             the inverter's own power (i16, W, + to the loads): the load is this and the grid together. On 15 kW and more some
                              firmware gives grid and load in tens of watts, and this one in watts: that tells which (#1394)
  186-189       672-675       PV1 to PV4 power (W; the last two on larger models, #992)
  72-73, 74-75  516-17, 518-19 lifetime battery charge / discharge (low word first, 0.1 kWh)
  250-255       148-153       program 1-6 start time (HHMM)
  256-261       154-159       program 1-6 power (W: the most the battery gives in that slot)
  268-273       166-171       program 1-6 capacity (SOC % the slot keeps the battery at or above)
  274-279       172-177       program 1-6 flags: bit 0 charge from the grid, bit 1 from the generator, sell (0x40 / 0x20)
  244           142           load limit ("work mode": 0 selling first / allow export, 1 zero export to load, 2 to CT)
  248 bit 0     146 bit 0     use timer (the program slots apply); bits 1-7 each weekday, Monday first (single-phase too, #1191)
  232 bit 0     130           grid charge enabled
  230           128           grid charge current (A)
  16-17         -             rated power (low word first, 0.1 W)
  22-24         62-64         the inverter's clock (YY MM / DD hh / mm ss, a byte each; 22 on a three-phase one is its inputs and phases, #1189)
  210           108           the most the battery may be charged with (A): 185 on the smaller models, 240 and more on large ones (#1189)
  3-7                         serial (text)

There is no plain power setpoint: HomePower rewrites the program slot in force on the inverter's own clock (as the inverter's
schedule works), and only what has to change is written (these are settings in the inverter's memory):
  Hold      the slot's capacity = the charge level now, grid charging off for it: the battery does not discharge below where it is
  Charge    the slot's capacity = the target, grid charging on for it, the grid charge current for the power asked
  Discharge load limit "selling first", the slot's power = the power asked, its capacity = the reserve, selling on
  Auto      every register HomePower changed goes back as it was: saved before the first change, kept over a restart
When the time passes into another slot while HomePower holds the battery, the slot it had changed goes back to the user's own
and the new one is set.

One Modbus client at a time on RS485: the Sunsynk/Deye add-on or a Solarman integration must not write at the same time.
The registers are from kellerza/sunsynk (MIT) and Deye's Modbus document. Not verified on hardware by HomePower: run Test
control first, and check the program slots in the inverter's menu.
"""
from __future__ import annotations
from typing import Any

import math
import time

from ..core.models import Actual, Desired, Mode
from ..core.reconcile import other_level
from .modbus import PASSING, ModbusError
from .stamp import stamp
from .vendor_modbus import VendorModbusDriver, pct, s16, text, u32

MAPS: dict[str, dict[str, Any]] = {
    "single": {"own": 175, "soc": 184, "power": 190, "volt": 183, "temp": 182, "grid": 169, "ct": 172, "load": 178, "pv": (186, 187), "charged": 72,
               "discharged": 74, "time": 250, "ppow": 256, "pcap": 268, "pflag": 274, "sell": 0x40, "load_limit": 244,
               "timer": 248, "grid_en": 232, "grid_amps": 230, "block": 230, "clock": 22, "top_amps": 210, "spans": ((169, 23), (72, 4))},
    "three": {"soc": 588, "power": 590, "volt": 587, "temp": 586, "grid": 625, "ct": 619, "load": 653, "pv": (672, 673), "charged": 516,
              "discharged": 518, "time": 148, "ppow": 154, "pcap": 166, "pflag": 172, "sell": 0x20, "load_limit": 142,
              "timer": 146, "grid_en": 130, "grid_amps": 128, "block": 128, "clock": 62, "top_amps": 108,
              "spans": ((586, 10), (619, 7), (653, 1), (672, 4), (516, 4))},
}
BLOCK = 50                                  # the settings block: grid charge current ... program 6 flags
# register 0, as kellerza/sunsynk and davidrapan/ha-solarman know it (some firmware gives the two bytes the other way round)
SINGLE_TYPES = {0x0002, 0x0003, 0x0004, 0x0103, 0x0200, 0x0300, 0x0400}
THREE_TYPES = {0x0005, 0x0500}
HV_TYPES = {0x0006, 0x0007, 0x0008, 0x0600, 0x0601, 0x0602, 0x0700, 0x0800}
MAX_AMPS = 185                              # where the inverter does not say what it may charge with
TOP_AMPS = 350                              # the most any of them takes: more is no current
HOLD_STEP_PCT = 3                           # held, and the sun has added this much: held at the new level (#1200)
GIVING_W = 100                              # held, but giving this much: held at the new level from 1 % on
UNIT_W, UNIT_SEEN = 500, 5                  # the unit of a large one's grid and load is told by so much power, seen so many times
UNDONE_S = 300.0                            # settings gone back this soon after they were sent: the inverter did not keep them
LO = "little"


def slot_now(times: list[int], hhmm: int) -> int:
    """The program slot (0-5) in force at hhmm: the last whose start is at or before it, round the clock."""
    starts = sorted(range(6), key=lambda i: times[i])
    current = starts[-1]                    # before the first start of the day: the last slot of the day before
    for i in starts:
        if times[i] <= hhmm:
            current = i
    return current


class SunsynkDriver(VendorModbusDriver):
    PROBE_HINT = ("Is this the address of the gateway on the inverter's RS485 port (port 502, unit id 1), and is nothing else "
                  "(the Sunsynk add-on, a Solarman integration) writing to the inverter at the same time?")
    QUOTA_NAMES = {
        "soc": ("Battery SOC", "%", "live"), "battery_power": ("Battery power (+ discharging)", "W", "live"),
        "soc_1": ("Battery 1 SOC", "%", "live"), "soc_2": ("Battery 2 SOC", "%", "live"), "battery_2_power": ("Battery 2 power (+ discharging)", "W", "live"),
        "battery_voltage": ("Battery voltage", "V", "live"), "battery_temp": ("Battery temperature", "°C", "live"),
        "grid": ("Grid power (+ import)", "W", "live"),
        "grid_ct": ("Grid CT power (+ import)", "W", "live"), "load": ("Load power", "W", "live"), "pv1": ("PV1 power", "W", "live"),
        "pv2": ("PV2 power", "W", "live"), "pv3": ("PV3 power", "W", "live"), "pv4": ("PV4 power", "W", "live"), "charged": ("Total battery charge", "kWh", "live"),
        "inverter": ("Inverter power (+ to the loads)", "W", "live"),
        "discharged": ("Total battery discharge", "kWh", "live"), "slot": ("Program in force", "", "live"),
        "load_limit": ("Load limit", "", "live"), "use_timer": ("Use timer", "", "live")}

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._large: bool | None = None     # single-phase, 15 kW or more: some of their firmware gives the grid and the load in tens of watts
        self._unit, self._unit_seen = 0, (0, 0)          # ... and this one in so many watts (0: not known yet); the last finding, and how often
        self._apart: set[int] = set()       # blocks this inverter refuses: read one by one
        self._undone = 0                    # times in a row that what was sent had gone back soon after (#1192)
        self._put_at = 0.0
        self._ahead = 0                     # minutes its clock is ahead of this machine's
        self._ct = False                    # the external clamp has read something: there is one
        self._family: str | None = {"single": "single", "three": "three"}.get(str(self.conn.get("model") or ""))

    async def _detect(self) -> str:
        if self._family is None:
            kind = (await self.holding(0, 1))[0]
            if kind in HV_TYPES:
                raise ValueError("this is a high-voltage three-phase inverter: its register map is not supported yet")
            if kind not in SINGLE_TYPES | THREE_TYPES:           # never a guess: its settings would be written at the wrong places (#1021)
                raise ValueError(f"HomePower does not know this inverter's type (0x{kind:04X}), so it cannot tell which registers it has: "
                                 "if it is a single-phase or a low-voltage three-phase hybrid, choose that as the Model in the battery's settings")
            self._family = "three" if kind in THREE_TYPES else "single"
        return self._family

    def _m(self) -> dict[str, Any]:
        return MAPS[self._family or "single"]

    async def _settings(self) -> list[int]:
        return await self.holding(self._m()["block"], BLOCK)

    async def _clock(self) -> int:
        """The inverter's own time as HHMM (its schedule runs on it). While it cannot be read, what it would show by now: this
        machine's time, as far off as it was at the last reading (#1396)."""
        r = await self.optional(self.holding, self._m()["clock"], 3)
        now = stamp()                   # (Home Assistant's zone: the system's may be left on UTC)
        here = int(now[11:13]) * 60 + int(now[14:16])
        if r and 1 <= (r[0] & 0xFF) <= 12 and 1 <= (r[1] >> 8) <= 31 and (r[1] & 0xFF) < 24 and (r[2] >> 8) < 60:      # (a date too, or it is no clock)
            self._ahead = (r[1] & 0xFF) * 60 + (r[2] >> 8) - here
        there = (here + self._ahead) % 1440
        return there // 60 * 100 + there % 60

    async def _top_amps(self) -> int:
        """The most its battery may be charged with, as set in the inverter: the grid charge current stays within it (#1189)."""
        r = await self.optional(self.holding, self._m()["top_amps"], 1)
        return r[0] if r and 0 < r[0] <= TOP_AMPS else MAX_AMPS

    async def _flow(self) -> dict[str, Any]:
        """The figures that belong together, in as few reads as it takes: read one by one they are from different moments,
        and do not add up while something changes (#1004)."""
        m = self._m()
        pv = [m["pv"][0] + i for i in range(4)]
        two = [589, 593, 595] if self._family == "three" else []            # a second battery's (#1190)
        one = [m["own"]] if self._family == "single" else []
        may_lack = {m["ct"], pv[2], pv[3], *two, *one}
        need = {*(m[k] for k in ("soc", "power", "volt", "temp", "grid", "load")), *may_lack, *pv,
                *(m[k] + i for k in ("charged", "discharged") for i in (0, 1))}
        v: dict[int, int] = {}
        for start, count in m["spans"]:
            if start not in self._apart:
                try:
                    v.update(zip(range(start, start + count), await self.holding(start, count)))
                    continue
                except ModbusError as err:
                    if err.code is None:
                        raise
                    if err.code not in PASSING:          # (busy, or lost on the bus: whole again next time, #1008)
                        self._apart.add(start)
            for a in sorted(need & set(range(start, start + count))):
                v[a] = ((await self.optional(self.holding, a, 1) or [0]) if a in may_lack else await self.holding(a, 1))[0]
        q: dict[str, Any] = {"soc": pct(float(v[m["soc"]])), "battery_power": s16(v[m["power"]]), "battery_voltage": v[m["volt"]] / 100,
                "battery_temp": round(v[m["temp"]] / 10 - 100, 1), "grid": s16(v[m["grid"]]), "grid_ct": s16(v[m["ct"]]), "load": s16(v[m["load"]]),
                "pv1": v[pv[0]], "pv2": v[pv[1]], "pv3": v[pv[2]], "pv4": v[pv[3]],
                "charged": u32([v[m["charged"]], v[m["charged"] + 1]], 0, LO) / 10,
                "discharged": u32([v[m["discharged"]], v[m["discharged"] + 1]], 0, LO) / 10}
        if one:
            q["inverter"] = s16(v[one[0]])
        if two and v[593] >= 1000 and 0 < v[589] <= 100:                      # (10 V: something is connected there)
            q.update(soc_1=q["soc"], soc_2=float(v[589]), battery_2_power=s16(v[595]), battery_power=q["battery_power"] + s16(v[595]))
            q["soc"] = q["soc_2"] if q["soc_1"] is None else round((q["soc_1"] + q["soc_2"]) / 2, 1)
        return q

    async def _size(self) -> bool:
        """Is it a large one (or not known yet: taken for one meanwhile, so that its figures are not trusted unproven)?"""
        if self._large is None:
            rated, sure = await self.once(self.holding, 16, 2) if self._family == "single" else (None, True)
            if not sure:
                return True
            self._large = rated is not None and u32(rated, 0, LO) >= 150_000
        return self._large

    def _in_watts(self, q: dict[str, Any], clamp: bool, seen: int = UNIT_SEEN) -> bool:
        """A large one's grid and load put into watts. False while it is not known what they are in (#1394)."""
        through = q["load"] - q["grid_ct" if clamp else "grid"]
        ratio = q["inverter"] / through if through and abs(q["inverter"]) >= UNIT_W else 0.0
        unit = 10 if 8 < ratio < 12.5 else 1 if 0.8 < ratio < 1.25 else 0
        if unit:
            self._unit_seen = unit, self._unit_seen[1] + 1 if unit == self._unit_seen[0] else 1
            if self._unit_seen[1] >= seen:
                self._unit = unit
        for k in ("grid", "grid_ct", "load"):
            q[k] *= self._unit or 1
        return self._unit > 0

    async def _read(self) -> Actual:
        await self._detect()
        q = await self._flow()
        large = await self._size()
        m, regs = self._m(), await self._settings()
        b = m["block"]
        times = regs[m["time"] - b:m["time"] - b + 6]
        slot = slot_now(times, await self._clock())
        q.update(slot=slot + 1, load_limit={0: "selling first", 1: "zero export to load", 2: "zero export to CT"}.get(
            regs[m["load_limit"] - b], regs[m["load_limit"] - b]), use_timer="on" if regs[m["timer"] - b] & 1 else "off")
        self._ct = self._ct or q["grid_ct"] != 0
        clamp = self._ct or regs[m["load_limit"] - b] == 2          # ("zero export to CT" needs one)
        known = not large or self._in_watts(q, clamp)
        self.last_quota = q
        held = (self.orig or {}).get("held")
        mode: Mode = Mode.AUTO
        set_w: int | None = None
        if self.orig:
            since = time.monotonic() - self._put_at
            sent: dict[str, Any] | None = (held if isinstance(held, dict) and held.get("slot") == slot
                                           and held.get("mode") in ("hold", "charge", "discharge") else None)
            if sent and self._in_force(sent, regs, q["soc"]):
                mode, set_w = Mode(sent["mode"]), int(sent.get("watts") or 0)
                if since > UNDONE_S:
                    self._undone = 0
            else:
                # the time has passed into another slot, the inverter or somebody at its menu has undone the command (#1192), or
                # what was held is unreadable: the user's own settings go back now, and reading Auto makes the controller send
                # its command again for the slot in force
                if sent:
                    self._undone = self._undone + 1 if since <= UNDONE_S else 0
                await self._command(Desired(Mode.AUTO))
        return Actual(online=True, soc=q["soc"], power_w=-float(q["battery_power"]), grid_w=float(q["grid_ct"] if clamp else q["grid"]),
                      grid_metered=None if known else False,
                      pv_w=float(q["pv1"] + q["pv2"] + q["pv3"] + q["pv4"]), load_w=float(q["load"]) if known else None, mode=mode, set_power_w=set_w,
                      temp_c=q["battery_temp"], own_kwh=(q["charged"], q["discharged"]))

    def _in_force(self, held: dict[str, Any], regs: list[int], soc: float | None) -> bool:
        """The settings still do what was asked. Judged by what they do, not by every value: an inverter may keep a limit of its
        own instead of the one sent."""
        m = self._m()
        b, slot, mode = m["block"], held["slot"], held["mode"]
        grid, cap, asked = regs[m["pflag"] + slot - b] & 1, regs[m["pcap"] + slot - b], held.get("cap")
        if not regs[m["timer"] - b] & 1 or grid != (mode == "charge"):
            return False
        if mode == "discharge":
            return bool(regs[m["load_limit"] - b] == 0)
        if not isinstance(asked, int):                             # (kept by a version that did not note it)
            return True
        if mode == "hold":
            return bool(cap >= asked)
        return bool(regs[m["grid_en"] - b] & 1 and not (soc is not None and cap <= soc < asked))

    async def _probe(self) -> dict[str, Any]:
        fam = await self._detect()
        q = await self._flow()
        if await self._size():
            self._in_watts(q, q["grid_ct"] != 0, 1)
        sn = await self.optional(self.holding, 3, 5)
        return {"soc": q["soc"], "power_w": -q["battery_power"], "grid_w": q["grid_ct"] or q["grid"], "pv_w": q["pv1"] + q["pv2"] + q["pv3"] + q["pv4"],
                "load_w": q["load"], "model": "Sunsynk / Deye hybrid (" + ("single-phase" if fam == "single" else "three-phase") + ")",
                "serial": text(sn) if sn else None}

    def _stop_at(self, desired: Desired) -> int:
        if desired.mode is Mode.CHARGE:
            return int(desired.target_soc or 100)
        return int(desired.reserve_soc if desired.reserve_soc is not None else max(self.config.caps.min_soc, 10))

    def behind(self, desired: Desired, soc: float | None = None) -> str | None:
        held = (self.orig or {}).get("held")                       # (kept over a restart)
        if desired.mode is Mode.HOLD or not isinstance(held, dict) or held.get("mode") != desired.mode.value:
            return None
        return other_level(held.get("cap"), self._stop_at(desired), desired.mode, soc)

    async def _command(self, desired: Desired) -> None:
        await self._detect()
        m, regs = self._m(), await self._settings()
        b = m["block"]
        kept = self.orig or {}
        own: dict[int, int] = {int(k): int(v) for k, v in (kept.get("regs") or {}).items()}
        touched = {int(a) for a in (kept.get("touched") or []) if str(a).isdigit() and int(a) in own}
        # first: what HomePower changed back as the user had it (only that: a setting changed in the inverter's menu meanwhile
        # is the user's, and stays)
        want: dict[int, int] = {a: own[a] for a in touched}
        if desired.mode is Mode.AUTO:
            await self._write(regs, b, want)
            self.remember(None)
            return
        if not own:                                                # the user's own settings, before the first change
            own = {b + i: regs[i] for i in range(BLOCK)}
        times = regs[m["time"] - b:m["time"] - b + 6]
        slot = slot_now(times, await self._clock())
        cap, flag, ppow = m["pcap"] + slot, m["pflag"] + slot, m["ppow"] + slot
        watts = self.watts(desired)
        flow = self.last_quota if "soc" in self.last_quota else await self._flow()      # (a command before the first read)
        # the program slots must apply: Use Timer on, and every weekday's bit too (bits 1-7, Monday on; #1191), not only
        # today's: a slot that runs past midnight is not commanded again, and must go on applying the next day (#480, #485).
        # They go back as they were on Auto.
        want[m["timer"]] = own[m["timer"]] | 0xFF
        if desired.mode is Mode.HOLD:
            soc = flow.get("soc")
            want[cap] = max(int(math.ceil(soc)) if soc is not None else own[cap], self.config.caps.min_soc)
            want[flag] = own[flag] & ~1
        elif desired.mode is Mode.CHARGE:
            volts = flow.get("battery_voltage") or 50.0
            want[cap] = self._stop_at(desired)
            want[flag] = own[flag] | 1
            want[m["grid_en"]] = own[m["grid_en"]] | 1
            want[m["grid_amps"]] = max(1, min(await self._top_amps(), int(math.ceil(watts / max(volts, 10.0)))))
        else:
            want[m["load_limit"]] = 0                              # selling first
            want[ppow] = watts
            want[cap] = self._stop_at(desired)
            want[flag] = (own[flag] & ~1) | m["sell"]
        touched |= {a for a, v in want.items() if v != own.get(a)}
        self.remember({"regs": {str(k): v for k, v in own.items()}, "touched": sorted(touched),
                       "held": {"slot": slot, "mode": desired.mode.value, "watts": 0 if desired.mode is Mode.HOLD else watts,
                                "cap": want[cap]}})
        await self._write(regs, b, want)
        self._put_at = time.monotonic()
        if self._undone >= 2:
            raise ValueError("the inverter took the settings and put them back soon after, more than once: some of its RS485 ports can "
                             "only be read (try the other one), or something else (its app, another integration) is changing them")

    async def renew(self) -> None:
        """Each cycle while HomePower may write: what the sun adds while the battery is held is held too (#1200)."""
        held, soc = (self.orig or {}).get("held"), self.last_quota.get("soc")
        if (isinstance(held, dict) and held.get("mode") == "hold" and isinstance(held.get("cap"), int) and soc is not None
                and soc >= held["cap"] + (1 if self.last_quota.get("battery_power", 0) >= GIVING_W else HOLD_STEP_PCT)):
            await self._command(Desired(Mode.HOLD))

    async def _write(self, regs: list[int], b: int, want: dict[int, int]) -> None:
        """Only what differs from what the inverter holds (its settings memory wears with every write)."""
        for addr in sorted(want):
            i = addr - b
            if 0 <= i < BLOCK and regs[i] != want[addr]:
                try:
                    await self.client.write_multiple(addr, [want[addr] & 0xFFFF])
                except ModbusError as err:
                    if err.code != 3 or addr != self._m()["timer"] or want[addr] & 0xFF != 0xFF or regs[i] & 1:
                        raise
                    await self.client.write_multiple(addr, [regs[i] | 1])      # (one that knows no weekdays: only on or off)
