"""What the vendor Modbus TCP drivers share (#455-#468): the connection, reading into Actual, the battery's sheet, and
remembering the battery's own settings so Auto can put them back.

Each vendor driver says how to read (`_read`), how to identify the battery (`_probe`) and how to command it (`_command`);
this class keeps one persistent connection (inverters that take a single Modbus client refuse a second one, and some refuse
connections for a while after rapid reconnects), turns a failed read into "offline" with the reason, and adds the setup hint
to a failed probe.

Commands that expire on the battery's side (a dispatch or remote-control timeout: the battery returns to its own control by
itself when Home Assistant stops) are sent again by `renew` while HomePower holds the battery, every `REFRESH_S`; the
controller calls it only while it may write (not paused, control on), so a pause lets the command run out (#492).
"""
from __future__ import annotations
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import logging
import time

from ..core.models import Actual, Desired, DeviceConfig, Mode
from ..core.reconcile import UNSAID, other_level
from ..core.reserve import Reserve, percent
from .modbus import PASSING, ModbusError, ModbusTcpClient, describe_failure, known_down, to_text

_LOGGER = logging.getLogger(__name__)


def s16(v: int) -> int:
    return v - 0x10000 if v & 0x8000 else v


def u32(regs: list[int], i: int = 0, order: str = "big") -> int:
    a, b = regs[i], regs[i + 1]
    return (a << 16) | b if order == "big" else (b << 16) | a


def s32(regs: list[int], i: int = 0, order: str = "big") -> int:
    v = u32(regs, i, order)
    return v - (1 << 32) if v & 0x80000000 else v


def words32(value: int, order: str = "big") -> list[int]:
    v = int(value) & 0xFFFFFFFF
    hi, lo = v >> 16, v & 0xFFFF
    return [hi, lo] if order == "big" else [lo, hi]


def text(regs: list[int]) -> str | None:
    return to_text(regs) or None


def pct(v: float | None) -> float | None:
    """A charge level: anything outside 0-100 is no reading."""
    return v if v is not None and 0 <= v <= 100 else None


def coldest(low: float | None, high: float | None) -> float | None:
    """The temperature that decides about charging in the cold: the coldest cell's (#986). A battery without that register answers
    0 (or nothing), and one above the hottest is no reading either: the hottest then, as the only one there is."""
    return high if low is None or low == 0 or (high is not None and low > high) else low


SUN_W = 50.0             # solar worth taking into account
SUN_REFRESH_S = 9.0      # with it, a command worked out from it is worked out again this often
FULL_PCT = 98.0          # from here a battery takes hardly any surplus
BUSY_TIMES = 10          # so often a block may be answered with "busy" before it counts as one the inverter does not have
KEPT_EVERY_S = 600.0     # the reserve set in the inverter is read this often, and at once after a change from here


def ac_side(mode: Mode, watts: int, solar_w: float | None, house_w: float | None, soc: float | None) -> int:
    """What a hybrid inverter's AC side has to give (+ out) for its battery to do what is asked, its own solar on top (#1001).
    Hold: the solar covers the house, and what is left of it goes into the battery, unless that is full or the house's use is
    not known: then all of it goes out, and the battery rests."""
    sun = solar_w if solar_w is not None and solar_w >= SUN_W else 0.0
    if mode is Mode.HOLD:
        spare = house_w is not None and house_w > 0 and (soc is None or soc < FULL_PCT)
        return int(min(sun, house_w) if spare and house_w is not None else sun)
    return int(sun + (watts if mode is Mode.DISCHARGE else -watts))


class VendorModbusDriver:
    PORT = 502
    UNIT = 1
    SETTLE_S = 0.0                    # quiet time after connecting (see ModbusTcpClient.settle)
    REFRESH_S = 0.0                   # >0: a command the battery lets expire is sent again this often while held
    PROBE_HINT = ""                   # added to a failed probe: where to switch Modbus TCP on
    QUOTA_NAMES: dict[str, tuple[str, str, str]] = {}   # the battery's sheet: key -> (name, unit, kind)
    # the backup reserve (#788): (holding register, what 1 % is in it, lowest, highest, step); None: this make has none known
    RESERVE: tuple[int, int, int, int, int] | None = None
    RESERVE_MANY = True                # written with function 16, as the make's other settings are; False: 6

    def __init__(self, config: DeviceConfig, client: ModbusTcpClient | None = None, orig: dict[str, Any] | None = None,
                 on_orig: Callable[[dict[str, Any] | None], None] | None = None) -> None:
        self.config = config
        c = config.extra["connection"]
        self.conn: dict[str, Any] = c
        self.client = client or ModbusTcpClient(c["host"], int(c.get("port") or self.PORT), int(c.get("unit_id", self.UNIT)),
                                                settle=self.SETTLE_S)
        self.last_quota: dict[str, Any] = {}
        self.last_error: str | None = None
        self.orig: dict[str, Any] | None = dict(orig) if isinstance(orig, dict) and orig else None
        self._on_orig = on_orig
        self._held: Desired | None = None     # the last command sent while HomePower holds the battery (None: handed back)
        self._sent_at = 0.0
        self._kept, self._kept_at = 0, float("-inf")      # the charge its own reserve keeps back, and when that was read (#1137)
        self._busy: dict[int, int] = {}       # the blocks asked for once: how often that was answered with "busy"
        self._top: int | None = None          # the hardware's most, where the battery's limit is set above it (#760)

    async def close(self) -> None:
        await self.client.close()

    def remember(self, value: dict[str, Any] | None) -> None:
        """The battery's own settings before HomePower changed them (None: handed back), kept across a restart."""
        self.orig = dict(value) if value else None
        if self._on_orig is not None:
            try:
                self._on_orig(self.orig)
            except Exception:  # noqa: BLE001 - failing to save must never stop a command
                _LOGGER.debug("could not save the battery's own settings", exc_info=True)

    # ------------------------------------------------------------------ for the vendor drivers
    async def holding(self, addr: int, count: int) -> list[int]:
        return await self.client.read_holding(addr, count)

    async def inputs(self, addr: int, count: int) -> list[int]:
        return await self.client.read_input(addr, count)

    async def optional(self, fn: Callable[[int, int], Any], addr: int, count: int) -> list[int] | None:
        """A block not every model or firmware has: an exception reply is None, a dropped link still fails the read."""
        try:
            regs: list[int] = await fn(addr, count)
            return regs
        except ModbusError as err:
            if err.code is None:
                raise
            return None

    async def once(self, fn: Callable[[int, int], Any], addr: int, count: int) -> tuple[list[int] | None, bool]:
        """A block by which something is decided for good (how large the inverter is, which batteries it has): what it reads, and
        whether that is its answer. Busy is none: to be asked again at the next read, but not for ever, as some gateways say so for
        every block the inverter does not have (#1395)."""
        try:
            return await fn(addr, count), True
        except ModbusError as err:
            if err.code is None:
                raise
            self._busy[addr] = self._busy.get(addr, 0) + 1
            return None, err.code not in PASSING or self._busy[addr] >= BUSY_TIMES

    def watts(self, desired: Desired, top: int = 1_000_000) -> int:
        """The power for Charge / Discharge within the battery's own limit (and the register's), 0 otherwise."""
        if desired.mode not in (Mode.CHARGE, Mode.DISCHARGE):
            return 0
        caps = self.config.caps
        limit = caps.max_charge_w if desired.mode is Mode.CHARGE else caps.max_discharge_w
        self._top = top if top < limit else None
        return int(max(0, min(desired.power_w if desired.power_w is not None else limit, limit, top)))

    # ------------------------------------------------------------------ the backup reserve (#788)
    async def reserve(self) -> Reserve | None:
        if self.RESERVE is None:
            return None
        addr, scale, lo, hi, step = self.RESERVE
        got = await self.optional(self.holding, addr, 1)
        level = percent(got[0] / scale) if got else None
        return None if level is None else Reserve(level, lo, hi, step)

    async def set_reserve(self, level: int, on: bool | None = None) -> None:
        assert self.RESERVE is not None                       # (only ever asked of a battery whose reserve was read)
        addr, value = self.RESERVE[0], level * self.RESERVE[1]
        if self.RESERVE_MANY:
            await self.client.write_multiple(addr, [value])
        else:
            await self.client.write_register(addr, value)
        self._kept_at = float("-inf")

    def kept_back(self) -> int:
        """The charge (%) its own reserve keeps back from everyday use, as last read; 0 where it gives none."""
        return self._kept

    def _keeps(self, r: Reserve) -> int:
        return r.level or 0

    async def _read_kept(self) -> None:
        """The reserve with the slow readings (#1137). A miss leaves the last one: it never makes the battery offline."""
        if time.monotonic() - self._kept_at < KEPT_EVERY_S:
            return
        self._kept_at = time.monotonic()
        try:
            got = await self.reserve()
        except (ModbusError, ValueError) as err:
            _LOGGER.debug("%s: its backup reserve could not be read: %s", self.config.device_id, err)
            return
        self._kept = 0 if got is None else self._keeps(got)

    # ------------------------------------------------------------------ to be provided
    async def _read(self) -> Actual:
        raise NotImplementedError

    async def _probe(self) -> dict[str, Any]:
        raise NotImplementedError

    async def _command(self, desired: Desired) -> None:
        raise NotImplementedError

    # ------------------------------------------------------------------ the driver contract
    async def renew(self) -> None:
        """The held command again, before it runs out on the battery's side. Called by the controller only while it may write
        (not paused, control on): reading never writes (#492)."""
        if self._held is not None and self.REFRESH_S and time.monotonic() - self._sent_at >= self.REFRESH_S:
            await self._command(self._held)
            self._sent_at = time.monotonic()

    def _stop_at(self, desired: Desired) -> float | None:
        """The charge level this make is told to stop at by itself, with a Charge or Discharge (None: it is told none)."""
        return None

    def behind(self, desired: Desired, soc: float | None = None) -> str | None:
        """Why a command the battery reads as following must be sent all the same: it was not sent since the start, so it would
        not be kept going (#1207), or it stops at another charge level (#1208)."""
        if self._held is None:
            return UNSAID if self.REFRESH_S else None
        if desired.mode is Mode.HOLD or self._held.mode is not desired.mode:
            return None
        return other_level(self._stop_at(self._held), self._stop_at(desired), desired.mode, soc)

    async def read(self) -> Actual:
        try:
            actual = await self._read()
        except (ModbusError, ValueError) as err:          # ValueError: a model this driver cannot read (said in the error)
            self.last_error = describe_failure(err)
            _LOGGER.debug("%s read failed: %s", self.config.device_id, err)
            return Actual(online=False, gone=known_down(err))
        self.last_error = None
        if actual.online:
            await self._read_kept()
        return actual if self._top is None else replace(actual, set_power_top_w=self._top)

    async def probe(self) -> dict[str, Any]:
        try:
            info = await self._probe()
        except ModbusError as err:
            raise ModbusError(f"{describe_failure(err)}. {self.PROBE_HINT}".strip(), code=err.code, reason=err.reason) from err
        base: dict[str, Any] = {"soc": None, "power_w": None, "grid_w": None, "pv_w": None, "load_w": None, "ac_w": None,
                                "mode": None, "model": None, "serial": None, "firmware": None, "capacity_wh": None,
                                "max_charge_w": None, "max_discharge_w": None, "min_soc": None, "control": True}
        return {**base, **info}

    async def apply(self, desired: Desired) -> None:
        if desired.mode not in self.config.caps.supported_modes:
            raise ValueError(f"cannot {desired.mode.value}")
        self._held = None                 # (#491) a command that fails part-way never has the previous one renewed over it
        await self._command(desired)
        self._held = None if desired.mode is Mode.AUTO else desired
        self._sent_at = time.monotonic()
