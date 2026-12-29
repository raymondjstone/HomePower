"""The schedules set in the EcoFlow app, HA-free (drivers/ecoflow_app_cloud.py talks to EcoFlow) (#558).

EcoFlow's developer API (the access and secret keys HomePower reads batteries with) does not carry them: only the app's own
login does. The app reaches a battery over MQTT, in protobuf messages (the EcoFlow interface notes, kept outside the repository, have the whole story):
  ES5000 / STREAM 5000 ("bkw")  report 254/39, field 40: the task list; field 25: the work mode (2 = the tasks are followed)
                                write   254/38 PropertyCmd {actionId 39, 39: the whole list}, acknowledged on set_reply
  STREAM Ultra X ("stream")     report 254/21, field 584: the task list; field 393 {2}: Scheduled mode is on
                                write   254/17 ConfigWrite {6: the time, 595: {1: one task}}, no acknowledgement: the next
                                        full report shows it
A task: on or off, daily or on some weekdays, a start and an end (minutes), and either a charge (to a level, with a limit on
what it takes from the grid) or a discharge. A change is made to the task as the battery reported it (fields HomePower
does not know are sent back as they were), and only to its times, whether it is on, its level and its limit."""
from __future__ import annotations

import time as _time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from .anker_app import Plan, Slot, hhmm

HOST = "https://api.ecoflow.com"
LOGIN, DEVICES, CERT = "/auth/login", "/app/user/device/list", "/iot-auth/app/certification"
POLL_S = 1800                # a change made in the app is picked up within this
FIRST_RETRY_S = 120          # after the first read of a start failed (Home Assistant or the network may still be starting)
RETRY_S = 300                # after a failure
REFRESH_MIN_S = 10           # Refresh pressed again sooner than this: the schedules just read are shown
READ_WAIT_S = 45             # how long a read waits for the batteries' reports
CONFIRM_WAIT_S = 120         # how long a change waits for the battery to show it
ASK_AGAIN_S = 20             # the batteries asked again this often while waiting

# the battery families, by the product type EcoFlow's device list gives
FAMILIES = {396: "bkw", 56: "stream"}
CMD_FUNC = 254
BKW_REPORT, BKW_WRITE, BKW_ASK = 39, 38, 37
STREAM_REPORT, STREAM_WRITE = 21, 17
ASK_BKW = bytes.fromhex("08132801")        # ActionCmd {actionId 19, getDeviceOtherProperty: true}: send everything
ASK_STREAM = bytes.fromhex("b80401")       # ConfigWrite {activeDisplayPropertyFullUpload: true}

# where a task's parts are, by family: (isCfg, index, on, in effect, time mode, time parameter, times, charge task)
ROW = {"bkw": (1, 2, 3, 4, 5, 6, 7, 8), "stream": (2, 3, 4, 5, 8, 9, 10, 11)}
DAILY, WEEKLY, ONCE = 1, 2, 4
# the app's mode: by workMode (bkw), and by which flag of energyStrategyOperateMode is set (stream) (#616)
BKW_MODES = {0: "self", 1: "ai", 2: "scheduled", 3: "tou", 4: "stop"}
STREAM_MODES = {1: "self", 2: "scheduled", 3: "tou", 4: "ai"}
NO_END = 65535


class EcoFlowAppError(Exception):
    """EcoFlow could not be reached or answered something else; the message is shown to the user."""


class EcoFlowAuthError(EcoFlowAppError):
    """The login was refused: not tried again until it is entered again."""


# ------------------------------------------------------------------ protobuf, just what is needed

def varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b, n = n & 0x7F, n >> 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _read_varint(b: bytes, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        if i >= len(b) or s > 63:
            raise ValueError("cut short")
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        s += 7
        if c < 0x80:
            return r, i


Field = tuple[int, int, Any]          # (number, wire type, an int for 0, bytes for 2, raw bytes for 1 and 5)


def fields(b: bytes) -> list[Field]:
    """A message's fields, in order; ValueError when it is not one."""
    out: list[Field] = []
    i = 0
    while i < len(b):
        key, i = _read_varint(b, i)
        no, wt = key >> 3, key & 7
        if no == 0:
            raise ValueError("field 0")
        v: int | bytes
        if wt == 0:
            v, i = _read_varint(b, i)
        elif wt in (1, 5):
            n = 8 if wt == 1 else 4
            v, i = b[i:i + n], i + n
        elif wt == 2:
            n, i = _read_varint(b, i)
            v, i = b[i:i + n], i + n
        else:
            raise ValueError(f"wire type {wt}")
        if i > len(b):
            raise ValueError("cut short")
        out.append((no, wt, v))
    return out


def encode(fs: list[Field]) -> bytes:
    out = bytearray()
    for no, wt, v in fs:
        out += varint(no << 3 | wt)
        if wt == 0:
            out += varint(v)
        elif wt == 2:
            out += varint(len(v)) + v
        else:
            out += v
    return bytes(out)


def one(no: int, value: int | bytes | str) -> bytes:
    if isinstance(value, str):
        value = value.encode()
    return encode([(no, 2, value)] if isinstance(value, bytes) else [(no, 0, value)])


def _get(fs: list[Field], no: int, default: Any = None) -> Any:
    return next((v for n, _, v in fs if n == no), default)


def _num(v: Any) -> int:
    """A number field's value; 0 for one that came as something else (the formats were worked out, not published)."""
    return v if isinstance(v, int) else 0


def _set(fs: list[Field], no: int, value: int | bytes | None) -> list[Field]:
    """value None: the field left out (a bool's false, as the app sends it)."""
    out = [f for f in fs if f[0] != no]
    if value is not None:
        at = next((i for i, f in enumerate(out) if f[0] > no), len(out))
        out.insert(at, (no, 2 if isinstance(value, bytes) else 0, value))
    return out


def _sub(b: Any) -> list[Field]:
    try:
        return fields(b) if isinstance(b, bytes) else []
    except ValueError:
        return []


def _packed(b: Any) -> list[int]:
    out: list[int] = []
    if isinstance(b, int):
        return [b]
    i = 0
    try:
        while isinstance(b, bytes) and i < len(b):
            v, i = _read_varint(b, i)
            out.append(v)
    except ValueError:
        return []
    return out


# ------------------------------------------------------------------ the envelope every MQTT message comes in

def envelope(pdata: bytes, sn: str, cmd_id: int, seq: int) -> bytes:
    """HeaderMessage {header: Header} as the app sends a command: src 32 (the app), dest 2."""
    h = (one(1, pdata) + one(2, 32) + one(3, 2) + one(4, 1) + one(5, 1) + one(8, CMD_FUNC) + one(9, cmd_id) + one(10, len(pdata))
         + one(11, 1) + one(14, seq) + one(16, 3) + one(17, 1) + one(23, "Android") + one(25, sn))
    return one(1, h)


@dataclass(frozen=True)
class Message:
    cmd_func: int
    cmd_id: int
    is_ack: bool
    pdata: bytes


def messages(payload: bytes) -> list[Message]:
    """The messages in what came over MQTT (a payload EcoFlow sends as text, or damaged: none)."""
    try:
        heads = [v for n, wt, v in fields(payload) if n == 1 and wt == 2]
        out = []
        for h in heads:
            fs = fields(h)
            pd, seq = _get(fs, 1, b""), _get(fs, 14, 0)
            if _get(fs, 6) == 1 and isinstance(pd, bytes) and isinstance(seq, int):     # enc_type 1: XORed with the seq's low byte
                pd = bytes(c ^ (seq & 0xFF) for c in pd)
            out.append(Message(_get(fs, 8, 0), _get(fs, 9, 0), _get(fs, 12) == 1, pd if isinstance(pd, bytes) else b""))
        return out
    except ValueError:
        return []


# ------------------------------------------------------------------ tasks

@dataclass
class Task:
    family: str
    row: list[Field]                  # as the battery reported it

    def _at(self, part: int) -> int:
        return ROW[self.family][part]

    @property
    def index(self) -> int:
        return _num(_get(self.row, self._at(1)))

    @property
    def enabled(self) -> bool:
        return bool(_num(_get(self.row, self._at(2))))

    @property
    def running(self) -> bool:
        return bool(_num(_get(self.row, self._at(3))))

    @property
    def time_mode(self) -> int:
        return _num(_get(self.row, self._at(4)))

    @property
    def days(self) -> list[int]:
        """The weekdays it runs on, Monday 0; none for a one-off or monthly task (not shown on the week)."""
        if self.time_mode == DAILY:
            return list(range(7))
        if self.time_mode == WEEKLY:
            bits = _num(_get(self.row, self._at(5)))
            return [d for d in range(7) if bits >> d & 1]
        return []

    @property
    def once(self) -> date | None:
        """The day a one-off task runs (packed day | month << 5 | year << 9), or None."""
        v = _num(_get(self.row, self._at(5)))
        try:
            return date(v >> 9, v >> 5 & 15, v & 31) if self.time_mode == ONCE else None
        except (ValueError, OverflowError):
            return None

    @property
    def times(self) -> tuple[int, int]:
        """(start, end) in minutes from midnight; an end of 0 or none is midnight (1440)."""
        packed = _packed(_get(self.row, self._at(6)))
        v = packed[0] if packed else 0
        a, b = v & 0xFFFF, v >> 16
        return min(a, 1440), 1440 if b in (0, NO_END) or b > 1440 else b

    @property
    def charge(self) -> bool:
        return _get(self.row, self._at(7)) is not None

    def _target(self) -> list[Field]:
        return _sub(_get(_sub(_get(self.row, self._at(7))), 3))

    @property
    def soc(self) -> int | None:
        got = _get(self._target(), 2)
        return int(got) if self.charge and isinstance(got, int) and 0 < got <= 100 else None

    @property
    def limit_w(self) -> int | None:
        got = _get(self._target(), 3)
        return int(got) if self.charge and isinstance(got, int) and got > 0 else None

    @property
    def home_w(self) -> int:
        """A discharge's power for the home (0: what the home needs)."""
        got = _get(_sub(_get(self.row, 9)), 1) if self.family == "bkw" else None
        return int(got) if isinstance(got, int) else 0

    def view(self) -> dict[str, Any]:
        a, b = self.times
        return {"index": self.index, "enabled": self.enabled, "running": self.running, "kind": "charge" if self.charge else "discharge",
                "days": self.days, "once": self.once.isoformat() if self.once else None, "start": hhmm(a), "end": hhmm(b), "soc": self.soc, "limit_w": self.limit_w, "home_w": self.home_w}

    def changed(self, *, enabled: bool, start: int, end: int, soc: int | None, limit_w: int | None) -> Task:
        """The same task with these changed (a discharge has no level or limit: those are left as they are)."""
        row = _set(self.row, self._at(2), 1 if enabled else None)
        old = _packed(_get(row, self._at(6)))
        times = [(end % 1440) << 16 | start] + old[1:]
        row = _set(row, self._at(6), b"".join(varint(t) for t in times))
        if self.charge:
            chg = _sub(_get(row, self._at(7)))
            target = _sub(_get(chg, 3))
            if soc is not None:
                target = _set(target, 2, soc)
            if limit_w is not None:
                target = _set(target, 3, limit_w or None)
            row = _set(row, self._at(7), encode(_set(chg, 3, encode(target))))
        return Task(self.family, row)


def tasks_of(family: str, listed: bytes) -> list[Task]:
    """The tasks in a report's task list ({1: task, 1: task...})."""
    return [Task(family, r) for n, wt, v in _sub(listed) if n == 1 and wt == 2 and (r := _sub(v))]


@dataclass
class Battery:
    sn: str
    name: str
    family: str = ""                    # "bkw" or "stream": known once its schedule has been read
    scheduled: bool | None = None       # is the battery following its tasks (None: not reported yet)
    tasks: list[Task] | None = None     # None: not read
    online: bool = True
    mode: str = ""                      # BKW_MODES / STREAM_MODES ("": not reported, or none of them)

    def plan(self, today: date | None = None) -> Plan:
        """The tasks switched on, as the Plan screen's week and timeline take them (Monday first); a one-off task on its day,
        when that is one of the seven from today."""
        days: list[list[Slot]] = [[] for _ in range(7)]
        for t in self.tasks or []:
            if t.enabled:
                a, b = t.times
                slot = Slot(a, b, "charge", t.limit_w or 0, t.soc) if t.charge else Slot(a, b, "discharge", t.home_w, None)
                once = t.once
                if once is not None:
                    # a one-off task: by its date, its part after midnight too, and only within the seven days from today
                    # (one that started yesterday still has today's part; one six days on does not spill onto today)
                    if today is None:
                        continue
                    off = (once - today).days
                    parts = [(off, a, b if b > a else 1440)] + ([(off + 1, 0, b)] if b <= a and b else [])
                    for o, x, y in parts:
                        if 0 <= o < 7:
                            days[(today.weekday() + o) % 7].append(Slot(x, y, slot.mode, slot.power_w, slot.soc))
                    continue
                for d in t.days:
                    if b > a:
                        days[d].append(slot)
                    else:                           # (crosses midnight: its end is the next day's)
                        days[d].append(Slot(a, 1440, slot.mode, slot.power_w, slot.soc))
                        if b:
                            days[(d + 1) % 7].append(Slot(0, b, slot.mode, slot.power_w, slot.soc))
        return Plan("custom" if self.scheduled else "other", [sorted(d, key=lambda s: s.start_min) for d in days])


def read_report(bat: Battery, msg: Message) -> bool:
    """Take what a report says about the schedule; True when it gave the task list."""
    if msg.cmd_func != CMD_FUNC or msg.is_ack:
        return False
    fs = _sub(msg.pdata)
    if msg.cmd_id == BKW_REPORT:
        if (mode := _get(fs, 25)) is not None and isinstance(mode, int):
            bat.scheduled, bat.family, bat.mode = mode == 2, "bkw", BKW_MODES.get(mode, "")
        if isinstance(listed := _get(fs, 40), bytes):
            bat.family, bat.tasks = "bkw", tasks_of("bkw", listed)
            return True
    if msg.cmd_id == STREAM_REPORT:
        if isinstance(mode := _get(fs, 393), bytes):
            on = [n for n in STREAM_MODES if _get(_sub(mode), n, 0)]
            bat.scheduled, bat.family, bat.mode = 2 in on, "stream", "scheduled" if 2 in on else STREAM_MODES[on[0]] if on else ""
        if isinstance(listed := _get(fs, 584), bytes):
            bat.family, bat.tasks = "stream", tasks_of("stream", listed)
            return True
    return False


# ------------------------------------------------------------------ changing a task

def _spans(t: Task, a: int, b: int, today: date) -> list[tuple[int, int, int]]:
    """(weekday, start, end) the task covers; one crossing midnight goes on into the next day. A one-off task: the weekday of
    its date, unless that has passed."""
    out = []
    if t.once is not None and t.once == today - timedelta(days=1) and b <= a and b:
        out.append((today.weekday(), 0, b))       # a one-off task from yesterday still running past midnight: today's part (#599)
    for d in t.days or ([t.once.weekday()] if t.once is not None and t.once >= today else []):
        if b > a:
            out.append((d, a, b))
        else:
            out.append((d, a, 1440))
            if b:
                out.append(((d + 1) % 7, 0, b))
    return out


def _once_span(t: Task, day: date, today: date) -> tuple[int, int]:
    """A one-off task's start and end in minutes from the start of today."""
    (a, b), base = t.times, (day - today).days * 1440
    return base + a, base + (b if b > a else b + 1440)


def clash(tasks: list[Task], new: Task, today: date) -> Task | None:
    """Another task switched on that the new one would overlap (the batteries accept it, so HomePower must not)."""
    if not new.enabled:
        return None
    mine = _spans(new, *new.times, today)
    for t in tasks:
        if t.index == new.index or not t.enabled:
            continue
        if t.once and new.once:                   # two one-off tasks: by their dates, the end of one past midnight too (#1061)
            (a, b), (x, y) = _once_span(t, t.once, today), _once_span(new, new.once, today)
            if max(a, x) < min(b, y) and min(b, y) > 0:            # (from today on)
                return t
            continue
        for d, a, b in _spans(t, *t.times, today):
            if any(d == e and a < y and x < b for e, x, y in mine):
                return t
    return None


def clashes(tasks: list[Task], today: date) -> list[list[int]]:
    """The pairs of tasks switched on that overlap, as set in the app (the batteries take them; which one wins is not known):
    [[index, index], ...] for the Schedules tab's warning (#638)."""
    return [[t.index, u.index] for n, t in enumerate(tasks) for u in tasks[n + 1:] if clash([u], t, today) is not None]


def _minutes(value: Any) -> int:
    parts = [x.strip() for x in str(value).split(":")]
    if len(parts) != 2 or not all(x.isdecimal() for x in parts):      # (digits only: "-0:30" is no time)
        raise ValueError(f"not a time: {value}")
    h, m = (int(x) for x in parts)
    if not (0 <= h <= 24 and 0 <= m < 60 and h * 60 + m <= 1440):
        raise ValueError(f"not a time: {value}")
    return h * 60 + m


def change(bat: Battery, index: int, raw: dict[str, Any], today: date | None = None) -> tuple[Task, bytes, int]:
    """The task as changed and the message that changes it (and its command): ValueError, in words, when it cannot be."""
    if not bat.tasks or bat.family not in ROW:
        raise ValueError("this battery's schedule has not been read yet: press Refresh EcoFlow")
    old = next((t for t in bat.tasks if t.index == index), None)
    if old is None:
        raise ValueError(f"the battery has no task {index}: press Refresh EcoFlow, it may have been changed in the app")
    start, end = _minutes(raw.get("start")), _minutes(raw.get("end")) or 1440      # (an end of 00:00 is midnight)
    if start >= end and (start, end) != old.times:          # (one set so in the app can still be switched off)
        raise ValueError("the task must start before it ends (it cannot run on past midnight)")
    soc = limit = None
    if old.charge:
        try:            # a whole number each (a box left with 50.5 or text in it: said in words, not as Python's int() error)
            soc, limit = (int(float(raw.get(k) or 0)) for k in ("soc", "limit_w"))
        except (TypeError, ValueError, OverflowError) as err:
            raise ValueError("the level to charge to and the grid charging limit must be numbers") from err
        if not 1 <= soc <= 100:
            raise ValueError("the level to charge to must be 1 to 100 %")
        if not 0 <= limit <= 20000:
            raise ValueError("the grid charging limit must be 0 to 20000 W")
    new = old.changed(enabled=bool(raw.get("enabled")), start=start, end=end, soc=soc, limit_w=limit)
    other = clash(bat.tasks, new, today or date.today())
    if other is not None:
        a, b = other.times
        raise ValueError(f"it would overlap task {other.index} ({hhmm(a)}–{hhmm(b)}): tasks must not overlap")
    if bat.family == "bkw":            # the whole list, with this one changed
        rows = b"".join(one(1, encode(new.row if t.index == index else t.row)) for t in bat.tasks)
        return new, one(1, 39) + one(39, rows), BKW_WRITE
    return new, one(6, int(_time.time())) + one(595, one(1, encode(new.row))), STREAM_WRITE


def same(a: Task, b: Task) -> bool:
    """The battery shows the change (in effect may differ: it is the battery's to say)."""
    return (a.index, a.enabled, a.times, a.soc, a.limit_w) == (b.index, b.enabled, b.times, b.soc, b.limit_w)


def acked(msg: Message) -> list[Task] | None:
    """A bkw battery's answer to a change: the list it now holds (None: not an answer to a change; ValueError: refused)."""
    if msg.cmd_func != CMD_FUNC or msg.cmd_id != BKW_WRITE or not msg.is_ack:
        return None
    fs = _sub(msg.pdata)
    if _get(fs, 1) != 39:
        return None
    if _get(fs, 2) != 1:
        raise ValueError(f"the battery refused the change (answer {_get(fs, 2)})")
    listed = _get(fs, 39)
    return tasks_of("bkw", listed) if isinstance(listed, bytes) else []


# ------------------------------------------------------------------ kept over a restart

def pack(found: list[Battery]) -> list[dict[str, Any]]:
    return [{"sn": b.sn, "name": b.name, "family": b.family, "scheduled": b.scheduled, "online": b.online, "mode": b.mode,
             "tasks": None if b.tasks is None else [encode(t.row).hex() for t in b.tasks]} for b in found]


def unpack(raw: Any) -> list[Battery]:
    try:
        out = []
        for b in raw:
            fam, tasks = str(b["family"]), b["tasks"]
            if fam not in ("", *ROW) or (tasks is not None and not fam):
                raise ValueError(fam)
            out.append(Battery(str(b["sn"]), str(b["name"]), fam, None if b["scheduled"] is None else bool(b["scheduled"]),
                               None if tasks is None else [Task(fam, fields(bytes.fromhex(h))) for h in tasks], bool(b["online"]), str(b.get("mode") or "")))
        return out
    except (AttributeError, KeyError, TypeError, ValueError):
        return []


def is_ecoflow(dev: dict[str, Any]) -> bool:
    return str(dev.get("driver") or "").startswith("ecoflow") or str(dev.get("kind") or "").startswith("ecoflow")


def match(devices: Any, found: list[Battery]) -> dict[str, int]:
    """Which of the account's batteries each of HomePower's EcoFlow batteries is, by its serial."""
    out: dict[str, int] = {}
    for d in devices:
        sn = str((d.get("connection") or {}).get("sn") or "").strip().upper()
        if is_ecoflow(d) and sn:
            n = next((n for n, b in enumerate(found) if b.sn.upper() == sn), None)
            if n is not None:
                out[str(d["device_id"])] = n
    return out
