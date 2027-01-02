"""Recent lightning (#1429): the satellite's pictures as its service really sends them, where things are against known places, and
what the user is told over made-up storms."""
import io
import math
import random
from datetime import datetime, timezone

import pytest
from PIL import Image

from core import lightning as lt
from core import settings as st

HOME = (55.95, -3.19)                  # Edinburgh
UTC = timezone.utc
T0 = datetime(2027, 1, 2, 13, 45, tzinfo=UTC).timestamp()
# as https://view.eumetsat.int answered on 02-01-2027
CAPS = b'<Layer><Name>li_afa</Name><Dimension name="time" default="2027-01-02T13:45:00Z" units="ISO8601" nearestValue="1">2025-05-30T15:00:00.000Z/2027-01-02T13:45:00.000Z/PT5M</Dimension></Layer>'


def picture(b, *spots, size=None):
    """A picture with these places (latitude, longitude) lit up."""
    south, west, north, east = b
    img = Image.new("RGBA", size or ((east - west) * 50, (north - south) * 50), (0, 0, 0, 0))
    for lat, lon in spots:
        img.putpixel((int((lon - west) * 50), int((north - lat) * 50)), (254, 249, 189, 255))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def test_newest_picture():
    assert lt.newest(CAPS) == T0
    for bad in (b"", b"<html>", CAPS.replace(b"PT5M", b"PT1H"), CAPS.replace(b'name="time"', b'name="elevation"')):
        with pytest.raises(ValueError, match="does not say"):
            lt.newest(bad)


def test_picture_address():
    u = lt.picture_url((50, -10, 60, 5), T0)
    assert "bbox=-10,50,5,60&width=750&height=500" in u and u.endswith("time=2027-01-02T13:45:00.000Z") and "crs=CRS:84" in u
    assert "GetCapabilities" in lt.newest_url()


@pytest.mark.parametrize(("place", "km", "wind"), [((55.86, -4.25), 67, "west"), ((51.507, -0.128), 534, "south-east"), ((57.15, -2.09), 149, "north"),
                                                   ((54.97, -1.61), 147, "south-east"), ((54.60, -5.93), 228, "south-west")])
def test_known_distances(place, km, wind):
    """Glasgow, London, Aberdeen, Newcastle and Belfast from Edinburgh."""
    assert lt.km_to(HOME, *place) == pytest.approx(km, rel=0.02)
    assert lt.WINDS[lt.wind(HOME, *place)].split("-")[0] in (wind.split("-")[0], wind.split("-")[-1])


def test_distance_against_the_great_circle():
    rnd = random.Random(1)
    for _ in range(3000):
        home = rnd.uniform(-68, 68), rnd.uniform(-180, 180)
        lat, lon = home[0] + rnd.uniform(-2.7, 2.7), home[1] + rnd.uniform(-2.7, 2.7) / math.cos(math.radians(home[0]))
        a, b = math.radians(home[0]), math.radians(lat)
        true = 6371.0 * 2 * math.asin(math.sqrt(math.sin((b - a) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(math.radians(lon - home[1]) / 2) ** 2))
        got = lt.km_to(home, lat, (lon + 540) % 360 - 180)
        assert got == pytest.approx(true, rel=0.015, abs=0.1), (home, lat, lon)


def test_winds():
    steps = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
    assert [lt.wind((0.0, 0.0), a, b) for a, b in steps] == list(range(8))


def test_what_the_satellite_sees():
    assert all(lt.seen(p) for p in (HOME, (51.5, -0.1), (60.2, 24.9), (-33.9, 18.4), (35.2, 33.4), (64.1, -21.9)))
    assert not any(lt.seen(p) for p in ((40.7, -74.0), (-33.9, 151.2), (35.7, 139.7), (78.2, 15.6), (28.6, 77.2)))


def test_box_holds_the_map_and_hides_the_home():
    rnd = random.Random(2)
    for _ in range(3000):
        home = rnd.uniform(-70, 70), rnd.uniform(-70, 70)
        b = south, west, north, east = lt.box(home)
        assert all(v % 5 == 0 for v in b)
        for turn in range(0, 360, 15):
            lat = home[0] + 300 / 111.2 * math.cos(math.radians(turn))
            lon = home[1] + 300 / 111.32 / math.cos(math.radians(home[0])) * math.sin(math.radians(turn))
            assert south <= lat <= north and west <= lon <= east, home
        assert (north - south) * 111.2 < 600 + 2 * 5 * 111.2              # and not much more: it is a picture to fetch
    assert lt.box((55.90, -3.3)) == lt.box((56.1, -3.0)) and lt.box((89.9, 179))[2:] == (90, 180)


def test_a_picture_of_another_time():
    said = "99 Nearest value used: time=2027-01-02T13:45:00.000Z ISO8601 (mtg_fd:li_afa)"      # (also sent with the right picture, for a time written another way)
    assert not lt.other_time(None, T0) and not lt.other_time("99 other", T0) and not lt.other_time(said, T0)
    assert lt.other_time(said, T0 + 300) and lt.other_time("99 Nearest value used", T0) and lt.other_time("Nearest value used: time=x", T0)


def test_when_to_look():
    assert lt.due(None, None, 0, T0) and lt.due(T0, T0, 0, T0 - 3600)                          # never yet; the clock put back
    assert not lt.due(T0 + 660, T0, 0, T0 + 899) and lt.due(T0 + 660, T0, 0, T0 + 900)         # the next is there 15 minutes after this one's start
    waits = [next(s for s in range(0, 2000, 10) if lt.due(T0, T0 - 9999, n, T0 + s)) for n in range(7)]
    assert waits == [60, 60, 120, 240, 480, 600, 600]


def test_which_pictures_to_read():
    assert lt.to_read(None, T0) == [T0 - 300 * n for n in (5, 4, 3, 2, 1, 0)]
    assert lt.to_read(T0 - 600, T0) == [T0 - 300, T0] and lt.to_read(T0, T0) == []
    assert len(lt.to_read(T0 - 86400, T0)) == 6


def test_reading_a_picture():
    b = lt.box(HOME)
    s = lt.read_picture(picture(b, (55.86, -4.25), (57.15, -2.09), (51.0, 1.0)), b, HOME, T0)
    assert s.at == T0 and s.near.km == pytest.approx(67, abs=3) and lt.WINDS[s.near.wind] == "west"
    assert len(s.cells) == 2                                         # (the third is further than the map goes)
    assert all(min(lt.km_to(c, *p) for p in ((55.86, -4.25), (57.15, -2.09))) < 5 for c in s.cells)
    none = lt.read_picture(picture(b), b, HOME, T0)
    assert none.near is None and none.cells == ()


def test_not_the_picture():
    b = lt.box(HOME)
    for bad in (b"", b"<ServiceExceptionReport/>", picture(b, size=(10, 10)), picture(b, HOME)[:60]):
        with pytest.raises(ValueError, match="something other"):
            lt.read_picture(bad, b, HOME, T0)


def test_each_square_once_with_its_last_time():
    a, b = (55.0, -3.0), (55.1, -3.0)
    assert lt.latest_cells([lt.Slot(T0 + 300, None, (a,)), lt.Slot(T0, None, (a, b))]) == [[*a, T0 + 600], [*b, T0 + 300]]


# ---------------------------------------------------------------- the message
def slots(*km, start=T0):
    return [lt.Slot(start + 300 * n, None if k is None else lt.Near(k, 5), ()) for n, k in enumerate(km)]


def storm(kms, within=30):
    """The messages as the pictures come one by one."""
    told, out = None, []
    for n in range(1, len(kms) + 1):
        told, say = lt.follow(told, slots(*kms[:n]), within, UTC)
        if say:
            out.append((n - 1, say[1], say[0]))
    return told, out


def test_only_closer_than_the_distance():
    assert storm([None, 80, 31, 30.1])[1] == []
    told, out = storm([80, 29.9])
    assert [(n, r) for n, r, _ in out] == [(1, True)] and "about 30 km to the south-west of your home" in out[0][2]
    assert "between 13:50 and 13:55" in out[0][2] and "Do not rely" in out[0][2] and told.km == 29.9


def test_a_storm_comes_and_goes():
    told, out = storm([40, 25, 24, 20, 12, 11, 7, 5, 2, 9, 20, 40, None, None, None, None, None, None])
    assert [(n, r) for n, r, _ in out] == [(1, True), (4, True), (7, True), (8, True), (16, False)]      # near, half as far, again, overhead; 30 min after the last
    assert "has come closer: about 12 km" in out[1][2] and "over or beside your home" in out[3][2] and "30 minutes" in out[4][2] and told is None


def test_it_is_not_over_while_it_goes_on():
    assert [(n, r) for n, r, _ in storm([20] + [None] * 5 + [28] + [None] * 5 + [29] + [None] * 6)[1]] == [(0, True), (18, False)]


def test_after_a_start_only_what_is_recent():
    assert lt.follow(None, slots(20, None, None, None), 30, UTC) == (None, None)
    told, say = lt.follow(None, slots(5, None, 20, None), 30, UTC)
    assert say[1] and "about 20 km" in say[0] and told.last == T0 + 600


def test_no_pictures_say_nothing():
    told = lt.Told(T0, 10, 30, "x")
    assert lt.follow(told, [], 30, UTC) == (told, None) and lt.follow(None, [], 30, UTC) == (None, None)
    assert lt.follow(told, slots(None), 30, UTC) == (told, None)


def test_another_distance_is_judged_afresh():
    told = lt.Told(T0, 20, 30, "x")
    assert lt.follow(told, slots(20), 10, UTC) == (None, ("", False))
    again, say = lt.follow(told, slots(20), 25, UTC)
    assert again.within == 25 and say[1] and "within 25 km" in say[0]


def test_an_old_picture_read_late_is_no_news():
    told = lt.Told(T0, 28, 30, "x")
    assert lt.follow(told, slots(28, 5, None, None, None), 30, UTC) == (lt.Told(T0 + 300, 28, 30, "x"), None)


def test_kept_over_a_restart():
    t = lt.Told(T0, 12.5, 30, "x")
    assert lt.stored({"told": {"last": T0, "km": 12.5, "within": 30, "text": "x"}}) == t
    assert all(lt.stored(x) is None for x in (None, {}, {"told": None}, {"told": {"last": "a"}}, []))


def test_single_strikes():
    near = {"latitude": 55.86, "longitude": -4.25}
    got = lt.strikes([{**near, "publication_date": datetime.fromtimestamp(T0 - 60, UTC)}, {**near, "publication_date": "2027-01-02T13:44:30+00:00"},
                      {**near, "publication_date": datetime.fromtimestamp(T0 - 7300, UTC)}, {**near, "publication_date": "soon"}, {"latitude": 1}, {**near, "longitude": None},
                      {"latitude": 40, "longitude": 0, "publication_date": datetime.fromtimestamp(T0, UTC)}], HOME, T0)
    assert got == [[55.86, -4.25, T0 - 30], [55.86, -4.25, T0 - 60]]


def test_outline():
    o = lt.outline(HOME)
    at = {n: (x, y) for n, x, y, _ in o["places"]}
    assert abs(at["Edinburgh"][0]) < 8 and abs(at["Edinburgh"][1]) < 8 and at["Glasgow"][0] == pytest.approx(-66, abs=5) and "London" not in at
    assert all(abs(v) <= 300 for p in at.values() for v in p) and o["borders"]
    pts = [(c[i], c[i + 1]) for c in o["coast"] for i in range(0, len(c), 2)]
    assert min(math.hypot(x, y) for x, y in pts) < 8                 # the Forth is beside Edinburgh
    assert all(len(c) >= 4 and len(c) % 2 == 0 for c in o["coast"])
    for c in o["coast"]:                                           # each stretch touches the map: nothing beside it is sent
        assert all(min(c[i], c[i + 2]) <= 450.1 and max(c[i], c[i + 2]) >= -450.1 and min(c[i + 1], c[i + 3]) <= 450.1 and max(c[i + 1], c[i + 3]) >= -450.1 for i in range(0, len(c) - 2, 2))
    fiji = lt.outline((-17.8, 179.0))                                # across the date line
    assert max(c[i] for c in fiji["coast"] for i in range(0, len(c), 2)) > 110
    assert all(abs(c[i + 2] - c[i]) < 700 for c in fiji["coast"] for i in range(0, len(c) - 2, 2))


def test_settings():
    s = st.build({})
    assert (s.lightning, s.lightning_notify, s.lightning_km) == (False, False, 30)
    assert st.clean({"lightning_km": ""})["lightning_km"] == 30 and st.clean({"lightning_km": "45"})["lightning_km"] == 45
    for bad in (0, 201):
        with pytest.raises(st.SettingsError, match="1-200 km"):
            st.clean({"lightning_km": bad})
