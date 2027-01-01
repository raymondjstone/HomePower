"""Battery discovery when things go wrong or are unusual, on the real config-flow class and a running HomePower with simulated
Anker batteries: a battery that does not report its capacity is asked for it; a save that is refused, a battery that cannot be
read, HomePower set up but not running, a pending battery that cannot be added at start-up; the serial kept (or not) through
edits; the serial learned over HomePower's own connection when a battery is offline or will not save; and the background scan's
timing (the first scan after start-up, the 12-hourly one, switched off, and a scan that fails never reaching control)."""
import _home  # noqa: F401 - sets up the paths first
import asyncio
import inspect
import json
from types import SimpleNamespace

from test_drivers import FakeAnker
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import AbortFlow
from custom_components.homepower import autodiscover, runtime, websocket_api
from custom_components.homepower import _add_discovered
from custom_components.homepower.config_flow import HomePowerConfigFlow
from custom_components.homepower.core.serde import ValidationError


def use_entries(hass, *entries):
    def async_entries(domain=None, include_ignore=True, include_disabled=True):
        return [e for e in entries if include_ignore or getattr(e, "source", "user") != "ignore"]
    hass.config_entries.async_entries = async_entries
    hass.config_entries.async_entry_for_domain_unique_id = lambda domain, uid: next((e for e in entries if e.unique_id == uid), None)


def flow_for(hass, source="integration_discovery"):
    f = HomePowerConfigFlow()
    f.hass, f.handler, f.flow_id = hass, "homepower", "f1"
    f.context = {"source": source}
    return f


def found(port, serial, **kw):
    return {"vendor": "anker", "host": "127.0.0.1", "port": port, "serial": serial, "model": "A17C5", "x1": False, **kw}


def put_text(fake, addr, text, regs=8):
    raw = text.encode().ljust(regs * 2, b"\0")
    for i in range(regs):
        fake.inp[addr + i] = (raw[2 * i] << 8) | raw[2 * i + 1]


async def swapped():
    """Two batteries the router gave each other's address (#1322)."""
    h = await _home.Home().start(batteries=("a", "b", "c"), options={"auto_discover": True})
    mgr = h.mgr
    for did, sn in (("a", "AZV1AAAA"), ("b", "AZV1BBBB"), ("c", "AZV1CCCC")):
        put_text(h.fakes[did], 10100, sn)
        await mgr.save_device({**mgr.devices[did], "connection": {**mgr.devices[did]["connection"], "serial": sn}})
    port = {did: mgr.devices[did]["connection"]["port"] for did in "abc"}

    async def nothing(skip=frozenset()):
        return []
    mgr.discover_anker = nothing
    where = lambda: {did: mgr.devices[did]["connection"]["port"] for did in "abc"}
    await autodiscover.scan_once(h.hass, h.entry, mgr)
    assert where() == port, "each at its own address: nothing moves"
    put_text(h.fakes["a"], 10100, "AZV1BBBB"), put_text(h.fakes["b"], 10100, "AZV1AAAA")
    await autodiscover.scan_once(h.hass, h.entry, mgr)
    assert where() == {"a": port["b"], "b": port["a"], "c": port["c"]}, where()
    assert [mgr.devices[d]["connection"]["serial"] for d in "abc"] == ["AZV1AAAA", "AZV1BBBB", "AZV1CCCC"]
    await autodiscover.scan_once(h.hass, h.entry, mgr)
    assert where() == {"a": port["b"], "b": port["a"], "c": port["c"]}, "put right once"
    # b's address (a's first one) has a device nobody knows: b is looked for
    put_text(h.fakes["a"], 10100, "AZV1ZZZZ")
    looked, real = [], autodiscover.follow_moved

    async def follow(m, did, skip):
        looked.append((did, sorted(skip)))
    autodiscover.follow_moved = follow
    try:
        await autodiscover.scan_once(h.hass, h.entry, mgr)
        assert [d for d, _ in looked] == ["b"], looked
        # two silent together may have each other's address: each is looked for at the other's too; one that answers is left alone
        mgr.devices["c"]["connection"]["host"] = "10.9.9.9"
        for silent, left in ((["b"], True), (["b", "c"], False)):
            looked.clear()
            await autodiscover.scan_once(h.hass, h.entry, mgr, silent)
            assert ("10.9.9.9" in dict(looked)["b"]) is left, (silent, looked)
        mgr.devices["c"]["connection"]["host"] = "127.0.0.1"
        # while saving fails, or the battery was changed meanwhile, nothing is moved
        now = where()
        save, mgr.save_device = mgr.save_device, refused
        put_text(h.fakes["b"], 10100, "AZV1BBBB")
        put_text(h.fakes["a"], 10100, "AZV1AAAA")
        assert await autodiscover.put_right(mgr) == [] and where() == now
        mgr.save_device = save
        gone, mgr.being_let_go = mgr.being_let_go, lambda did: True
        assert await autodiscover.put_right(mgr) == [] and where() == now
        mgr.being_let_go = gone
        # one that does not answer says nothing of who is at its address
        for a in mgr.coordinator.adapters:
            a.driver.read_serial = refused_read
        assert await autodiscover.put_right(mgr) == [] and where() == now
    finally:
        autodiscover.follow_moved = real
    await h.stop()


async def refused_read():
    raise OSError("no answer")


async def refused(raw, new=False):
    raise ValidationError("no")


async def main():
    h = await _home.Home().start(batteries=("a",), options={"auto_discover": True})
    hass, entry, mgr = h.hass, h.entry, h.mgr
    port_a = mgr.devices["a"]["connection"]["port"]
    use_entries(hass, entry)
    hass.config_entries.flow = SimpleNamespace(async_progress_by_handler=lambda *a, **k: [])

    # ---- a battery that does not report its capacity or limits: asked for exactly those, then added with them
    fake = FakeAnker()
    fake.put(10250, 0)                     # no rated energy
    fake.put(10036, 0)
    fake.put(10038, 0)                     # no max charge / discharge power
    fake.put(10008, -300)                  # but it reports power, so its word order can be learned
    srv = await asyncio.start_server(fake.handle, "127.0.0.1", 0)
    port_b = srv.sockets[0].getsockname()[1]
    f = flow_for(hass)
    await f.async_step_integration_discovery(found(port_b, "BLANK001"))
    r = await f.async_step_discovery_confirm({"name": "Blank", "kind": "anker_e5000_pro", "control_enabled": False})
    assert r["type"] == "form" and r["step_id"] == "discovery_details", r
    assert {str(k) for k in r["data_schema"].schema} == {"capacity_wh", "max_charge_w", "max_discharge_w"}, r["data_schema"].schema
    r = await f.async_step_discovery_details({"capacity_wh": 5120, "max_charge_w": 1200, "max_discharge_w": 1200})
    assert r["reason"] == "battery_added", r
    d = mgr.devices["blank"]
    assert (d["capacity_wh"], d["max_charge_w"], d["max_discharge_w"], d["min_soc"]) == (5120, 1200, 1200, 10), d
    print("details  : asked only for what the battery did not report")

    # ---- waiting to be added and found again: at the same address it stays as it is, at another the new one takes its place (#1070)
    waiting, gone, with_other = {"flow_id": "w1", "context": {}}, [], False
    def progress(*_a, match_context=None, **_k):
        ok = "w1" not in gone and all(waiting["context"].get(k) == v for k, v in (match_context or {}).items())
        other = {"flow_id": "w2", "context": {"unique_id": "anker_OTHER", "source": "integration_discovery", "title_placeholders": {"at": "10.0.0.9:502"}}}
        ok2 = with_other and all(other["context"].get(k) == v for k, v in (match_context or {}).items())       # (another battery's card stays)
        return [*([waiting] if ok else []), *([other] if ok2 else [])]
    hass.config_entries.flow = SimpleNamespace(async_progress_by_handler=progress, async_abort=gone.append)
    f = flow_for(hass)
    await f.async_step_integration_discovery(found(port_b, "MOVED001"))
    waiting["context"] = f.context
    known = waiting["context"]
    for port, taken in ((port_b + 1, None), (port_b, False), (port_b + 1, True)):
        # (None: that one has only just begun, and has no address yet)
        waiting["context"] = {k: v for k, v in known.items() if k != "title_placeholders"} if taken is None else known
        f, with_other = flow_for(hass), True
        try:
            r = await f.async_step_integration_discovery(found(port, "MOVED001"))
        except AbortFlow as err:
            r = {"type": err.reason}
        assert (r["type"], gone) == (("form", ["w1"]) if taken else ("already_in_progress", [])), (port, r, gone)
    assert r["description_placeholders"]["host"] == f"127.0.0.1:{port_b + 1}", r
    hass.config_entries.flow = SimpleNamespace(async_progress_by_handler=lambda *a, **k: [])
    print("moved    : a battery waiting to be added is offered at the address it has now")

    # ---- a battery added in the panel is no longer offered (#1071): by its serial, or by its address when none is known
    d = dict(mgr.devices["a"])
    offers = {"w1": ("anker_NOTMINE1", f"127.0.0.1:{port_a + 7}"), "w2": (f"anker_127.0.0.1:{port_a}", f"127.0.0.1:{port_a}"),
              "w3": (None, None), "w4": ("anker_NOTMINE2", f"[fe80::1]:{port_a}"), "w5": (f"ecoflow_127.0.0.1:{port_a}", f"127.0.0.1:{port_a}")}
    gone = []
    hass.config_entries.flow = SimpleNamespace(async_abort=gone.append, async_progress_by_handler=lambda *a, **k: [
        {"flow_id": k, "context": {"unique_id": u, **({"title_placeholders": {"name": "x", "at": at}} if at else {})}} for k, (u, at) in offers.items()])
    save, said = inspect.unwrap(websocket_api.ws_save_device), []
    conn = SimpleNamespace(send_result=lambda i, r=None: said.append(r), send_error=lambda *a: said.append(a))
    msg = {"id": 1, "type": "homepower/device/save", "device": d, "new": False}
    await save(hass, conn, msg)
    assert said[0]["device_id"] == "a" and gone == ["w2"], (said, gone)
    gone.clear()       # (offered by its address alone, and its serial known since: the same battery)
    await save(hass, conn, {**msg, "device": {**d, "connection": {**d["connection"], "serial": "KNOWNSINCE"}}})
    assert gone == ["w2"], gone
    await save(hass, conn, msg)
    said[1:] = []
    hass.config_entries.flow = None                    # (the offers cannot be had: the battery is saved all the same)
    await save(hass, conn, msg)
    assert said[1]["device_id"] == "a", said
    hass.config_entries.flow = SimpleNamespace(async_progress_by_handler=lambda *a, **k: [])
    print("offered  : a battery added in the panel is no longer offered")

    # ---- two found batteries given the same name do not overwrite each other
    f = flow_for(hass)
    await f.async_step_integration_discovery(found(port_b, "BLANK002"))
    await f.async_step_discovery_confirm({"name": "Blank", "kind": "anker_e5000_pro", "control_enabled": False})
    r = await f.async_step_discovery_details({"capacity_wh": 5120, "max_charge_w": 1200, "max_discharge_w": 1200})
    assert r["reason"] == "battery_added" and "blank_2" in mgr.devices and mgr.devices["blank"]["connection"]["serial"] == "BLANK001"
    await mgr.delete_device("blank_2")

    # ---- the save is refused (say, a battery of that name was added in the panel meanwhile): the form again, nothing half-added
    real_save = mgr.save_device

    async def refuse(raw, new=False):
        raise ValidationError("A battery with that name already exists. Give this one a different name.")
    f = flow_for(hass)
    await f.async_step_integration_discovery(found(port_a + 1000, "REFUSED1"))
    f._found["port"] = port_b                     # reachable, so the probe works
    await f.async_step_discovery_confirm({"name": "Refused", "kind": "anker_e5000_pro", "control_enabled": False})
    mgr.save_device = refuse
    r = await f.async_step_discovery_details({"capacity_wh": 5120, "max_charge_w": 1200, "max_discharge_w": 1200})
    mgr.save_device = real_save
    assert r["type"] == "form" and r["errors"] == {"base": "invalid"} and "already exists" in r["description_placeholders"]["error"], r
    assert {k.schema: k.description["suggested_value"] for k in r["data_schema"].schema}["max_charge_w"] == 1200, "what was typed stays (#1283)"
    assert "refused" not in mgr.devices
    print("refused  : a refused save shows the form again with the reason")

    # ---- a known battery that moved, whose new address cannot be saved: still "known", not offered as a new one
    mgr.save_device = refuse
    r = await flow_for(hass).async_step_integration_discovery(found(port_b + 7, "BLANK001"))
    mgr.save_device = real_save
    assert r["reason"] == "battery_known" and mgr.devices["blank"]["connection"]["port"] == port_b, r
    with mgr._leaving("blank"):                   # its control is being given up just now: left alone, the next scan does it (#1082)
        r = await flow_for(hass).async_step_integration_discovery(found(port_b + 7, "BLANK001"))
    assert r["reason"] == "battery_known" and mgr.devices["blank"]["connection"]["port"] == port_b, r

    # ---- HomePower set up but not running (it failed to start): nothing is added behind its back
    real_running = runtime.running
    runtime.running = lambda h_: None
    try:
        f = flow_for(hass)
        r = await f.async_step_integration_discovery(found(port_b, "NOTRUN01"))
    finally:
        runtime.running = real_running
    assert r["type"] == "abort" and r["reason"] == "not_loaded", r
    print("not run  : HomePower set up but not running: not added")

    # ---- the serial is kept through an edit at the same address, and dropped when the battery is pointed elsewhere
    a = mgr.devices["a"]
    await mgr.save_device({**a, "connection": {**a["connection"], "serial": "KEEP0001"}})
    await mgr.save_device({**mgr.devices["a"], "connection": {"host": "127.0.0.1", "port": port_a}})
    assert mgr.devices["a"]["connection"].get("serial") == "KEEP0001"
    try:
        await mgr.save_device({**mgr.devices["a"], "connection": {"host": "127.0.0.1", "port": "not a port"}})
        raise AssertionError("a junk port was accepted")
    except ValidationError:
        pass                                       # refused by validation, with no crash on the way
    await mgr.save_device({**mgr.devices["a"], "connection": {"host": "127.0.0.1", "port": port_b}})
    assert "serial" not in mgr.devices["a"]["connection"], "pointed at another address: it may be another battery"
    await mgr.save_device({**mgr.devices["a"], "connection": {"host": "127.0.0.1", "port": port_a}})
    print("serial   : kept through an edit, dropped for another address")

    # ---- learning serials over HomePower's own connection: an offline battery or a refused save is tried again next time
    for did in ("a", "blank"):
        mgr.devices[did]["connection"].pop("serial", None)
    srv.close()
    await srv.wait_closed()                        # "blank" is now offline
    put_text = lambda fk, text: [fk.inp.__setitem__(10100 + i, (b << 8) | c)
                                 for i, (b, c) in enumerate(zip(*[iter(text.encode().ljust(16, b"\0"))] * 2))]
    put_text(h.fakes["a"], "OWNSERIAL")
    mgr.save_device = refuse
    await autodiscover.learn_serials(mgr)          # refused: nothing saved, no error
    mgr.save_device = real_save
    assert "serial" not in mgr.devices["a"]["connection"]
    await autodiscover.learn_serials(mgr)
    assert mgr.devices["a"]["connection"]["serial"] == "OWNSERIAL"
    assert "serial" not in mgr.devices["blank"]["connection"], "offline: tried again at the next scan"
    # a driver that cannot read a serial at all, and one whose read fails with an error (a reset connection, a timeout):
    # skipped without a crash, and the battery learns it once its driver can read it again
    ad = next(x for x in mgr.coordinator.adapters if x.config.device_id == "a")
    real_driver = ad.driver
    mgr.devices["a"]["connection"].pop("serial", None)
    ad.driver = SimpleNamespace()                  # no read_serial
    await autodiscover.learn_serials(mgr)
    assert "serial" not in mgr.devices["a"]["connection"], "a driver with no way to read it: nothing learnt"

    async def reset() -> str:
        raise ConnectionResetError("the battery closed the connection")
    ad.driver = SimpleNamespace(read_serial=reset)
    await autodiscover.learn_serials(mgr)
    assert "serial" not in mgr.devices["a"]["connection"], "a failed read: tried again at the next scan"
    ad.driver = real_driver
    await autodiscover.learn_serials(mgr)
    assert mgr.devices["a"]["connection"]["serial"] == "OWNSERIAL"
    print("learn    : offline and refused batteries are left for the next scan")

    # ---- the background scan: off does nothing; a moved battery that will not save is logged; a failed scan is contained
    asked = []

    async def discover(skip=frozenset()):
        asked.append(set(skip))
        return [{"host": "10.0.0.9", "port": 502, "serial": "OWNSERIAL", "model": "A17C5", "x1": False}]
    mgr.discover_anker = discover
    entry_off = SimpleNamespace(options={"auto_discover": False})
    assert await autodiscover.scan_once(hass, entry_off, mgr) == [] and not asked, "switched off: nothing is scanned"
    with mgr._leaving("a"):                       # (its control is being given up: left to the next scan, #1082)
        await autodiscover.scan_once(hass, entry, mgr)
    assert mgr.devices["a"]["connection"]["host"] == "127.0.0.1"
    mgr.save_device = refuse
    await autodiscover.scan_once(hass, entry, mgr)
    mgr.save_device = real_save
    assert mgr.devices["a"]["connection"]["host"] == "127.0.0.1", "the refused update left it as it was"
    # a battery Anker's own integration reads is not contacted (it holds the battery's one Modbus connection)
    real_entries = hass.config_entries.async_entries
    anker = [SimpleNamespace(data={"ip_address": "10.0.0.20"}), SimpleNamespace(data={})]
    hass.config_entries.async_entries = lambda domain=None, *a, **k: anker if domain == "anker_solix_official" else real_entries(domain, *a, **k)
    asked.clear()
    mgr.save_device = refuse                      # (the battery found is not moved here: only what is asked matters)
    await autodiscover.scan_once(hass, entry, mgr)
    mgr.save_device = real_save
    assert asked == [{"127.0.0.1", "10.0.0.20"}], asked
    hass.config_entries.async_entries = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("not set up"))
    assert autodiscover.anker_integration_hosts(hass) == set(), "a failure only leaves the scan as wide as before"
    hass.config_entries.async_entries = real_entries

    tasks, unloads, timers = [], [], []
    fake_entry = SimpleNamespace(options={"auto_discover": True}, async_on_unload=unloads.append,
                                 async_create_background_task=lambda hass_, coro, name: tasks.append(coro))
    real_track, real_first = autodiscover.async_track_time_interval, autodiscover.FIRST_SCAN_AFTER_S
    autodiscover.async_track_time_interval = lambda hass_, fn, every: timers.append((fn, every)) or (lambda: None)
    autodiscover.FIRST_SCAN_AFTER_S = 0
    try:
        autodiscover.async_start(hass, fake_entry, mgr)
        assert len(tasks) == 1 and timers[0][1] == autodiscover.SCAN_EVERY and unloads, (tasks, timers)
        asked.clear()
        await tasks.pop()                          # the first scan, after start-up
        assert asked == [{"127.0.0.1"}], asked
        timers[0][0](None)                         # twelve hours later
        assert len(tasks) == 1
        mgr.discover_anker = lambda skip=frozenset(): (_ for _ in ()).throw(OSError("network down"))
        await tasks.pop()                          # a scan that fails is logged, never raised
        mgr.discover_anker = discover
        # a battery at an IP address not answering: a scan sooner, once it has been silent ten minutes, at most once an hour (#536)
        check = next(fn for fn, every in timers if every == autodiscover.CHECK_EVERY)
        real_mono, busy = autodiscover.time.monotonic, autodiscover.scan_once
        clock, scans = [10_000_000.0], []
        autodiscover.time.monotonic = lambda: clock[0]
        async def counted(*a):
            scans.append((clock[0], list(a[3]) if len(a) > 3 else []))
            return []
        autodiscover.scan_once = counted
        snap = mgr.coordinator._snap.devices
        was_link = {d: st.link for d, st in snap.items()}
        for st in snap.values():
            st.link = "online"
        snap["a"].link = "offline"
        check(None)
        assert not tasks, "silent from now: not yet"
        clock[0] += autodiscover.DOWN_SCAN_AFTER_S
        check(None)
        assert len(tasks) == 1, tasks
        await tasks.pop()
        assert scans == [(clock[0], ["a"])], scans
        clock[0] += 600
        check(None)
        assert not tasks, "a scan less than an hour ago: not again yet"
        clock[0] += autodiscover.DOWN_SCAN_GAP_S
        gate = asyncio.Event()
        async def slow(*a):
            await gate.wait()
            return []
        autodiscover.scan_once = slow
        check(None)
        running = asyncio.ensure_future(tasks.pop())
        await asyncio.sleep(0)
        clock[0] += autodiscover.DOWN_SCAN_GAP_S
        check(None)
        assert not tasks, "a scan is running: no second one"
        timers[0][0](None)                         # the 12-hourly one at the same moment does not run either
        await tasks.pop()
        gate.set(); await running
        autodiscover.scan_once = counted
        clock[0] += autodiscover.DOWN_SCAN_GAP_S
        fake_entry.options["auto_discover"] = False
        check(None)
        assert not tasks, "switched off: no scan"
        fake_entry.options["auto_discover"] = True
        # still not found: looked for less and less often (the search connects to every device on its port), at most daily;
        # answering again starts afresh (#594)
        def hours_to_next() -> int | None:
            for h in range(1, 60):
                clock[0] += 3600
                check(None)
                if tasks:
                    return h
            return None
        gaps = []
        for _ in range(7):
            gaps.append(hours_to_next())
            await tasks.pop()
        assert gaps[1:] == [4, 8, 16, 24, 24, 24], gaps
        clock[0] += autodiscover.DOWN_SCAN_GAP_S   # (the last scan of any kind an hour ago)
        snap["a"].link = "online"
        check(None)                                # answering: forgotten
        snap["a"].link = "offline"
        check(None)
        clock[0] += autodiscover.DOWN_SCAN_AFTER_S
        check(None)
        assert len(tasks) == 1, "silent again: looked for after ten minutes, as at first"
        await tasks.pop()
        assert hours_to_next() == 1, "and an hour after that"
        await tasks.pop()
        # answering again: forgotten, so a later silence is timed afresh; one with no address, or gone, is never counted
        since = {}
        assert autodiscover.silent_long(mgr, clock[0], since) == [] and "a" in since
        snap["a"].link = "online"
        since["gone"] = 0.0
        assert autodiscover.silent_long(mgr, clock[0] + 9e9, since) == [] and since == {}
        snap["a"].link = "stale"
        real_conn = mgr.devices["a"]["connection"]
        mgr.devices["a"]["connection"] = {}
        assert autodiscover.silent_long(mgr, 0, since) == [] and autodiscover.silent_long(mgr, 9e9, since) == []
        mgr.devices["a"]["connection"] = real_conn
        assert autodiscover.silent_long(SimpleNamespace(coordinator=None, devices={}), 0, {}) == []
        for d, link in was_link.items():
            snap[d].link = link
        autodiscover.time.monotonic, autodiscover.scan_once = real_mono, busy
        fake_entry.options["auto_discover"] = False
        autodiscover.async_start(hass, fake_entry, mgr)
        asked.clear()
        mgr.discover_anker = discover
        await tasks.pop()                          # off at start-up: no wait and no scan
        assert not asked
    finally:
        autodiscover.async_track_time_interval, autodiscover.FIRST_SCAN_AFTER_S = real_track, real_first
    print("scan     : first scan, 12-hourly, sooner for a silent battery, off, and a failure contained")

    # ---- a battery confirmed before HomePower was set up that cannot be added when it starts: said so, HomePower still starts
    notes, updated = [], {}
    import homeassistant.components.persistent_notification as pn
    real_create = pn.async_create
    pn.async_create = lambda hass_, message, title=None, notification_id=None: notes.append((notification_id, message))
    hass.config_entries.async_update_entry = lambda e, data=None, **kw: updated.update(data=data)
    try:
        pending = SimpleNamespace(data={"discovered": {"name": "Gone", "kind": "anker_e5000_pro",
                                                       "connection": {"host": "127.0.0.1", "port": 1}}})
        await _add_discovered(hass, pending, mgr)    # unreachable, so its capacity cannot be read and the save is refused
    finally:
        pn.async_create = real_create
    assert "gone" not in mgr.devices and updated["data"] == {}, (mgr.devices.keys(), updated)
    assert notes and notes[0][0] == "homepower_discovered" and "Gone" in notes[0][1], notes
    await _add_discovered(hass, SimpleNamespace(data={}), mgr)     # nothing pending: nothing happens
    print("pending  : a battery that cannot be added is reported; HomePower still starts")

    assert entry.state is ConfigEntryState.LOADED
    await h.stop()
    # ---- a battery other than Anker's that the router moved: found again by its serial on its old network (#536)
    saved_devs, probes = [], []
    fm = SimpleNamespace(being_let_go=lambda did: False, devices={
        "ez": {"device_id": "ez", "driver": "apsystems_ezhi", "connection": {"host": "192.168.7.20", "serial": "EZ123"}},
        "mb": {"device_id": "mb", "driver": "ecoflow_modbus", "connection": {"host": "192.168.7.30", "port": "x"}},
        "hn": {"device_id": "hn", "driver": "zendure", "connection": {"host": "solarflow.lan", "serial": "Z1"}},
        "ak": {"device_id": "ak", "driver": "anker_modbus", "connection": {"host": "192.168.7.40", "serial": "A1"}},
        "cl": {"device_id": "cl", "driver": "ecoflow_stream", "connection": {"sn": "S"}},
        "new": {"device_id": "new", "driver": "apsystems_ezhi", "connection": {"host": "192.168.7.50"}},
        "bad": {"device_id": "bad", "driver": "apsystems_ezhi", "connection": {"host": "192.168.7.60"}},
        "nos": {"device_id": "nos", "driver": "local_http", "connection": {"host": "192.168.7.70"}},
        "off": {"device_id": "off", "driver": "zendure", "connection": {"host": "192.168.7.80"}},
    })
    answers = {"192.168.7.21": {"serial": "OTHER"}, "192.168.7.22": "fail", "192.168.7.23": {"serial": "ez123"},
               "192.168.7.50": {"serial": "new9"}, "192.168.7.60": {"serial": "bad1"}, "192.168.7.70": {"serial": None}}
    async def fprobe(raw):
        host = raw["connection"]["host"]
        probes.append((raw["device_id"], host))
        got = answers.get(host, "fail")
        if got == "fail":
            raise ValidationError("could not read the battery")
        return got
    async def fsave(raw, new=False):
        if raw["device_id"] == "bad":
            raise ValidationError("refused")
        saved_devs.append(raw)
        fm.devices[raw["device_id"]] = raw
        return raw
    fm.probe, fm.save_device = fprobe, fsave
    real_open = autodiscover._port_open
    autodiscover._port_open = lambda h, port, timeout=1.0: asyncio.sleep(0, result=h in answers and port == 80)
    try:
        # learnt while it answers (not Anker's, not one with no address, not one silent now, not one whose driver has none)
        await autodiscover.learn_device_serials(fm, ["mb"])
        assert fm.devices["new"]["connection"]["serial"] == "NEW9", fm.devices["new"]
        assert not any("serial" in fm.devices[d]["connection"] for d in ("bad", "nos", "off")), "refused, none read, not answering"
        assert {d for d, _h in probes} == {"new", "bad", "nos", "off"}, probes
        probes.clear(); saved_devs.clear()
        # moved: the other devices on its port are asked, and it goes to the one with its serial; the skipped one is not asked
        assert await autodiscover.follow_moved(fm, "ez", {"192.168.7.21"}) == "192.168.7.23"
        assert [h for _d, h in probes] == ["192.168.7.22", "192.168.7.23"] and all(d == "ez-moved" for d, _h in probes), probes
        assert fm.devices["ez"]["connection"] == {"host": "192.168.7.23", "serial": "EZ123"}, fm.devices["ez"]
        # settings changed while it was looked for are kept, a battery removed or moved by hand meanwhile is left alone (#1058)
        base = {"device_id": "ez", "driver": "apsystems_ezhi", "name": "Old", "connection": {"host": "192.168.7.20", "serial": "EZ123"}}
        def meanwhile(change):
            async def probe(raw):
                change()
                return await fprobe(raw)
            fm.devices["ez"], fm.probe = json.loads(json.dumps(base)), probe
            return autodiscover.follow_moved(fm, "ez", {"192.168.7.21", "192.168.7.22"})
        assert await meanwhile(lambda: fm.devices["ez"].update(name="New")) == "192.168.7.23"
        assert fm.devices["ez"]["name"] == "New" and fm.devices["ez"]["connection"]["host"] == "192.168.7.23", fm.devices["ez"]
        assert await meanwhile(lambda: fm.devices.pop("ez", None)) is None and "ez" not in fm.devices, "not brought back"
        assert await meanwhile(lambda: fm.devices["ez"].update(connection={"host": "192.168.7.99"})) is None
        assert fm.devices["ez"]["connection"] == {"host": "192.168.7.99"}, fm.devices["ez"]
        fm.devices["ez"], fm.probe = json.loads(json.dumps(base)), fprobe
        # nothing with its serial: left where it was
        fm.devices["ez"]["connection"]["host"] = "192.168.7.20"; answers.pop("192.168.7.23")
        assert await autodiscover.follow_moved(fm, "ez", set()) is None and fm.devices["ez"]["connection"]["host"] == "192.168.7.20"
        # never: no serial, a port that is not a number, a host name, Anker's (the scan's), no address, unknown
        for did in ("mb", "hn", "ak", "cl", "nope"):
            assert await autodiscover.follow_moved(fm, did, set()) is None, did
        fm.devices["mb"]["connection"]["serial"] = "M1"
        assert await autodiscover.follow_moved(fm, "mb", set()) is None, "a port that is not a number"
        fm.devices["mb"]["connection"]["port"] = None
        assert autodiscover._port_of(fm.devices["mb"]) == 502 and autodiscover._port_of(fm.devices["ez"]) == 80
        # in a scan: each silent battery is looked for, and one that fails does not stop the next
        followed = []
        real_follow = autodiscover.follow_moved
        async def follow(m, did, skip):
            followed.append(did)
            if did == "x":
                raise OSError("network down")
        autodiscover.follow_moved = follow
        real_disc = mgr.discover_anker
        mgr.discover_anker = lambda skip=frozenset(): asyncio.sleep(0, result=[])
        try:
            await autodiscover.scan_once(hass, SimpleNamespace(options={"auto_discover": True}), mgr, ["x", "y"])
        finally:
            autodiscover.follow_moved, mgr.discover_anker = real_follow, real_disc
        assert followed == ["x", "y"], followed
    finally:
        autodiscover._port_open = real_open
    # a port really open, and one that is not
    srv = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    assert await autodiscover._port_open("127.0.0.1", port)
    srv.close(); await srv.wait_closed()
    assert not await autodiscover._port_open("127.0.0.1", port, 0.5)
    await swapped()
    print("moved    : a battery found again by its serial, learnt first, nothing moved on less")
    print("E2E DISCOVERY EDGES OK")


asyncio.run(main())
