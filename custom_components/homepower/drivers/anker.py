"""Anker SOLIX over local Modbus TCP: Solarbank Max / Max AC, XE / XE AC, Solarbank 4 E5000 Pro, Power Dock, X1.

X1: Anker's own "X1 Series Modbus Protocol" V1.0.0 (see core/anker_x1_map.py) is the reference. On the X1, 32-bit
values come LOW word first and text registers hold their characters low byte first; both are handled below.
Register map (from the vendors' published Modbus protocol as used by the open-source integrations):
  input regs (read FC04):  10001 battery status | 10002 PV W (i32) | 10008 battery W (i32, negative =
                           charging) | 10010 load W | 10012 grid W (+ importing) | 10014 SOC %
                           10036 max charge W | 10038 max discharge W | 10250 rated energy (x0.1 kWh)
                           10100 serial | 32768 model
  holding regs (FC03/06/16): 10064 work mode (3 = third-party/VPP control) | 10071 battery setpoint
                           (i32, negative = charge, positive = discharge) | 10080 comms watchdog (s, X1)
32-bit values are two registers; the word order is detected from the device's own readings (the
units seen so far send the HIGH word first).
"""
from __future__ import annotations
from collections.abc import Callable
from typing import Any

import asyncio
import logging

from ..core.models import Actual, Desired, DeviceConfig, Mode, Pack
import time

from ..core.anker_x1_map import alarm_texts
from ..core.reserve import NO_SWITCH, Reserve, percent
from .discovery import read_serial
from .stamp import stamp
from .modbus import PASSING, ModbusError, ModbusTcpClient, describe_failure, known_down, detect_word_order, from_i32, to_i32, to_text, to_text_low_first, to_u32

_LOGGER = logging.getLogger(__name__)

REG_BASE, REG_COUNT = 10000, 51          # one read covers 10000..10050
REG_HOLD_BASE, REG_HOLD_COUNT = 10060, 13  # 10060..10072
MODE_REG, SETPOINT_REG, WATCHDOG_REG = 10064, 10071, 10080
MODE_THIRD_PARTY = 3
WATCHDOG_SECONDS = 600
APP_RUN_MODES = {16: "Dynamic Tariff", 20: "app-managed"}    # X1 work modes whose schedule only the Anker app starts
HANDBACK_NOTE_S = 6 * 3600     # how long the "choose it again in the app" alert stands after such a hand-back


PAIRS = (10002, 10008, 10010, 10012, 10036, 10038)  # 32-bit power registers used to detect word order


PV_TOTAL_MAX_W = 200_000
STATUS = {1: "on_grid", 2: "off_grid", 3: "standby", 4: "fault"}       # the system status (10000)
TOTALS = {"charge": 10022, "discharge": 10024, "load": 10026, "grid_in": 10030, "grid_out": 10034}
# the models whose lifetime totals Anker publishes (its Modbus protocol document); on others they are not known to be kept
TOTAL_STEP_KWH = 5.0        # more than a battery's lifetime counter can grow between two reads seconds apart
TOTAL_REPLACED_S = 3600.0   # a lifetime total lower for this long is another battery's at that address, not a bad read (#1076)
X1_LIMIT_MAX_W = 30000       # the most an X1's own import/export limit is set to (Anker's app and its integration's range)
PACK_STATUS = {1: "charging", 2: "discharging", 3: "standby", 4: "sleep", 5: "SOC/SOH correction", 6: "heating"}


def _kwh10(raw: int) -> float | None:
    """A capacity in tenths of a kWh; 0, or more than any home battery holds, is no reading."""
    return raw / 10 if 0 < raw <= 10000 else None


def _deg(raw: int) -> float | None:
    """A pack temperature: whole degrees (Anker's X1 document: gain 1), below 0 as a negative 16-bit number; beyond what a
    battery can be is no reading."""
    t = raw - 0x10000 if raw & 0x8000 else raw
    return float(t) if -40 <= t <= 100 else None


def x1_pack(n: int, r: list[int], ident: tuple[str | None, str | None, str | None], order: str) -> Pack:
    """One X1 pack from its 12 live registers (block + 34: rated capacity u32 0.1 kWh, status, voltage 0.1 V, power i32 W
    + discharging, SOC %, SOH %, total discharge u32, maximum and minimum temperature) and its model, serial and software."""
    return Pack(n=n, model=ident[0], serial=ident[1], software=ident[2], capacity_kwh=_kwh10(to_u32(r[0], r[1], order)),
                status=PACK_STATUS.get(r[2]), voltage_v=r[3] / 10 if r[3] else None,
                power_w=float(-to_i32(r[4], r[5], order)),                   # the X1 counts + discharging; HomePower + charging
                soc=float(r[6]) if r[6] <= 100 else None, soh=float(r[7]) if 0 < r[7] <= 100 else None,
                temp_max_c=_deg(r[10]), temp_min_c=_deg(r[11]))
TOTALS_MODELS = frozenset({"anker_solarbank_max_ac", "anker_solarbank_max", "anker_xe_ac", "anker_xe", "anker_power_dock"})
EPS_MODELS = frozenset({"anker_e5000_pro"})     # the off-grid (backup) port power (10233), as the Anker SOLIX Extras integration finds
EXTRAS_BUDGET_S = 10.0     # extras are only started this long into a read: a slow X1 must not run the whole read past
                            # the coordinator's 20 s limit and lose the readings already in (#642)
PV_TOTAL_FRESH_S = 60       # X1 total PV power is read every 15 s: older than this it is no longer "now"


class AnkerModbusDriver:
    _pv_total_ok: float | None = None
    logs_link = True          # says itself when the battery stops answering and when it answers again

    def __init__(self, config: DeviceConfig, client: ModbusTcpClient | None = None, orig: dict[str, Any] | None = None,
                 on_orig: Callable[[dict[str, Any] | None], None] | None = None) -> None:
        self.config = config
        c = config.extra["connection"]
        self.client = client or ModbusTcpClient(c["host"], int(c.get("port", 502)), int(c.get("unit_id", 1)))
        self._on_orig = on_orig                        # called when the remembered mode changes, so it survives a restart or an edit
        self._warned_unknown = False                   # logged once that a hand-back was skipped (original mode unknown)
        self._restore_val: int | None = int(orig["restore"]) if isinstance(orig, dict) and isinstance(orig.get("restore"), int) else None
        # X1: the comms watchdog it had before HomePower set its own (put back on hand-back, saved with the work mode)
        self._watchdog_left: int | None = None         # the user's own, where putting it back was refused (#1147)
        self._watchdog_orig: int | None = int(orig["watchdog"]) if isinstance(orig, dict) and isinstance(orig.get("watchdog"), int) else None
        # X1: handed back to a mode the Anker app runs (16 dynamic tariff, 20 app-managed) and when (monotonic). Writing it does
        # not start the app's schedule again (afewyards/anker-x1-ha, firmware 1.0.19.16): the user is told to choose it in the app
        self.app_mode_handback: tuple[int, float] | None = None
        self._order: str | None = None    # "big" / "little" once detected
        # Solarbank: the setpoint HomePower sent last, and whether the register gives it back (see _setpoint, #786)
        self._told: int | None = None
        self._echo_live: bool | None = None         # True: older firmware, it gives the live power; False: shown to be the setpoint
        self._echo_seen: set[int] = set()
        self._slow_at = 0.0               # X1: next time to refresh the slowly-changing extras (temperature)
        self.model: str | None = None       # the model it reports ("X1-H6K-S"), for the hardware report
        self.rated_w: tuple[int | None, ...] | None = None      # X1: the most it says it can charge / discharge at (W)
        self._firmware: str | None = None
        self._fw_at: float | None = None    # monotonic time the firmware was last read (None: not read here yet, so due)
        self._temp: float | None = None
        self._own_kwh: tuple[float, float] | None = None     # its own lifetime charged / discharged kWh (10262 / 10264)
        self._meter_status: int | None = None       # X1: its external grid meter's status (10631: 0 normal, 1 offline, 3 fault)
        self._limits: tuple[Any, ...] | None = None
        self._pack_v: tuple[Any, ...] = ()
        self._soh: float | None = None     # X1: the battery's state of health (10257, %)
        self._eps: float | None = None     # Solarbank: its off-grid port's power (10233), read each cycle while it answers
        self._eps_ok = True                # False once the battery refuses that register (a model without it)
        self._tot_last: dict[str, float] = {}      # the last good lifetime totals (they never go down)
        self._tot_low: dict[str, float] = {}       # the totals now read lower than kept, since when
        self._tot_pend: dict[str, float] = {}      # a first value or a jump, waiting for the next read to agree with it
        self._packs_at = 0.0
        self._packs: tuple[Pack, ...] = ()
        self._pack_ident: dict[int, tuple[str | None, str | None, str | None]] = {}   # X1: each pack's model, serial, software
        self._ident_at = 0.0                   # when the packs' model / serial / software are next read (they rarely change)
        self._inner_temp: float | None = None  # X1: its inverter's internal temperature (10156): the battery's only without packs
        self._rated: float | None = None       # rated capacity (10250, kWh), expansion batteries included
        self._export_limit: float | None = None  # X1: its own export limit in watts (10074-10076); None = off or not read
        self._pv: tuple[Any, ...] = ()                   # X1: ((V, A) x 8) from 10167-10182
        self._pv_total: float | None = None    # X1: total PV power, 10183
        self._pv_at = 0.0
        self._read_started: float | None = None     # when the read under way began (EXTRAS_BUDGET_S)
        self.last_error: str | None = None     # why the last read failed, in plain words (None while it answers)
        # X1: its copy of its external meter's registers (core/meters.X1_METER_BLOCKS), read right after its own each cycle
        # once an X1 meter asks (meter_sources.X1MeterSource), so the meter adds no requests of its own on the connection
        self.meter_wanted = False
        self.meter_regs: dict[int, int] | None = None
        self.meter_at = 0.0                    # monotonic time they were read
        self.meter_error: str | None = None
        self.read_pending: asyncio.Future[None] | None = None    # the read under way: the X1 meter waits for it (same cycle)
        self.outages: list[dict[str, Any]] = []          # the last few times it stopped answering: {"at": when it went quiet, "seconds": for how long}
        self._down_since: float | None = None
        self._down_wall = 0.0

    @property
    def _restore(self) -> int | None:
        """The mode the device was in before we took control (saved, so a restart or an edit does not lose it)."""
        return self._restore_val

    @_restore.setter
    def _restore(self, value: int | None) -> None:
        self._restore_val = value
        if value is None:
            self._watchdog_orig = None      # handed back (or no longer ours): nothing left to put back
        self._save_orig()

    def _save_orig(self) -> None:
        if self._on_orig is not None:
            try:
                v = self._restore_val
                self._on_orig(None if v is None else {"restore": v, **({"watchdog": self._watchdog_orig} if self._watchdog_orig is not None else {})})
            except Exception:  # noqa: BLE001 - failing to save must never stop a command
                _LOGGER.debug("could not save the original mode", exc_info=True)

    async def _put_back_watchdog(self) -> None:
        """X1: the comms watchdog it had before HomePower set 600 s, unless someone has changed it since."""
        if self._watchdog_orig is None:
            return
        try:
            now = (await self.client.read_holding(WATCHDOG_REG, 1))[0]
            if now == WATCHDOG_SECONDS and now != self._watchdog_orig:     # still HomePower's: put the user's back
                await self.client.write_register(WATCHDOG_REG, self._watchdog_orig)
            self._watchdog_left = None
        except ModbusError as err:
            if err.code is None:
                raise                   # no answer: the whole hand-back is retried
            self._watchdog_left = self._watchdog_orig
            _LOGGER.warning("%s: could not put the comms watchdog back: %s", self.config.device_id, err)

    async def close(self) -> None:
        await self.client.close()

    async def read_serial(self) -> str | None:
        """The battery's serial over HomePower's own connection (a second Modbus client could be refused, or disturb control).
        Read the same way as the network scan reads it, so the two can be compared."""
        return await read_serial(self.client, bool(self.config.extra.get("house_meter")))

    # ------------------------------------------------------------------ read
    async def _blocks(self) -> tuple[list[int], list[int]]:
        return (await self.client.read_input(REG_BASE, REG_COUNT),
                await self.client.read_holding(REG_HOLD_BASE, REG_HOLD_COUNT))

    def _i32(self, regs: list[int], addr: int, base: int = REG_BASE) -> int:
        i = addr - base
        return to_i32(regs[i], regs[i + 1], self._order or "big")

    def _learn_order(self, inp: list[int], hold: list[int]) -> None:
        if self._order is None:
            pairs = [(inp[a - REG_BASE], inp[a - REG_BASE + 1]) for a in PAIRS]
            pairs.append((hold[SETPOINT_REG - REG_HOLD_BASE], hold[SETPOINT_REG - REG_HOLD_BASE + 1]))
            self._order = detect_word_order(pairs)

    def _setpoint(self, sp: int, live: int) -> int:
        """The setpoint in force (+ discharging). Older Solarbank firmware answers the setpoint register with the live power
        (Anker, ha-anker-solix-official #202: an E5000 Pro on 1.0.2.51, right on 1.0.3.37), so a battery doing less than it was
        told (cold, nearly full) seemed not to follow (#786). Only on proof is what was sent taken as in force: the register
        changing with nobody writing it, always equal to the live power. Once it has given back what was sent while the
        battery was doing something else, it is the setpoint, and another value is someone else's."""
        told = self._told
        if told is None or self.config.extra.get("house_meter"):
            return sp
        if sp == told:
            if abs(sp - live) > 60:
                self._echo_live = False
            self._echo_seen.clear()
            return sp
        same_way = min(told, 0) - 30 <= sp <= max(told, 0) + 30          # as told, or less of it
        if self._echo_live is False or not same_way or abs(sp - live) > max(30, abs(live) // 20):
            self._echo_seen.clear()
            return sp
        self._echo_seen.add(sp)
        if len(self._echo_seen) >= 4:
            self._echo_live = True
        return told if self._echo_live else sp

    def _avail(self, inp: list[int], addr: int) -> float | None:
        """The charging / discharging power the battery says it can take now (W). 0 is a reading (full or empty, or too cold
        to charge: what to wait for before charging); a negative or impossible figure is none."""
        w = self._i32(inp, addr)
        return float(w) if 0 <= w <= 100_000 else None

    def _totals(self, inp: list[int]) -> dict[str, float] | None:
        """A Solarbank's own lifetime energy (Anker's register list: 10022 charge, 10024 discharge, 10026 load, 10030 grid import,
        10034 grid export; 0.1 kWh), on the models Anker publishes them for. None until a good value has been read."""
        if self.config.kind not in TOTALS_MODELS:
            return None
        last, pend = self._tot_last, self._tot_pend
        if self._order is None:
            return dict(last) if last else None       # the word order is not known yet: a guess could read a pair backwards
        for k, a in TOTALS.items():
            v = to_u32(inp[a - REG_BASE], inp[a - REG_BASE + 1], self._order) / 10
            # a lifetime total only grows: a 0 or a drop is a bad read, and would read as a meter reset (its whole life counted
            # again in Home Assistant's statistics), so the last good value stays, unless it has been lower for long
            if not 0 < v < 1_000_000:                                      # (a million kWh: no home battery's life)
                continue
            if v < last.get(k, 0.0) - 0.05 and time.monotonic() - self._tot_low.setdefault(k, time.monotonic()) < TOTAL_REPLACED_S:
                continue
            self._tot_low.pop(k, None)
            # a first value, or a jump no battery makes between two reads, is taken only once the next read agrees: one bad read
            # taken would stand above every true value after it, and the total would stop for good
            if k in last and v - last[k] <= TOTAL_STEP_KWH:
                last[k] = v
                pend.pop(k, None)
            elif k in pend and 0 <= v - pend[k] <= TOTAL_STEP_KWH:
                last[k] = v
                pend.pop(k, None)
            else:
                pend[k] = v
        return dict(last) if last else None

    def _decode(self, inp: list[int], hold: list[int]) -> Actual:
        self._learn_order(inp, hold)
        mode_raw = hold[MODE_REG - REG_HOLD_BASE]
        sp = self._i32(hold, SETPOINT_REG, REG_HOLD_BASE)
        if mode_raw != MODE_THIRD_PARTY:
            mode, set_w, self._told = Mode.AUTO, None, None
        elif (sp := self._setpoint(sp, self._i32(inp, 10008))) == 0:
            mode, set_w = Mode.HOLD, 0
        else:
            mode, set_w = (Mode.DISCHARGE if sp > 0 else Mode.CHARGE), abs(sp)
        # X1: plant status 1 = on-grid, 2 = off-grid. While the grid is lost the inverter runs the house
        # itself, so HomePower must not fight it (protected makes the engine leave it alone).
        x1 = bool(self.config.extra.get("house_meter"))
        alarms = tuple(alarm_texts(inp[42:50])) if x1 else ()      # System Alarm 1-8 (10042-10049), all inside the block read
        plant = inp[0] if x1 else None
        off_grid = (plant == 2) if plant in (1, 2) else None
        status = STATUS.get(inp[0])                 # shown for every model; only an X1's is trusted to stop control (above)
        soh = self._soh if x1 else (float(inp[15]) if 0 < inp[15] <= 100 else None)     # a Solarbank's: 10015, in the block
        # An X1 under third-party (VPP) control reports the command it was given as its "available" power, not what it could
        # take (40 W while held at 0 W: afewyards/anker-x1-ha's README, seen on hardware): no limit to cap a charge by, then.
        # Its cold protection still comes from its packs' temperatures.
        echo = x1 and mode_raw == MODE_THIRD_PARTY
        # An X1 the user says has no panels (its Solar setting "no"): some firmware counts grid overflow as PV and leaves noise
        # in the string registers (afewyards/anker-x1-ha's "PV connected" option), so its PV readings are not taken at all
        no_pv = x1 and self.config.extra.get("solar") == "no"
        return Actual(
            online=True, off_grid=off_grid, protected=bool(off_grid), alarms=alarms, firmware=self._firmware, temp_c=self._temp, limits=self._limits, pack_v=self._pack_v, own_kwh=self._own_kwh, soh=soh,
            packs=self._packs if x1 else (), rated_kwh=self._rated, export_limit_w=self._export_limit if x1 else None,
            inner_temp_c=self._inner_temp if x1 else None,
            status=status, avail_charge_w=None if echo else self._avail(inp, 10036), avail_discharge_w=None if echo else self._avail(inp, 10038),
            eps_w=self._eps, totals=None if x1 else self._totals(inp),
            grid_metered=None if not x1 or self._meter_status is None else self._meter_status == 0,
            pv_strings=() if no_pv else self._pv, pv_total_w=None if no_pv else self._pv_total_now(),
            soc=float(inp[14]),
            power_w=float(-self._i32(inp, 10008)),  # register: negative = charging; we use + charging
            mode=mode, set_power_w=set_w,
            grid_w=float(self._i32(inp, 10012)), pv_w=0.0 if no_pv else self._solar_w(inp), load_w=float(self._i32(inp, 10010)),
            # (an X1's 10006 does not add up with its battery and solar, so its AC side is its inverter's PV less its charging)
            ac_w=((0.0 if no_pv else float(self._i32(inp, 10002))) + self._i32(inp, 10008)) if x1 else float(self._i32(inp, 10006)),
            # (its 10006 is the inverter's whole AC output, its backup port (10233) included: seen live, an E5000 Pro discharging
            # 280 W with 280 W on 10006 and 280 W on its port. So ac_port_apart stays False: the port is taken off, #320)
            pv_ext_w=self._ext_solar_w(inp),
        )

    async def _refresh_extras(self) -> None:
        """X1: internal temperature (10156, INT16, tenths of a degree) every minute and the software version
        (10112, text) every few hours. Failures are ignored: they are extras, not needed for control."""
        now = time.monotonic()
        if now < self._slow_at or not self._in_time():
            return
        self._slow_at = now + 60
        if not await self._read_own_kwh():
            return              # it is not answering at all: the other extras would only wait as long again
        if not self.config.extra.get("house_meter"):
            try:   # Solarbank: its own charge / discharge limits and backup reserve (holding 60000-60003, Anker's register file)
                lim = await self.client.read_holding(60000, 4)
                self._limits = (lim[0], lim[1], lim[2], bool(lim[3]))
            except ModbusError:
                self._limits = None
            try:   # its battery temperature (10156, INT16, tenths of a degree: users report it as the battery's on the Solarbanks)
                t = (await self.client.read_input(10156, 1))[0]
                self._temp = round((t - 0x10000 if t & 0x8000 else t) / 10, 1)
            except ModbusError:
                self._temp = None
            if now >= self._packs_at:      # its rated capacity, expansion batteries included (10250, UINT32, tenths of a kWh)
                self._packs_at = now + 300
                try:
                    r = await self.client.read_input(10250, 2)
                    self._rated = _kwh10(to_u32(r[0], r[1], self._order or "big"))
                except ModbusError:
                    pass
            return
        try:   # the inverter's internal temperature (Anker's X1 document: 10156, INT16): the battery's own is each pack's
            t = (await self.client.read_input(10156, 1))[0]
            self._inner_temp = round((t - 0x10000 if t & 0x8000 else t) / 10, 1)
        except ModbusError as err:
            if err.code is None:
                return          # it is not answering at all: the other extras would only wait as long again
        try:   # its external grid meter: without it the X1's "grid power" is no meter reading (Anker's integration checks the same)
            self._meter_status = (await self.client.read_input(10631, 1))[0]
        except ModbusError:
            self._meter_status = None
        if now >= self._packs_at and self._in_time():      # its battery packs every 5 minutes
            self._packs_at = now + 300
            await self._read_packs(now)
            try:      # its state of health (%, Anker's X1 register list): 0 or above 100 is no reading
                h = (await self.client.read_input(10257, 1))[0]
                self._soh = float(h) if 0 < h <= 100 else None
            except ModbusError:
                self._soh = None
            await self._read_export_limit()
        packs_t = [p.temp_min_c for p in self._packs if p.temp_min_c is not None]
        # the battery's temperature is its coldest pack's (what charging must allow for); the inverter's only without pack readings
        self._temp = min(packs_t) if packs_t else self._inner_temp
        if (self._firmware is None or self._fw_at is None or now - self._fw_at > 6 * 3600) and self._in_time():
            try:
                self._firmware = to_text_low_first(await self.client.read_input(10112, 6)) or None
                self._fw_at = now
                if self.model is None:      # refused: asked again with the next firmware read
                    self.model = to_text_low_first(await self.client.read_input(10090, 10)) or None
            except ModbusError:
                pass
        if self.rated_w is None and self._order is not None and self._in_time():
            self.rated_w = (None, None)          # asked once: it does not change, and one that refuses it would refuse it again
            try:
                await self._read_rated_w()
            except ModbusError as err:
                if err.code is None or err.code in PASSING:
                    self.rated_w = None          # no answer (a moment's timeout, or busy, #1395): asked again

    async def _read_rated_w(self) -> None:
        """X1: its rated power (charging) and most active power (discharging), 10124 / 10126 (U32, W); beyond 100 kW is no reading."""
        r = await self.client.read_input(10124, 4)
        order = self._order or "little"
        self.rated_w = tuple(w if 0 < w <= 100_000 else None for w in (to_u32(r[0], r[1], order), to_u32(r[2], r[3], order)))

    async def _read_export_limit(self) -> None:
        """X1: its own export limit (10074 mode: 0 off, 1 percent of its rated power 10124, 2 fixed watts; 10075-10076 the
        value), as an installer set it for the grid code, for the day plan to plan paid export within it (#687). Refused,
        off, or a percentage of an unknown rating: None. Fixed at 0 W is a limit: no export at all, as set_grid_limits takes
        it (#693). No answer (a moment's timeout): the last one stands, as the packs' do, or the plan would sell past it (#694)."""
        if self._order is None:
            return              # the 32-bit word order is not known yet: never read a number that could be misread
        try:
            mode, hi, lo = await self.client.read_holding(10074, 3)
            v = to_u32(hi, lo, self._order)
            if mode == 1:
                r = await self.client.read_input(10124, 2)
                rated = to_u32(r[0], r[1], self._order)
                self._export_limit = v * rated / 100 if rated and 0 < v <= 100 else None
            else:
                self._export_limit = float(v) if mode == 2 and 0 <= v <= X1_LIMIT_MAX_W else None
        except ModbusError as err:
            if err.code is not None:
                self._export_limit = None

    async def _read_packs(self, now: float) -> None:
        """X1: how many packs (10249), the rated capacity (10250), and each pack's block (pack n at 10284 + 56 (n-1), Anker's X1
        document): its live figures each time, its model / serial / software every few hours. A pack that does not answer
        ends the list; its voltages also feed the health trend."""
        order = self._order or "big"
        try:
            head = await self.client.read_input(10249, 3)
        except ModbusError as err:
            if err.code is None:
                return       # no answer (a moment's timeout): the last packs stand, rather than none and the inverter's warmth
            head = None
        if head is not None:
            self._rated = _kwh10(to_u32(head[1], head[2], order))
        count = head[0] if head is not None and 1 <= head[0] <= 6 else 6       # (no count: look at all six places)
        ident_due = now >= self._ident_at
        packs: list[Pack] = []
        for i in range(count):
            if not self._in_time():
                return       # out of time in this read: the last packs stand, and are read whole next time
            b = 10284 + 56 * i
            try:
                r = await self.client.read_input(b + 34, 12)
            except ModbusError as err:
                if err.code is None:
                    return   # no answer: the last packs stand (a refusal is the end of the list)
                break
            if not r[3] and not to_u32(r[0], r[1], order):
                continue                       # an empty place (no voltage, no capacity)
            if ident_due or i not in self._pack_ident:
                try:
                    s = await self.client.read_input(b, 34)
                    self._pack_ident[i] = (to_text_low_first(s[0:10]) or None, to_text_low_first(s[10:22]) or None,
                                           to_text_low_first(s[22:28]) or None)
                except ModbusError:
                    self._pack_ident.setdefault(i, (None, None, None))
            packs.append(x1_pack(i + 1, r, self._pack_ident[i], order))
        if ident_due:
            self._ident_at = now + 6 * 3600
        self._packs = tuple(packs)
        self._pack_v = tuple(p.voltage_v for p in packs if p.voltage_v)

    async def _refresh_eps(self) -> None:
        """A Solarbank's off-grid (backup) port: its power now (10233-10234, signed 32-bit W; the E5000 Pro has it). A model
        that refuses the register as one it does not have (illegal function / address) is not asked again; any other refusal
        (busy, a gateway error while its Modbus server restarts) or no answer leaves it unknown this cycle (#315)."""
        if (self.config.kind not in EPS_MODELS and not self.config.extra.get("house_meter")) or not self._eps_ok or not self._in_time():
            return          # (an X1's is "Backup active power" in Anker's X1 document, as afewyards/anker-x1-ha reads it)
        try:
            r = await self.client.read_input(10233, 2)
        except ModbusError as err:
            self._eps = None
            if err.code in (1, 2):
                self._eps_ok = False
            return
        w = to_i32(r[0], r[1], self._order or "big")
        self._eps = float(w) if abs(w) <= 100_000 else None

    async def _read_own_kwh(self) -> bool:
        """Its own lifetime charged / discharged energy (10262 / 10264): a Solarbank's in 0.1 kWh, an X1's in 0.01 kWh except
        on firmware 1.0.18.x (0.1 kWh); an X1 on firmware whose steps are not known gives none (no guessing). False when
        the battery did not answer at all."""
        from ..core.device_details import _x1_energy_gain

        gain = _x1_energy_gain(self._firmware) if self.config.extra.get("house_meter") else 10
        if not gain:
            self._own_kwh = None
            return True
        order = self._order
        if order is None:
            return True                     # the word order is not known yet: a guess could read the pair backwards
        try:
            r = await self.client.read_input(10262, 4)
        except ModbusError as err:
            return err.code is not None     # refused (an answer): kept as it was; no answer at all: False
        chg, dsg = to_u32(r[0], r[1], order) / gain, to_u32(r[2], r[3], order) / gain
        # both at zero: a firmware that does not keep them (a battery in use has charged something): not reported
        self._own_kwh = (chg, dsg) if chg > 0 or dsg > 0 else None
        return True

    def _pv_total_now(self) -> float | None:
        """The X1's total PV power while it is recent. A kept value must not go on being counted as solar for hours."""
        at = self._pv_total_ok
        return self._pv_total if at is not None and time.monotonic() - at <= PV_TOTAL_FRESH_S else None

    def _solar_w(self, inp: list[int]) -> float:
        """The solar power now. On an X1 that is the inverter's total of its PV inputs (10183): its "PV power" (10002) reads
        well under what the strings give (about 100 W low on a real unit, so nothing at all in weak light). 10002 is used on
        other models, and on an X1 only while 10183 cannot be read."""
        total = self._pv_total_now()
        return total if total is not None else float(self._i32(inp, 10002))

    def _ext_solar_w(self, inp: list[int]) -> float | None:
        """"3rd Party PV Power" (10004, in Anker's Modbus documents for the Solarbanks and the X1): solar from another inverter,
        as the Anker smart meter paired with the battery measures it. Its direction is not documented, so it is read as a size; a misread is no reading."""
        w = abs(float(self._i32(inp, 10004)))
        return None if w > 100_000 else w

    async def _refresh_pv(self) -> None:
        """X1: each PV string's voltage (0.1 V) and current (0.01 A), 10167-10182, and the total PV power (10183, 32-bit),
        at most every 15 s. A failure keeps the last values; they are extras, not needed for control."""
        now = time.monotonic()
        if now < self._pv_at or not self.config.extra.get("house_meter") or not self._in_time():
            return
        self._pv_at = now + 15
        try:
            regs = await self.client.read_input(10167, 18)
        except ModbusError:
            return

        def s16(w: int) -> int:
            return w - 0x10000 if w & 0x8000 else w
        self._pv = tuple((max(0, s16(regs[2 * i])) / 10, max(0, s16(regs[2 * i + 1])) / 100) for i in range(8))
        # The total is 32-bit: not before the word order is known (learned from the first full read). Read the wrong way
        # round, 388 W is 25 million W. (The strings above are single registers.)
        if self._order is None:
            self._pv_at = 0.0               # try again next cycle, not in 15 s
            return
        total = float(max(0, to_i32(regs[16], regs[17], self._order)))
        if total > PV_TOTAL_MAX_W:
            return                          # no home inverter makes this: not a reading
        self._pv_total, self._pv_total_ok = total, time.monotonic()

    def _note_down(self, err: ModbusError) -> None:
        self.last_error = describe_failure(err)
        if self._down_since is None:
            self._down_since, self._down_wall = time.monotonic(), time.time()
            _LOGGER.warning("%s: the battery stopped answering: %s", self.config.device_id, self.last_error)

    def _note_up(self) -> None:
        if self._down_since is not None:
            seconds = round(time.monotonic() - self._down_since)
            self.outages = (self.outages + [{"at": stamp(self._down_wall), "seconds": seconds}])[-10:]
            _LOGGER.info("%s: the battery answers again after %d s", self.config.device_id, seconds)
            self._down_since = None
        self.last_error = None

    async def read(self) -> Actual:
        done: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.read_pending = done
        try:
            return await self._read()
        finally:
            self._read_started = None
            if not done.done():
                done.set_result(None)

    async def _read(self) -> Actual:
        try:
            self._read_started = time.monotonic()
            blocks = await self._blocks()
            self._learn_order(*blocks)          # first: the PV total below cannot be read without the word order
            await self._read_meter()            # next: an X1's meter is the house's grid reading; the extras can wait
            if self.read_pending is not None and not self.read_pending.done():
                self.read_pending.set_result(None)  # the X1 meter waiting for this cycle's copy has it now, not after the extras (#643)
            await self._refresh_extras()
            await self._refresh_pv()
            await self._refresh_eps()
            actual = self._decode(*blocks)
        except ModbusError as err:
            _LOGGER.debug("%s read failed: %s", self.config.device_id, err)
            self._note_down(err)
            self.meter_regs, self.meter_error = None, "its X1 did not answer"
            return Actual(online=False, gone=known_down(err))
        self._note_up()
        return actual

    def _in_time(self) -> bool:
        """Whether an extra may still be asked for in this read (EXTRAS_BUDGET_S): one left out keeps its last value."""
        return self._read_started is None or time.monotonic() - self._read_started < EXTRAS_BUDGET_S

    async def _read_meter(self) -> None:
        """X1 with an X1 meter: its copy of the meter's registers, after its own (in turn, never alongside them). A failure here
        is the meter's, never the battery's."""
        if not (self.meter_wanted and self.config.extra.get("house_meter")):
            return
        from ..core.meters import X1_METER_BLOCKS

        regs: dict[int, int] = {}
        try:
            for addr, n in X1_METER_BLOCKS:
                regs.update(zip(range(addr, addr + n), await self.client.read_input(addr, n)))
        except ModbusError as err:
            self.meter_regs, self.meter_error = None, f"its X1 did not give the meter's readings ({describe_failure(err)})"
            return
        self.meter_regs, self.meter_at, self.meter_error = regs, time.monotonic(), None

    async def probe(self) -> dict[str, Any]:
        """Everything useful for setup, read from the battery itself: live values, model, capacity,
        power limits and its configured minimum charge. Never writes."""
        inp, hold = await self._blocks()
        a = self._decode(inp, hold)
        info: dict[str, Any] = {
            "soc": a.soc, "power_w": a.power_w, "mode": a.mode.value if a.mode else None,
            "grid_w": a.grid_w, "pv_w": a.pv_w, "pv_ext_w": a.pv_ext_w, "load_w": a.load_w, "word_order": self._order,
            "max_charge_w": self._i32(inp, 10036) or None, "max_discharge_w": self._i32(inp, 10038) or None,
            "min_soc": None,
        }
        x1 = bool(self.config.extra.get("house_meter"))
        if x1:   # its rated power (charging) and most active power (discharging), 10124 / 10126 (U32, W): 10036 / 10038 follow
            try:  # the command under third-party control (see _decode), so a battery HomePower holds at 0 W would read 40 W
                await self._read_rated_w()
                for key, w in zip(("max_charge_w", "max_discharge_w"), self.rated_w or ()):
                    if w:
                        info[key] = w
            except ModbusError:
                pass
        info["serial"] = await read_serial(self.client, x1)        # the same read as the network scan's (an X1's is 12 registers)
        for key, addr, count in (("model", 10090 if x1 else 32768, 10 if x1 else 16),):
            try:
                regs = await self.client.read_input(addr, count)
                info[key] = (to_text_low_first(regs) if x1 else to_text(regs)) or None
            except ModbusError:
                info[key] = None
        self.model = info["model"] or self.model
        if x1:
            info["firmware"] = self._firmware = a.firmware or None
            try:
                info["firmware"] = self._firmware = to_text_low_first(await self.client.read_input(10112, 6)) or None
                self._fw_at = time.monotonic()
            except ModbusError:
                pass
        try:
            hi_w, lo_w = await self.client.read_input(10250, 2)
            rated = to_u32(hi_w, lo_w, self._order or "big")
            info["capacity_wh"] = int(rated * 100) or None  # register is in 0.1 kWh
        except ModbusError:
            info["capacity_wh"] = None
        try:  # the battery's own discharge floor (not present on every model)
            info["min_soc"] = (await self.client.read_holding(60001, 1))[0]
        except ModbusError:
            pass
        return info

    async def set_grid_limits(self, import_w: int | None, export_w: int | None, mine: dict[str, int] | None = None,
                              orig: dict[str, list[Any]] | None = None) -> list[str]:
        """X1 only: mirror HomePower's house import / export limit into the inverter's own limit registers
        (10074 export mode, 10075-76 value, 10077 import mode, 10078-79 value; mode 0 off, 2 fixed watts), so the
        limit also holds if Home Assistant is down. Cautious by design: a limit HomePower did not write (an installer's
        grid-code limit) is only ever tightened, never raised or switched off; nothing that is already right is written.
        `mine` holds the limits HomePower itself wrote ({"export": W, "import": W}, kept across restarts by the caller and
        updated here): one of those still in place follows HomePower's setting up as well as down, and is switched off
        again when HomePower's limit is cleared. `orig` ({"export": [mode, W], ...}, kept with `mine`) holds what a slot had
        before HomePower first wrote it: clearing HomePower's limit puts exactly that back (an installer's looser limit, or
        off), not simply "off". Returns what it changed."""
        if self._order is None:
            return []             # the 32-bit word order is not known yet: never write a number that could be misread
        mine = mine if mine is not None else {}
        orig = orig if orig is not None else {}
        hold = await self.client.read_holding(10074, 6)
        order, changed = self._order, []
        rated: list[int | None] = []

        async def watts(m: int, v: int) -> int | None:
            """A limit slot's value in watts: mode 1 is percent of its rated power (10124), read once; unknown: None."""
            if m != 1:
                return v
            if not rated:
                try:
                    r = await self.client.read_input(10124, 2)
                    rated.append(to_u32(r[0], r[1], order) or None)
                except ModbusError:
                    rated.append(None)
            return round(v * rated[0] / 100) if rated[0] else None

        for label, base, want in (("export", 0, export_w), ("import", 3, import_w)):
            if want and want > X1_LIMIT_MAX_W:
                want = None      # more than the X1's limit takes (Anker's own tools stop at 30 kW): not mirrored, as if none
            mode, cur = hold[base], to_u32(hold[base + 1], hold[base + 2], order)
            ours = mode == 2 and mine.get(label) == cur          # still the value HomePower wrote: nobody has changed it since
            if mine.get(label) is not None and not ours:
                mine.pop(label, None)                            # changed in the app or by an installer since: no longer ours
                orig.pop(label, None)
            if not want or want <= 0:
                if ours:                                         # HomePower's limit was cleared: put back what was there before
                    was = orig.get(label)
                    if isinstance(was, list) and len(was) == 2 and was[0] != 0:
                        await self.client.write_multiple(10074 + base + 1, from_i32(int(was[1]), order))
                        await self.client.write_register(10074 + base, int(was[0]))
                        changed.append(f"{label} limit back to {was[1]} W" if was[0] == 2 else f"{label} limit back to its own setting")
                    else:                                        # it was off before (or, saved by an older version, not recorded)
                        await self.client.write_register(10074 + base, 0)
                        changed.append(f"{label} limit off")
                    mine.pop(label, None)
                    orig.pop(label, None)
                continue
            was = orig.get(label)
            was_w = await watts(int(was[0]), int(was[1])) if isinstance(was, list) and len(was) == 2 and was[0] != 0 else None
            if ours and isinstance(was, list) and len(was) == 2 and was[0] != 0 and (was[1] or was[0] == 2) and (was_w is None or was_w < want):
                # taken over from someone else's limit (an installer's, often a grid-code one): HomePower's follows its own
                # setting up again, but never above the limit that was there before (#323; a percent one in watts, or left
                # where it is if its watts cannot be known)
                if was_w is None:
                    continue
                want = was_w
            if mode == 2 and cur == want:
                continue
            cur_w = await watts(mode, cur) if mode != 0 else None
            if mode != 0 and (cur or mode == 2) and (cur_w is None or cur_w < want) and not ours:
                continue          # the inverter already has a stricter limit someone else set (0 W fixed: no export at all), or a
                                  # percent one whose watts cannot be known: leave it alone
            if not ours and label not in orig:
                orig[label] = [int(mode), int(cur)]              # what the slot had before HomePower's first write
            if not ours and mode == 2:
                mine[label] = int(want)     # before the write: it may take effect with its answer lost (if it did not, the slot
                                            # does not read this value next time, and is not ours) (#698)
            await self.client.write_multiple(10074 + base + 1, from_i32(int(want), order))
            # HomePower's from here: a slot already in fixed watts has its new value in force even if the mode write fails,
            # and it must still be put back when HomePower's limit is cleared (a slot that was off is not ours next time)
            mine[label] = int(want)
            await self.client.write_register(10074 + base, 2)
            changed.append(f"{label} limit {want} W")
        return changed

    async def scan(self, ranges: tuple[tuple[int, int], ...] = ((10000, 10700), (60000, 60100))) -> dict[str, dict[str, int]]:
        """Read-only dump of raw registers (holding and input) for finding which register an app setting lives in:
        scan, change one setting in the vendor app, scan again and compare. Never writes. A device that does not
        answer a range at all (some stay silent instead of returning an error) is skipped after a few tries."""
        out: dict[str, dict[str, int]] = {"holding": {}, "input": {}}
        for kind, read in (("holding", self.client.read_holding), ("input", self.client.read_input)):
            for lo, hi in ranges:
                addr, silent = lo, 0
                while addr <= hi and silent < 3:
                    n = min(10, hi - addr + 1)
                    try:
                        vals = await read(addr, n)
                        out[kind].update({str(addr + i): v for i, v in enumerate(vals)})
                        silent = 0
                    except ModbusError as err:
                        if err.code is None:      # no reply at all
                            silent += 1
                        else:                     # the device refused this block: try its registers one by one
                            for a in range(addr, addr + n):
                                try:
                                    out[kind][str(a)] = (await read(a, 1))[0]
                                except ModbusError:
                                    pass
                    addr += n
        return out

    async def reserve(self) -> Reserve | None:
        """A Solarbank's backup reserve (#788), read now: 60002, between the discharge limit (60001) and the charge limit (60000)
        (60003 says whether it is on, read-only: switched through Anker's cloud, #791). An X1 has it in the cloud alone (manager_reserve)."""
        if self.config.extra.get("house_meter"):
            return None
        regs = await self.read_registers([60000, 60001, 60002, 60003])
        level, caps = percent(regs.get("60002")), (await self.read_registers([32775])).get("32775")
        if level is None or (caps is not None and not caps >> 2 & 1):
            return None
        on = None if regs.get("60003") is None else regs["60003"] == 1
        self._limits = (regs.get("60000"), regs.get("60001"), level, bool(on))      # (as fresh for the figures that count down to it)
        return Reserve(level, percent(regs.get("60001")) or 0, max(1, (percent(regs.get("60000")) or 100) - 1), on=on, locked="" if on is not None else NO_SWITCH)

    def soc_limits(self) -> tuple[int | None, int | None]:
        """Its charge and discharge limits as last read (None: not known)."""
        high, low, *_ = self._limits or (None, None)
        return percent(high), percent(low)

    def kept_back(self) -> int:
        """The charge its own settings stop it discharging at (its limits, read with the slow readings)."""
        _, low, reserve, on = self._limits or (None, None, None, False)
        return max(percent(low) or 0, (percent(reserve) or 0) if on else 0)

    async def set_reserve(self, level: int, on: bool | None = None) -> None:
        await self.client.write_register(60002, level)

    async def read_registers(self, addrs: list[int], span: int = 20) -> dict[str, int]:
        """Read-only: the current value of the given registers (the holding copy, or the input copy if refused).
        Nearby addresses are read together, `span` at most; a block the device refuses is retried register by register."""
        from ..core.device_details import blocks, most

        out: dict[str, int] = {}
        silent = 0
        for run in blocks(sorted(set(int(a) for a in addrs))[:most(span)], span):
            if silent >= 3:        # the device ignores these addresses: stop waiting on each one (the connection is shared)
                break
            left = list(run)
            for read in (self.client.read_holding, self.client.read_input):
                if not left:
                    break
                try:
                    vals = await read(left[0], left[-1] - left[0] + 1)
                    out.update({str(left[0] + i): v for i, v in enumerate(vals) if left[0] + i in left})
                    left = []
                except ModbusError as err:
                    if err.code is None:       # no reply: try the other kind of register
                        silent += 1
                        continue
                    for a in list(left):       # refused as a block: one by one
                        try:
                            out[str(a)] = (await read(a, 1))[0]
                            left.remove(a)
                        except ModbusError:
                            pass
        return out

    async def keepalive(self) -> None:
        """Re-send the current setpoint unchanged so the device's comms watchdog (X1) stays fed."""
        hold = await self.client.read_holding(REG_HOLD_BASE, REG_HOLD_COUNT)
        if hold[MODE_REG - REG_HOLD_BASE] == MODE_THIRD_PARTY:
            i = SETPOINT_REG - REG_HOLD_BASE
            await self.client.write_multiple(SETPOINT_REG, hold[i:i + 2])

    # ----------------------------------------------------------------- write
    async def _set_setpoint(self, watts: int) -> None:
        await self.client.write_multiple(SETPOINT_REG, from_i32(watts, self._order or "big"))
        self._told = watts
        self._echo_seen.clear()

    async def apply(self, desired: Desired) -> None:
        caps, extra = self.config.caps, self.config.extra
        hold = await self.client.read_holding(REG_HOLD_BASE, REG_HOLD_COUNT)
        cur_mode = hold[MODE_REG - REG_HOLD_BASE]

        if desired.mode in (Mode.CHARGE, Mode.DISCHARGE):
            if self._order is None:   # learn the 32-bit word order before the first non-zero setpoint
                self._learn_order(await self.client.read_input(REG_BASE, REG_COUNT), hold)
            if self._order is None:
                raise ModbusError("the battery's 32-bit word order is not known yet (all readings are zero), "
                                  "so no setpoint was sent; it is learned automatically once the battery reports power")
            limit = caps.max_charge_w if desired.mode is Mode.CHARGE else caps.max_discharge_w
            watts = desired.power_w if desired.power_w is not None else limit
            desired = Desired(desired.mode, int(max(0, min(watts, limit))), desired.target_soc, desired.reserve_soc)

        if desired.mode is Mode.AUTO:
            if cur_mode == MODE_THIRD_PARTY:
                if self._restore in (None, MODE_THIRD_PARTY):
                    # The mode it had before is not known (it is saved when HomePower takes control, so this is someone
                    # else's third-party control, or a takeover from before that was saved). Never write a made-up mode.
                    # The power HomePower itself set is taken back, or the battery would go on with it until it is full or empty
                    # (#825); one that somebody has changed since is theirs.
                    if self._told and (self._echo_live or self._i32(hold, SETPOINT_REG, REG_HOLD_BASE) == self._told):
                        await self._set_setpoint(0)
                    if not self._warned_unknown:
                        self._warned_unknown = True
                        _LOGGER.warning("%s: in third-party control, but HomePower does not know the mode it had before, so it is "
                                        "left as it is: choose its work mode in the Anker app if it should run itself again",
                                        self.config.device_id)
                    return
                await self._set_setpoint(0)
                self._told = None
                await self._put_back_watchdog()
                await self.client.write_register(MODE_REG, self._restore)
                if self.config.extra.get("house_meter") and self._restore in APP_RUN_MODES:
                    self.app_mode_handback = (self._restore, time.monotonic())
                self._restore = None
            elif self._restore is not None:
                # Out of third-party control already (someone chose another mode in the app, or the X1's watchdog fired):
                # that mode is kept, but HomePower's own watchdog value is still undone.
                await self._put_back_watchdog()
                self._restore = None
            return

        if cur_mode != MODE_THIRD_PARTY:  # taking control: remember what to hand back to (read just above; saved across restarts)
            wd = None
            if extra.get("watchdog"):
                try:
                    wd = (await self.client.read_holding(WATCHDOG_REG, 1))[0]      # the user's own, put back on hand-back
                except ModbusError as err:
                    if err.code is None:
                        raise
                    wd = self._watchdog_left
                    _LOGGER.warning("%s: could not read the comms watchdog, so it will not be put back: %s", self.config.device_id, err)
            if wd == WATCHDOG_SECONDS and self._watchdog_left is not None:
                wd = self._watchdog_left        # still HomePower's own
            self._watchdog_orig = wd
            self._restore = cur_mode
            self.app_mode_handback = None
            self._warned_unknown = False
            await self.client.write_register(MODE_REG, MODE_THIRD_PARTY)
            if extra.get("watchdog"):
                try:
                    await self.client.write_register(WATCHDOG_REG, WATCHDOG_SECONDS)
                except ModbusError as err:  # non-fatal: the safety net is optional
                    _LOGGER.warning("%s: could not set comms watchdog: %s", self.config.device_id, err)

        if desired.mode is Mode.HOLD:
            await self._set_setpoint(0)
        elif desired.mode is Mode.CHARGE:
            await self._set_setpoint(-int(desired.power_w if desired.power_w is not None else caps.max_charge_w))
        else:
            await self._set_setpoint(int(desired.power_w if desired.power_w is not None else caps.max_discharge_w))
