"""Official weather warnings (#1358): MeteoAlarm's feeds read into the same rows, found for a home, and followed as they are updated."""
import json
import math
from datetime import datetime, timezone

import pytest

from core import meteoalarm as m
from core.routes import group_of
from core.settings import DEFAULTS, SettingsError, build, clean
from core.setup_copy import export_setup, remap

NOW = datetime(2027, 1, 1, 12, tzinfo=timezone.utc).timestamp()
BOX = "51.0,-1.0 52.0,-1.0 52.0,1.0 51.0,1.0 51.0,-1.0"          # around London
LONDON, LEEDS = (51.5, -0.12), (53.8, -1.55)
UTC = timezone.utc


def area(**kw):
    return {"areaDesc": "London", "polygon": [BOX], **kw}


def info(level="2; yellow; Moderate", kind="1; Wind", **kw):
    return {"language": "en-GB", "event": "Yellow wind warning", "headline": "Windy", "description": "Strong\nwinds", "instruction": "Stay in", "senderName": "UK Met Office",
            "web": "https://www.metoffice.gov.uk/", "onset": "2027-01-01T15:00:00+00:00", "expires": "2027-01-01T20:00:00+00:00", "severity": "Moderate",
            "parameter": [{"valueName": "awareness_level", "value": level}, {"valueName": "awareness_type", "value": kind}, {"valueName": "impacts", "value": "Delays"}],
            "area": [area()], **kw}


def alert(ident="A", refs="", *infos, **kw):
    return {"alert": {"identifier": ident, "status": "Actual", "msgType": "Update" if refs else "Alert", "sent": "2027-01-01T11:00:00+00:00",
                      **({"references": " ".join(f"https://x/,{r},2027-01-01T10:00:00+00:00" for r in refs.split())} if refs else {}), "info": list(infos or [info()]), **kw}, "uuid": "u"}


def feed(*warnings):
    return json.dumps({"warnings": list(warnings)}).encode()


def read(*warnings, country="UK", language="en-GB", now=NOW):
    return m.parse(country, feed(*warnings), language, now)


def test_a_warning_is_read():
    (r,), bad = read(alert())
    assert bad == 0 and r == {
        "id": "A", "refs": [], "updated": False, "level": 2, "type": 1, "event": "Yellow wind warning", "headline": "Windy", "description": "Strong\nwinds", "instruction": "Stay in",
        "impacts": ["Delays"], "sender": "UK Met Office", "web": "https://www.metoffice.gov.uk/", "sent": "2027-01-01T11:00:00+00:00", "onset": "2027-01-01T15:00:00+00:00",
        "expires": "2027-01-01T20:00:00+00:00", "where": ["London"], "areas": [{"codes": [], "shapes": [[(51.0, -1.0), (52.0, -1.0), (52.0, 1.0), (51.0, 1.0)]]}], "height": False, "link": ""}
    assert read() == ([], 0)                                 # an empty list is a list: there are none


def test_what_is_left_out():
    green, over = info(level="1; green; Minor"), info(expires="2027-01-01T11:59:00+00:00")
    rows, bad = read(alert("green", "", green), alert("over", "", over), alert("test", status="Test"), alert("stop", "old", msgType="Cancel"), alert("old"),
                     alert("new", "was"), alert("was"), alert("self", "self"), alert("back", msgType="Ack"))
    assert [r["id"] for r in rows] == ["new", "self"] and bad == 0        # (Austria's refer to themselves; Ukraine keeps those replaced in its list)
    # an update that cannot be read replaces nothing: the last one that can be stays (#1360)
    kept, bad = read(alert("was"), alert("broken", "was", info(area=[area(polygon=["x"])])))
    assert [r["id"] for r in kept] == ["was"] and bad == 1
    # an update to green is the end of the warning it takes the place of
    assert read(alert("was"), alert("fine", "was", green)) == ([], 0)
    assert rows[0]["updated"] and rows[0]["refs"] == ["was"] and rows[1]["refs"] == []


def test_a_list_that_is_none_is_a_failure_never_no_warnings():
    for raw in (b"", b"<html>", b"[]", b'{"warnings": null}', b'{"error": 1}', b"[" * 100000, feed("junk"), feed({"alert": {"identifier": "A"}, "x": 1}, 3, {"alert": {"status": "Actual", "msgType": "Alert", "info": 4, "references": 3}})):
        if raw == feed({"alert": {"identifier": "A"}, "x": 1}, 3, {"alert": {"status": "Actual", "msgType": "Alert", "info": 4, "references": 3}}):
            assert m.parse("UK", raw, "en", NOW) == ([], 1)      # (not in force, and one with no text at all: only the 3 is unreadable)
            continue
        with pytest.raises(ValueError, match="something other than its list of warnings for United Kingdom"):
            m.parse("UK", raw, "en", NOW)
    for raw in (b"", b"<html/>", b"<feed><entry><title>Hello</title></entry></feed>", b"{}"):
        with pytest.raises(ValueError, match="for Germany"):
            m.parse("DE", raw, "en", NOW)
    assert m.parse("DE", b'<feed xmlns="http://www.w3.org/2005/Atom"><title>x</title></feed>', "en", NOW) == ([], 0)
    # some that cannot be read do not cost the others, and are counted
    rows, bad = read(alert("ok"), alert("broken", "", info(area=[area(polygon=["51.0,x 52"])])), alert("noid", identifier=None) | {"alert": {"status": "Actual", "msgType": "Alert", "info": [info()]}}, "junk")
    assert [r["id"] for r in rows] == ["ok"] and bad == 3
    with pytest.raises(ValueError, match="something other"):
        read(alert("broken", "", info(area=[area(polygon="51.0")])))


def test_the_level_is_never_played_down():
    def level(**kw):
        return read(alert("A", "", info(**kw)))[0][0]["level"]
    assert [level(level=f"{n}; x; y") for n in (2, 3, 4, 7)] == [2, 3, 4, 4]
    none = {"parameter": [], "severity": "Extreme"}
    assert [level(**{**none, "severity": s}) for s in ("Extreme", "Severe", "Moderate", "Minor", None)] == [4, 3, 2, 2, 2]
    assert read(alert("A", "", info(**none)))[0][0]["type"] == 0
    assert m.level_word(3, "UK") == "amber" and m.level_word(3, "FR") == "orange" and m.level_word(9, "FR") == "yellow"


def test_times_texts_and_links():
    (r,), _ = read(alert("A", "", info(onset=None, effective="2027-01-01T10:00:00+02:00", expires=None, web="javascript:alert(1)", description="a  b\r\n \n\n c " + "word " * 3000)))
    assert r["onset"] == "2027-01-01T08:00:00+00:00" and r["expires"] is None and r["web"] == ""
    assert r["description"].startswith("a b\n\nc word") and r["description"].endswith("word…") and len(r["description"]) <= m.TEXT_LEN
    assert not m.over(r, NOW + 9e8) and m.begun(r, NOW)                  # no end given: it stands while it is in the list
    assert m._when("2027-01-01T10:00:00") == "2027-01-01T10:00:00+00:00" and m._when("1900-01-01") is None and m._when("soon") is None


def test_the_language_of_the_home():
    de, en, latin, cyr = (info(language=x, headline=x) for x in ("de-DE", "en-GB", "sr-Latn", "sr"))
    def said(language, *infos):
        return read(alert("A", "", *infos), language=language)[0][0]["headline"]
    assert said("de", de, en) == "de-DE" and said("fr", de, en) == "en-GB" and said("fr", de) == "de-DE" and said("", de, en) == "en-GB"
    assert said("sr-Latn", cyr, latin) == "sr-Latn" and said("sr", latin, cyr) == "sr" and said("nb", en, info(language="no", headline="no")) == "no"
    assert said("en", info(language=None, headline="none")) == "none"
    # two texts in one language: two times of one warning
    assert len(read(alert("A", "", en, info(onset="2027-01-02T15:00:00+00:00", expires="2027-01-02T20:00:00+00:00")))[0]) == 2


def test_one_warning_sent_for_each_of_its_places_is_one():
    a = alert("A", "", info(area=[{"areaDesc": "Baden", "geocode": [{"valueName": "EMMA_ID", "value": "AT306"}]}]))
    b = alert("A", "", info(area=[{"areaDesc": "Bludenz", "geocode": [{"valueName": "EMMA_ID", "value": "AT801"}]}, {"areaDesc": "Baden"}]))
    (r,), _ = read(a, b, country="AT")
    assert r["where"] == ["Baden", "Bludenz"] and [x["codes"] for x in r["areas"]] == [["EMMA_ID:AT306"], ["EMMA_ID:AT801"], []]


def test_heights():
    def part(**kw):
        return read(alert("A", "", info(area=[area(**kw)])))[0][0]["height"]
    assert not part() and not part(altitude=0.0, ceiling=9842.5) and not part(altitude="x")
    assert part(altitude=1312.3, ceiling=9842.5) and part(altitude=0.0, ceiling=80.0)


# ---------------------------------------------------------------- the short feeds
ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom" xmlns:cap="urn:oasis:names:tc:emergency:cap:1.2"><title>t</title>{}</feed>"""
ENTRY = """<entry>{where}<cap:areaDesc>{name}</cap:areaDesc><cap:event>wind gusts</cap:event><cap:sent>2027-01-01T10:00:00+00:00</cap:sent><cap:expires>2027-01-01T20:00:00+00:00</cap:expires>
<cap:onset>2027-01-01T11:00:00+00:00</cap:onset><cap:message_type>Alert</cap:message_type><cap:status>Actual</cap:status><cap:identifier>{id}</cap:identifier>
<link type="application/cap+xml" href="{link}"/><title>{title} Warning issued for Germany - {name}</title></entry>"""
CODE = "<cap:geocode><valueName>EMMA_ID</valueName><value>{}</value></cap:geocode>"
LINK = f"{m.HOST}/api/v1/warnings/feeds-germany/1"
CAP = """<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2"><identifier>A</identifier><sent>2027-01-01T10:00:00+00:00</sent><status>Actual</status><msgType>Update</msgType>
<references>x@y,OLD,2027-01-01T09:00:00+00:00</references>{}</alert>"""
CAP_INFO = """<info><language>{lang}</language><event>{lang} event</event><onset>{onset}</onset><expires>2027-01-01T20:00:00+00:00</expires><senderName>DWD</senderName><headline>{lang} {onset}</headline>
<description>Böen</description><web>https://dwd.de/</web><parameter><valueName>impacts</valueName><value>Äste</value></parameter><parameter><valueName>awareness_level</valueName><value>3; orange; Severe</value></parameter>
<area><areaDesc>Berlin</areaDesc><altitude>2000</altitude><geocode><valueName>EMMA_ID</valueName><value>DE001</value></geocode></area></info>"""


def test_a_short_feed_and_the_full_text_of_one_of_its_warnings():
    raw = ATOM.format(ENTRY.format(where=CODE.format("DE1"), name="Köln", id="A", link=LINK, title="Orange Wind")
                      + ENTRY.format(where=CODE.format("DE2"), name="Bonn", id="A", link=LINK + "2", title="Orange Wind")
                      + ENTRY.format(where=f"<cap:polygon>{BOX}</cap:polygon>", name="Sea", id="B", link="https://elsewhere/", title="Red Something")
                      + ENTRY.format(where="", name="x", id="C", link="", title="Green Fog") + "<entry><title>Notice</title></entry>").encode()
    rows, bad = m.parse("DE", raw, "de", NOW)
    assert bad == 1 and [(r["id"], r["level"], r["type"], r["where"], r["link"]) for r in rows] == [("A", 3, 1, ["Köln", "Bonn"], LINK), ("B", 4, 0, ["Sea"], "")]
    assert rows[0]["areas"][0]["codes"] == ["EMMA_ID:DE1"] and rows[1]["areas"][0]["shapes"] and rows[0]["sender"] == ""
    texts = CAP.format(CAP_INFO.format(lang="de-DE", onset="2027-01-02T11:00:00+00:00") + CAP_INFO.format(lang="de-DE", onset="2027-01-01T11:00:00+00:00") + CAP_INFO.format(lang="en", onset="2027-01-01T11:00:00+00:00"))
    full = m.with_text(rows[0], texts.encode(), "de")
    assert full["headline"] == "de-DE 2027-01-01T11:00:00+00:00" and full["sender"] == "DWD" and full["impacts"] == ["Äste"] and full["refs"] == ["OLD"] and full["updated"] and full["height"]
    assert full["description"] == "Böen" and {k: full[k] for k in ("level", "areas", "where", "link")} == {k: rows[0][k] for k in ("level", "areas", "where", "link")}
    for broken in (b"<html/>", CAP.format("").encode()):
        with pytest.raises((ValueError, IndexError)):
            m.with_text(rows[0], broken, "de")


def test_every_country_has_its_address():
    assert {k for k, c in m.COUNTRIES.items() if c.short} == {"DE", "IL", "NL", "CH"}       # (the others' warnings for later days are there at once, #1362)
    assert len(m.COUNTRIES) == 39 and m.url("UK") == "https://feeds.meteoalarm.org/api/v1/warnings/feeds-united-kingdom"
    assert m.url("NL") == "https://feeds.meteoalarm.org/feeds/meteoalarm-legacy-atom-netherlands"


# ---------------------------------------------------------------- where the home is
def test_a_place():
    for text in ("51.5, -0.12", "51.5 -0.12", "(51.5,-0.12)", "51.5;-0.12", "51,5; -0,12", "51,5 -0,12", "51,5° N; 0,12° W", "51.5° N, 0.12° W", "51.5N 0.12W"):
        assert m.place(text) == LONDON, text
    assert m.place("-33.9, 151.2") == (-33.9, 151.2) and m.place("33.9S, 151.2E") == (-33.9, 151.2) and m.place_text(" 51.50 , -0.120") == "51.5, -0.12"
    for bad in ("", None, "London", "EH14 2BN", "51.5", "51,5, 0,1", "51.5, -0.1, 3"):
        with pytest.raises(ValueError, match="not a latitude and longitude"):
            m.place(bad)
    for bad in ("91, 0", "51, 181"):
        with pytest.raises(ValueError, match="not on the map"):
            m.place(bad)


def test_shapes():
    square = [(0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0)]
    hole = [(0.4, 0.4), (0.4, 0.6), (0.6, 0.6), (0.6, 0.4)]
    assert m.away_km([square], (0.5, 0.5)) == 0 and m.away_km([square, hole], (0.5, 0.5)) == pytest.approx(11.1, abs=0.1)
    assert m.away_km([square], (0.5, 1.1)) == pytest.approx(11.1, abs=0.1) and m.away_km([square], (-0.1, -0.1)) == pytest.approx(15.7, abs=0.1)
    circle = [(50 + math.sin(a / 50) * 0.5, math.cos(a / 50)) for a in range(315)]
    cut = m.simplify([*circle, circle[0]], 0.01)
    assert 8 < len(cut) < 40 and all(m.away_km([cut], p) < 1.2 for p in circle)
    assert m.simplify(square + square[:1], 9) == square and m.simplify([(1.0, 1.0)], 1) == [(1.0, 1.0)]
    assert len(m.simplify([(0.0, 0.0), (0.0, 0.0), (0.0, 1.0), (0.0, 1.0), (0.0, 0.0), (1.0, 1.0)], 0.1)) < 6       # (points on top of each other)
    ring = m._circle("51.5,-0.12 20")
    assert m.away_km([ring], LONDON) == 0 and m.away_km([ring], (51.5, 0.3)) == pytest.approx(9, abs=1)
    # one too small to have three corners left still has its place (#1359)
    dot = " ".join(f"{53.8 + 0.001 * math.sin(a * math.pi / 6):.4f},{-1.55 + 0.002 * math.cos(a * math.pi / 6):.4f}" for a in range(13))
    for tiny in (dot, "53.8,-1.55", "53.8,-1.55 53.81,-1.55 53.8,-1.55"):
        (r,), _ = read(alert("A", "", info(area=[area(polygon=[tiny])])))
        assert m.covers(r, m.Home(LEEDS)) and not m.covers(r, m.Home(LONDON)), tiny
    # both ways a warning can be drawn, one shape or several
    for kw in ({"polygon": BOX}, {"polygon": None, "circle": ["51.5,-0.12 20"]}, {"polygon": ["1,1 1,2 2,2", BOX]}):
        (r,), _ = read(alert("A", "", info(area=[area(**kw)])))
        assert m.covers(r, m.Home(LONDON)) and not m.covers(r, m.Home(LEEDS))


def test_the_homes_region():
    berlin = m.find_home("DE", (52.52, 13.4))
    assert berlin.regions == ("Stadt Berlin",) and not berlin.outside and any(c.startswith("WARNCELLID:") for c in berlin.codes)
    vienna = m.find_home("AT", (48.1985, 16.367))
    assert 1 <= len(vienna.regions) <= 2 and all("Wien" in r for r in vienna.regions)        # a city of small regions: not all those around it
    assert m.find_home("PT", (38.72, -9.14)).codes and m.find_home("PT", (38.72, -9.14)).regions == ()      # every one is called Portugal
    assert m.find_home("FR", (48.85, 2.35)).codes >= {"NUTS3:FR101"}
    assert m.find_home("DE", LONDON) == m.Home(LONDON, outside=True) and not m.find_home("UK", LONDON).outside and m.find_home("UK", (48.85, 2.35)).outside
    island = m.find_home("DK", (55.33, 15.19 + 0.2))                     # just off Bornholm: the nearest region's
    assert island.codes and not island.outside
    for country in m.COUNTRIES:                                          # each can say whether a home is in it
        assert m.find_home(country, (0.0, 0.0)).outside, country


def test_a_warning_for_the_home():
    home = m.Home((52.52, 13.4), frozenset({"EMMA_ID:DE001", "NUTS3:X"}))
    def holds(*areas):
        return m.covers(read(alert("A", "", info(area=list(areas))))[0][0], home)
    code = lambda t, v: {"geocode": [{"valueName": t, "value": v}]}        # noqa: E731
    assert holds(code("NUTS3", "X")) and holds(code("NUTS3", "Y"), code("EMMA_ID", "DE001")) and not holds(code("NUTS2", "X"))
    assert not holds({**code("NUTS3", "X"), "polygon": BOX})              # drawn as well as named: the shape says more
    assert holds({"areaDesc": "everywhere"}) and holds()                  # no place named: taken to hold everywhere
    (r,), _ = read(alert())
    assert m.for_home([r], m.Home(LONDON)) == [r] and m.for_home([r], m.Home(LONDON, outside=True)) == []


def test_the_same_warning_for_two_districts_is_one():
    a, b = (read(alert(i, "", info(area=[area(areaDesc=i)])))[0][0] for i in "XY")
    (one,) = m.together([a, b])
    assert one["refs"] == ["Y"] and one["where"] == ["X", "Y"] and a["refs"] == [] and m.together([a, {**b, "level": 3}]) == [a, {**b, "level": 3}]
    told = {}
    assert len(tell(told, one, ids="XY").say) == 1 and tell(told, *m.together([b, a]), ids="XY").say == [] and len(told) == 1        # either way round


def test_order_and_status():
    def row(onset, level=2):
        return {"onset": f"2027-01-01T{onset}:00:00+00:00", "expires": None, "level": level}
    now, red, soon, late = row(10), row(11, 4), row(13), row(15, 4)
    assert m.in_order([late, now, soon, red], NOW) == [red, now, soon, late]
    assert m.status([], NOW) == "clear" and m.status([late, soon], NOW) == "ahead" and m.status([late, now], NOW) == "now"
    assert m.wait_s(None, 5, 60) == 0 and m.wait_s(10, 20, 60) == 50 and m.wait_s(99, 20, 60) == 0


# ---------------------------------------------------------------- a warning followed as it is updated
def row(ident="A", level=2, kind=1, onset=15, expires=20, refs=(), sender="UK Met Office", sent=11, headline="Windy.", day=1):
    at = lambda h: datetime.fromtimestamp(datetime(2027, 1, day, tzinfo=UTC).timestamp() + h * 3600, UTC).isoformat()        # noqa: E731
    return {"id": ident, "level": level, "type": kind, "onset": at(onset), "expires": None if expires is None else at(expires), "refs": list(refs), "sender": sender, "sent": sent and at(sent), "headline": headline,
            "event": "Wind"}


def tell(told, *mine, ids=None, now=NOW, least=2, country="UK", **kw):
    return m.follow(told, list(mine), set(ids) if ids is not None else {r["id"] for r in mine}, country, least, now, UTC, **kw)


def test_a_new_warning_is_told_once():
    told = {}
    (key, text, raised), = (news := tell(told, row())).say
    assert raised and text == "Yellow weather warning for wind, from 15:00 Fri 01-01-2027 to 20:00 Fri 01-01-2027: Windy. (UK Met Office, issued 11:00 01-01-2027)"
    assert group_of(key) == "weather" and ":" not in key and news.log == ["Yellow weather warning for wind, from 15:00 Fri 01-01-2027 to 20:00 Fri 01-01-2027"]
    again = tell(told, row())
    assert again.say == [] and list(told) == [key] and again.standing == [(key, text)] and news.standing == []
    (_, text, _), = tell({}, row(kind=0, level=3, expires=None, sender="", sent=None, headline="")).say
    assert text == "Amber weather warning, from 15:00 Fri 01-01-2027: Wind."
    told = {}
    assert tell(told, row(), least=3).say == [] and told == {} and len(tell(told, row(level=3), least=3).say) == 1
    # one id, two warnings (two times of one): a message each
    told = {}
    assert len({k for k, _, _ in tell(told, row(), row(onset=40, expires=44)).say}) == 2 and tell(told, row(onset=40, expires=44), row()).say == []


def test_an_update_is_told_only_when_it_matters_and_in_place_of_the_last():
    told = {}
    (key, _, _), = tell(told, row()).say
    assert tell(told, row("B", refs=["A"], headline="Said in other words", expires=20.25)).say == []     # nothing that matters
    ((k, text, raised),) = tell(told, row("C", 3, refs=["B"], expires=23)).say                             # ... and still followed
    assert k == key and raised and text.startswith("Weather warning updated: now amber, was yellow; until 23:00 Fri 01-01-2027, was 20:00 Fri 01-01-2027. Amber weather warning for wind, from")
    ((k, text, _),) = tell(told, row("D", 2, refs=["C"], expires=23), least=3).say                         # lowered below the level asked for: still told
    assert k == key and "now yellow, was amber" in text
    ((_, text, _),) = tell(told, row("E", 2, 2, 17, 23, refs=["D"])).say
    assert "now for snow and ice, was for wind; starts 17:00 Fri 01-01-2027, was 15:00 Fri 01-01-2027" in text
    ((_, text, _),) = tell(told, row("E", 2, 0, 17, None, refs=["D"])).say
    assert "now for other weather, was for snow and ice; until further notice, was 23:00" in text
    # small steps that add up are told; a start moved once it has begun is not
    told = {}
    tell(told, row())
    assert tell(told, row("B", refs=["A"], expires=20.4)).say == [] and len(tell(told, row("C", refs=["B"], expires=20.8)).say) == 1
    told = {}
    tell(told, row(onset=9))
    assert tell(told, row("B", refs=["A"], onset=11.9)).say == []


def test_a_version_missed_or_issued_anew_is_the_same_warning():
    told = {}
    (key, _, _), = tell(told, row()).say
    ((k, text, _),) = tell(told, row("Z", 3)).say                        # no word of the old one, which is gone: the same wind, upgraded
    assert k == key and "now amber" in text
    told = {}
    tell(told, row())
    assert len(tell(told, row(), row("Z", 3)).say) == 1 and len(told) == 2       # the old one still stands: another warning
    told = {}
    tell(told, row())
    said = tell(told, row("Z", 2, 2)).say                                # ice instead of wind: the wind is withdrawn, the ice new
    assert [r for _, _, r in said] == [True, False] and "for snow and ice" in said[0][1] and "no longer applies" in said[1][1]
    told = {}
    tell(told, row(), row("B", onset=40, expires=44))
    assert tell(told, row("A2", onset=40, expires=44), row("B2")).say == []       # both issued anew: each goes on as the one nearest to it


def test_withdrawn_run_out_and_merged():
    told = {}
    (key, _, _), = tell(told, row()).say
    assert (said := tell(told).say) == [(key, "the yellow weather warning for wind, from 15:00 Fri 01-01-2027 to 20:00 Fri 01-01-2027, no longer applies to your home: it was withdrawn or changed (UK Met Office).", False)] and told == {}
    assert said and tell(told).say == []
    tell(told, row())                                                    # part of the list could not be read: it may be there (#1360)
    assert tell(told, unsure=True).say == [] and list(told) == [key] and tell(told, now=NOW + 8 * 3600, unsure=True).say == [(key, "", False)]
    tell(told, row())
    assert tell(told, ids="A", unsure=True).say[0][2] is False and not told      # in the list, for other places now: that is sure
    tell(told, row(sender=""))
    assert tell(told).say[0][1].endswith("changed.")
    tell(told, row())
    assert tell(told, now=NOW + 7.5 * 3600).say == [(key, "", False)]    # it ran its course: taken down without a word
    tell(told, row())
    assert tell(told, moved=True).say == [(key, "", False)]              # the home's place was changed
    tell(told, row(), row("B"))
    said = tell(told, row("C", refs=["A", "B"])).say                     # two made one: nothing new in it, and one message less
    assert [(t, r) for _, t, r in said] == [("", False)] and len(told) == 1
    tell(told, row("C"))
    said = tell(told, row("D", refs=["C"]), row("E", refs=["C"], onset=40, expires=44)).say          # one made two: the second is new
    assert len(said) == 1 and "from 16:00 Sat 02-01-2027" in said[0][1] and len(told) == 2


def test_one_that_goes_while_another_covers_the_same_hours_is_no_all_clear():
    """Germany has had ice from 15:38 to 21:00 and ice from 16:00 to 08:00 in force at once (#1369)."""
    def left(*stays, now=NOW, **gone):                                   # both told of, then the first is gone: what is said of it
        told = {}
        tell(told, row("A", **gone), *stays)
        ((_, text, raised),) = tell(told, *stays, now=now).say
        assert not raised and len(told) == len(stays)
        return text
    assert left(row("B", onset=15.4, expires=32)) == "" and left(row("B", level=3, onset=14, expires=19.6)) == ""
    assert left(row("B", onset=17, expires=32), now=NOW + 4.8 * 3600) == ""                     # only what was left of it counts
    for part in (row("B", onset=17, expires=32), row("B", onset=14, expires=19), row("B", kind=2), row("C", level=3, kind=2, expires=32)):
        assert "no longer applies" in left(part)
    assert "no longer applies" in left(row("B"), level=3)                                       # a lower one stands: that the higher went is news
    told = {}
    tell(told, row("A"), row("B", expires=22))
    assert sorted(bool(t) for _, t, _ in tell(told).say) == [True, True]                        # both gone: each is said


def test_what_is_kept_over_a_restart():
    (r,), _ = read(alert())
    told = {}
    tell(told, row())
    good = {"lists": {"UK": {"asked": 5, "received": 6, "error": "", "unread": 2, "rows": [r]}}, "told": {k: vars(t) for k, t in told.items()}}
    lists, back = m.stored(json.loads(json.dumps(good)))
    assert back == told and lists["UK"]["received"] == 6.0 and lists["UK"]["unread"] == 2 and m.for_home(lists["UK"]["rows"], m.Home(LONDON))
    assert m.stored(None) == m.stored({"lists": 3, "told": []}) == ({}, {})
    lists, back = m.stored({"lists": {"XX": {"asked": 1}, "UK": 3, "FR": {"asked": "x"}, "DE": {"asked": 1, "received": 2, "rows": [{"id": 1}], "unread": "x"}}, "told": {"a": {"id": 1}, "b": 3}})
    assert lists == {"DE": {"asked": 1.0, "received": None, "error": "", "unread": 0, "rows": []}} and back == {}


# ---------------------------------------------------------------- the settings
def test_settings():
    got = clean({"warn_country": "UK", "warn_place": "51.50 , -0.12", "warn_all": True, "warn_notify": "on", "warn_level": "3"})
    assert got == {"warn_country": "UK", "warn_place": "51.5, -0.12", "warn_all": True, "warn_notify": True, "warn_level": 3}
    s = build(got)
    assert (s.warn_country, s.warn_place, s.warn_all, s.warn_notify, s.warn_level) == ("UK", "51.5, -0.12", True, True, 3)
    for bad, words in (({"warn_country": "ZZ"}, "must be one of AD, AT"), ({"warn_place": "EH14 2BN"}, "not a latitude and longitude"), ({"warn_level": 1}, "warn_level must be"), ({"warn_level": 5}, "warn_level must be")):
        with pytest.raises(SettingsError, match=words):
            clean(bad)
    assert clean({"warn_country": "", "warn_place": "", "warn_level": ""}) == {"warn_country": "", "warn_place": "", "warn_level": 2}
    off = build({})
    assert not off.warn_country and not off.warn_notify and off.warn_level == 2
    hand = build({"warn_country": "ZZ", "warn_place": "here", "warn_level": 9})        # (put in the file by hand)
    assert (hand.warn_country, hand.warn_place, hand.warn_level) == ("", "", 4)
    # where this house is goes into no setup copy, and comes out of none
    mine = {**DEFAULTS, "warn_country": "UK", "warn_place": "51.5, -0.12", "warn_all": True}
    assert not {"warn_country", "warn_place", "warn_all"} & set(export_setup([], [], [], [], mine)["settings"])
    assert "warn_country" not in remap({"settings": {"warn_country": "UK", "cooldown_s": 60}}, [])[0]["settings"]


# ---------------------------------------------------------------- facts from elsewhere, so that a slip in the tables shows
def test_the_corners_of_the_countries_without_region_shapes():
    """Real places near each edge are in their country, and places beyond it are not."""
    inside = {"AD": [(42.44, 1.49), (42.64, 1.49), (42.57, 1.73)], "EE": [(58.38, 21.83), (59.38, 28.19), (57.55, 26.6), (59.67, 25.02)],
              "IL": [(29.55, 34.95), (33.28, 35.58), (31.5, 34.46), (33.2, 35.78)], "LU": [(49.46, 6.03), (50.17, 6.02), (49.81, 6.42), (49.54, 5.82)],
              "NO": [(58.0, 7.05), (78.22, 15.65), (70.37, 31.1), (61.04, 4.51)], "SE": [(55.38, 13.35), (68.44, 22.48), (65.83, 24.14), (58.94, 11.17)],
              "CH": [(46.15, 5.97), (45.83, 9.03), (46.63, 10.45), (47.79, 8.6)], "UA": [(48.43, 22.2), (44.4, 33.78), (49.37, 40.15), (52.33, 33.28)],
              "UK": [(60.8, -0.8), (49.91, -6.3), (52.48, 1.76), (54.48, -8.09)]}
    beyond = {"AD": [(42.36, 1.46), (42.72, 1.84)], "EE": [(56.95, 24.1), (60.17, 24.94), (59.33, 18.06), (59.93, 30.34)], "IL": [(33.89, 35.5), (29.3, 34.7), (31.95, 35.97), (31.2, 29.9)],
              "LU": [(49.12, 6.18), (50.85, 4.35), (49.76, 6.64), (49.9, 5.3)], "NO": [(57.05, 9.92), (60.15, -1.15), (68.97, 35.5)], "SE": [(54.32, 10.14), (69.65, 18.96), (65.01, 25.47), (55.68, 10.4)],
              "CH": [(45.46, 9.19), (48.0, 7.85), (47.27, 11.39), (45.76, 4.84)], "UA": [(41.01, 28.98), (53.9, 27.56), (48.15, 17.1), (48.71, 44.51)], "UK": [(62.01, -6.77), (48.86, 2.35), (49.18, -2.1), (53.27, -9.05)]}
    assert set(inside) == set(beyond) == {k for k, c in m.COUNTRIES.items() if c.box}
    for country, places in inside.items():
        assert not any(m.find_home(country, p).outside for p in places), country
        assert all(m.find_home(country, p).outside for p in beyond[country]), country


def test_each_kind_of_weather_has_its_name():
    """MeteoAlarm's own list of awareness types, and the words its short feeds use for them."""
    kinds = {1: ("Wind", "wind"), 2: ("Snow-Ice", "snow and ice"), 3: ("Thunderstorm", "thunderstorms"), 4: ("Fog", "fog"), 5: ("High-Temperature", "high temperatures"),
             6: ("Low-Temperature", "low temperatures"), 7: ("Coastalevent", "coastal conditions"), 8: ("Forest-Fire", "forest fire"), 9: ("Avalanches", "avalanches"), 10: ("Rain", "rain"),
             12: ("Flooding", "flooding"), 13: ("Rain-Flood", "rain and flooding")}
    for n, (word, said) in kinds.items():
        raw = ATOM.format(ENTRY.format(where=CODE.format("DE1"), name="Köln", id="A", link=LINK, title=f"Yellow {word}")).encode()
        (r,), _ = m.parse("DE", raw, "de", NOW)
        assert r["type"] == n and r["level"] == 2
        (_, text, _), = tell({}, row(kind=n)).say
        assert text.startswith(f"Yellow weather warning for {said}, from")


def test_exact_moments_and_lengths():
    assert m._when("2027-07-01T10:00:00") == "2027-07-01T10:00:00+00:00"                     # no zone given: UTC, also in summer time
    (r,), _ = read(alert())
    at = m.stamp(r["expires"], 0)
    assert m.over(r, at) and not m.over(r, at - 1) and m.begun(r, m.stamp(r["onset"], 0)) and not m.begun(r, m.stamp(r["onset"], 0) - 1)
    assert len(m._text("x" * 100, 100)) == 100 and not m._text("x" * 100, 100).endswith("…") and m._text("ab cd ef", 6) == "ab…"
    assert m.MANUAL_S == 60 and m.NOTIFY_S == 1800 and m.AUTO_S == 3600 and m.OLD_S == 7800           # as the README says
    east = (51.5, 1.0 + 1.5 / (111.32 * math.cos(math.radians(51.5))))                             # 1.5 km out: too far for the kilometre allowed
    assert not m.covers(r, m.Home(east)) and m.covers(r, m.Home((51.5, 1.0 + 0.9 / (111.32 * math.cos(math.radians(51.5))))))


def test_which_of_two_goes_on_is_the_nearest():
    told = {}
    (a, _, _), (b, _, _) = tell(told, row("A", onset=13, expires=20), row("B", onset=18, expires=30)).say
    assert tell(told, row("X", onset=18, expires=30), row("Y", onset=13, expires=20)).say == [] and told[a].id == "Y" and told[b].id == "X"
    told = {}
    (a, _, _), (b, _, _) = tell(told, row("A", kind=1), row("B", kind=2)).say                           # one that replaces both goes on as the one of its own kind
    said = tell(told, row("C", kind=2, refs=["A", "B"])).say
    assert said == [(a, "", False)] and told[b].id == "C"
    told = {}
    tell(told, row(expires=20))
    assert len(tell(told, row("N", onset=20, expires=30)).say) == 2                                     # one that starts as another ends is another
    told = {}
    tell(told, row())
    assert len(tell(told, row("B", refs=["A"], expires=20.5)).say) == 1                                 # half an hour more is said


def test_half_a_character_is_not_passed_on():
    """Home Assistant can neither send one to the panel nor save it (#1365)."""
    (r,), bad = read(alert("A\ud83d"))
    (key, _, _), = tell({}, r).say
    assert bad == 0 and r["id"] == "A?" and key.startswith(m.KEY)
    whole = json.dumps(m.stored({"lists": {"UK": {"asked": NOW, "received": NOW, "rows": [r], "unread": 0}}})[0], ensure_ascii=False)
    assert whole.encode()
    (r,), bad = read(alert("B", "", info(kind="12345678901234567890; Wind")))                            # nor a number this long
    assert bad == 0 and r["type"] == 0
