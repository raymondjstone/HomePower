"""Drivers and the network scan when the other side misbehaves: replies that do not match, are cut short, or never come."""
import asyncio
import errno
import struct
import time

import pytest

from hp.drivers import discovery, portscan
from hp.drivers.modbus import ModbusError, ModbusTcpClient, describe_failure


async def _server(reply):
    """A Modbus TCP server that answers each request with reply(tid, unit, pdu) -> bytes."""
    async def handle(r, w):
        try:
            while True:
                tid, _p, ln, unit = struct.unpack(">HHHB", await r.readexactly(7))
                pdu = await r.readexactly(ln - 1)
                w.write(reply(tid, unit, pdu))
                await w.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            w.close()
    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1]


def _frame(tid, unit, body):
    return struct.pack(">HHHB", tid, 0, len(body) + 1, unit) + body


def test_a_reply_to_another_request_is_not_taken_as_this_one():
    async def go():
        srv, port = await _server(lambda tid, unit, pdu: _frame((tid + 1) & 0xFFFF, unit, bytes([4, 2, 0, 1])))
        c = ModbusTcpClient("127.0.0.1", port, timeout=0.3, patience=0.3)
        with pytest.raises(ModbusError) as e:
            await c.read_input(10000, 1)
        assert e.value.reason == "out_of_step" and "reply was to another request" in describe_failure(e.value)   # a Modbus device all the same (#542)
        await c.close(); srv.close()
    asyncio.run(go())


def test_a_late_reply_to_an_earlier_request_is_passed_over():
    async def go():
        # each request is answered twice: the second copy is read first by the next request, which skips it (#640)
        srv, port = await _server(lambda tid, unit, pdu: _frame(tid, unit, bytes([4, 2, 0, tid & 0xFF])) * 2)
        c = ModbusTcpClient("127.0.0.1", port, timeout=0.3, patience=0.3)
        assert await c.read_input(10000, 1) == [1]
        assert await c.read_input(10000, 1) == [2]
        assert await c.read_input(10000, 1) == [3]
        await c.close(); srv.close()
    asyncio.run(go())


def test_a_request_cut_off_by_a_time_limit_is_not_followed_on_the_same_connection():
    async def go():
        conns = []

        async def handle(r, w):
            conns.append(w)
            try:
                while True:
                    tid, _p, ln, unit = struct.unpack(">HHHB", await r.readexactly(7))
                    await r.readexactly(ln - 1)
                    if tid == 1:
                        await asyncio.sleep(0.2)                       # slower than the caller's limit; half the reply comes later
                        w.write(_frame(tid, unit, bytes([4, 2, 0, 9]))[:9])
                    else:
                        w.write(_frame(tid, unit, bytes([4, 2, 0, 7])))
                    await w.drain()
            except (asyncio.IncompleteReadError, ConnectionError):
                pass
            finally:
                w.close()
        srv = await asyncio.start_server(handle, "127.0.0.1", 0)
        c = ModbusTcpClient("127.0.0.1", srv.sockets[0].getsockname()[1], timeout=1, patience=1)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(c.read_input(10000, 1), 0.1)
        assert c._w is None                                            # the cut-off connection is not kept
        await asyncio.sleep(0.3)                                       # the half reply arrives on the old connection
        assert await c.read_input(10000, 1) == [7]                     # read on a fresh one, never the half reply (#641)
        assert len(conns) == 2
        await c.close(); srv.close()
    asyncio.run(go())


def test_a_battery_that_only_sends_late_replies_is_out_of_step():
    async def go():
        srv, port = await _server(lambda tid, unit, pdu: _frame((tid - 1) & 0xFFFF, unit, bytes([4, 2, 0, 1])) * 9)
        c = ModbusTcpClient("127.0.0.1", port, timeout=0.3, patience=0.3)
        with pytest.raises(ModbusError) as e:
            await c.read_input(10000, 1)
        assert e.value.reason == "out_of_step"
        await c.close(); srv.close()
    asyncio.run(go())


def test_a_reply_with_fewer_registers_than_asked_for():
    async def go():
        srv, port = await _server(lambda tid, unit, pdu: _frame(tid, unit, bytes([4, 2, 0, 1])))     # one register, two asked
        c = ModbusTcpClient("127.0.0.1", port, timeout=0.3)
        with pytest.raises(ModbusError, match="short response"):
            await c.read_input(10000, 2)
        await c.close(); srv.close()
    asyncio.run(go())


def test_a_host_the_network_says_is_not_there(monkeypatch):
    async def nowhere(*a, **k):
        raise OSError(errno.EHOSTUNREACH, "No route to host")
    monkeypatch.setattr(asyncio, "open_connection", nowhere)

    async def go():
        c = ModbusTcpClient("10.9.9.9", 502, timeout=0.2)
        with pytest.raises(ModbusError) as e:
            await c.read_input(10000, 1)
        assert e.value.reason == "unreachable" and "not there" in describe_failure(e.value)
    asyncio.run(go())


def test_scan_something_that_answers_but_is_neither_battery_nor_meter():
    async def go():
        def reply(tid, unit, pdu):
            fc, addr, n = struct.unpack(">BHH", pdu[:5])
            regs = [500] * n if addr == 10000 else [0] * n                 # a "charge level" of 500%, and no meter text
            return _frame(tid, unit, bytes([fc, 2 * n]) + struct.pack(f">{n}H", *regs))
        srv, port = await _server(reply)
        assert await discovery.probe_host("127.0.0.1", port) is None
        srv.close()
    asyncio.run(go())


def test_scan_survives_a_device_that_breaks_the_reader(monkeypatch):
    async def boom(self, addr, count):
        raise RuntimeError("an inverter answered with something odd")
    monkeypatch.setattr(ModbusTcpClient, "read_input", boom)
    assert asyncio.run(discovery.probe_host("127.0.0.1", 1)) is None


def test_scan_finds_a_battery_whose_quick_check_connection_fails_to_close(monkeypatch):
    # the cheap TCP check before the Modbus probe: the device resets that connection as it is closed. Not a reason to skip
    # the address, the battery is still probed and found.
    class Writer:
        closed = False

        def close(self):
            Writer.closed = True

        async def wait_closed(self):
            raise ConnectionResetError("reset by peer")

    async def opened(host, port):
        return object(), Writer()

    async def probe(host, port, unit):
        return {"host": host, "port": port, "model": "A17C5", "serial": "S1", "x1": False}
    monkeypatch.setattr(asyncio, "open_connection", opened)
    monkeypatch.setattr(discovery, "probe_host", probe)
    found = asyncio.run(discovery.scan(["192.168.1.40"]))
    assert found == [{"host": "192.168.1.40", "port": 502, "model": "A17C5", "serial": "S1", "x1": False}] and Writer.closed


def test_port_scan_a_name_that_does_not_resolve(monkeypatch):
    async def nothing(*a, **k):
        return []

    async def go():
        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", nothing)
        with pytest.raises(ValueError, match="could not find"):
            await portscan.check_host("nas.local")
    asyncio.run(go())


def test_closing_a_connection_that_will_not_finish_closing_does_not_hang(monkeypatch):
    import time
    from hp.drivers import modbus as M

    class Stuck:
        def close(self):
            self.closed = True

        async def wait_closed(self):
            await asyncio.sleep(3600)                 # never finishes (the hang seen on Windows)

    async def go():
        monkeypatch.setattr(M, "CLOSE_WAIT_S", 0.2)
        c = ModbusTcpClient("127.0.0.1", 1)
        c._w, c._r = Stuck(), object()
        t = time.monotonic()
        await c.close()
        assert time.monotonic() - t < 2 and c._w is None and c._r is None
    asyncio.run(go())


def test_closing_a_connection_whose_close_waiter_was_cancelled_is_not_a_cancellation_of_the_read(monkeypatch):
    # #682: a battery gone quiet, its close never finishing, the waiter cancelled: wait_closed raises CancelledError although
    # nothing cancelled this task. It ended every update of every battery, all shown unavailable with nothing in the log.
    class Cancelled:
        def close(self):
            self.closed = True

        async def wait_closed(self):
            raise asyncio.CancelledError

    async def go():
        c = ModbusTcpClient("127.0.0.1", 1)
        w = Cancelled()
        c._w, c._r = w, object()
        await c.close()
        assert c._w is None and c._r is None and w.closed

    asyncio.run(go())


def test_closing_while_the_read_itself_is_being_cancelled_still_stops(monkeypatch):
    # an unload or a time limit cancelling this task during the close: that cancellation is not swallowed
    from hp.drivers import modbus as M

    started = asyncio.Event()

    class Slow:
        def close(self):
            pass

        async def wait_closed(self):
            started.set()
            await asyncio.sleep(3600)

    async def go():
        monkeypatch.setattr(M, "CLOSE_WAIT_S", 60)
        c = ModbusTcpClient("127.0.0.1", 1)
        c._w, c._r = Slow(), object()
        task = asyncio.ensure_future(c.close())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert c._w is None

    asyncio.run(go())


def test_a_read_cut_off_while_a_dead_connection_will_not_close_is_never_a_cancellation(monkeypatch):
    # the X1 seen live (#682): it took the connection, never answered, and the close never finished. Every read under a time
    # limit ends in a timeout or a Modbus error, never a CancelledError of its own.
    from hp.drivers import modbus as M

    async def handler(r, w):
        await asyncio.sleep(3600)

    async def go():
        monkeypatch.setattr(M, "CLOSE_WAIT_S", 0.3)
        monkeypatch.setattr(asyncio.StreamWriter, "close", lambda self: None)       # a dead peer: the close never finishes
        srv = await asyncio.start_server(handler, "127.0.0.1", 0)
        c = ModbusTcpClient("127.0.0.1", srv.sockets[0].getsockname()[1], timeout=0.2)
        seen = set()
        for limit in (0.42, 0.45, 0.48, 0.51, 0.54, 0.57, 0.6, 0.66, 0.72):
            try:
                await asyncio.wait_for(c.read_input(0, 2), limit)
            except asyncio.CancelledError:
                seen.add("cancelled")
            except (asyncio.TimeoutError, M.ModbusError) as err:
                seen.add(type(err).__name__)
        srv.close()
        assert "cancelled" not in seen, seen

    asyncio.run(go())


def test_a_battery_that_went_quiet_is_read_again_once_it_answers_and_its_dead_connections_are_dropped(monkeypatch):
    # #685, after the X1 seen live (#682): it took connections and never answered, and each close never finished (Python kept
    # the socket open, still sending). Once the battery answers again, the next read works, and none of the dead connections is
    # left open on the battery's side, where they could use up the few it takes.
    import struct as _s

    from hp.drivers import modbus as M

    state = {"answer": False, "open": 0}

    async def handler(r, w):
        state["open"] += 1
        try:
            while True:
                head = await r.readexactly(7)
                tid, _p, length, unit = _s.unpack(">HHHB", head)
                await r.readexactly(length - 1)
                if state["answer"]:
                    w.write(_s.pack(">HHHB", tid, 0, 7, unit) + bytes([4, 4]) + _s.pack(">HH", 11, 22))
                    await w.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            state["open"] -= 1

    async def go():
        monkeypatch.setattr(M, "CLOSE_WAIT_S", 0.2)
        real_close = asyncio.StreamWriter.close
        monkeypatch.setattr(asyncio.StreamWriter, "close", lambda self: None)     # a dead peer: no close ever finishes
        srv = await asyncio.start_server(handler, "127.0.0.1", 0)
        c = ModbusTcpClient("127.0.0.1", srv.sockets[0].getsockname()[1], timeout=0.2)
        for limit in (0.3, 0.45, 0.6, 1.0):                   # quiet: cut off by the time limit, or no reply
            with pytest.raises((asyncio.TimeoutError, M.ModbusError)):
                await asyncio.wait_for(c.read_input(0, 2), limit)
        await asyncio.sleep(0.2)
        assert state["open"] == 0, state                      # every dead connection dropped, none left on the battery
        state["answer"] = True
        assert await asyncio.wait_for(c.read_input(0, 2), 2) == [11, 22]
        monkeypatch.setattr(asyncio.StreamWriter, "close", real_close)
        await c.close()
        srv.close()

    asyncio.run(go())


def test_dropping_a_connection_that_is_already_gone_is_quiet():
    from hp.drivers import modbus as M

    class Gone:
        def abort(self):
            raise OSError("already closed")

    class W:
        transport = Gone()

    M._abort(W())                                         # no error: there was nothing left to drop


# ---------------------------------------------------------------- one connection for each address and port (#1006)

async def _one_client_gateway(silent=()):
    """An RS485 gateway: one client at a time (a second is dropped), several inverters behind it by unit id."""
    seen = {"open": 0, "most": 0, "all": 0, "refused": 0, "busy": 0, "overlap": 0}

    async def handle(r, w):
        if seen["open"]:
            seen["refused"] += 1
            w.close()
            return
        seen["open"] += 1
        seen["all"] += 1
        try:
            while True:
                tid, _p, ln, unit = struct.unpack(">HHHB", await r.readexactly(7))
                await r.readexactly(ln - 1)
                if unit in silent:
                    continue
                await asyncio.sleep(0.01)
                w.write(_frame(tid, unit, bytes([3, 2, 0, unit])))
                await w.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            seen["open"] -= 1
            w.close()
    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1], seen


def test_two_inverters_behind_one_gateway_share_its_one_connection():
    async def go():
        srv, port, seen = await _one_client_gateway()
        a, b = ModbusTcpClient("127.0.0.1", port, 1, timeout=1), ModbusTcpClient(" 127.0.0.1", port, 2, timeout=1)
        got = await asyncio.gather(*(c.read_holding(100, 1) for _ in range(5) for c in (a, b)))
        assert got == [[1], [2]] * 5 and seen["all"] == 1 and seen["refused"] == 0
        # one of them saved again (its reader replaced) or deleted: the other's connection stays
        await a.close()
        assert a._w is not None and await b.read_holding(100, 1) == [2] and seen["all"] == 1
        again = ModbusTcpClient("127.0.0.1", port, 1, timeout=1)
        assert await again.read_holding(100, 1) == [1] and seen["all"] == 1
        await again.close()
        await b.close()                                     # the last one: closed
        assert b._w is None
        await asyncio.sleep(0.05)
        assert seen["open"] == 0
        srv.close()
    asyncio.run(go())


def test_an_inverter_that_does_not_answer_leaves_the_other_behind_its_gateway_readable():
    async def go():
        srv, port, seen = await _one_client_gateway(silent=(1,))
        a, b = (ModbusTcpClient("127.0.0.1", port, u, timeout=0.1, patience=0.2) for u in (1, 2))
        bad, good = await asyncio.gather(a.read_holding(100, 1), b.read_holding(100, 1), return_exceptions=True)
        assert isinstance(bad, ModbusError) and bad.reason == "no_reply" and good == [2]
        await a.close(); await b.close(); srv.close()
    asyncio.run(go())


def test_a_client_closed_while_the_other_waits_its_turn_leaves_the_connection_to_it():
    async def go():
        srv, port, seen = await _one_client_gateway()
        a, b = ModbusTcpClient("127.0.0.1", port, 1, timeout=1), ModbusTcpClient("127.0.0.1", port, 2, timeout=1)
        await a.read_holding(100, 1)
        first, second = asyncio.create_task(a.read_holding(100, 1)), asyncio.create_task(b.read_holding(100, 1))
        await asyncio.sleep(0)
        await a.close()
        assert await first == [1] and await second == [2] and seen["all"] == 1
        await b.close(); srv.close()
    asyncio.run(go())


def test_the_network_scan_asks_over_a_connection_of_its_own():
    a, b = ModbusTcpClient("192.0.2.1"), ModbusTcpClient("192.0.2.1", shared=False)
    assert a._link is not b._link and a._link is ModbusTcpClient("192.0.2.1", 502, 9)._link
    assert a._link is not ModbusTcpClient("192.0.2.1", 503)._link


def test_a_busy_device_or_a_lost_frame_behind_a_gateway_is_asked_once_more():
    # #1008
    async def go():
        for code, times, want in ((6, 1, [7]), (11, 1, [7]), (11, 9, 11), (2, 1, 2)):
            asked = []

            def reply(tid, unit, pdu):
                asked.append(pdu)
                return _frame(tid, unit, bytes([0x83, code]) if len(asked) <= times else bytes([3, 2, 0, 7]))
            srv, port = await _server(reply)
            c = ModbusTcpClient("127.0.0.1", port, timeout=0.3, patience=0.3)
            try:
                got = await c.read_holding(1, 1)
            except ModbusError as err:
                got = err.code
            assert got == want and len(asked) == (1 if code == 2 else 2), (code, times, got, len(asked))
            await c.close(); srv.close()
    asyncio.run(go())


def test_an_inverter_that_is_off_behind_a_gateway_does_not_hold_up_the_others():
    # #1006: they share the line. Off, it is asked once and briefly, with the long wait again every tenth time
    async def go():
        answers, asked = {1}, []

        def reply(tid, unit, pdu):
            asked.append(unit)
            return _frame(tid, unit, bytes([3, 2, 0, 7])) if unit in answers else b""
        srv, port = await _server(reply)
        on, off = (ModbusTcpClient("127.0.0.1", port, unit=u, timeout=0.1, patience=0.4) for u in (1, 2))

        async def lost():
            t = time.monotonic()
            with pytest.raises(ModbusError):
                await off.read_holding(1, 1)
            return time.monotonic() - t
        try:
            assert await on.read_holding(1, 1) == [7]
            took = [await lost() for _ in range(11)]
            assert took[0] > 0.45 and max(took[1:10]) < 0.35 and took[10] > 0.35, took
            assert await on.read_holding(1, 1) == [7]
            answers.add(2)
            assert await off.read_holding(1, 1) == [7] and off._silent == 0
            answers.discard(2)
            await on.close()                                      # alone on the line: waited for as ever
            await lost()
            assert await lost() > 0.35
        finally:
            await on.close(); await off.close(); srv.close()
    asyncio.run(go())
