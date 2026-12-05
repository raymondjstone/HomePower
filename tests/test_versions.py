"""Which HomePower release is newer than the installed one, betas offered or not (#281)."""
import pytest

from core.settings import SettingsError, build, clean
from core.versions import newest, parse


def rel(tag, pre=None, draft=False):
    return {"tag_name": tag, "prerelease": "beta" in tag if pre is None else pre, "draft": draft, "html_url": f"https://x/{tag}"}


LIST = [rel("v0.3.21-beta.206"), rel("v0.3.21-beta.205"), rel("v0.3.20"), rel("v0.3.20-beta.190"), rel("v0.3.19"), rel("v0.4.0", draft=True),
        rel("nightly"), "junk"]


def test_parse():
    assert parse("v0.3.21") == (0, 3, 21, 1, 0) and parse("0.3.21-beta.7") == (0, 3, 21, 0, 7)
    assert parse("v0.3.21") > parse("v0.3.21-beta.206") > parse("v0.3.21-beta.9") > parse("v0.3.20")
    assert parse("nightly") is None and parse(None) is None and parse("v1.2") is None


def test_newest_with_and_without_betas():
    assert newest(LIST, "v0.3.21-beta.203", True) == {"version": "v0.3.21-beta.206", "url": "https://x/v0.3.21-beta.206", "beta": True}
    assert newest(LIST, "v0.3.21-beta.203", False) is None            # on a beta, betas off: waits for v0.3.21 (never goes back)
    assert newest(LIST, "v0.3.19", False)["version"] == "v0.3.20"
    assert newest(LIST, "v0.3.21-beta.206", True) is None             # up to date
    assert newest(LIST + [rel("v0.3.21")], "v0.3.21-beta.206", False)["version"] == "v0.3.21"
    assert newest(LIST, "unknown", False)["version"] == "v0.3.20"     # installed version not known: the newest is offered
    assert newest("x", "v0.3.19", True) is None and newest([], "v0.3.19", True) is None


def test_manifest_form():
    assert parse("0.3.21b207") == parse("v0.3.21-beta.207") == (0, 3, 21, 0, 207)    # the manifest's form (#283)
    assert newest([{"tag_name": "v0.3.21-beta.207"}], "v0.3.21b207", True) is None   # the installed beta is not an update
    assert parse("v0.3.21-beta.") is None and parse("v0.3.21b") is None


def test_check_interval_setting():
    assert build({}).update_check_min == 15 and build({"update_check_min": 1}).update_check_min == 1     # (#284)
    assert clean({"update_check_min": ""})["update_check_min"] == 15 and clean({"update_check_min": "60"})["update_check_min"] == 60
    for bad in (0, 1441):
        with pytest.raises(SettingsError):
            clean({"update_check_min": bad})
