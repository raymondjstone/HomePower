"""Which whole-house grid reading is right (core/sanity.judge_grid_sources)."""
from core.sanity import judge_grid_sources

NAMES = {"glow": "Glow display", "bat.x1": "Garden X1", "meter.house": "smart meter House", "inuse": "sensor.grid"}


def by(r):
    return {s["key"]: s for s in r["sources"]}


def test_the_glow_is_the_reference_and_the_x1_on_another_building_is_named():
    samples = [{"glow": 400 + i * 10, "bat.x1": -1500 + i * 5, "meter.house": 410 + i * 10} for i in range(20)]
    r = judge_grid_sources(samples, NAMES)
    s = by(r)
    assert r["reference"] == "glow" and r["reference_name"] == "Glow display" and r["sources"][0]["key"] == "glow"
    assert s["meter.house"]["ok"] and s["meter.house"]["agree_pct"] == 100 and s["meter.house"]["verdict"] == "agrees"
    assert not s["bat.x1"]["ok"] and s["bat.x1"]["agree_pct"] == 0 and "measure the whole house?\" to No" in s["bat.x1"]["verdict"]
    assert s["bat.x1"]["now_w"] == -1405 and s["glow"]["avg_w"] == 495


def test_without_a_glow_the_most_agreed_reading_is_the_reference_and_a_reversed_one_is_called_reversed():
    samples = [{"inuse": 1200, "meter.house": 1180, "bat.x1": 1210, "meter.shed": -1190} for _ in range(10)]
    r = judge_grid_sources(samples, {**NAMES, "meter.shed": "smart meter Shed"})
    s = by(r)
    assert r["reference"] in ("inuse", "meter.house", "bat.x1") and s["meter.shed"]["verdict"].startswith("reads the wrong way round: tick Reverse")
    samples = [{"glow": 900, "inuse": -880} for _ in range(5)]
    assert "positive when exporting" in by(judge_grid_sources(samples, NAMES))["inuse"]["verdict"]


def test_too_little_to_go_on():
    assert judge_grid_sources([], NAMES) == {"reference": None, "sources": []}
    assert judge_grid_sources([{"glow": 1}] * 10, NAMES)["sources"] == []                 # one reading: nothing to compare
    r = judge_grid_sources([{"glow": 100, "bat.x1": 100}] * 3 + [{"glow": 100}] * 5, NAMES)
    assert by(r)["bat.x1"]["agree_pct"] == 100
    r = judge_grid_sources([{"glow": 100, "bat.x1": 100}] * 2 + [{"glow": 100}] * 5, NAMES)
    assert by(r)["bat.x1"]["verdict"] == "not enough readings yet" and by(r)["bat.x1"]["agree_pct"] is None


def test_two_readings_and_no_glow_cannot_say_which():
    r = judge_grid_sources([{"bat.x1": 2000, "meter.house": 20}] * 5, NAMES, prefer="meter.house")
    assert r["reference"] == "meter.house" and "one of the two" in by(r)["bat.x1"]["verdict"]


def test_a_meter_or_your_own_sensor_that_measures_something_else():
    samples = [{"glow": 400, "meter.shed": 2500, "inuse": -1800} for _ in range(5)]
    s = by(judge_grid_sources(samples, {**NAMES, "meter.shed": "smart meter Shed"}))
    assert "grid clamp" in s["meter.shed"]["verdict"] and "Settings > Grid meter" in s["inuse"]["verdict"]
    from core.sanity import mirror_images
    assert not mirror_images(None, 100) and not mirror_images(1000, 900)


def test_a_meter_turned_round_is_found_while_batteries_hold_the_grid_near_zero():
    # the user's Anker smart meter: the batteries keep the grid within a few watts of 0 most of the time, where the two
    # readings agree whichever way round; when the house does import (cheap-rate charging), it reads the same as export
    near0 = [{"glow": 10 + i, "meter.anker": -8 - i} for i in range(26)]
    charging = [{"glow": 1500 + 20 * i, "meter.anker": -1490 - 20 * i} for i in range(4)]
    s = by(judge_grid_sources(near0 + charging, {**NAMES, "meter.anker": "smart meter Anker"}))["meter.anker"]
    assert s["agree_pct"] == 87, s
    assert s["verdict"].startswith("reads the wrong way round: tick Reverse"), s
    assert not s["ok"]
    # a meter that measures something else, not turned round, near 0 most of the time too: still "does not measure"
    other = [{"glow": 1500, "meter.anker": 200}] * 4
    s = by(judge_grid_sources(near0 + other, {**NAMES, "meter.anker": "smart meter Anker"}))["meter.anker"]
    assert s["verdict"].startswith("does not measure the whole house"), s
    # mirrored when clear of zero, but near 0 so often it agrees 90 %+: still called turned round, never "ok"
    s = by(judge_grid_sources(near0 * 2 + charging, NAMES | {"meter.anker": "A"}))["meter.anker"]
    assert s["agree_pct"] >= 90 and s["verdict"].startswith("reads the wrong way round") and not s["ok"], s


def test_the_fix_for_a_reversed_reading_follows_its_setting_now():
    samples = [{"glow": 1200, "meter.anker": -1190, "inuse": -1180} for _ in range(5)]
    s = by(judge_grid_sources(samples, NAMES))
    assert s["meter.anker"]["verdict"] == "reads the wrong way round: tick Reverse on its grid part"
    assert "tick 'positive when exporting'" in s["inuse"]["verdict"] and "untick" not in s["inuse"]["verdict"]
    # the user's Anker meter: Reverse already ticked on its grid part, which is what turned it round
    s = by(judge_grid_sources(samples, NAMES, flipped={"meter.anker", "inuse"}))
    assert s["meter.anker"]["verdict"] == "reads the wrong way round: untick Reverse on its grid part (it is ticked)"
    assert "untick 'positive when exporting'" in s["inuse"]["verdict"]
    # the Glow cloud sensor in use (no sensor picked): the setting does not turn it round, so the fix is to pick it first
    s = by(judge_grid_sources(samples, NAMES, flipped={"inuse.glow"}))
    assert s["inuse"]["verdict"] == ("reads the wrong way round: pick it in Settings > Grid meter as the grid sensor and tick "
                                     "'positive when exporting'"), s["inuse"]
