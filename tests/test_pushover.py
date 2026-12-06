"""Pushover (core/pushover.py, #294): settings checked, the form sent, its reply read."""
import pytest

from core.pushover import MASK, check, payload, read_reply, sound_names
from core.settings import SettingsError, build, clean

KEY = "u" * 30


def test_check():
    check("", "", "", "", "0")
    check(KEY, MASK, "phone, tablet_2", "siren", "-1")
    for args, words in (((KEY[:-1], "", "", "", "0"), "user key"), (("", "x", "", "", "0"), "API token"),
                        (("", "", "my phone", "", "0"), "device name"), (("", "", "", "si ren", "0"), "sound"),
                        (("", "", "", "", "2"), "priority")):
        with pytest.raises(ValueError, match=words):
            check(*args)


def test_payload_and_reply():
    p = payload(KEY, KEY, "x" * 2000, "T", " a, ,b ", "siren", -1)
    assert p == {"token": KEY, "user": KEY, "title": "T", "message": "x" * 1024, "priority": "-1", "device": "a,b", "sound": "siren"}
    assert "device" not in payload(KEY, KEY, "") and payload(KEY, KEY, "")["message"] == "-"
    read_reply(200, {"status": 1})
    with pytest.raises(RuntimeError, match="user key is invalid; token is invalid"):
        read_reply(400, {"status": 0, "errors": ["user key is invalid", "token is invalid", ""]})
    with pytest.raises(RuntimeError, match="answered 500"):
        read_reply(500, "not json")
    with pytest.raises(RuntimeError, match="answered 200"):
        read_reply(200, {"status": 0, "errors": "x"})


def test_sound_names():
    assert sound_names({"sounds": {"siren": "Siren", "my sound": "x", "custom_1": "Mine"}}) == {"siren": "Siren", "custom_1": "Mine"}
    assert sound_names(None) == {} and sound_names({"sounds": []}) == {}


def test_settings():
    assert clean({"pushover_priority": ""})["pushover_priority"] == "0"
    assert clean({"pushover_user": KEY, "pushover_sound": "siren"}) == {"pushover_user": KEY, "pushover_sound": "siren"}
    with pytest.raises(SettingsError, match="user key"):
        clean({"pushover_user": "short"})
    s = build({"pushover_on": True, "pushover_user": KEY, "pushover_priority": "1", "phone_actions": True})
    assert s.pushover_on and s.pushover_priority == 1 and s.phone_actions
    assert build({"pushover_priority": "7"}).pushover_priority == 0 and build({}).pushover_priority == 0
