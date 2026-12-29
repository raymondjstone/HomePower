"""Smart meters (core/meters.py, meter_sources.py): settings, the Anker Smart Meter Gen 2's registers, Shelly channels, and
solar from another inverter counted once."""
import asyncio

import pytest

from core.meters import (MeterReading, channel_watts, combine, decode_anker_meter, ext_solar, measures, meter_from_dict, seen_solar,
                         shelly_channels)
from core.serde import ValidationError
from hp.drivers.anker import AnkerModbusDriver
from hp.drivers.modbus import from_i32
from hp.meter_sources import AnkerMeterSource, reading_view
from test_drivers import cfg as battery_cfg, fake_anker


def anker(**chan):
    return {"meter_id": "house", "name": "House meter", "kind": "anker_smart_meter_gen2",
            "connection": {"host": "192.168.1.30"}, "channels": [{"key": k, "role": r} for k, r in chan.items()]}


def test_meter_settings_are_checked_and_tidied():
    m = meter_from_dict(anker())
    assert m["connection"] == {"host": "192.168.1.30", "port": 502, "unit_id": 1}
    assert [(c["key"], c["role"]) for c in m["channels"]] == [("ct1", "grid"), ("ct2", "solar")]     # the usual wiring
    assert [c["role"] for c in meter_from_dict(anker(ct2="none", ct1="grid"))["channels"]] == ["grid", "none"]   # its own order
    s = meter_from_dict({"meter_id": "shelly", "name": "Shelly", "kind": "shelly", "ha_device": "abc",
                         "channels": [{"entity": "sensor.em_power", "role": "grid", "invert": "yes"}, {"entity": "sensor.pv", "role": "solar"}]})
    assert s["channels"][0] == {"key": "sensor.em_power", "entity": "sensor.em_power", "role": "grid", "invert": True, "label": "sensor.em_power"}
    assert s["ha_device"] == "abc"
    for bad in ({**anker(), "meter_id": "House!"}, {**anker(), "name": ""}, {**anker(), "kind": "toaster"},
                {**anker(), "connection": {}}, anker(ct1="wind"), anker(ct3="grid"), anker(ct1="none", ct2="none"),
                {"meter_id": "x", "name": "x", "kind": "entities", "channels": [{"entity": "not an entity", "role": "grid"}]},
                {"meter_id": "x", "name": "x", "kind": "entities", "channels": [{"entity": "sensor.a", "role": "grid"}, {"entity": "sensor.a", "role": "solar"}]},
                {"meter_id": "x", "name": "x", "kind": "entities", "channels": []}, "nonsense"):
        with pytest.raises(ValidationError):
            meter_from_dict(bad)


def test_channel_roles():
    assert channel_watts("grid", 500.0, False) == 500.0 and channel_watts("grid", 500.0, True) == -500.0
    assert channel_watts("solar", -2400.0, False) == 2400.0           # a solar clamp fitted either way round
    assert channel_watts("solar", -4.0, False) == 0.0                 # the inverter's own draw at night: no solar
    assert channel_watts("grid", float("nan"), False) is None and channel_watts("grid", 5e6, False) is None
    m = meter_from_dict({"meter_id": "s", "name": "S", "kind": "shelly", "channels": [
        {"entity": "sensor.a", "role": "grid"}, {"entity": "sensor.b", "role": "grid"}, {"entity": "sensor.c", "role": "grid"},
        {"entity": "sensor.pv", "role": "solar"}, {"entity": "sensor.x", "role": "none"}]})
    r = combine(m, {"sensor.a": 100.0, "sensor.b": -50.0, "sensor.c": 20.0, "sensor.pv": -1500.0, "sensor.x": 9.0})
    assert (r.online, r.grid_w, r.solar_w) == (True, 70.0, 1500.0)      # three phases add up to the grid
    r = combine(m, {"sensor.a": 100.0, "sensor.b": None, "sensor.c": 20.0, "sensor.pv": 800.0})
    assert r.grid_w is None and r.solar_w == 800.0                      # half a sum is a wrong figure, not a smaller one
    assert r.missing == ("grid",)                                       # ...and it says which part is missing
    r = combine(m, {"sensor.a": None, "sensor.b": None, "sensor.c": None, "sensor.pv": None})
    assert not r.online and r.error
    r = combine(m, {"sensor.a": None, "sensor.b": None, "sensor.c": None, "sensor.pv": None, "sensor.x": 9.0})
    assert not r.online, "a channel that is not used answering is no reading of the meter"


def _meter_regs(ct1=-850, ct2=-2300, order="big"):
    regs = {a: 0 for a in range(10620, 10713)}

    def put(a, v):
        regs[a], regs[a + 1] = from_i32(v, order)

    for i, w in enumerate(b"A17X8".ljust(20, b"\x00")[::2]):
        regs[10620 + i] = (w << 8) | b"A17X8".ljust(20, b"\x00")[2 * i + 1]
    for i, w in enumerate(range(0, 20, 2)):
        pair = b"AZV8E0A1234567890000"[w:w + 2]
        regs[10702 + i] = (pair[0] << 8) | pair[1]
    regs[10630] = 1
    regs[10632] = 2398                       # 239.8 V
    regs[10635] = 0xFFFF & -362              # -3.62 A
    put(10638, ct1)
    put(10644, ct1)
    put(10669, ct2)
    put(10675, ct2)
    put(10656, 123456)                       # 12345.6 kWh bought
    put(10664, 789)                          # 78.9 kWh sold
    regs[10696], regs[10697] = 0x0102, 0x0304
    return regs


def test_anker_smart_meter_gen2_registers():
    raw, info = decode_anker_meter(_meter_regs())
    assert raw == {"ct1": -850.0, "ct2": -2300.0}
    assert info["model"] == "A17X8" and info["serial"] == "AZV8E0A1234567890000" and info["firmware"] == "1.2.3.4"
    assert info["phases"] == "single phase" and info["voltage"][0] == 239.8 and info["ct1_current"][0] == -3.62
    assert info["ct1_import_kwh"] == 12345.6 and info["ct1_export_kwh"] == 78.9
    assert decode_anker_meter(_meter_regs(order="little"))[0] == raw              # words the other way round are recognised
    r = combine(meter_from_dict(anker()), raw, info)
    assert (r.grid_w, r.solar_w) == (-850.0, 2300.0)                              # exporting 850 W while the panels give 2.3 kW


def test_anker_meter_read_over_modbus_and_a_meter_that_does_not_answer():
    async def go():
        async with fake_anker() as dev:
            dev.inp.update(_meter_regs(ct1=420, ct2=-1900))
            m = meter_from_dict({**anker(), "connection": {"host": "127.0.0.1", "port": dev.port}})
            src = AnkerMeterSource(m)
            r = await src.read()
            assert (r.online, r.grid_w, r.solar_w) == (True, 420.0, 1900.0)
            v = reading_view(m, r)
            assert v["channels"] == {"ct1": 420, "ct2": -1900} and v["info"]["model"] == "A17X8"
            await src.close()
        dead = AnkerMeterSource(meter_from_dict({**anker(), "connection": {"host": "127.0.0.1", "port": 1}}))
        r = await dead.read()
        assert not r.online and r.error and r.grid_w is None
        await dead.close()
    asyncio.run(go())


def test_shelly_channels_and_their_usual_roles():
    pro3em = [{"entity_id": f"sensor.pro3em_phase_{p}_power", "unique_id": f"aa:bb-em:0-{p}_act_power", "name": f"Phase {p.upper()}"} for p in "abc"]
    pro3em.append({"entity_id": "sensor.pro3em_total_power", "unique_id": "aa:bb-em:0-total_act_power", "name": "Total"})
    ch = shelly_channels(pro3em)
    assert ch[0]["entity"] == "sensor.pro3em_total_power" and ch[0]["role"] == "grid"
    assert [c["role"] for c in ch[1:]] == ["none"] * 3                          # the phases are in the total already
    no_total = shelly_channels(pro3em[:3])
    assert [c["role"] for c in no_total] == ["grid"] * 3
    proem = [{"entity_id": f"sensor.proem_{n}", "unique_id": f"cc-em1:{n}-power_em1", "name": f"Channel {n + 1}"} for n in (1, 0)]
    assert [(c["entity"], c["role"]) for c in shelly_channels(proem)] == [("sensor.proem_0", "grid"), ("sensor.proem_1", "solar")]
    em = [{"entity_id": f"sensor.em_{n}", "unique_id": f"dd-emeter_{n}-power", "name": f"EM {n}"} for n in (0, 1)]
    assert [c["role"] for c in shelly_channels(em)] == ["grid", "solar"]
    em3 = [{"entity_id": f"sensor.em3_{n}", "unique_id": f"ee-emeter_{n}-power", "name": f"Phase {n}"} for n in (0, 1, 2)]
    assert [c["role"] for c in shelly_channels(em3)] == ["grid"] * 3            # a 3EM's three phases are the grid
    relay = [{"entity_id": "sensor.plug_power", "unique_id": "ff-switch:0-power", "name": "Plug"}]
    assert [c["role"] for c in shelly_channels(relay)] == ["none"]


def test_solar_from_another_inverter_is_counted_once():
    m_solar = meter_from_dict(anker())
    m_grid = meter_from_dict(anker(ct1="grid", ct2="none"))
    ok = MeterReading(online=True, grid_w=-500.0, solar_w=1800.0)
    assert measures(m_solar, "solar") and not measures(m_grid, "solar")
    assert ext_solar([(m_solar, ok)], [1750.0]) == (1800.0, "House meter")            # the meter, not the battery's copy as well
    assert ext_solar([(m_solar, MeterReading(online=False))], [1750.0]) == (None, "")  # the meter measures it but is offline
    assert ext_solar([(m_grid, ok)], [1750.0]) == (1750.0, "the batteries' paired meter")
    assert ext_solar([], []) == (None, "")


def test_the_same_solar_seen_by_two_batteries_counts_once():
    # #1005
    assert seen_solar([]) == [] and seen_solar([("anker_modbus", 0.0)]) == [0.0]
    assert seen_solar([("anker_modbus", 1750.0), ("anker_modbus", 1742.0), ("solis", 1760.0)]) == [1760.0]
    assert seen_solar([("sessy", 600.0), ("sessy", 610.0)]) == [1210.0]                  # a clamp each, on two phases
    assert seen_solar([("sessy", 600.0), ("anker_modbus", 1800.0), ("sessy", 610.0)]) == [1800.0]


def test_solarbank_reports_third_party_pv_apart_from_its_own_panels():
    async def go():
        async with fake_anker() as dev:
            dev.put(10002, 600)                      # its own panels
            dev.put(10004, -1200)                    # solar from another inverter, as its paired Anker meter measures it
            d = AnkerModbusDriver(battery_cfg(dev.port))
            a = await d.read()
            assert a.pv_w == 600 and a.pv_ext_w == 1200
            dev.put(10004, 9_000_000)                # a misread
            assert (await d.read()).pv_ext_w is None
            await d.close()
        async with fake_anker() as dev:
            dev.put(10004, 2100)
            x1 = AnkerModbusDriver(battery_cfg(dev.port, house_meter=True))
            assert (await x1.read()).pv_ext_w == 2100   # an X1 has the same reading (Anker's X1 document)
            await x1.close()
    asyncio.run(go())


def test_finding_meters_by_themselves():
    from core.meters import anker_product_code, integration_meters, looks_like_anker_meter, not_added

    assert anker_product_code("AZVDNSL1234567890") == "DNSL" and anker_product_code("123QNA4567890123") == "QNA"
    assert anker_product_code("short") is None
    assert looks_like_anker_meter(None, "AZVDNSM1234567890", None)                  # the serial says so
    assert looks_like_anker_meter("A17X8", "", 2) and not looks_like_anker_meter("A17X8", "", 0)
    assert not looks_like_anker_meter("", "", 1) and not looks_like_anker_meter("\x00\x01", None, 1)
    sensors = [
        {"entity_id": "sensor.meter_ct1", "unique_id": "01J_primary_total_active_power", "platform": "anker_solix_official", "device_id": "d1", "device_name": "Anker meter"},
        {"entity_id": "sensor.meter_ct2", "unique_id": "01J_secondary_total_active_power", "platform": "anker_solix_official", "device_id": "d1", "device_name": "Anker meter"},
        {"entity_id": "sensor.meter_v", "unique_id": "01J_primary_phase_1_voltage", "platform": "anker_solix_official", "device_id": "d1"},
        {"entity_id": "sensor.sb_power", "unique_id": "01K_battery_power", "platform": "anker_solix_official", "device_id": "d2"},
        {"entity_id": "sensor.ef_meter", "unique_id": "ecoflow-api-M123-powGetSysGrid", "platform": "ecoflow_cloud", "device_id": "d3", "device_name": "EF meter", "device_model": "Smart Meter"},
        {"entity_id": "sensor.stream_grid", "unique_id": "ecoflow-api-BK1-powGetSysGrid", "platform": "ecoflow_cloud", "device_id": "d4", "device_model": "STREAM Ultra X"},
    ]
    found = integration_meters(sensors)
    assert [(f["name"], [(c["entity"], c["role"]) for c in f["channels"]]) for f in found] == [
        ("Anker meter", [("sensor.meter_ct1", "grid"), ("sensor.meter_ct2", "solar")]), ("EF meter", [("sensor.ef_meter", "grid")])]
    assert all(meter_from_dict({**f, "meter_id": "x"}) for f in found)                 # ready to save as they are
    have = [{"meter_id": "a", "kind": "entities", "channels": [{"entity": "sensor.ef_meter", "role": "grid"}]},
            {"meter_id": "b", "kind": "anker_smart_meter_gen2", "connection": {"host": "10.0.0.5", "serial": "AZVDNSL1"}}]
    net = [{"kind": "anker_smart_meter_gen2", "connection": {"host": "10.0.0.9", "serial": "azvdnsl1"}},   # moved: same serial
           {"kind": "anker_smart_meter_gen2", "connection": {"host": "10.0.0.5"}},
           {"kind": "anker_smart_meter_gen2", "connection": {"host": "10.0.0.7", "serial": "OTHER"}}]
    left = not_added(found + net, have)
    assert [f.get("name") or f["connection"]["host"] for f in left] == ["Anker meter", "10.0.0.7"]


def test_the_network_scan_tells_a_meter_from_a_battery():
    from hp.drivers import discovery

    async def go():
        async with fake_anker() as dev:                       # a battery: still a battery
            r = await discovery.probe_host("127.0.0.1", dev.port)
            assert r and not r.get("meter") and r["soc"] == 62
        async with fake_anker() as dev:                       # an X1 in standby: no power limits, and its own meter's block
            dev.inp[10014], dev.inp[10000] = 40, 3
            for a in range(10036, 10040):
                dev.inp[a] = 0
            dev.inp.update(_meter_regs())
            r = await discovery.probe_host("127.0.0.1", dev.port)
            assert r and not r.get("meter"), r                # still a battery
        async with fake_anker() as dev:                       # a meter: no battery figures, its meter registers
            for a in range(10000, 10260):
                dev.inp[a] = 0
            dev.inp[10014] = 0
            dev.inp.update(_meter_regs())
            r = await discovery.probe_host("127.0.0.1", dev.port)
            assert r and r["meter"] and r["kind"] == "anker_smart_meter_gen2" and r["serial"] == "AZV8E0A1234567890000", r
    asyncio.run(go())


def test_a_meter_that_does_not_answer_is_not_asked_every_cycle():
    import time

    async def go():
        from hp.drivers.modbus import ModbusTcpClient
        src = AnkerMeterSource(meter_from_dict({**anker(), "connection": {"host": "127.0.0.1", "port": 1}}),
                               client=ModbusTcpClient("127.0.0.1", 1, 1, timeout=0.2))
        r = await src.read()
        assert not r.online and "the meter" in r.error and "battery" not in r.error, r.error
        t = time.monotonic()
        r = await src.read()                                  # straight after: not asked again (no connection attempt)
        assert time.monotonic() - t < 0.2 and "trying again in" in r.error, r.error
        first = src._wait
        src._retry_at = 0
        await src.read()
        assert src._wait == 2 * first                        # longer each time it still does not answer
        src._wait, src._retry_at = 240, 0
        await src.read()
        assert src._wait == 300                              # five minutes at most
        await src.close()
        async with fake_anker() as dev:                       # and as soon as it answers again, back to every cycle
            dev.inp.update(_meter_regs())
            src.client = type(src.client)("127.0.0.1", dev.port, 1)
            assert (await src.read(force=True)).online and src._retry_at == 0 and src._wait == 0
            assert (await src.read()).online
            await src.close()
    asyncio.run(go())


def test_one_meter_two_ways_in_is_offered_once():
    from core.meters import merge_found

    net = {"kind": "anker_smart_meter_gen2", "name": "A17X8", "connection": {"host": "10.0.0.7", "port": 502}}
    integ = {"kind": "entities", "name": "Anker meter", "host": "10.0.0.7", "ha_device": "d1",
             "channels": [{"entity": "sensor.ct1", "role": "grid"}]}
    shelly = {"kind": "shelly", "name": "Shelly", "ha_device": "d2", "channels": [{"entity": "sensor.sh", "role": "grid"}]}
    got = merge_found([net, shelly], [integ], [])
    assert [f["name"] for f in got] == ["Shelly", "Anker meter"] and all("host" not in f for f in got)   # via its integration only
    mine = [{"meter_id": "m", "kind": "anker_smart_meter_gen2", "connection": {"host": "10.0.0.7"}, "channels": []}]
    assert [f["name"] for f in merge_found([net, shelly], [integ], mine)] == ["Shelly"]     # read over Modbus already: neither
    assert [f["name"] for f in merge_found([net], [], [])] == ["A17X8"]                    # no integration: the network one


def test_a_meters_grid_energy_from_its_own_counters():
    """An Anker meter's grid energy: its counters' rises, added to totals that only go up (coord_meters._count_meter_grid)."""
    from types import SimpleNamespace
    from core.energy import EnergyMeter
    from core.meters import meter_energy_keys
    from hp.coord_meters import CoordMetersMixin

    c = SimpleNamespace(meter=EnergyMeter())
    clock = [0.0]
    def count(m, info, after=31.0):
        clock[0] += after
        CoordMetersMixin._count_meter_grid(c, m, info, "mgrid:m", clock[0])
    both = meter_from_dict({**anker(), "channels": [{"key": "ct1", "role": "grid"}, {"key": "ct2", "role": "grid", "invert": True}]})
    info = {"ct1_import_kwh": 100.0, "ct1_export_kwh": 10.0, "ct2_import_kwh": 50.0, "ct2_export_kwh": 5.0}
    count(both, info)
    assert (c.meter.get("mgrid:m_in"), c.meter.get("mgrid:m_out")) == (0.0, 0.0)          # the first counts: a starting point
    count(both, {**info, "ct1_import_kwh": 101.0, "ct2_import_kwh": 52.0, "ct2_export_kwh": 5.5})
    assert (c.meter.get("mgrid:m_in"), c.meter.get("mgrid:m_out")) == (1.5, 2.0)          # ct2 reversed: its import is export
    count(both, None)                                                                      # no reading: nothing, and nothing lost
    # a misread 0 (a battery in trouble) and back: nothing added, again and again (it was the whole count each time)
    for _ in range(3):
        count(both, {**info, "ct1_import_kwh": 0.0, "ct2_import_kwh": 52.0, "ct2_export_kwh": 5.5})
        count(both, {**info, "ct1_import_kwh": 101.0, "ct2_import_kwh": 52.0, "ct2_export_kwh": 5.5})
    assert (c.meter.get("mgrid:m_in"), c.meter.get("mgrid:m_out")) == (1.5, 2.0)
    count(both, {**info, "ct1_import_kwh": 40.0, "ct2_import_kwh": 52.0, "ct2_export_kwh": 5.5})    # a low misread, then more use
    count(both, {**info, "ct1_import_kwh": 101.5, "ct2_import_kwh": 52.0, "ct2_export_kwh": 5.5})
    assert c.meter.get("mgrid:m_in") == 2.0                                                  # only the real rise
    # a real reset: lower for longer than a dip, then the new count is the starting point
    count(both, {**info, "ct1_import_kwh": 0.5, "ct2_import_kwh": 52.0, "ct2_export_kwh": 5.5})
    count(both, {**info, "ct1_import_kwh": 0.6, "ct2_import_kwh": 52.0, "ct2_export_kwh": 5.5}, after=700.0)
    count(both, {**info, "ct1_import_kwh": 1.0, "ct2_import_kwh": 52.0, "ct2_export_kwh": 5.5})
    assert round(c.meter.get("mgrid:m_in"), 6) == 2.5                                       # (from the reset's first count, 0.5)
    count(both, {**info, "ct1_import_kwh": 101.0, "ct2_import_kwh": 52.0, "ct2_export_kwh": 5.5})   # (back where the test was)
    c.meter.totals["mgrid:m_in"] = 1.5
    count(both, {**info, "ct1_import_kwh": 1010.0, "ct2_import_kwh": 52.0, "ct2_export_kwh": 5.5})   # x10: a scale change, no jump
    count(both, {**info, "ct1_import_kwh": 1011.0, "ct2_import_kwh": 52.0, "ct2_export_kwh": 5.5})
    assert (c.meter.get("mgrid:m_in"), c.meter.get("mgrid:m_out")) == (2.5, 2.0)
    # Home Assistant down for four days: 120 kWh used meanwhile is real use (small beside the counter's 1011), not a jump
    count(both, {**info, "ct1_import_kwh": 1131.0, "ct2_import_kwh": 52.0, "ct2_export_kwh": 5.5})
    assert c.meter.get("mgrid:m_in") == 122.5
    count(meter_from_dict(anker(ct1="solar", ct2="solar")), info)                          # no grid clamp: nothing counted
    assert meter_energy_keys("house") == ("mgrid:house", "msolar:house")


def test_a_reading_the_wrong_way_round():
    from core.sanity import cannot_export, mirror_images, readings_disagree

    assert mirror_images(1200, -1150) and mirror_images(-800, 820)            # the same power, turned round
    assert not mirror_images(1200, 1150) and not mirror_images(1200, -300)     # agreeing; or another place altogether
    assert not mirror_images(100, -100)                                        # too small to tell
    assert readings_disagree(1200, -1150)                                       # (and they do disagree)
    assert cannot_export(True, 0, 0) and not cannot_export(False, 0, 0)        # night, nothing making power
    assert not cannot_export(True, 600, 0) and not cannot_export(True, 0, 300)  # a battery discharging, or solar: it can


def test_when_to_ask_for_a_hardware_report():
    from datetime import datetime, timedelta, timezone
    from core.report import hw_report_due

    now = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
    old, new = (now - timedelta(days=4)).isoformat(), (now - timedelta(days=1)).isoformat()
    b = lambda kind, at=old, pct=95, ok=True: {"kind": kind, "test_ok": ok, "test_at": at, "plan_pct": pct}
    assert hw_report_due([b("anker_e5000_pro"), b("anker_e5000_pro")], set(), False, now) == ["anker_e5000_pro"]   # once per type
    assert hw_report_due([b("x", new)], set(), False, now) == []          # passed only yesterday: not yet
    assert hw_report_due([b("x", pct=60)], set(), False, now) == []       # does not follow the plan
    assert hw_report_due([b("x", pct=None)], set(), False, now) == []     # not known yet
    assert hw_report_due([b("x", ok=False)], set(), False, now) == []
    assert hw_report_due([b("x", at="nonsense")], set(), False, now) == []
    assert hw_report_due([b("x")], {"x"}, False, now) == [] and hw_report_due([b("x")], set(), True, now) == []


# ---- the X1's own meter, read through the X1
def x1m(**kw):
    return {"meter_id": "x1m", "name": "X1 meter", "kind": "anker_x1_meter", "connection": {"battery": "x1"}, **kw}


def test_an_x1_meter_is_checked_and_its_one_part_is_the_grid():
    m = meter_from_dict(x1m())
    assert m["connection"] == {"battery": "x1"} and [(c["key"], c["role"]) for c in m["channels"]] == [("ct1", "grid")]
    assert meter_from_dict(x1m(channels=[{"key": "ct1", "role": "grid", "invert": True}]))["channels"][0]["invert"] is True
    with pytest.raises(ValidationError, match="pick the X1"):
        meter_from_dict(x1m(connection={}))
    with pytest.raises(ValidationError, match="not a channel"):
        meter_from_dict(x1m(channels=[{"key": "ct2", "role": "solar"}]))


def test_the_x1s_copy_of_its_meter_counts_in_hundredths_and_says_volts_either_way():
    from core.meters import decode_x1_meter
    regs = {a: v for a, v in _meter_regs(ct1=-640).items() if a < 10665}     # the X1 has no second clamp set, firmware or serial
    regs[10656], regs[10657] = from_i32(123456, "big")                         # 1234.56 kWh bought (0.01 kWh steps)
    regs[10664], regs[10665] = from_i32(789, "big")
    raw, info = decode_x1_meter(regs)
    assert raw == {"ct1": -640.0} and info["ct1_import_kwh"] == 1234.56 and info["ct1_export_kwh"] == 7.89
    assert info["voltage"][0] == 239.8 and "ct2_import_kwh" not in info and "serial" not in info
    regs[10632] = 241                                                           # whole volts (firmware 1.0.19.16)
    regs.update({10620 + i: w for i, w in enumerate((18499, 21582, 21343, 20041, 19527, 69, 0, 0, 0, 0))})      # its letters in pairs (#720)
    assert decode_x1_meter(regs)[1]["model"] == "CHNT_SINGLE"
    regs.update({10635: 5, 10636: 0, 10637: 0})                                 # and whole amps (firmware 1.0.20.5, #719)
    assert decode_x1_meter(regs)[1]["ct1_current"] == [5.0, 0.0, 0.0]
    regs[10635] = 0x10000 - 5
    assert decode_x1_meter(regs)[1]["ct1_current"][0] == -5.0
    regs[10635] = 130                                                           # over 100: hundredths of an amp
    assert decode_x1_meter(regs)[1]["ct1_current"][0] == 1.3
    regs[10635] = None
    assert decode_x1_meter(regs)[1]["ct1_current"][0] is None
    assert decode_x1_meter({**regs, 10632: 2410, 10635: 5})[1]["ct1_current"][0] == 0.05      # tenths of a volt: hundredths of an amp
    assert decode_x1_meter(regs)[1]["voltage"][0] == 241.0


def test_an_x1_meter_is_read_over_the_x1s_own_connection():
    from hp.meter_sources import X1MeterSource

    async def go():
        async with fake_anker() as dev:
            regs = {a: v for a, v in _meter_regs(ct1=1250).items() if a < 10665}
            for a, v in regs.items():
                dev.inp[a] = v
            drv = AnkerModbusDriver(battery_cfg(dev.port, house_meter=True))
            m = meter_from_dict(x1m())
            src = X1MeterSource(m, lambda did: drv if did == "x1" else None)

            async def cycle():                                                   # the X1's own read, then the meter's
                await drv.read()
                return await src.read()
            r = await src.read()                                                 # asks the X1 to read its meter's registers too
            assert not r.online and "waiting" in r.error and drv.meter_wanted
            r = await cycle()
            assert (r.online, r.grid_w) == (True, 1250.0) and r.info["phases"] == "single phase", r
            dev.inp[10631] = 1                                                   # the X1 says its meter is offline
            r = await cycle()
            assert not r.online and "meter is offline" in r.error
            dev.inp[10631] = 3
            assert "at fault" in (await cycle()).error
            dev.inp[10631] = 2                                                   # not in Anker's list: not a reading either
            r2 = await cycle()
            assert not r2.online and "in state 2" in r2.error
            dev.inp[10631] = 0                                                   # normal again: read again
            assert (await cycle()).online
            assert (await src.read(force=True)).online, "the Test button reads now"
            assert "not in HomePower" in (await X1MeterSource(m, lambda did: None).read()).error
            drv.meter_at -= 120                                                  # the X1's reads failing for two minutes
            assert "has not been read for" in (await src.read()).error
            del dev.inp[10650]                                                   # the X1 refuses the meter's block
            act = await drv.read()
            assert act.online and act.soc is not None, "the meter's registers failing never takes the battery offline"
            assert "did not give the meter's readings" in (await src.read()).error
            # the meter read while the X1's read is under way waits for it: this cycle's registers, not the last cycle's
            dev.inp[10650] = 0
            dev.inp[10644], dev.inp[10645] = 0, 777
            both = await asyncio.gather(drv.read(), src.read())
            assert both[1].online and both[1].grid_w == 777.0, both[1]
            await drv.close()
        r = await cycle()                                                        # the X1 gone from the network
        assert not r.online and "did not answer" in r.error
        assert "did not answer" in (await src.read(force=True)).error
        await src.close()
    asyncio.run(go())


def test_an_x1_meter_already_read_is_not_offered_again():
    from core.meters import not_added
    found = [{"kind": "anker_x1_meter", "name": "X1 meter", "connection": {"battery": "x1"}, "channels": []},
             {"kind": "anker_x1_meter", "name": "Shed X1 meter", "connection": {"battery": "shed"}, "channels": []}]
    assert [f["name"] for f in not_added(found, [meter_from_dict(x1m())])] == ["Shed X1 meter"]


# ---- a meter that measures the house's use or circuits, not the grid (#167)
def _sub(**chans):
    return meter_from_dict({"meter_id": "sub", "name": "Sub-meter", "kind": "entities", "channels": [
        {"entity": e, "role": r, **({"label": "Oven"} if e == "sensor.oven" else {}), **({"invert": True} if e == "sensor.lights" else {})}
        for e, r in chans.items()]})


def test_a_house_channel_is_the_house_figure_and_never_the_grid():
    m = _sub(**{"sensor.house": "house", "sensor.oven": "circuit", "sensor.lights": "circuit"})
    r = combine(m, {"sensor.house": 2000.0, "sensor.oven": 800.0, "sensor.lights": -150.0})
    assert r.online and r.house_w == 2000.0 and r.grid_w is None and r.solar_w is None and r.missing == ()
    assert combine(m, {"sensor.house": -5.0, "sensor.oven": 1.0, "sensor.lights": 1.0}).house_w == 0.0, "never below 0"
    r = combine(m, {"sensor.house": None, "sensor.oven": None, "sensor.lights": 3.0})
    assert r.online and r.house_w is None and r.missing == ("house", "circuit"), r.missing
    assert not measures(m, "grid") and measures(m, "house")
    assert channel_watts("circuit", -150.0, True) == 150.0 and channel_watts("house", 300.0, False) == 300.0


def test_a_meter_of_circuits_alone_is_a_meter_and_nothing_is_still_refused():
    assert _sub(**{"sensor.oven": "circuit"})["channels"][0]["role"] == "circuit"
    with pytest.raises(ValidationError, match="the grid, solar, the house or a circuit"):
        _sub(**{"sensor.oven": "none"})


def test_each_circuit_is_a_socket_of_its_own():
    from core.meters import all_sockets, circuit_id, circuit_sockets

    m = _sub(**{"sensor.house": "house", "sensor.oven": "circuit", "sensor.lights": "circuit"})
    got = circuit_sockets([m])
    assert [c["socket_id"] for c in got] == ["sub__sensor_oven", "sub__sensor_lights"]
    assert got[0] == {"socket_id": "sub__sensor_oven", "name": "Oven", "entity": "sensor.oven", "invert": False, "group": "Sub-meter",
                      "icon": "", "feeds_battery": False, "parent": "", "meter": "sub", "channel": "sensor.oven"}
    assert got[1]["name"] == "sensor.lights" and got[1]["invert"] is True
    assert circuit_id("x", "CT1") == "x__ct1"
    a = {"meter_id": "a", "name": "A", "channels": [{"key": "b__c", "role": "circuit"}]}
    b = {"meter_id": "a__b", "name": "B", "channels": [{"key": "c", "role": "circuit"}]}
    assert [c["group"] for c in circuit_sockets([a, b])] == ["A"], "one id, one socket"
    hand = [{"socket_id": "sub__sensor_oven", "name": "Hand"}, {"socket_id": "k", "name": "K"}]
    assert [s["name"] for s in all_sockets(hand, got)] == ["Hand", "K", "sensor.lights"], "a hand-added socket keeps its id"


def test_a_house_figure_is_shown_with_the_meters_reading():
    m = _sub(**{"sensor.house": "house"})
    assert reading_view(m, combine(m, {"sensor.house": 1234.4}))["house_w"] == 1234


# ---- the word order of an Anker meter's 32-bit pairs, near 0 W (the owner's X1 keeps its meter's copy low word first)
def test_the_word_order_is_told_by_a_house_sized_power_else_the_last_one_told():
    from core.meters import word_order

    assert word_order({10644: 0, 10645: 3}) == "big"             # 3 W high word first; 196608 W the other way round
    assert word_order({10644: 3, 10645: 0}) == "little"
    assert word_order({10644: 0, 10645: 0}, default="little") == "little", "0 W cannot tell: the last order told"
    assert word_order({10644: 0xFFFF, 0xFFFF: 0}, default=None) is None
    assert word_order({10644: 0xFFFF, 10645: 0xFFFF}, default="little") == "little", "-1 W reads the same either way"


def test_an_x1_meter_near_0_w_is_read_in_the_x1s_own_word_order():
    from hp.meter_sources import X1MeterSource

    m = meter_from_dict(x1m())
    regs = {a: v for a, v in _meter_regs(ct1=-3, order="little").items() if a < 10665}
    regs[10644], regs[10645] = from_i32(3, "little")              # the X1's total: +3 W, its phase -3 W (as the owner's reads)
    regs[10656], regs[10657] = from_i32(63, "little")             # 0.63 kWh bought
    regs[10631] = 0
    src = X1MeterSource(m, lambda did: None)
    r = src._decode(regs, 0.0, "little")
    assert r.grid_w == 3.0 and r.info["ct1_import_kwh"] == 0.63 and r.info["ct1_phase_w"][0] == -3.0, r
    assert src._decode(regs, 0.0, None).grid_w == 3.0, "the X1's order not known: the order the copy last told"
    assert X1MeterSource(m, lambda did: None)._decode(regs, 0.0, None).grid_w == 3.0, "a few watts tell the order by themselves"
    # 0 W and -1 W read the same either way round: only the kWh counter differs, and it cannot tell
    quiet = {**regs, 10638: 0xFFFF, 10639: 0xFFFF, 10644: 0, 10645: 0}
    fresh = X1MeterSource(m, lambda did: None)
    assert fresh._decode(quiet, 0.0, None).info["ct1_import_kwh"] == 41287.68, "nothing told yet: high word first, as Anker documents"
    assert fresh._decode(regs, 0.0, None).grid_w == 3.0 and fresh._decode(quiet, 0.0, None).info["ct1_import_kwh"] == 0.63, "told once, kept"


def test_an_anker_meter_keeps_the_word_order_its_readings_last_told():
    from hp.meter_sources import AnkerMeterSource

    m = meter_from_dict({"meter_id": "am", "name": "AM", "kind": "anker_smart_meter_gen2", "connection": {"host": "h"}})

    class Client:
        regs: dict = {}

        async def read_input(self, addr, n):
            return [self.regs.get(a, 0) for a in range(addr, addr + n)]

        async def close(self):
            return None
    c = Client()
    src = AnkerMeterSource(m, client=c)
    c.regs = _meter_regs(ct1=1500, ct2=0, order="little")
    assert asyncio.run(src.read()).channels["ct1"] == 1500.0 and src.order == "little"
    c.regs = _meter_regs(ct1=2, ct2=0, order="little")
    assert asyncio.run(src.read()).channels["ct1"] == 2.0, "a reading near 0 W in the order last told"


def test_a_circuit_that_reads_the_wrong_way_or_too_much_is_told_where_its_reverse_is():
    import types
    from hp.coord_sockets import CoordSocketsMixin
    from core.meters import MeterReading

    s = {"socket_id": "m__a", "meter": "m", "channel": "a", "invert": False}
    host = types.SimpleNamespace(meter_readings={"m": MeterReading(online=True, channels={"a": -900.0})})
    r = CoordSocketsMixin._read_circuit(host, s)
    assert r["w"] is None and "tick Reverse on this part of the meter (Edit its meter)" in r["error"], r
    host.meter_readings["m"] = MeterReading(online=True, channels={"a": 90_000.0})
    assert "more than a circuit can draw" in CoordSocketsMixin._read_circuit(host, s)["error"]
    host.meter_readings["m"] = MeterReading(online=True, channels={"a": 900.0})
    assert CoordSocketsMixin._read_circuit(host, s) == {"w": 900.0, "online": True, "stale": False, "age_s": 0, "error": None}


def test_meter_label_does_not_say_meter_twice():
    from core.meters import meter_label
    assert meter_label("House") == "smart meter House"
    assert meter_label("Anker X1 meter") == "Anker X1 meter"           # not "smart meter Anker X1 meter"
    assert meter_label("Anker SOLIX Smart Meter Gen 2") == "Anker SOLIX Smart Meter Gen 2"


def test_an_anker_p1_meter_is_told_by_its_serial_and_read_as_its_one_grid_figure():
    # Anker's integration v1.6.0: the P1 Meter answers at the Gen 2's registers, with one figure (the grid's, 10644)
    from core.meters import ANKER_METER_CODES, KINDS, anker_meter_kind, integration_meters, looks_like_anker_meter
    from hp.drivers import discovery

    assert anker_meter_kind("AZVE33N1234567890") == anker_meter_kind("azvdmgu1234567890") == "anker_p1_meter"
    assert anker_meter_kind("AZVDNSL1234567890") == anker_meter_kind(None) == "anker_smart_meter_gen2"
    assert {"E33N", "DMGU", "DNSL"} <= set(ANKER_METER_CODES) and looks_like_anker_meter(None, "AZVE33N1234567890", None)
    assert [c["key"] for c in KINDS["anker_p1_meter"]["channels"]] == ["ct1"] and KINDS["anker_p1_meter"]["driver"] == "anker_meter"

    def regs(ct1):
        r = _meter_regs(ct1=ct1, ct2=-2300)
        sn = b"AZVE33N1234567890".ljust(20, b"\x00")              # 17 characters: the product code is the 4th to 7th
        for i in range(10):
            r[10702 + i] = (sn[2 * i] << 8) | sn[2 * i + 1]
        return r

    async def go():
        async with fake_anker() as dev:
            for a in range(10000, 10260):
                dev.inp[a] = 0
            dev.inp.update(regs(640))
            found = await discovery.probe_host("127.0.0.1", dev.port)
            assert found and found["meter"] and found["kind"] == "anker_p1_meter", found
            m = meter_from_dict({"meter_id": "p1", "name": "P1", "kind": "anker_p1_meter", "connection": {"host": "127.0.0.1", "port": dev.port},
                                 "channels": [{"key": "ct1", "role": "grid"}]})
            src = AnkerMeterSource(m)
            r = await src.read()
            assert (r.online, r.grid_w, r.solar_w) == (True, 640.0, None)
            assert r.channels == {"ct1": 640.0}                                    # no second clamp set
            assert set(r.info) == {"model", "serial", "firmware", "ct1_import_kwh", "ct1_export_kwh", "age_s"}, r.info
            assert r.info["ct1_import_kwh"] == 12345.6 and r.info["ct1_export_kwh"] == 78.9
            await src.close()
    asyncio.run(go())
    # read by Anker's own integration: its one figure, under the bare key, is the grid; a Gen 2's are still its CT1 / CT2
    sensors = [{"entity_id": "sensor.p1_power", "unique_id": "01P_total_active_power", "platform": "anker_solix_official", "device_id": "p", "device_name": "P1"},
               {"entity_id": "sensor.g2_ct1", "unique_id": "01G_primary_total_active_power", "platform": "anker_solix_official", "device_id": "g", "device_name": "Gen 2"},
               {"entity_id": "sensor.g2_ct2", "unique_id": "01G_secondary_total_active_power", "platform": "anker_solix_official", "device_id": "g", "device_name": "Gen 2"}]
    got = {f["name"]: [(c["entity"], c["role"]) for c in f["channels"]] for f in integration_meters(sensors)}
    assert got == {"P1": [("sensor.p1_power", "grid")], "Gen 2": [("sensor.g2_ct1", "grid"), ("sensor.g2_ct2", "solar")]}, got


def test_an_x1s_meter_does_not_wait_long_for_an_x1_that_is_failing(monkeypatch):
    # #1020: a silent X1 is given two seconds of the cycle; its meter, which waits for that read, must not take fifteen
    import time

    from types import SimpleNamespace

    from hp import meter_sources as ms

    monkeypatch.setattr(ms, "READ_TIMEOUT_S", 0.4)
    monkeypatch.setattr(ms.X1MeterSource, "BRIEF_S", 0.02)

    async def took(last_error):
        drv = SimpleNamespace(client=object(), last_error=last_error, read_pending=asyncio.get_running_loop().create_future(),
                              meter_regs=None, meter_error=None)
        t = time.monotonic()
        r = await ms.X1MeterSource({"connection": {"battery": "x"}}, lambda _b: drv).read()
        assert not r.online and not drv.read_pending.cancelled()
        return time.monotonic() - t
    assert asyncio.run(took("no reply")) < 0.3 <= asyncio.run(took(None)) + 0.05


def test_a_sensor_chosen_twice_is_refused_by_name():
    with pytest.raises(ValidationError, match="sensor.power is chosen twice"):
        meter_from_dict({"meter_id": "m", "name": "M", "kind": "entities", "channels": [
            {"entity": "sensor.power", "role": "grid"}, {"entity": "sensor.house", "role": "house"}, {"entity": "sensor.power", "role": "circuit"}]})


def test_a_row_with_no_sensor_yet_is_said_not_dropped():
    # #1142: the page left them out and saved the rest
    from core.settings import SettingsError, clean_rules
    with pytest.raises(ValidationError, match="choose the sensor of 'Oven'"):
        meter_from_dict({"meter_id": "m", "name": "M", "kind": "entities", "channels": [
            {"entity": "sensor.power", "role": "grid"}, {"entity": "", "label": "Oven", "role": "circuit"}]})
    with pytest.raises(SettingsError, match="above 1500 W has no sensor"):
        clean_rules([{"entity": "", "above_w": "1500", "block": "discharge"}])
    assert clean_rules([{"entity": "", "above_w": "", "block": "discharge"}]) == []
