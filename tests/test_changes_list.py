"""tools/changes.py: the Help tab's list of changes since the last main release (#808)."""
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import changes  # noqa: E402


def test_the_newest_release_that_is_no_beta():
    assert changes.last_release(["v0.3.9", "v0.3.35", "v0.3.36-beta.480", "v0.4", "notes"]) == "v0.4"
    assert changes.last_release(["v0.3.9", "v0.3.35"]) == "v0.3.35"
    with pytest.raises(SystemExit):
        changes.last_release(["v0.3.36-beta.1"])


def test_only_issues_named_in_the_commits_are_listed_newest_first():
    wanted = changes.named(["Fix a thing (#12)", "Two (#7, #9)", "No issue"])
    assert wanted == {7, 9, 12}
    issues = [{"number": 7, "title": "A  bug\n", "labels": [{"name": "bug"}]}, {"number": 8, "title": "not this", "labels": []},
              {"number": 12, "title": 'New "x" </script>', "labels": [{"name": "enhancement"}]}]
    items = changes.rows(issues, wanted)
    assert items == [[12, 'New "x" </script>', "new"], [7, "A bug", "fixed"]]
    out = changes.text("v0.3.35", items)
    assert 'since: "0.3.35"' in out and [json.loads(x) for x in re.findall(r"^  (\[.*\]),$", out, re.M)] == items


def test_release_notes_say_what_is_new_in_the_beta_and_since_the_last_release():
    items = [[12, "New <ip> *x* @someone", "new"], [7, "A bug", "fixed"], [5, "Old bug", "fixed"]]
    out = changes.notes("v0.3.35", items, {7, 99}, "## Before you update\n\nRead this.\n")
    first, rest = out.split("## Changes since v0.3.35")
    assert first == "## Before you update\n\nRead this.\n\n## New in this pre-release\n\n### Fixed\n\n- A bug (#7)\n\n"
    assert rest == ("\n\n### New and improved\n\n- New \\<ip\\> \\*x\\* @\u200bsomeone (#12)\n\n### Fixed\n\n- A bug (#7)\n- Old bug (#5)\n\n")
    assert "pre-release" not in changes.notes("v0.3.35", items) and changes.notes("v0.3.35", []) == ""


def test_the_list_in_the_repository_is_one_the_panel_can_read():
    src = (changes.OUT).read_text(encoding="utf-8")
    items = [json.loads(x) for x in re.findall(r"^  (\[.*\]),$", src, re.M)]
    assert re.search(r'^export default \{ since: "\d+(\.\d+)+", items: \[$', src, re.M) and src.endswith("] };\n")
    assert all(isinstance(n, int) and t.strip() and k in ("new", "fixed") for n, t, k in items)
    assert [i[0] for i in items] == sorted({i[0] for i in items}, reverse=True)
