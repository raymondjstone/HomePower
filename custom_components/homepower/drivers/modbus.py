"""Minimal asyncio Modbus TCP client (function codes 03, 04, 06, 16). No third-party packages."""
from __future__ import annotations

from typing import Any

import asyncio
import errno
import struct
import time
import weakref


class ModbusError(Exception):
    def __init__(self, msg: str, code: int | None = None, reason: str | None = None) -> None:
        super().__init__(msg)
        self.code = code  # Modbus exception code, if the device answered with one
        self.reason = reason  # why there was no answer: refused / no_connect / no_reply / closed / garbage / out_of_step


class _BadReply(OSError):
    """Something answered that is not a Modbus TCP reply."""


class _OutOfStep(_BadReply):
    """A Modbus reply, but to another request (a late one, or the battery out of step): a Modbus device all the same (#542)."""


_WHY = {
    "refused": "the battery refused the connection (its Modbus service is not running)",
    "no_connect": "no reply when connecting (the battery is not reachable on the network)",
    "no_reply": "connected, but the battery did not answer in time",
    "closed": "the battery closed the connection",
    "garbage": "something answered that is not a Modbus device",
    "out_of_step": "the battery's reply was to another request (a late or mixed-up reply)",
    "unreachable": "the network reports the battery is not there (host unreachable)",
}

_REFUSED = "device returned exception {}"
_CODES = {              # what the battery answered a request with (#1024)
    1: "the battery does not know what was asked of it", 2: "the battery does not have what was asked for",
    3: "the battery does not take the value sent", 4: "the battery could not do it", 5: "the battery is still busy with it", 6: "the battery is busy",
    10: "the gateway cannot pass the request on to the battery", 11: "the gateway got no answer from the battery behind it (is the unit id right?)",
}

# "no route to the host / network" (this platform's errno, and the Winsock codes): the network itself says nothing is there.
_UNREACHABLE = {errno.EHOSTUNREACH, errno.ENETUNREACH}
_UNREACHABLE_WIN = {10065, 10051, 1231, 1232}


def known_down(err: Exception) -> bool:
    """True when a failure shows the battery is off the network, not merely busy (another Modbus client holding it, a slow
    reply): only then is it shown offline straight away; other failures are shown as stale readings for a while first."""
    return getattr(err, "reason", None) == "unreachable"


def describe_failure(err: Exception) -> str:
    """A plain-words reason for a failed read, for the panel and the log."""
    text = str(err)
    if (code := getattr(err, "code", None)) is not None and text == _REFUSED.format(code):
        text = f"{_CODES.get(code, 'the battery refused what was asked')} (Modbus error {code})"
    return _WHY.get(getattr(err, "reason", None) or "", "") or text


def _signed(v: int) -> int:
    return v - (1 << 32) if v & 0x80000000 else v


def to_u32(a: int, b: int, order: str = "big") -> int:
    """32-bit unsigned from two registers. order="big": first register is the HIGH word."""
    return (a << 16) | b if order == "big" else (b << 16) | a


def to_i32(a: int, b: int, order: str = "big") -> int:
    return _signed(to_u32(a, b, order))


def from_i32(value: int, order: str = "big") -> list[int]:
    v = value & 0xFFFFFFFF
    hi, lo = v >> 16, v & 0xFFFF
    return [hi, lo] if order == "big" else [lo, hi]


def detect_word_order(pairs: list[tuple[int, int]], limit: int = 200_000) -> str | None:
    """Work out which register of a 32-bit pair is the high word.

    A power value in the wrong order looks like millions of watts, so for every non-trivial pair
    the order that gives a plausible magnitude wins. Returns None when the data can't tell
    (e.g. everything is zero).
    """
    big = little = 0
    for a, b in pairs:
        vb, vl = to_i32(a, b, "big"), to_i32(a, b, "little")
        if vb == vl:
            continue
        ok_b, ok_l = abs(vb) <= limit, abs(vl) <= limit
        if ok_b and not ok_l:
            big += 1
        elif ok_l and not ok_b:
            little += 1
    return "big" if big > little else "little" if little > big else None


def to_text(regs: list[int]) -> str:
    raw = b"".join(struct.pack(">H", r) for r in regs)
    return "".join(c for c in raw.decode("latin-1") if c.isprintable()).strip()


def to_text_low_first(regs: list[int]) -> str:
    """Text where each register holds its two characters low byte first (the Anker X1's string registers)."""
    raw = b"".join(struct.pack("<H", r) for r in regs)
    return "".join(c for c in raw.decode("latin-1") if c.isprintable()).strip()


CLOSE_WAIT_S = 3.0
PASSING = (6, 11)    # Modbus exceptions that are no refusal: the device is busy; behind a gateway, it did not answer this once
LONG_EVERY = 10      # one gone quiet on a line others use too gets the long wait at one request in this many
AGAIN_S = 0.3        # ... and how long after one it is asked again
STALE_SKIPS = 4      # late replies to earlier requests passed over before ours (#640)


def _abort(w: Any) -> None:
    """Drop a connection at once. A close waits to send what is still queued, and with a battery gone quiet that never ends:
    the socket stays open, still sending, and the battery may keep the connection and not take the fresh one HomePower opens
    to reconnect (#685)."""
    transport = getattr(w, "transport", None)
    try:
        if transport is not None:
            transport.abort()
        else:
            w.close()
    except Exception:  # noqa: BLE001 - already gone
        pass


class _Link:
    """One TCP connection to one address and port, for every client that asks something there (#1006): two inverters behind one
    RS485 gateway or dongle differ only in their unit id, and many of those take one Modbus client only (or mix two up)."""

    def __init__(self) -> None:
        self.r: Any = None
        self.w: Any = None
        self.tid = 0
        self.lock = asyncio.Lock()
        self.users: weakref.WeakSet[ModbusTcpClient] = weakref.WeakSet()       # who has asked over it and not closed since


_LINKS: weakref.WeakValueDictionary[tuple[str, int], _Link] = weakref.WeakValueDictionary()


def _link(host: str, port: int) -> _Link:
    key = (str(host).strip().lower(), int(port))
    link = _LINKS.get(key)
    if link is None:
        link = _LINKS[key] = _Link()
    return link


class ModbusTcpClient:
    """`shared`: over the one connection of everything HomePower asks at this address and port; False (a network scan's quick
    question): over its own."""

    def __init__(self, host: str, port: int = 502, unit: int = 1, timeout: float = 3.0, patience: float | None = None,
                 settle: float = 0.0, shared: bool = True) -> None:
        self.host, self.port, self.unit, self.timeout = host, port, unit, timeout
        self.settle = settle                # quiet time after connecting before the first request (a Huawei inverter drops one sooner)
        # How long a FRESH connection (or a battery that has been slow to answer) is waited for. A request is never re-sent while a
        # slow reply might still be on its way: a battery busy with its own cloud connection can take several seconds to answer.
        self.patience = patience if patience is not None else 2 * timeout
        self._slow = False                  # the last reply took longer than the short wait
        self._silent = 0                    # requests in a row it has not answered
        self.reply_s: float | None = None   # how long the last reply took
        self._link = _link(host, port) if shared else _Link()
        self._closes = 0                    # how many times it was closed: a connection that opens after a close is let go

    @property
    def _r(self) -> Any:
        return self._link.r

    @_r.setter
    def _r(self, r: Any) -> None:
        self._link.r = r

    @property
    def _w(self) -> Any:
        return self._link.w

    @_w.setter
    def _w(self, w: Any) -> None:
        self._link.w = w

    async def close(self) -> None:
        """Done with it: the connection is closed, unless another client still uses it."""
        self._closes += 1
        self._link.users.discard(self)
        if not self._link.users:
            await self._drop()

    async def _drop(self) -> None:
        w, self._r, self._w = self._w, None, None      # let go first: nothing uses a connection that is being closed
        if w is not None:
            w.close()
            try:
                # a few seconds at most: waiting for the close to finish can hang (seen on Windows when the other end has gone),
                # which would stall a reload or a shutdown; the connection is closed on our side either way
                await asyncio.wait_for(w.wait_closed(), CLOSE_WAIT_S)
            except (OSError, asyncio.TimeoutError):
                _abort(w)
            except asyncio.CancelledError:
                _abort(w)
                # The close's own waiter was cancelled (a close that never finished, with a battery gone quiet), not this task:
                # passed over. Let through, it ended every later update of every battery, silently (#682)
                task = asyncio.current_task()
                if task is not None and task.cancelling():
                    raise

    async def _txn(self, pdu: bytes) -> bytes:
        """One request. "Busy" and a gateway's "no reply from the target" pass by themselves: asked once more (#1008)."""
        try:
            return await self._ask(pdu)
        except ModbusError as err:
            if err.code not in PASSING:
                raise
        await asyncio.sleep(AGAIN_S)
        return await self._ask(pdu)

    async def _ask(self, pdu: bytes) -> bytes:
        link = self._link
        link.users.add(self)                # (before waiting its turn: whoever closes meanwhile leaves the connection open)
        async with link.lock:
            last: Exception | None = None
            reason = "closed"
            body: bytes | None = None
            closes = self._closes
            # one that is off behind a gateway holds up all the others there: asked once, briefly, while it stays quiet (#1006)
            brief = len(link.users) > 1 and self._silent % LONG_EVERY != 0
            for _ in range(2):  # one transparent reconnect
                patient, phase = False, "connect"
                try:
                    fresh = self._w is None
                    if fresh:
                        r, w = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), self.timeout)
                        if self._closes != closes:     # closed (an unload) while connecting: never left open behind it (a
                            w.close()                  # meter that takes one connection would refuse the next one)
                            raise ModbusError(f"{self.host}:{self.port} closed while connecting", reason="closed")
                        self._r, self._w = r, w
                        if self.settle:
                            await asyncio.sleep(self.settle)
                    # An old connection that has gone quiet may simply be dead, so it gets the short wait and then a fresh one. A fresh
                    # connection, or a battery that has been slow to answer, gets the long wait: its request is not sent again meanwhile.
                    wait = self.patience if (fresh or self._slow) and not brief else self.timeout
                    patient, phase = wait > self.timeout, "reply"
                    link.tid = (link.tid + 1) & 0xFFFF
                    reader, writer = self._r, self._w      # (a close meanwhile lets go of both: the request then ends, below)
                    if reader is None or writer is None:
                        raise ModbusError(f"{self.host}:{self.port} closed while connecting", reason="closed")
                    writer.write(struct.pack(">HHHB", link.tid, 0, len(pdu) + 1, self.unit) + pdu)
                    await writer.drain()
                    sent = time.monotonic()
                    for _skip in range(STALE_SKIPS + 1):
                        tid, _proto, length, _unit = struct.unpack(
                            ">HHHB", await asyncio.wait_for(reader.readexactly(7), wait))
                        if not 2 <= length <= 260 or _proto != 0:       # not a Modbus reply (another service on this port, or garbage)
                            raise _BadReply("not a Modbus TCP reply")
                        body = await asyncio.wait_for(reader.readexactly(length - 1), wait)
                        if tid == link.tid:
                            break
                        # A late reply to an earlier request (a battery that answers twice, or one still busy with an earlier
                        # request) is passed over and ours read next; anything else is out of step (#640)
                        if not 0 < (link.tid - tid) & 0xFFFF <= STALE_SKIPS:
                            raise _OutOfStep("transaction id mismatch")
                    else:
                        raise _OutOfStep("transaction id mismatch")
                    self.reply_s = time.monotonic() - sent
                    self._slow, self._silent = self.reply_s > self.timeout, 0
                    break
                except asyncio.CancelledError:
                    # Cut off mid-request (a read stopped by its time limit, an unload): its reply may still come, or be half
                    # read, so the connection is not used again; the next request starts on a fresh one (#641)
                    if self._w is not None:
                        _abort(self._w)
                    self._r = self._w = None
                    raise
                except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError) as err:
                    if self._closes != closes:         # closed while asking (its settings saved, an unload): not opened again (#742)
                        raise ModbusError(f"{self.host}:{self.port} closed while asking", reason="closed") from err
                    last, body = err, None
                    if isinstance(err, _BadReply):
                        reason = "out_of_step" if isinstance(err, _OutOfStep) else "garbage"
                    elif isinstance(err, ConnectionRefusedError):
                        reason = "refused"
                    elif getattr(err, "errno", None) in _UNREACHABLE or getattr(err, "winerror", None) in _UNREACHABLE_WIN:
                        reason = "unreachable"
                    elif isinstance(err, asyncio.TimeoutError):
                        reason = "no_connect" if phase == "connect" else "no_reply"
                    else:
                        reason = "closed"
                    await self._drop()
                    if (patient or brief) and isinstance(err, asyncio.TimeoutError):
                        break      # it had the long wait on a fresh connection: asking again would only double the wait
            if body is None:
                self._silent += reason == "no_reply"
                raise ModbusError(f"{self.host}:{self.port} unreachable: {last!r}", reason=reason)
        if body[0] & 0x80:
            code = body[1] if len(body) > 1 else 0
            raise ModbusError(_REFUSED.format(code), code=code)
        return body

    async def _read(self, fc: int, addr: int, count: int) -> list[int]:
        out: list[int] = []
        while count > 0:
            n = min(count, 125)
            body = await self._txn(struct.pack(">BHH", fc, addr, n))
            if len(body) < 2 + 2 * n:
                raise ModbusError("short response")
            out += list(struct.unpack(f">{n}H", body[2:2 + 2 * n]))
            addr, count = addr + n, count - n
        return out

    async def read_holding(self, addr: int, count: int) -> list[int]:
        return await self._read(3, addr, count)

    async def read_input(self, addr: int, count: int) -> list[int]:
        return await self._read(4, addr, count)

    async def write_single(self, addr: int, value: int) -> None:
        await self._txn(struct.pack(">BHH", 6, addr, value & 0xFFFF))

    async def write_multiple(self, addr: int, values: list[int]) -> None:
        data = struct.pack(f">{len(values)}H", *[v & 0xFFFF for v in values])
        await self._txn(struct.pack(">BHHB", 16, addr, len(values), len(data)) + data)

    async def write_register(self, addr: int, value: int) -> None:
        """Write one register; some devices only accept function 16."""
        try:
            await self.write_single(addr, value)
        except ModbusError as err:
            if err.code != 1:  # 1 = illegal function
                raise
            await self.write_multiple(addr, [value])
