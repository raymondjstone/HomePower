"""Power cuts the network operators publish (#886): each operator's list read into the same rows, and what it means for a home."""
import json

import pytest

from core import powercuts as pc, sectors as sc
from core.settings import SettingsError, build, clean
from core.setup_copy import export_setup, remap


def j(x):
    return [json.dumps(x).encode()]


def test_postcodes():
    assert pc.postcode(" eh142bn ") == "EH14 2BN" and pc.postcode("w1a 1aa") == "W1A 1AA" and pc.postcode("G3 6SF") == "G3 6SF"
    for bad in ("", None, "EH14", "EH14 2", "12345", "EH14 2BNX", "EH14 \uff12BN"):
        with pytest.raises(ValueError, match="whole UK postcode"):
            pc.postcode(bad)
    for away, where in (("IM1 1AA", "Isle of Man"), ("BT1 1AA", "Northern Ireland"), ("JE2 3AB", "Jersey"), ("GY1 1AA", "Guernsey")):
        with pytest.raises(ValueError, match=where):
            pc.postcode(away)
    assert pc.postcode("B1 1AA") == "B1 1AA" and pc.postcode("G1 1AA") == "G1 1AA"          # not BT, GY
    # parts of postcodes are in the lists too, and what is no postcode at all
    assert pc._places("SY13 2PG, SY13, UK,, G3 1, LU54BG") == (["LU54BG", "SY132PG"], ["G3", "LU5", "SY13"], ["G3 1", "LU5 4", "SY13 2"])
    assert pc._places(None) == ([], [], [])


def test_a_postcode_is_found_however_either_side_writes_it():
    for home in ("EH14 2BN", "EH142BN", "eh14 2bn", "eh142bn", " Eh 14 2bN ", "eh14\u00a02bn"):
        for listed in ("EH14 2BN", "EH142BN", "eh14 2bn", "eh142bn", "EH14  2BN"):
            mine, _ = pc.match([pc._cut("a", False, f"G1 1AA, {listed}")], build(clean({"dno_postcode": home})).dno_postcode)
            assert [c["ref"] for c in mine] == ["a"], (home, listed)
        assert build({"dno_postcode": home}).dno_postcode == "EH14 2BN"       # (put in the file by hand)


def test_times():
    assert pc._when("2026-07-01T12:00:00") == "2026-07-01T11:00+00:00"                      # no offset: UK time, in summer an hour on
    assert pc._when("2026-12-25T22:36:00.000+0000") == "2026-12-25T22:36+00:00" and pc._when("2026-07-01T12:00:00Z") == "2026-07-01T12:00+00:00"
    assert pc._when("12/11/2026, 2:02 PM") == "2026-12-11T14:02+00:00" and pc._when("12/11/2026, 14:02", True) == "2026-11-12T14:02+00:00"
    assert pc._when("26/12/2026, 14:02") == "2026-12-26T14:02+00:00"                        # cannot be month first
    assert pc._when("9999-12-31T23:59:59-01:00") is None and pc._when("9999-12-31T23:59:59") is None        # ("never")
    assert pc._when("0001-01-01T00:00:00") is None and pc._when("") is None and pc._when("soon") is None


def test_words_and_counts():
    assert pc._text("Sorry.<br/><br/>Call &amp; quote <a href='x'>it</a>") == "Sorry. Call & quote it"
    assert len(pc._text("x" * 5000)) == pc.MESSAGE_LEN and pc._text("x" * 5000).endswith("…")
    cut = pc._text("we're aiming, " * 500)                  # cut between two words, not inside one (#967)
    assert cut.endswith(("we're…", "aiming…")) and pc.MESSAGE_LEN - 10 < len(cut) <= pc.MESSAGE_LEN
    assert pc._count("0", "15") == 15 and pc._count(None, "x", 0) is None and pc._count("1e30", 7) == 7


def test_ssen():
    cuts = pc.parse("SSEN", j({"Faults": [
        {"reference": "UR1", "type": "LV", "name": "RG5 Area", "affectedAreas": ["RG5 4PG"], "engineerOnSiteTime": "2026-12-25T23:25:00.000+0000",
         "loggedAt": "2026-12-25T22:36:00.000+0000", "estimatedRestoration": "2026-12-26T16:00:00.000+0000", "affectedCustomerCount": 19, "message": "Sorry<br/>", "resolved": False},
        {"reference": "P1", "type": "PSI", "affectedAreas": ["DT2 9SD"], "loggedAt": "2026-12-27T08:30:00.000+0000"}, {"reference": "OLD", "resolved": True}, "junk"]}))
    assert cuts[0] == {"ref": "UR1", "planned": False, "state": "on_site", "where": "RG5 Area", "reported": "2026-12-25T22:36+00:00", "start": None,
                       "fix": "2026-12-26T16:00+00:00", "customers": 19, "message": "Sorry", "postcodes": ["RG54PG"], "areas": ["RG5"], "sectors": ["RG5 4"], "at": None}
    assert [(c["ref"], c["planned"], c["state"]) for c in cuts[1:]] == [("P1", True, "planned")]
    assert (cuts[1]["start"], cuts[1]["reported"]) == ("2026-12-27T08:30+00:00", None)         # planned work: when it begins (#890)


def test_scottish_power():
    one = {"incidentReference": "A", "isPlanned": False, "postcodeList": "SY13 2PG, SY13", "status": "Live Power Cut", "ipTown": "WHITCHURCH",
           "createdDate": "2026-12-26 12:02:39", "estimatedFix": "12/11/2026, 2:02 PM", "mainMessage": "m", "ivrMessage": "words"}
    pages = [*j({"returnValue": [one, {**one, "incidentReference": "B", "status": "Restored"}, {**one, "incidentReference": "C", "dispatchedDate": "x"}, {**one, "incidentReference": ""}]}),
             *j({"returnValue": [one, {**one, "incidentReference": "D", "status": "In Progress", "isPlanned": True, "ivrMessage": None}]}), *j({"returnValue": []})]
    assert [pc.sp_count(p) for p in pages] == [4, 2, 0]
    cuts = pc.parse("SP", pages)
    assert [(c["ref"], c["planned"], c["state"], c["fix"][:10], c["message"]) for c in cuts] == [
        ("A", False, "fault", "2026-12-11", "words"), ("C", False, "on_way", "2026-12-11", "words"), ("D", True, "on_site", "2026-11-12", "m")]
    assert cuts[0]["where"] == "Whitchurch"


def test_uk_power_networks():
    row = {"incidentreference": "I1", "powercuttype": "Unplanned", "fullpostcodedata": "W24TA;W24PS", "postcodesaffected": "W2 4;W1 2",
           "creationdatetime": "2026-12-25T14:39:57", "nocustomeraffected": 0, "noplannedcustomers": 0, "mainmessage": "main",
           "incidentcategorycustomerfriendlydescription": "A cable fault.", "plannedincidentreason": "Planned work."}
    cuts = pc.parse("UKPN", j([row, {**row, "powercuttype": "Restored"}, {**row, "powercuttype": "Multiple"}, {**row, "restoreddatetime": "2026-12-26T01:00:00"},
                               {**row, "incidentreference": "I2", "powercuttype": "Planned", "planneddate": "2026-12-28T09:00:00", "fullpostcodedata": None, "noplannedcustomers": 17}]))
    assert [(c["ref"], c["start"], c["customers"], c["message"]) for c in cuts] == [("I1", None, None, "A cable fault."), ("I2", "2026-12-28T09:00+00:00", 17, "Planned work.")]
    assert cuts[0]["areas"] == ["W1", "W2"] and cuts[1]["postcodes"] == []


def test_national_grid():
    head = "Upload Date,Region,Incident ID,Confirmed Off,Predicted Off,Status,Planned,Category,Resource Status,Start Time,ETR,Postcodes\n"
    row = "2026-12-26T13:05:00,South West,{},{},{},In Progress,{},LV GENERIC,{},2026-12-26T10:42:00,,\"BS14 9UG, BS14 9TZ\"\n"
    text = head + row.format("A", 0, 15, "false", "COMP") + row.format("B", 0, 0, "false", "COMP") + row.format("C", 9, 0, "true", "ONS") + row.format("D", 1, 0, "false", "UNASSIGNED") + row.format("E", 1, 0, "", "UNASSIGNED")
    cuts = pc.parse("NG", [("\ufeff" + text).encode()])
    # the crew done but homes still off: still a cut; done and nobody off: over
    assert [(c["ref"], c["planned"], c["state"], c["customers"]) for c in cuts] == [("A", False, "fault", 15), ("C", True, "on_site", 9), ("D", False, "fault", 1), ("E", False, "fault", 1)]
    assert cuts[0]["message"] == "LV generic" and cuts[0]["reported"] == cuts[1]["start"] == "2026-12-26T10:42+00:00" and cuts[1]["reported"] is None
    assert pc.parse("NG", [head.encode()]) == []                          # the table with no rows: no cuts
    for empty in (b"", b"  \n", b"<html>busy</html>"):                     # nothing at all is no sign that there are none
        with pytest.raises(ValueError, match="something other than"):
            pc.parse("NG", [empty])


def test_northern_powergrid():
    row = {"Reference": "R1", "Postcode": "LS25 5JA", "NatureOfOutage": "Large Area Fault", "CustomerStageSequence": 7, "TotalConfirmedPowercut": 0, "TotalPredictedPowercut": 5,
           "LoggedTime": "2026-12-25T21:14:00Z", "EstimatedTimeTillResolution": "2026-12-26T15:00:00Z", "Reason": "Why.", "CustomerStageSequenceMessage": "Stage.", "Area": "Yorkshire"}
    cuts = pc.parse("NPG", j([row, {**row, "Postcode": "S25 1AA"}, {**row, "Reference": "R2", "CustomerStageSequence": 3}, {**row, "Reference": "R3", "CustomerStageSequence": 1},
                              {**row, "Reference": "R4", "NatureOfOutage": "Planned Work"}, {**row, "Reference": "R5", "Reason": pc._OVER}]))
    assert [(c["ref"], c["state"]) for c in cuts] == [("R1", "on_site"), ("R2", "on_way"), ("R3", "fault"), ("R4", "planned")]
    assert (cuts[3]["start"], cuts[3]["reported"], cuts[0]["start"]) == ("2026-12-25T21:14+00:00", None, None)
    two = pc.parse("NPG", j([{**row, "Reference": "", "ID": 7}, {**row, "Reference": None, "ID": 8, "Postcode": "S25 1AA"}]))
    assert [(c["ref"], c["postcodes"]) for c in two] == [("7", ["LS255JA"]), ("8", ["S251AA"])]     # no reference: not one cut
    assert cuts[0]["postcodes"] == ["LS255JA", "S251AA"] and cuts[0]["message"] == "Why. Stage." and cuts[0]["customers"] == 5


def test_electricity_north_west():
    row = {"faultNumber": "INC 1", "faultType": "Current Fault", "faultStatus": "Team on their way", "date": "2026-12-26T08:08:46", "consumersOff": 205,
           "AffectedPostcodes": " BL3 1LH, BL3 1BE", "estimatedTimeOfRestoration": "2026-12-26T23:30:00", "AdditionalFaultInfo": "Info", "region": "Bolton"}
    cuts = pc.parse("ENW", j({"Items": [row, {**row, "faultNumber": "INC 2", "faultType": "Planned Work", "date": "2026-12-26T00:00:00"}, {**row, "faultStatus": "We're on site"},
                                        {**row, "AdditionalFaultInfo": pc._OVER}]}))
    assert [(c["state"], c["start"], c["reported"]) for c in cuts] == [("on_way", None, "2026-12-26T08:08+00:00"), ("planned", "2026-12-26", None), ("on_site", None, "2026-12-26T08:08+00:00")]


def test_an_unplanned_cut_at_midnight_keeps_its_time():
    row = {"faultNumber": "INC 1", "faultType": "Current Fault", "date": "2026-12-26T00:00:00", "AffectedPostcodes": "BL3 1LH"}
    work = {**row, "faultType": "Planned Work", "date": "2026-12-26T09:30:00"}
    cuts = pc.parse("ENW", j({"Items": [row, work]}))
    assert cuts[0]["reported"] == "2026-12-26T00:00+00:00" and cuts[1]["start"] == "2026-12-26T09:30+00:00"


def test_northern_powergrids_stages():
    said = {n: pc.parse("NPG", j([{"Reference": "R", "Postcode": "LS25 5JA", "CustomerStageSequence": n}]))[0]["state"] for n in (None, 0, 2, 3, 4, 7, 8)}
    assert said == {None: "fault", 0: "fault", 2: "fault", 3: "on_way", 4: "on_site", 7: "on_site", 8: "fault"}


def test_what_is_no_list_is_refused_and_an_odd_letter_is_not():
    for dno, raw in (("SSEN", b"[]"), ("SSEN", b"{}"), ("SP", b'{"error": 1}'), ("UKPN", b"{}"), ("NPG", b"<html>"), ("ENW", b"[]"), ("ENW", b'{"Items": null}')):
        with pytest.raises(ValueError, match=r"something other than its list of power cuts"):
            pc.parse(dno, [raw])
    assert pc.parse("NPG", [b"[]"]) == [] and set(pc._READ) == set(pc.DNOS)
    assert pc.parse("SSEN", [b'{"Faults": [{"reference": "U", "message": "We\x92re"}]}'])[0]["message"] == "We\ufffdre"
    half = pc.parse("SSEN", [rb'{"Faults": [{"reference": "U\uD83D", "message": "Off \ud83d\ude00 and \ud83d"}]}'])[0]      # cut short in an emoji (#1365)
    assert (half["ref"], half["message"]) == ("U?", "Off \U0001f600 and ?")


def cut(ref, places, planned=False, reported="2026-12-26T10:00+00:00"):
    return pc._cut(ref, planned, places, reported=reported)


def test_what_it_means_for_a_home():
    cuts = [cut("plan", "EH14 2BN", True), cut("mine", "EH14 2BN", reported="2026-12-26T08:00+00:00"), cut("newer", "EH14 2BN, G1 1AA"), cut("part", "EH14"), cut("next", "EH14 2BP"), cut("far", "EH1 4AA")]
    mine, near = pc.match(cuts, "EH14 2BN")
    assert [c["ref"] for c in mine] == ["newer", "mine", "plan"] and [c["ref"] for c in near] == ["part", "next"]
    assert pc.status(mine, near) == "cut" and pc.status(mine[2:], near) == "planned" and pc.status([], near) == "near" and pc.status([], []) == "clear"


def test_one_part_of_an_operators_area():
    """SSEN and Scottish Power each run a network in Scotland and one that is not (#1366)."""
    cuts = [cut("skye", "IV51 9EU"), cut("wight", "PO30 1AA, PO30"), cut("glasgow", "G1 1AA"), cut("mersey", "L22 5PW"), cut("berwick", "TD15 1AA"), cut("border", "CA6 5AA"), cut("nowhere", "****"),
            cut("cheshire", "CW12 4SN, WA7"), cut("powys", "SY23 3BU")]
    def refs(part):
        return [c["ref"] for c in pc.in_part(cuts, part)]
    assert refs("") == refs("gone") == [c["ref"] for c in cuts]
    assert refs("SHEPD") == refs("SPD") == ["skye", "glasgow", "berwick", "border", "nowhere"]        # (each operator has only its own; one with no postcode stays)
    assert refs("SEPD") == refs("SPM") == ["wight", "mersey", "nowhere", "cheshire", "powys"]
    assert pc.PART_NAMES["SHEPD"] == "SSEN: north Scotland" and pc.PART_NAMES["SPM"].startswith("SP Energy Networks: Merseyside")
    s = build(clean({"dno": "SSEN", "dno_all": True, "dno_part": "SEPD"}))
    assert (s.dno_part, build({}).dno_part, build({"dno": "SP", "dno_part": "SEPD"}).dno_part, build({"dno": "SP", "dno_part": "junk"}).dno_part) == ("SEPD", "", "", "")
    for bad, why in (({"dno_part": "WALES"}, "part of the network operator's area must be"), ({"dno": "SP", "dno_all": True, "dno_part": "SEPD"}, "another network operator")):
        with pytest.raises(SettingsError, match=why):
            clean(bad)
    assert "dno_part" not in export_setup([], [], [], [], {"dno": "SSEN", "dno_all": True, "dno_part": "SEPD"})["settings"]


def test_planned_work_is_listed_soonest_first():
    work = [{**cut(d or "none", "G1 1AA", True, None), "start": d} for d in ("2026-12-29", None, "2026-12-27T09:00+00:00", "2026-12-28")]
    assert [c["ref"] for c in pc.in_order([*work, cut("fault", "G1 1AA")])] == ["fault", "2026-12-27T09:00+00:00", "2026-12-28", "2026-12-29", "none"]


def test_a_failed_look_is_told_in_plain_words():
    import conftest  # noqa: F401  (makes the package importable as hp)
    from hp.drivers.local_http import err_words

    def like(*names):          # an aiohttp error, by its name and its parents' (aiohttp is not needed for these tests)
        kind = Exception
        for n in reversed(names):
            kind = type(n, (kind,), {})
        return err_words(kind("0, message='', url='http://10.0.0.5/x'"))
    assert like("TooManyRedirects", "ClientResponseError") == "it keeps sending the request somewhere else"
    assert like("ClientPayloadError") == like("ContentEncodingError", "HttpProcessingError") == "the answer was cut short or damaged"
    assert like("ClientResponseError").startswith("the answer was not understood")
    for text in (b"<html>", b"\xff"):                                                # not "Expecting value: line 1 column 1 (char 0)"
        with pytest.raises(ValueError) as bad:
            json.loads(text.decode())
        assert err_words(bad.value) == "the answer was not understood: something else may be at that address"
    for tls in ("ssl:default", "ssl:<ssl.SSLContext object at 0x000001C23D1CCE90>", "ssl:False"):          # #1023
        assert err_words(OSError(f"Cannot connect to host p1:443 {tls} [refused]")) == "Cannot connect to host p1:443 [refused]"
    assert err_words(TimeoutError()) == "no answer in time" and err_words(OSError("busy")) == "busy" and "(OSError)" in err_words(OSError())
    with pytest.raises(ValueError, match="something other than its list"):
        pc.parse("SSEN", [b"[" * 100_000])


def test_how_often():
    assert (pc.AUTO_S, pc.MANUAL_S) == (3600, 60)              # (what was asked for: hourly, and once a minute by hand)
    assert pc.wait_s(None, 100, 60) == 0 and pc.wait_s(100, 130, 60) == 30 and pc.wait_s(100, 160, 60) == 0
    assert pc.wait_s(5000, 100, 60) == 0                       # the clock was put back


def test_kept_over_a_restart():
    good = {"asked": 5, "received": 4, "error": "", "cuts": [cut("a", "EH14 2BN")]}
    assert pc.stored({"SP": good, "XX": good, "NG": "x", "UKPN": {"asked": "x"}, "ENW": {**good, "cuts": [{"ref": 1}]}}) == {
        "SP": {**good, "asked": 5.0, "received": 4.0}, "ENW": {"asked": 5.0, "received": None, "error": "", "cuts": []}}
    assert pc.stored(None) == {}
    old = {k: v for k, v in cut("a", "EH14 2BN, G1").items() if k not in ("at", "sectors")}        # from before the map (#1430)
    assert pc.stored({"SP": {**good, "cuts": [old]}})["SP"]["cuts"] == [cut("a", "EH14 2BN, G1")]
    for odd in ("x", [1], [55, None], 7):                      # damaged: as if the operator had not said
        assert pc.stored({"SP": {**good, "cuts": [{**cut("a", "EH14 2BN"), "at": odd}]}})["SP"]["cuts"] == [cut("a", "EH14 2BN")]


def test_settings():
    assert build({}).dno == "" and build({}).dno_postcode == ""
    s = build(clean({"dno": "SP", "dno_postcode": "eh142bn"}))
    assert (s.dno, s.dno_postcode) == ("SP", "EH14 2BN")
    assert clean({"dno": "", "dno_postcode": ""}) == {"dno": "", "dno_postcode": ""} and clean({"dno": "", "dno_postcode": "EH14 2BN"})["dno"] == ""
    for bad, why in (({"dno": "NIE"}, "network operator must be"), ({"dno_postcode": "IM1 1AA"}, "Isle of Man"), ({"dno": "SP", "dno_postcode": ""}, "needs your postcode")):
        with pytest.raises(SettingsError, match=why):
            clean(bad)
    s = build(clean({"dno": "SP", "dno_postcode": "", "dno_all": "on"}))                 # every cut: no postcode needed (#887)
    assert (s.dno, s.dno_postcode, s.dno_all) == ("SP", "", True) and build({}).dno_all is False
    with pytest.raises(SettingsError, match="needs your postcode"):
        clean({"dno": "SP", "dno_postcode": "", "dno_all": False})
    s = build({"dno": "gone", "dno_postcode": "junk"})
    assert (s.dno, s.dno_postcode) == ("", "")
    assert export_setup([], [], [], [], {"dno": "SP", "dno_postcode": "EH14 2BN", "dno_all": True, "octopus_region": "N", "currency": "£"})["settings"] == {"currency": "£"}
    assert remap({"settings": {"octopus_region": "N", "currency": "£"}}, [])[0]["settings"] == {"currency": "£"}       # (one made before #1314)


def test_a_national_grid_answer_the_table_reader_gives_up_on_is_said_plainly():
    """The csv module's own error is no ValueError (#1057)."""
    for raw in (b"<html><script>" + b"x" * 140000 + b"</script>", b"Incident ID,Planned,Postcodes\nA\rB,false,EH14 2BN\n"):
        with pytest.raises(ValueError, match="something other than its list of power cuts"):
            pc.parse("NG", [raw])


def test_what_each_list_leaves_unsaid_stays_unsaid():
    """A fault has no start of planned work, whatever else its row says; and the limits are those the README gives."""
    (uk,) = pc.parse("UKPN", j([{"incidentreference": "I", "powercuttype": "Unplanned", "planneddate": "2026-12-28T09:00:00", "creationdatetime": "2026-07-25T14:39:57"}]))
    assert uk["start"] is None and uk["reported"] == "2026-07-25T13:39+00:00"                     # (no zone given: UK time, an hour ahead in summer)
    (ng,) = pc.parse("NG", [b"Incident ID,Planned,Postcodes\nA,false,EH14 2BN\n"])                # only the columns it cannot do without
    assert (ng["ref"], ng["start"], ng["reported"]) == ("A", None, None)
    (ng,) = pc.parse("NG", [b"Incident ID,Planned,Postcodes,Start Time\nA,false,EH14 2BN,2026-12-26T10:42:00\n"])
    assert (ng["start"], ng["reported"]) == (None, "2026-12-26T10:42+00:00")
    with pytest.raises(ValueError, match="something other than"):
        pc.sp_count(b"[]")
    assert pc._when("2100-01-01T00:00:00") is None and pc._when("2099-12-31T00:00:00") == "2099-12-31T00:00+00:00"
    assert pc._count(10**9, 3) == 3 and pc._count(10**9 - 1) == 10**9 - 1
    assert pc._text("x" * pc.MESSAGE_LEN) == "x" * pc.MESSAGE_LEN and len(pc._text("x " * pc.MESSAGE_LEN)) <= pc.MESSAGE_LEN
    assert (pc.AUTO_S, pc.MANUAL_S, pc.OLD_S) == (3600, 60, 7800)
    assert pc.stored({"SP": {"asked": 5, "received": 4, "error": "no answer", "cuts": []}})["SP"]["error"] == "no answer"


# ---------------------------------------------------------------- the map (#1430)
def test_where_each_operator_says_a_cut_is():
    at = {"SSEN": j({"Faults": [{"reference": "a", "latitude": 51.88053, "longitude": -1.43896}, {"reference": "b"}]}),
          "UKPN": j([{"incidentreference": "a", "geopoint": {"lon": -0.44443, "lat": 51.65171}}, {"incidentreference": "b", "geopoint": None}]),
          "NG": [b"Incident ID,Planned,Postcodes,Location Latitude,Location Longitude\na,false,TQ1 3TQ,50.47022,-3.508483\nb,false,TQ1 3TQ,,\n"],
          "ENW": j({"Items": [{"faultNumber": "a", "outageCentrePoint": {"lat": 54.432464, "lng": -2.964438}}, {"faultNumber": "b", "outageCentrePoint": "x"}]}),
          "NPG": j([{"Reference": "a", "Postcode": "HU12 0BT", "Lat": la, "Lng": lo} for la, lo in ((53.0, -0.1), (53.1, -0.1), (53.3, -0.1))] + [{"Reference": "b", "Lat": 0, "Lng": 0}])}
    said = {dno: [c["at"] for c in pc.parse(dno, pages)] for dno, pages in at.items()}
    assert said == {"SSEN": [[51.8805, -1.439], None], "UKPN": [[51.6517, -0.4444], None], "NG": [[50.4702, -3.5085], None], "ENW": [[54.4325, -2.9644], None],
                    "NPG": [[53.1, -0.1], None]}                       # (of several places, the one nearest to their middle)
    assert pc.parse("SP", j({"returnValue": [{"incidentReference": "a", "postcodeList": "CW4 8AX"}]}))[0]["at"] is None


def test_places_that_are_none():
    assert pc.central() is None and pc.central((None, None), ("x", 1), (float("nan"), -3), (95, -3), (53, 30)) is None
    assert pc.central((None, 1), ("55.9", "-3.2")) == [55.9, -3.2]


def inside(at, rings):
    hit = False
    for r in rings:
        for (a, b), (c, d) in zip(r, r[1:] + r[:1], strict=True):
            hit ^= (b > at[1]) != (d > at[1]) and at[0] < (c - a) * (at[1] - b) / (d - b) + a
    return hit


def test_postcode_sectors():
    known = sc.read()
    assert sum(map(len, known.values())) > 10000 and {"ZE1", "TR21", "EH14", "W1A"} <= set(known)
    holyrood, parliament = (55.9520, -3.1750), (51.4995, -0.1248)       # EH99 is of its own; these two are in EH8 8 and SW1A 0
    assert inside(holyrood, sc.rings("EH8 8", known)) and inside(parliament, sc.rings("SW1A 0", known)) and not inside(holyrood, sc.rings("EH14 2", known))
    assert sc.middle(["SW1A 0"], known) == pytest.approx(parliament, abs=0.01)
    # a district with nothing more said of it: all of it. One with a sector listed: that one. What is not there: nothing
    assert sc.of_cut(["EH14 2", "ZZ1 1"], ["EH14", "G12", "ZZ1"], known) == ["EH14 2", *(f"G12 {d}" for d in known["G12"])]
    assert sc.of_cut(["EH14 7"], ["EH14"], {"EH14": {"2": [55900, -3250]}}) == ["EH14 2"] and sc.of_cut([""], [], known) == []
    assert sc.middle([], known) is None
    for d, each in known.items():
        for n, (lat, lon, *shape) in each.items():
            assert pc.in_gb(lat / 1000, lon / 1000) and all(len(r) >= 6 and len(r) % 2 == 0 for r in shape), (d, n)
