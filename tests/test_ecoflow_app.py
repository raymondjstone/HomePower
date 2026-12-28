"""The EcoFlow app's schedules (#558): protobuf in and out, the two batteries' task lists read into a week, a change checked
(no overlap) and built as the app builds it, kept over a restart, and the client (drivers/ecoflow_app_cloud.py) against a
fake web session and a fake MQTT link: the login, the token kept and renewed, a read, a change confirmed or not."""
import asyncio
import base64
import types
from contextlib import asynccontextmanager
from datetime import date, timedelta

import aiohttp
import pytest
from core import ecoflow_app as app
from hp.core import ecoflow_app as happ
from hp.drivers import ecoflow_app_cloud as C

E = app.encode
DAY = date(2026, 12, 16)
SN_ES, SN_UX = "ES00000000000001", "UX00000000000001"


def packed(*pairs):
    return b"".join(app.varint(e << 16 | s) for s, e in pairs)


def bkw_row(index, a, b, *, on=1, charge=True, soc=100, limit=1000, weekly=None):
    fs = [(2, 0, index)] + ([(3, 0, 1)] if on else []) + [(4, 0, 0), (5, 0, 2 if weekly else 1)]
    fs += [(6, 0, weekly)] if weekly else []
    fs += [(7, 2, packed((a, b)))]
    if charge:
        target = [(1, 2, SN_ES.encode()), (2, 0, soc)] + ([(3, 0, limit)] if limit else [])
        fs += [(8, 2, E([(1, 0, 1), (2, 0, 1), (3, 2, E(target))]))]
    else:
        fs += [(9, 2, E([(1, 0, 0), (2, 0, 1)]))]
    return E(fs)


def ux_row(index, a, b, *, on=1, charge=True, soc=100, limit=900):
    fs = [(3, 0, index)] + ([(4, 0, 1)] if on else []) + [(5, 0, 1), (8, 0, 1), (10, 2, packed((a, b)))]
    if charge:
        fs += [(11, 2, E([(1, 0, 1), (3, 2, E([(1, 2, SN_UX.encode()), (2, 0, soc), (3, 0, limit)]))]))]
    fs += [(12, 0, 0)]
    return E(fs)


def listed(*rows):
    return b"".join(app.one(1, r) for r in rows)


ES_ROWS = [bkw_row(4, 0, 60), bkw_row(1, 60, 450), bkw_row(2, 450, 960, charge=False), bkw_row(6, 960, 1410, charge=False),
           bkw_row(3, 1410, 0, limit=0)]
UX_ROWS = [ux_row(1, 0, 450), ux_row(3, 450, 960, charge=False), ux_row(2, 960, 1410, charge=False), ux_row(4, 1080, 1290, on=0, limit=1200)]


def es_report(rows=ES_ROWS, mode=2):
    return app.Message(254, 39, False, E([(25, 0, mode), (40, 2, listed(*rows))]))


def ux_report(rows=UX_ROWS, on=1):
    return app.Message(254, 21, False, E([(393, 2, E([(2, 0, on)])), (584, 2, listed(*rows))]))


def battery(family):
    b = app.Battery(SN_ES if family == "bkw" else SN_UX, "x", family)
    app.read_report(b, es_report() if family == "bkw" else ux_report())
    return b


# ------------------------------------------------------------------ the formats

def test_protobuf_both_ways():
    msg = E([(1, 0, 300), (2, 2, b"ab"), (3, 5, b"\x01\x02\x03\x04"), (4, 1, b"\x00" * 8)])
    assert app.fields(msg) == [(1, 0, 300), (2, 2, b"ab"), (3, 5, b"\x01\x02\x03\x04"), (4, 1, b"\x00" * 8)]
    for bad in (b"\x08", b"\x12\x05ab", b"\x0b", b"\x00\x01", b"\x08" + b"\xff" * 11):
        with pytest.raises(ValueError):
            app.fields(bad)
    assert app.one(1, "x") == b"\x0a\x01x" and app._packed(7) == [7] and app._packed(b"\xff") == [] and app._sub(b"\x0b") == []


def test_the_envelope_out_and_back():
    out = app.envelope(b"\x01\x02", SN_UX, 17, 1234)
    (m,) = app.messages(out)
    assert (m.cmd_func, m.cmd_id, m.is_ack, m.pdata) == (254, 17, False, b"\x01\x02")
    head = app.fields(app.fields(out)[0][2])
    assert app._get(head, 25) == SN_UX.encode() and app._get(head, 23) == b"Android" and app._get(head, 2) == 32
    # sent XORed with the seq's low byte (enc_type 1); an ack; and what is not one of these
    xored = app.one(1, E([(1, 2, bytes(c ^ 0x05 for c in b"hi")), (6, 0, 1), (8, 0, 254), (9, 0, 38), (12, 0, 1), (14, 0, 261)]))
    assert app.messages(xored) == [app.Message(254, 38, True, b"hi")]
    assert app.messages(b'{"json": 1}') == [] and app.messages(app.one(1, app.one(1, 5))) == [app.Message(0, 0, False, b"")]


def test_es5000_tasks_read():
    b = app.Battery(SN_ES, "STREAM 5000")
    assert app.read_report(b, es_report()) and b.family == "bkw" and b.scheduled
    views = [t.view() for t in b.tasks]
    assert views[0] == {"index": 4, "enabled": True, "running": False, "kind": "charge", "days": list(range(7)), "once": None, "start": "00:00", "end": "01:00",
                        "soc": 100, "limit_w": 1000, "home_w": 0}
    assert views[2]["kind"] == "discharge" and views[2]["soc"] is None and views[4]["end"] == "24:00" and views[4]["limit_w"] is None
    plan = b.plan()
    assert plan.custom and [(s.start_min, s.end_min, s.mode, s.power_w) for s in plan.days[0]] == [
        (0, 60, "charge", 1000), (60, 450, "charge", 1000), (450, 960, "discharge", 0), (960, 1410, "discharge", 0), (1410, 1440, "charge", 0)]
    # another work mode: the tasks are not followed; a report without the list says so but is not the list
    assert not app.read_report(b, app.Message(254, 39, False, E([(25, 0, 1)]))) and not b.scheduled and not b.plan().custom
    for m in (app.Message(254, 39, True, b""), app.Message(1, 39, False, b""), app.Message(254, 50, False, b"")):
        assert not app.read_report(b, m)


def test_ultra_x_tasks_read():
    b = app.Battery(SN_UX, "STREAM Ultra X")
    assert app.read_report(b, ux_report()) and b.family == "stream" and b.scheduled
    t = {t.index: t.view() for t in b.tasks}
    assert t[1]["limit_w"] == 900 and t[4]["enabled"] is False and t[3]["kind"] == "discharge" and t[3]["home_w"] == 0
    assert len(b.plan().days[2]) == 3                                  # (task 4 is off)
    assert not app.read_report(b, app.Message(254, 21, False, E([(393, 2, E([(1, 0, 1)]))]))) and b.scheduled is False


def test_weekly_once_and_past_midnight():
    rows = [bkw_row(1, 1380, 120, weekly=0b1000001), bkw_row(2, 600, 660), E([(2, 0, 3), (3, 0, 1), (5, 0, 4), (7, 2, packed((60, 120)))])]
    b = app.Battery(SN_ES, "x")
    app.read_report(b, es_report(rows))
    assert [t.days for t in b.tasks] == [[0, 6], list(range(7)), []]
    days = b.plan().days
    assert [(s.start_min, s.end_min) for s in days[0]] == [(0, 120), (600, 660), (1380, 1440)]       # (Sunday's runs into Monday)
    assert [(s.start_min, s.end_min) for s in days[1]] == [(0, 120), (600, 660)]
    # a task that runs over midnight clashes with one early the next day
    new = b.tasks[1].changed(enabled=True, start=60, end=90, soc=100, limit_w=0)
    assert app.clash(b.tasks, new, DAY) is b.tasks[0]
    assert app.Task("bkw", []).times == (0, 1440)
    # as set in the app: the pairs of tasks switched on that overlap, for the Schedules tab's warning (#638)
    assert app.clashes(b.tasks, DAY) == []
    over = app.Battery(SN_ES, "o")
    app.read_report(over, es_report([bkw_row(1, 0, 480), bkw_row(2, 450, 960), bkw_row(3, 900, 1000, on=0), bkw_row(4, 960, 1440)]))
    assert app.clashes(over.tasks, DAY) == [[1, 2]]                 # (3 is off; 4 starts as 2 ends)
    # one set in the app to run past midnight can be switched off here, its times left alone
    off, _, _ = app.change(b, 1, {"enabled": False, "start": "23:00", "end": "02:00", "soc": 100, "limit_w": 1000})
    assert not off.enabled and off.times == (1380, 120)


def test_tasks_on_different_days_do_not_clash_and_times_are_read_to_the_minute():
    b = app.Battery(SN_ES, "x")
    app.read_report(b, es_report([bkw_row(1, 60, 120, weekly=0b1), bkw_row(2, 60, 120, weekly=0b10), bkw_row(3, 600, 660, weekly=0b1)]))
    new, _, _ = app.change(b, 2, {"enabled": True, "start": "01:05", "end": "02:35", "soc": 100, "limit_w": 0}, DAY)        # (the same hours, another day)
    assert new.times == (65, 155)
    with pytest.raises(ValueError, match="overlap task 3"):
        app.change(b, 1, {"enabled": True, "start": "10:15", "end": "10:45", "soc": 100, "limit_w": 0}, DAY)
    with pytest.raises(ValueError, match="not been read yet"):
        app.change(app.Battery(SN_ES, "x", "other", tasks=b.tasks), 1, {})
    # a level typed with a fraction is taken as the whole number; text is refused in words, not with Python's int() error
    assert app.change(b, 2, {"enabled": True, "start": "01:05", "end": "02:35", "soc": "80.6", "limit_w": "500"}, DAY)[0].soc == 80
    with pytest.raises(ValueError, match="must be numbers"):
        app.change(b, 2, {"enabled": True, "start": "01:05", "end": "02:35", "soc": "lots", "limit_w": 0}, DAY)
    # an answer, or another part's message, is not a report; a report is not an answer
    report = es_report()
    assert not app.read_report(b, app.Message(254, report.cmd_id, True, report.pdata)) and not app.read_report(b, app.Message(32, report.cmd_id, False, report.pdata))
    good = E([(1, 0, 39), (2, 0, 1), (39, 2, listed(*ES_ROWS))])
    assert all(app.acked(app.Message(*m, good)) is None for m in ((254, 38, False), (254, 37, True), (32, 38, True)))


def test_one_off_tasks_clash_on_their_day_only():
    from datetime import date, timedelta
    pack = lambda d: d.day | d.month << 5 | d.year << 9  # noqa: E731
    once = lambda n, d, a=600, b=660: E([(2, 0, n), (3, 0, 1), (5, 0, 4), (6, 0, pack(d)), (7, 2, packed((a, b)))])  # noqa: E731
    today, soon = DAY, DAY + timedelta(days=3)
    b = app.Battery(SN_ES, "x")
    app.read_report(b, es_report([once(1, soon), bkw_row(2, 0, 60), once(3, today - timedelta(days=4)), once(4, soon + timedelta(days=7))]))
    one, daily, past, later = b.tasks
    # on the timeline on its day, when that is within the week; its card says the date
    assert [len(d) for d in b.plan(today).days] == [2 if n == soon.weekday() else 1 for n in range(7)] and sum(len(d) for d in b.plan().days) == 7
    assert one.view()["once"] == soon.isoformat() and daily.view()["once"] is None
    assert one.once == soon and daily.once is None and app.Task("bkw", [(5, 0, 4), (6, 0, 0)]).once is None
    over = daily.changed(enabled=True, start=630, end=700, soc=100, limit_w=0)
    assert app.clash([one], over, today) is one and app.clash([past], over, today) is None                  # (a day gone by does not count)
    assert app.clash([later], one, today) is None                                                   # (the same weekday, another date)
    # one-off tasks over midnight: placed by their date (#599). One six days on does not spill onto today; one that started
    # yesterday still has its part after midnight today; one tomorrow has both parts
    b2 = app.Battery(SN_ES, "y")
    app.read_report(b2, es_report([once(11, today + timedelta(days=6), 1380, 120), once(12, today - timedelta(days=1), 1320, 90),
                                   once(13, today + timedelta(days=1), 1410, 60)]))
    by_day = {(today + timedelta(days=o)).weekday(): o for o in range(7)}
    got = {by_day[d]: [(x.start_min, x.end_min) for x in slots] for d, slots in enumerate(b2.plan(today).days) if slots}
    assert got == {0: [(0, 90)], 1: [(1410, 1440)], 2: [(0, 60)], 6: [(1380, 1440)]}, got
    # and a change that would overlap yesterday's task's part after midnight is refused; the rest of its day is not counted
    _, last_night, _ = b2.tasks
    assert app.clash([last_night], daily.changed(enabled=True, start=30, end=60, soc=100, limit_w=0), today) is last_night
    assert app.clash([last_night], daily.changed(enabled=True, start=100, end=200, soc=100, limit_w=0), today) is None
    assert app.clash([last_night], daily.changed(enabled=True, start=1330, end=1400, soc=100, limit_w=0), today) is None


def test_a_damaged_task_is_still_shown():
    t = app.Task("bkw", [(2, 2, b"x"), (3, 2, b"x"), (4, 2, b"x"), (5, 2, b"x"), (6, 2, b"x"), (7, 1, b"12345678"), (8, 0, 5)])
    assert t.view()["index"] == 0 and t.view()["days"] == []


def test_a_change_checked_and_built():
    es = battery("bkw")
    with pytest.raises(ValueError, match="overlap task 1"):
        app.change(es, 4, {"enabled": True, "start": "00:00", "end": "02:00", "soc": 100, "limit_w": 1000})
    for raw, words in (({"start": "x", "end": "01:00"}, "not a time"), ({"start": "-0:30", "end": "01:00"}, "not a time"), ({"start": "25:00", "end": "01:00"}, "not a time"),
                       ({"start": "02:00", "end": "01:00"}, "start before it ends"), ({"start": "00:00", "end": "01:00", "soc": 0}, "1 to 100"),
                       ({"start": "00:00", "end": "01:00", "soc": 50, "limit_w": 30000}, "0 to 20000")):
        with pytest.raises(ValueError, match=words):
            app.change(es, 4, raw)
    with pytest.raises(ValueError, match="no task 9"):
        app.change(es, 9, {})
    with pytest.raises(ValueError, match="not been read"):
        app.change(app.Battery("s", "n"), 1, {})
    # the ES5000: the whole list, this task changed, the others as they were
    new, pdata, cmd = app.change(es, 1, {"enabled": True, "start": "01:00", "end": "07:30", "soc": 90, "limit_w": 950})
    assert cmd == 38 and (new.soc, new.limit_w, new.times) == (90, 950, (60, 450))
    fs = app.fields(pdata)
    assert app._get(fs, 1) == 39
    sent = app.tasks_of("bkw", app._get(fs, 39))
    assert [t.index for t in sent] == [4, 1, 2, 6, 3] and sent[1].limit_w == 950 and app.encode(sent[0].row) == ES_ROWS[0]
    # switched off, and a limit of 0 (none): an end of 00:00 is midnight; a switched-off task never clashes
    off, _, _ = app.change(es, 3, {"enabled": False, "start": "22:00", "end": "00:00", "soc": 100, "limit_w": 0})
    assert not off.enabled and off.times == (1320, 1440) and off.limit_w is None and app.clash(es.tasks, off, DAY) is None
    # a discharge keeps its level and limit (it has none)
    dis, _, _ = app.change(es, 2, {"enabled": True, "start": "07:30", "end": "16:00"})
    assert dis.soc is None and not dis.charge
    # the Ultra X: one task, with the time
    ux = battery("stream")
    new, pdata, cmd = app.change(ux, 4, {"enabled": False, "start": "18:00", "end": "21:30", "soc": 100, "limit_w": 1100})
    assert cmd == 17 and new.limit_w == 1100 and not new.enabled
    fs = app.fields(pdata)
    assert app._get(fs, 6) > 1.7e9 and app.Task("stream", app.fields(app._get(app.fields(app._get(fs, 595)), 1))).limit_w == 1100
    with pytest.raises(ValueError, match="overlap task 2"):              # (switched on, it would lie inside task 2)
        app.change(ux, 4, {"enabled": True, "start": "18:00", "end": "21:30", "soc": 100, "limit_w": 1100})


def test_the_battery_answers_a_change():
    ok = app.Message(254, 38, True, E([(1, 0, 39), (2, 0, 1), (39, 2, listed(*ES_ROWS))]))
    assert [t.index for t in app.acked(ok)] == [4, 1, 2, 6, 3]
    assert app.acked(app.Message(254, 38, True, E([(1, 0, 39), (2, 0, 1)]))) == []
    with pytest.raises(ValueError, match="refused"):
        app.acked(app.Message(254, 38, True, E([(1, 0, 39), (2, 0, 0)])))
    for m in (app.Message(254, 38, False, b""), app.Message(254, 38, True, E([(1, 0, 7)])), app.Message(254, 39, True, b"")):
        assert app.acked(m) is None
    a, b = battery("bkw").tasks[0], battery("bkw").tasks[0]
    assert app.same(a, b) and not app.same(a, b.changed(enabled=True, start=0, end=60, soc=99, limit_w=1000))


def test_kept_over_a_restart():
    import json
    found = [battery("bkw"), battery("stream"), app.Battery("OTHER", "Glacier", online=False)]
    saved = json.loads(json.dumps(app.pack(found)))
    back = app.unpack(saved)
    assert [(b.sn, b.family, b.scheduled, b.online, b.mode) for b in back] == [(b.sn, b.family, b.scheduled, b.online, b.mode) for b in found]
    assert [t.view() for t in back[0].tasks] == [t.view() for t in found[0].tasks] and back[2].tasks is None
    good = saved[0]
    for bad in (None, 5, [5], [{}], [{**good, "family": "moon"}], [{**good, "family": ""}], [{**good, "tasks": ["zz"]}]):
        assert app.unpack(bad) == []


def test_batteries_matched_by_serial():
    found = [app.Battery(SN_ES, "a"), app.Battery(SN_UX, "b")]
    devs = [{"device_id": "es", "driver": "ecoflow_stream", "connection": {"sn": SN_ES.lower()}},
            {"device_id": "ux", "kind": "ecoflow_stream_ultra_x", "connection": {"sn": SN_UX}},
            {"device_id": "mb", "driver": "ecoflow_modbus", "connection": {"host": "h"}},
            {"device_id": "an", "driver": "anker_modbus", "connection": {"sn": SN_ES}},
            {"device_id": "gone", "driver": "ecoflow_stream", "connection": {"sn": "NOPE"}}]
    assert app.match(devs, found) == {"es": 0, "ux": 1} and not app.is_ecoflow({})


# ------------------------------------------------------------------ the client

class Resp:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def json(self, content_type=None):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class Session:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def request(self, method, url, **kw):
        self.asked.append((method, url, kw))
        a = self.answers.pop(0)
        if isinstance(a, BaseException):
            raise a
        return a


def ok(data):
    return Resp(200, {"code": "0", "message": "Success", "data": data})


LOGIN = ok({"token": "tok", "user": {"userId": "42"}})
CERT = ok({"url": "broker", "port": "8883", "certificateAccount": "acct", "certificatePassword": "pw"})
DEVICES = ok([{"sn": SN_ES, "deviceName": "STREAM 5000", "productType": 396, "online": 1},
              {"sn": SN_UX, "deviceName": "STREAM Ultra X", "productType": 56, "online": 1},
              {"sn": "GLACIER", "deviceName": "Glacier", "productType": "x", "online": 0}, {"sn": ""}, "junk"])


class Link:
    """The MQTT connection: what is published is recorded, and the battery's answers come from answer()."""

    def __init__(self, answer):
        self.answer, self.subs, self.sent, self.queue = answer, [], [], []

    async def subscribe(self, topics):
        self.subs += topics

    async def publish(self, topic, payload):
        (m,) = app.messages(payload)
        self.sent.append((topic, m))
        self.queue += self.answer(topic.split("/")[3], m) or []

    async def recv(self, timeout):
        if self.queue:
            return self.queue.pop(0)
        return None


def connector(link, made):
    @asynccontextmanager
    async def connect(cert, client_id):
        made.append((cert, client_id))
        yield link
    return connect


def out(topic_sn, msg, ack=False):
    """A battery's message as it comes over MQTT."""
    head = E([(1, 2, msg.pdata), (8, 0, msg.cmd_func), (9, 0, msg.cmd_id)] + ([(12, 0, 1)] if ack else []))
    return (f"/app/device/property/{topic_sn}" if not ack else f"/app/42/{topic_sn}/thing/property/set_reply", app.one(1, head))


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(happ, "ASK_AGAIN_S", 0.01)
    monkeypatch.setattr(happ, "READ_WAIT_S", 0.2)
    monkeypatch.setattr(happ, "CONFIRM_WAIT_S", 0.2)
    sleep = asyncio.sleep
    monkeypatch.setattr(C.asyncio, "sleep", lambda s: sleep(0))


def test_reads_both_batteries(quick):
    async def go():
        def answer(sn, m):
            if sn == SN_ES and m.cmd_id == 37:
                return [out(SN_ES, app.Message(254, 39, False, E([(5, 0, 1)]))), out(SN_ES, es_report())]
            if sn == SN_UX and len(link.sent) > 2:               # (the Ultra X answers only when asked again)
                return [out(SN_UX, ux_report()), ("/app/device/property/NOT-OURS", b"x"), ("/short", b"x")]
            return None
        link, made, kept = Link(answer), [], []
        s = Session(LOGIN, DEVICES, CERT)
        c = C.EcoFlowAppCloud(s, "me@example.com", "pässword", on_auth=kept.append, connect=connector(link, made))
        found = await c.read()
        login = s.asked[0]
        assert login[1] == happ.HOST + happ.LOGIN and base64.b64decode(login[2]["json"]["password"]).decode() == "pässword"
        assert "Authorization" not in login[2]["headers"] and s.asked[1][2]["headers"]["Authorization"] == "Bearer tok"
        assert s.asked[2][2]["params"] == {"userId": "42"} and kept == [{"token": "tok", "user_id": "42"}]
        assert made[0][1].startswith("ANDROID_") and made[0][1].endswith("_42")
        assert f"/app/device/property/{SN_ES}" in link.subs and f"/app/42/{SN_UX}/thing/property/set_reply" in link.subs
        es, ux, gl = found
        assert es.tasks and ux.tasks and gl.tasks is None and not gl.online and gl.family == ""
        assert link.sent[0][0] == f"/app/42/{SN_ES}/thing/property/set" and link.sent[0][1].pdata == app.ASK_BKW
        assert link.sent[1][1].pdata == app.ASK_STREAM
        # no device: no connection
        assert await C.EcoFlowAppCloud(Session(ok([])), "m", "p", auth={"token": "t", "user_id": "u"}).read() == []
        assert await C.EcoFlowAppCloud(Session(ok(None)), "m", "p", auth={"token": "t", "user_id": "u"}).batteries() == []
    asyncio.run(go())


def test_the_token_kept_and_renewed(quick):
    async def go():
        # the token kept is used; refused: one new login, asked again
        s = Session(Resp(200, {"code": "8521", "message": "expired"}), LOGIN, DEVICES)
        c = C.EcoFlowAppCloud(s, "m", "p", auth={"token": "old", "user_id": "42"})
        assert len(await c.batteries()) == 3 and c.auth["token"] == "tok"
        # refused straight after a login: said, not logged in again and again
        s = Session(LOGIN, Resp(200, {"code": "1006", "message": "no"}))
        with pytest.raises(happ.EcoFlowAppError, match="EcoFlow answered 1006"):
            await C.EcoFlowAppCloud(s, "m", "p").batteries()
        # no MQTT login: said; no token yet for the session: logged in first
        link = Link(lambda sn, m: None)
        s = Session(LOGIN, ok({"url": ""}))
        c = C.EcoFlowAppCloud(s, "m", "p", connect=connector(link, []))
        with pytest.raises(happ.EcoFlowAppError, match="no MQTT login"):
            async with c._session(["x"]):
                pass

        @asynccontextmanager
        async def broken(cert, cid):
            raise OSError("refused")
            yield
        s = Session(CERT)
        c = C.EcoFlowAppCloud(s, "m", "p", auth={"token": "t", "user_id": "42"}, connect=broken)
        with pytest.raises(happ.EcoFlowAppError, match=r"could not reach the batteries through EcoFlow \(OSError\)"):
            async with c._session(["x"]):
                pass
    asyncio.run(go())


@pytest.mark.parametrize("answer, kind, words", [
    (Resp(200, {"code": "1001", "message": "wrong password"}), happ.EcoFlowAuthError, r"did not accept the login \(wrong password\)"),
    (Resp(200, {"code": "1001", "message": "no user me@example.com"}), happ.EcoFlowAuthError, r"\(no user <email>\)"),        # (it goes in the log)
    (Resp(200, {"code": "0", "data": {"token": "t"}}), happ.EcoFlowAuthError, "did not accept"),
    (Resp(401, None), happ.EcoFlowAuthError, r"\(refused\)"),
    (Resp(400, ValueError("not json")), happ.EcoFlowAuthError, "did not accept"),
    (Resp(429, {}), happ.EcoFlowAppError, "slow down"),
    (Resp(502, None), happ.EcoFlowAppError, r"not working just now \(502\)"),
    (Resp(200, ValueError("a web page")), happ.EcoFlowAppError, "was not EcoFlow's service"),      # (not a login refused: tried again)
    (asyncio.TimeoutError(), happ.EcoFlowAppError, "no answer"),
    (aiohttp.ClientConnectionError("me@example.com"), happ.EcoFlowAppError, r"could not reach EcoFlow \(ClientConnectionError\)$"),
])
def test_login_failures(answer, kind, words):
    async def go():
        with pytest.raises(kind, match=words) as got:
            await C.EcoFlowAppCloud(Session(answer), "me@example.com", "p").batteries()
        assert type(got.value) is kind
    asyncio.run(go())


def test_a_change_sent_and_confirmed(quick):
    async def go():
        auth = {"token": "t", "user_id": "42"}
        raw = {"enabled": True, "start": "01:00", "end": "07:30", "soc": 100, "limit_w": 950}
        # the ES5000 acknowledges with its new list
        es = battery("bkw")

        def es_answer(sn, m):
            if m.cmd_id == 37:
                return [out(SN_ES, es_report())]
            if m.cmd_id == 38:
                sent = app._get(app.fields(m.pdata), 39)
                return [out(SN_ES, app.Message(254, 38, False, E([(1, 0, 39), (2, 0, 1), (39, 2, sent)])), ack=True)]
            return None
        link = Link(es_answer)
        new = await C.EcoFlowAppCloud(Session(CERT), "m", "p", auth=auth, connect=connector(link, [])).write(es, 1, raw)
        assert new.limit_w == 950 and next(t for t in es.tasks if t.index == 1).limit_w == 950 and [m.cmd_id for _, m in link.sent] == [37, 38]

        # what was changed in the app since it was read is kept: the list sent is the battery's, as it is now
        newer = [bkw_row(6, 960, 1400, charge=False) if n == 3 else r for n, r in enumerate(ES_ROWS)]
        link = Link(lambda sn, m: [out(SN_ES, es_report(newer))] if m.cmd_id == 37 else es_answer(sn, m))
        es = battery("bkw")
        await C.EcoFlowAppCloud(Session(CERT), "m", "p", auth=auth, connect=connector(link, [])).write(es, 1, raw)
        sent = app.tasks_of("bkw", app._get(app.fields(link.sent[1][1].pdata), 39))
        assert next(t for t in sent if t.index == 6).times == (960, 1400) and next(t for t in sent if t.index == 1).limit_w == 950
        # the task itself changed there meanwhile: nothing is sent
        newer = [bkw_row(1, 60, 440) if n == 1 else r for n, r in enumerate(ES_ROWS)]
        link = Link(lambda sn, m: [out(SN_ES, es_report(newer))])
        with pytest.raises(ValueError, match="changed in the EcoFlow app meanwhile"):
            await C.EcoFlowAppCloud(Session(CERT), "m", "p", auth=auth, connect=connector(link, [])).write(battery("bkw"), 1, raw)
        assert [m.cmd_id for _, m in link.sent] == [37]
        # an ES5000 that does not send its list: nothing is sent either (its whole list would be)
        link = Link(lambda sn, m: None)
        with pytest.raises(happ.EcoFlowAppError, match="^the battery did not send its tasks"):
            await C.EcoFlowAppCloud(Session(CERT), "m", "p", auth=auth, connect=connector(link, [])).write(battery("bkw"), 1, raw)
        assert {m.cmd_id for _, m in link.sent} == {37}
        # refused by the battery
        refuse = Link(lambda sn, m: [out(SN_ES, es_report())] if m.cmd_id == 37 else [out(SN_ES, app.Message(254, 38, False, E([(1, 0, 39), (2, 0, 3)])), ack=True)])
        with pytest.raises(happ.EcoFlowAppError, match="refused the change"):
            await C.EcoFlowAppCloud(Session(CERT), "m", "p", auth=auth, connect=connector(refuse, [])).write(battery("bkw"), 1, raw)
        # the Ultra X: no answer; its full report shows the change
        ux = battery("stream")
        changed = [r if n != 3 else ux_row(4, 1080, 1290, on=0, limit=1100) for n, r in enumerate(UX_ROWS)]
        link = Link(lambda sn, m: [out(SN_UX, ux_report(changed if len(link.sent) > 2 else UX_ROWS))] if m.pdata == app.ASK_STREAM else None)
        await C.EcoFlowAppCloud(Session(CERT), "m", "p", auth=auth, connect=connector(link, [])).write(
            ux, 4, {"enabled": False, "start": "18:00", "end": "21:30", "soc": 100, "limit_w": 1100})
        assert [m.cmd_id for _, m in link.sent] == [17, 17, 17] and app.fields(link.sent[1][1].pdata)[1][0] == 595
        # never shown
        silent = Link(lambda sn, m: None)
        with pytest.raises(happ.EcoFlowAppError, match="did not show the change"):
            await C.EcoFlowAppCloud(Session(CERT), "m", "p", auth=auth, connect=connector(silent, [])).write(
                battery("stream"), 4, {"enabled": False, "start": "18:00", "end": "21:30", "soc": 100, "limit_w": 1000})
        assert sum(m.pdata == app.ASK_STREAM for _, m in silent.sent) >= 2             # (asked again while waiting)
        # refused before anything is sent
        with pytest.raises(ValueError):
            await C.EcoFlowAppCloud(Session(), "m", "p", auth=auth).write(battery("bkw"), 9, raw)
    asyncio.run(go())


def test_the_aiomqtt_link(monkeypatch):
    made = []

    class Client:
        def __init__(self, host, port, **kw):
            made.append(self)
            self.host, self.port, self.kw, self.subs, self.pubs = host, port, kw, [], []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def subscribe(self, topics):
            self.subs += topics

        async def publish(self, topic, payload, qos):
            self.pubs.append((topic, payload, qos))

        @property
        def messages(self):
            async def gen():
                yield types.SimpleNamespace(topic="t/1", payload=b"one")
                await asyncio.sleep(0.05)
                raise OSError("dropped")
            return gen()

    monkeypatch.setitem(__import__("sys").modules, "aiomqtt", types.SimpleNamespace(Client=Client))

    async def go():
        cert = {"url": "broker", "port": "8883", "certificateAccount": "a", "certificatePassword": "p"}
        async with C.mqtt_link(cert, "ANDROID_X_42") as link:
            await link.subscribe(["t/1"])
            await link.publish("t/2", b"x")
            assert await link.recv(1) == ("t/1", b"one") and await link.recv(0.01) is None
            with pytest.raises(ConnectionError):          # the connection dropped: said at once, not waited out
                await link.recv(5)
        c = made[0]
        assert (c.host, c.port, c.kw["username"], c.kw["identifier"]) == ("broker", 8883, "a", "ANDROID_X_42") and c.kw["tls_context"]
        assert c.subs == [("t/1", 1)] and c.pubs == [("t/2", b"x", 1)]
    asyncio.run(go())


def test_a_chatty_battery_does_not_stop_the_other_being_asked_again(quick):
    async def go():
        def answer(sn, m):
            if sn == SN_ES:            # (and something from another device in the account: left out)
                return [out("OTHER0000000001", es_report()), out(SN_ES, es_report())]
            return [out(SN_UX, ux_report())] if sum(t.split("/")[3] == SN_UX for t, _ in link.sent) > 1 else None

        class Chatty(Link):
            async def recv(self, timeout):
                await asyncio.sleep(0)
                return self.queue.pop(0) if self.queue else out(SN_ES, app.Message(254, 50, False, b""))       # never quiet
        link = Chatty(answer)
        c = C.EcoFlowAppCloud(Session(DEVICES, CERT), "m", "p", auth={"token": "t", "user_id": "42"}, connect=connector(link, []))
        assert all(b.tasks for b in (await c.read())[:2])
    asyncio.run(go())


def test_every_mode():
    b = app.Battery("S", "n")
    for n, mode in ((0, "self"), (1, "ai"), (2, "scheduled"), (3, "tou"), (4, "stop"), (9, "")):
        app.read_report(b, app.Message(254, 39, False, E([(25, 0, n)])))
        assert (b.mode, b.scheduled) == (mode, n == 2)
    for flags, mode in (((1,), "self"), ((2,), "scheduled"), ((3,), "tou"), ((4,), "ai"), ((1, 2), "scheduled"), ((), "")):
        app.read_report(b, app.Message(254, 21, False, E([(393, 2, E([(f, 0, 1) for f in flags]))])))
        assert (b.mode, b.scheduled) == (mode, 2 in flags)
    old = app.pack([b])
    old[0].pop("mode")                                # (saved by an earlier release)
    assert app.unpack(old)[0].mode == ""


def test_one_off_tasks_overlap_by_their_dates():
    """The first runs past midnight into the second's day (#1061); what is over before today is no overlap."""
    today = date(2026, 12, 28)

    def once(n, day, a, b):
        d = today + timedelta(days=day)
        return app.Task("bkw", [(2, 0, n), (3, 0, 1), (5, 0, app.ONCE), (6, 0, d.year << 9 | d.month << 5 | d.day), (7, 2, packed((a, b)))])
    late, early = once(1, 2, 1320, 120), once(2, 3, 30, 90)
    assert app.clashes([late, early], today) == [[1, 2]] and app.clash([early], late, today) is early
    assert not app.clashes([late, once(3, 3, 120, 180)], today) and not app.clashes([late, once(4, 9, 30, 90)], today)
    assert app.clashes([once(5, -1, 600, 60), once(6, -1, 1320, 90)], today) == [[5, 6]], "last night's, still running"
    assert not app.clashes([once(5, -1, 600, 720), once(6, -1, 660, 90)], today), "over before today"
