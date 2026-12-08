"""Tibber Pulse IR, read on the home network through its bridge (HA-free): the bridge's raw SML answer read into one
reading.

The Pulse IR reads a meter's optical port; its bridge keeps the newest SML (Smart Message Language 1.04) frame and serves
it at /data.json?node_id=N (firmware 1794 and later: /node_data.json), with HTTP basic auth "admin" and the password
printed on the bridge, once its web server is switched on (param 39 webserver_force_enable, set in the bridge's own
access point mode). SML is a small binary TLV format; each value in a frame is a list of 7: the OBIS code (6 bytes), a
status, a time, the unit, a power-of-ten scaler, the value, a signature. Read here: 1-0:16.7.0 power (W; negative while
exporting), 1-0:1.8.0 import and 1-0:2.8.0 export registers (Wh), and the power per phase where the meter sends it."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

POLL_S = 5                  # the bridge keeps the newest frame (the meter sends each 1 to 4 s): every 5 s
STALE_S = 30.0
NEW_URLS_FROM = 1794        # firmware from this build serves node_data.json
PASSWORD_RX = re.compile(r"^[A-Za-z0-9]{4}-[A-Za-z0-9]{4}$")
MAX_DEPTH = 16              # a real frame nests a handful of lists: deeper is not one
_START = b"\x1b\x1b\x1b\x1b\x01\x01\x01\x01"
_END = b"\x1b\x1b\x1b\x1b\x1a"

POWER, IMPORT, EXPORT = "0100100700ff", "0100010800ff", "0100020800ff"
PHASES = {1: "0100240700ff", 2: "0100380700ff", 3: "01004c0700ff"}
# other names meters use for the power now (as the community integration takes them): 1.7.0 is the power drawn (none while
# exporting: the power fed in is 2.7.0, taken off it here), 15.7.0 the power either way (its size only, so it is the last)
IMPORT_W, EXPORT_W = ("0100010700ff", "01000107ffff"), ("0100020700ff", "01000207ffff")
POWER_ALIASES = (*IMPORT_W, "01000f0700ff")


class TibberError(ValueError):
    pass


def valid_password(pw: str) -> bool:
    return bool(PASSWORD_RX.fullmatch(pw or ""))


def _tlv(data: bytes, i: int, depth: int = 0) -> tuple[Any, int]:
    """One SML element at data[i]: (its value, the index after it). Lists are Python lists, octet strings bytes, numbers
    ints, an absent optional value None."""
    b = data[i]
    kind, length, more, tl = (b >> 4) & 0x07, b & 0x0F, b & 0x80, 1
    while more:
        nb = data[i + tl]
        length, more, tl = (length << 4) | (nb & 0x0F), nb & 0x80, tl + 1
    if kind == 7:                                   # a list: length is its number of elements
        if depth >= MAX_DEPTH:
            raise TibberError("a broken SML frame")
        j, out = i + tl, []
        for _ in range(length):
            v, j = _tlv(data, j, depth + 1)
            out.append(v)
        return out, j
    if length < tl or i + length > len(data):
        raise TibberError("a broken SML frame")
    body = data[i + tl:i + length]
    if length == tl:
        return None, i + length                    # (an optional value left out)
    if kind == 0:
        return bytes(body), i + length
    if kind == 4:
        return bool(body[0]), i + length
    if kind in (5, 6):
        return int.from_bytes(body, "big", signed=kind == 5), i + length
    raise TibberError("a broken SML frame")


def _entries(node: Any, out: dict[str, tuple[float, int | None]]) -> None:
    if not isinstance(node, list):
        return
    if len(node) == 7 and isinstance(node[0], bytes) and len(node[0]) == 6 and isinstance(node[5], int) \
            and not isinstance(node[5], bool):
        scaler = node[4] if isinstance(node[4], int) and not isinstance(node[4], bool) else 0
        if scaler > 127:
            scaler -= 256                           # (a scaler sent as unsigned)
        out[node[0].hex()] = (node[5] * 10.0 ** scaler, node[3] if isinstance(node[3], int) else None)
        return
    for x in node:
        _entries(x, out)


def sml_values(data: bytes) -> dict[str, tuple[float, int | None]]:
    """Every OBIS value in the answer's SML frames: {obis as hex: (value, SML unit code)}; the newest frame's last."""
    if not isinstance(data, (bytes, bytearray)):
        raise TibberError("the bridge's answer is not an SML frame")
    out: dict[str, tuple[float, int | None]] = {}
    pos, found = 0, False
    while (start := data.find(_START, pos)) >= 0:
        i = start + len(_START)
        end = data.find(_END, i)
        stop = end if end >= 0 else len(data)
        while i < stop:
            if data[i] == 0x00:                     # (the end of a message, or padding)
                i += 1
                continue
            try:
                node, i = _tlv(data, i)
            except (IndexError, TibberError):
                break                               # (a frame cut short: what was read so far stays)
            _entries(node, out)
            found = True
        pos = stop + 1
    if not found:
        raise TibberError("the bridge's answer has no SML frame (is the Pulse paired and reading the meter?)")
    return out


@dataclass
class TibberReading:
    power_w: float | None = None
    import_kwh: float | None = None
    export_kwh: float | None = None
    phases_w: dict[int, float] = field(default_factory=dict)

    def view(self) -> dict[str, Any]:
        return {"power_w": self.power_w, "import_kwh": self.import_kwh, "export_kwh": self.export_kwh,
                "phases_w": {str(k): v for k, v in self.phases_w.items()}}


def reading(values: dict[str, tuple[float, int | None]]) -> TibberReading:
    """The figures HomePower uses; raises if there is neither power nor an import register."""
    def get(*keys: str) -> float | None:
        return next((values[k][0] for k in keys if k in values), None)

    imp, exp = get(IMPORT), get(EXPORT)
    power = get(POWER)
    if power is None and (drawn := get(*IMPORT_W)) is not None:
        power = drawn - (get(*EXPORT_W) or 0.0)       # a meter giving the two directions apart: fed in reads below 0
    r = TibberReading(power_w=power if power is not None else get(*POWER_ALIASES), import_kwh=imp / 1000.0 if imp is not None else None,
                      export_kwh=exp / 1000.0 if exp is not None else None,
                      phases_w={n: v for n, k in PHASES.items() if (v := get(k)) is not None})
    if r.power_w is None and r.import_kwh is None:
        raise TibberError("the meter's frame has neither its power nor its register in it")
    return r


def firmware(raw: Any) -> int | None:
    """The bridge's firmware build (from /test.json's esp32_fw_v, e.g. "1794-03b6cbaf")."""
    v = raw.get("esp32_fw_v") if isinstance(raw, dict) else None
    try:
        return int(str(v).split("-")[0])
    except ValueError:
        return None
