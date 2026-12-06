"""The Tibber Pulse: its bridge's SML frames read into one reading (core/tibber.py), built here with a small SML
encoder as a meter sends them (a GetList response of OBIS entries: unit, scaler, value), long and short lengths, odd and
broken frames; and the client (drivers/tibber_api.py) against a fake web session: the firmware's two addresses, the
password sent as basic auth, and each answer (a frame, refused, web server off, an outage, no answer)."""
import asyncio

import aiohttp
import pytest
from core import tibber as tb
from hp.drivers import tibber_api as A

NONE = b"\x01"


def octet(b):
    n = len(b) + 1
    return bytes([n]) + b if n < 16 else bytes([0x80 | (n + 1) >> 4, (n + 1) & 0x0F]) + b


def num(v, size, signed):
    return bytes([(0x50 if signed else 0x60) | (size + 1)]) + v.to_bytes(size, "big", signed=signed)


def lst(*items):
    return bytes([0x70 | len(items)]) + b"".join(items)


def entry(obis, unit, scaler, value, size=4, signed=True):
    return lst(octet(bytes.fromhex(obis)), NONE, NONE, num(unit, 1, False), num(scaler, 1, True), num(value, size, signed), NONE)


def frame(*entries, cut=False):
    body = lst(octet(b"\x00\x01"), num(0, 1, False), num(0, 1, False),
               lst(num(0x0701, 2, False), lst(NONE, octet(b"server-id-is-long!"), NONE, NONE, lst(*entries), NONE, NONE)),
               num(0x1234, 2, False)) + b"\x00"
    if cut:
        body = body[:-12]
    return tb._START + body + b"\x00\x00" + tb._END + b"\x02\x00\x00"


def test_a_meters_frame():
    data = frame(entry(tb.IMPORT, 30, -1, 123456789), entry(tb.EXPORT, 30, 0, 5000, size=2, signed=False),
                 entry(tb.POWER, 27, 0, -678), entry(tb.PHASES[1], 27, 0, -700), entry(tb.PHASES[3], 27, 0, 22),
                 lst(octet(bytes.fromhex("010060320101")), NONE, NONE, NONE, NONE, octet(b"ISK"), NONE))
    v = tb.sml_values(data)
    assert v[tb.POWER] == (-678.0, 27) and v[tb.IMPORT][0] == pytest.approx(12345678.9)
    r = tb.reading(v)
    assert r.power_w == -678 and r.import_kwh == pytest.approx(12345.6789) and r.export_kwh == 5.0 and r.phases_w == {1: -700, 3: 22}
    assert r.view()["phases_w"] == {"1": -700, "3": 22}
    two = tb.sml_values(frame(entry(tb.POWER, 27, 0, 100)) + frame(entry(tb.POWER, 27, 0, 200)))
    assert two[tb.POWER][0] == 200                                           # (the newest frame's)


def test_aliases_scalers_and_odd_frames():
    r = tb.reading(tb.sml_values(frame(entry("0100010700ff", 27, 0, 42), entry(tb.IMPORT, 30, 255 - 256, 10))))
    assert r.power_w == 42 and r.import_kwh == 0.001 and r.export_kwh is None
    # a meter giving the power drawn (1.7.0) and fed in (2.7.0) apart: exporting reads below 0, not as the 0 W drawn
    r = tb.reading(tb.sml_values(frame(entry("0100010700ff", 27, 0, 0), entry("0100020700ff", 27, 0, 900))))
    assert r.power_w == -900
    assert tb.reading(tb.sml_values(frame(entry("01000f0700ff", 27, 0, 300)))).power_w == 300     # (its size only: last resort)
    unsigned_scaler = lst(octet(bytes.fromhex(tb.POWER)), NONE, NONE, num(27, 1, False), num(255, 1, False), num(50, 2, True), NONE)
    assert tb.sml_values(frame(unsigned_scaler))[tb.POWER][0] == 5.0            # (a scaler of 255 sent unsigned: -1)
    no_scaler = lst(octet(bytes.fromhex(tb.POWER)), NONE, NONE, NONE, NONE, num(7, 1, True), NONE)
    assert tb.sml_values(frame(no_scaler))[tb.POWER] == (7.0, None)
    flag = lst(octet(bytes.fromhex(tb.POWER)), NONE, NONE, NONE, NONE, bytes([0x42, 0x01]), NONE)
    assert tb.POWER not in tb.sml_values(frame(flag, entry(tb.IMPORT, 30, 0, 1)))  # (a boolean is no value)
    cut = tb.sml_values(frame(entry(tb.POWER, 27, 0, 5)) + frame(entry(tb.POWER, 27, 0, 9), cut=True))
    assert cut[tb.POWER][0] == 5                                             # (the next frame cut short: the last whole one's)
    with pytest.raises(tb.TibberError, match="no SML frame"):
        tb.sml_values(b"<html>no</html>")
    with pytest.raises(tb.TibberError, match="no SML frame"):
        tb.sml_values(tb._START + b"\x0f\x01" + tb._END)                     # (a length past the end: nothing read)
    with pytest.raises(tb.TibberError, match="no SML frame"):
        tb.sml_values(tb._START + b"\x71" * 5000 + tb._END)                  # (garbage nesting lists: a broken frame, not a crash)
    with pytest.raises(tb.TibberError, match="not an SML frame"):
        tb.sml_values("text")
    with pytest.raises(tb.TibberError, match="neither"):
        tb.reading(tb.sml_values(frame(entry("0100200700ff", 35, 0, 230))))
    with pytest.raises(tb.TibberError):
        tb._tlv(b"\x32\x00", 0)                                            # (an unknown type)
    with pytest.raises(tb.TibberError):
        tb._tlv(b"\x00", 0)                                                 # (a length shorter than its own tag)
    assert tb.valid_password("AD56-54BA") and tb.valid_password("ad56-54ba") and not tb.valid_password("AD5654BA")
    assert tb.firmware({"esp32_fw_v": "1794-03b6cbaf"}) == 1794 and tb.firmware({"esp32_fw_v": "x"}) is None and tb.firmware(None) is None


class Resp:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def json(self, content_type=None):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body

    async def read(self):
        return self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class Session:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def get(self, url, **kw):
        self.asked.append((url, kw))
        a = self.answers.pop(0)
        if isinstance(a, BaseException):
            raise a
        return a


def test_client_addresses_and_auth():
    async def go():
        data = frame(entry(tb.POWER, 27, 0, 1))
        s = Session(Resp(200, {"esp32_fw_v": "1794-03b6cbaf"}), Resp(200, data), Resp(200, data))
        c = A.TibberBridgeClient(s, "tibber-bridge", "AD56-54BA", 2)
        assert await c.frame() == data and await c.frame() == data
        assert [u for u, _ in s.asked] == ["http://tibber-bridge/test.json", "http://tibber-bridge/node_data.json?node_id=2",
                                          "http://tibber-bridge/node_data.json?node_id=2"]
        assert s.asked[0][1]["headers"] == {"Authorization": "Basic YWRtaW46QUQ1Ni01NEJB"}         # admin:AD56-54BA
        s = Session(Resp(200, ValueError("not json")), Resp(200, data))
        c = A.TibberBridgeClient(s, "fe80::1", "AD56-54BA")
        await c.frame()
        assert s.asked[1][0] == "http://[fe80::1]/data.json?node_id=1" and c.new_urls is False      # (older firmware)
        s = Session(Resp(404, None), Resp(200, {"esp32_fw_v": "1800-0"}), Resp(200, data), Resp(401, None))
        c.session = s
        with pytest.raises(tb.TibberError, match="not switched on"):
            await c.frame()                                         # (updated since: data.json is gone)
        assert c.new_urls is None
        assert await c.frame() == data and s.asked[-1][0] == "http://[fe80::1]/node_data.json?node_id=1"   # (learnt again, #239)
        with pytest.raises(A.TibberAuthError):
            await c.frame()
        assert c.new_urls is True                                   # (a refused password is not a firmware change)
    asyncio.run(go())


@pytest.mark.parametrize("answer, kind, words", [
    (Resp(401, None), A.TibberAuthError, "refused the password"),
    (Resp(404, None), tb.TibberError, "web server is not switched on"),
    (Resp(500, None), tb.TibberError, "answered 500"),
    (asyncio.TimeoutError(), tb.TibberError, "no answer from h"),
    (aiohttp.ClientConnectionError("refused"), tb.TibberError, "could not reach h: refused"),
])
def test_client_errors(answer, kind, words):
    async def go():
        c = A.TibberBridgeClient(Session(answer), "h", "AD56-54BA")
        c.new_urls = True
        with pytest.raises(kind, match=words):
            await c.frame()
    asyncio.run(go())
