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
    def message(n, kind, *inside):       # as a meter sends it: a list of SIX, the last element the 00 that ends it (#980)
        return lst(octet(bytes([5, n])), num(0, 1, False), num(0, 1, False), lst(num(kind, 2, False), lst(*inside)), num(0x1234, 2, False), b"\x00")

    body = (message(1, 0x0101, NONE, NONE, octet(b"\x00\x02"), octet(b"server-id"), NONE, NONE)
            + message(2, 0x0701, NONE, octet(b"server-id-is-long!"), NONE, NONE, lst(*entries), NONE, NONE)
            + (b"" if cut else message(3, 0x0201, NONE)))
    if cut:
        body = body[:-12]
    data = tb._START + body + b"\x00\x00" + tb._END + b"\x02"
    return data + tb._crc(data)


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
    r = tb.reading(tb.sml_values(frame(entry("0100010700ff", 27, 0, 42), entry(tb.IMPORT, 30, 255 - 256, 10), entry(tb.PHASES[2], 27, -2, 2706))))
    assert r.phases_w == {2: 27.06}                                          # (not 27.060000000000002)
    assert r.power_w == 42 and r.import_kwh == 0.001 and r.export_kwh is None
    # a meter giving the power drawn (1.7.0) and fed in (2.7.0) apart: exporting reads below 0, not as the 0 W drawn
    r = tb.reading(tb.sml_values(frame(entry("0100010700ff", 27, 0, 0), entry("0100020700ff", 27, 0, 900))))
    assert r.power_w == -900
    assert tb.reading(tb.sml_values(frame(entry("01000f0700ff", 27, 0, 300)))).power_w == 300     # (its size only: last resort)
    # a power far beyond any house (a scaler read wrong): no reading, the import register still read
    r = tb.reading(tb.sml_values(frame(entry(tb.POWER, 27, 100, 5), entry(tb.PHASES[1], 27, 100, 5), entry(tb.IMPORT, 30, 0, 1000))))
    assert r.power_w is None and r.phases_w == {} and r.import_kwh == 1.0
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
        tb._tlv(b"\x60", 0)                                                 # (a length shorter than its own tag)
    assert tb._tlv(b"\x00", 0) == (None, 1)                                 # (the end of a message)
    huge = lst(octet(bytes.fromhex(tb.EXPORT)), NONE, NONE, NONE, num(9999, 2, True), num(7, 1, True), NONE)
    assert set(tb.sml_values(frame(huge, entry(tb.IMPORT, 30, 0, 1)))) == {tb.IMPORT}     # (a figure too big for a number)
    assert tb.valid_password("AD56-54BA") and tb.valid_password("ad56-54ba") and not tb.valid_password("AD5654BA")
    assert tb.firmware({"esp32_fw_v": "1794-03b6cbaf"}) == 1794 and tb.firmware({"esp32_fw_v": "x"}) is None and tb.firmware(None) is None


def test_a_frames_checksum_and_escapes():
    good = frame(entry(tb.POWER, 27, 0, 5))
    assert tb._crc(b"123456789") == bytes.fromhex("6e90")                    # (CRC-16/X-25's published check value, 0x906E)
    assert tb.sound(good) and tb.sound(good + good) and tb.sound(good[:-9]) and tb.sound(b"")
    bad = bytearray(good)
    bad[-20] ^= 1
    assert not tb.sound(bytes(bad)) and not tb.sound(good + bytes(bad))
    # 1B1B1B1B inside a frame is sent twice, also when it looks like the frame's end
    name = lst(octet(bytes.fromhex("0100600100ff")), NONE, NONE, NONE, NONE, octet(tb._ESC + b"\x1a" + b"abc"), NONE)
    raw = frame(name, entry(tb.POWER, 27, 0, 77))
    i = raw.index(tb._ESC + b"\x1aabc")
    sent = raw[:i] + tb._ESC + raw[i:-2]
    sent += tb._crc(sent)
    assert tb.sml_values(sent)[tb.POWER][0] == 77 and tb.sound(sent)


def test_an_old_or_damaged_frame_is_not_the_reading_now(monkeypatch):
    # #979: the bridge serves the last frame for ever once the Pulse is flat, and a frame can come damaged
    pytest.importorskip("homeassistant.core")        # (or the stand-in test_coordinator_logic.py leaves)
    from hp import ihd_tibber as I

    clock = [1000.0]
    monkeypatch.setattr(I.time, "monotonic", lambda: clock[0])
    p = I.TibberPulse(None, {"host": "b", "password": "x"}, session=object())
    served = {}

    async def give():
        return served["frame"]
    p.client.frame = give

    def poll(data, later=5.0):
        clock[0] += later
        served["frame"] = data
        asyncio.run(p.poll())
        return p.power_w() and p.power_w()[0]

    def hurt(w):
        d = bytearray(frame(entry(tb.POWER, 27, 0, w)))
        d[-1] ^= 1
        return bytes(d)
    assert poll(hurt(1)) == 1                                # (no frame has passed yet: a meter with a checksum of its own)
    assert poll(frame(entry(tb.POWER, 27, 0, 2))) == 2
    assert poll(hurt(9999)) == 2 and "damaged" in p.error    # left out, the last good one stands for its half minute
    same = frame(entry(tb.POWER, 27, 0, 3))
    assert [poll(same, 20.0) for _ in range(6)] == [3] * 6 and p.error == ""
    assert [poll(same, 20.0) for _ in range(4)] == [3, 3, None, None] and "stopped sending" in p.error
    assert poll(frame(entry(tb.POWER, 27, 0, 4))) == 4 and p.error == ""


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
