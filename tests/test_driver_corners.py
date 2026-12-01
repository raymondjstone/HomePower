"""Drivers and the network scan when the other side misbehaves: replies that do not match, are cut short, or never come."""
import asyncio
import errno
import struct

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
        assert e.value.reason == "garbage"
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
