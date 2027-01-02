"""tools/push_local.py on a made-up share and a made-up Home Assistant: what is written, what is kept, and when the old version goes back."""
import asyncio
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("push_local", Path(__file__).parent.parent / "tools" / "push_local.py")
pl = sys.modules["push_local"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pl)


def files(version, **more):
    return {"manifest.json": json.dumps({"version": version}).encode(), **{k.replace("_", "/", 1) + ".py": v for k, v in more.items()}}


class FakeHa(pl.Ha):
    """Down for one look after each restart, then running whatever is in the folder; `bad` versions do not load."""
    def __init__(self, to, bad=(), deaf=False):
        super().__init__(to)
        self.bad, self.deaf, self.restarts, self.down, self.ran = bad, deaf, 0, 0, pl.version(pl.read(to.folder))

    async def look(self):
        if self.down:
            self.down -= 1
            raise OSError("down")
        return "RUNNING", "setup_error" if self.ran in self.bad else "loaded", self.ran

    async def restart(self):
        self.restarts += 1
        if not self.deaf:
            self.down, self.ran = 2, pl.version(pl.read(self.to.folder))

    async def until(self, want, pause=0):
        return await super().until(want, 0)


@pytest.fixture
def to(tmp_path, monkeypatch):
    monkeypatch.setattr(pl, "LOAD_S", 0)
    monkeypatch.setattr(pl, "DOWN_S", 0.05)
    t = pl.Target("https://ha", tmp_path / "config", "secret")
    pl.write(t.folder, files("1", core_a=b"old", core_gone=b"x"), {})
    (t.folder / "core" / "page.js.gz").write_bytes(b"made by HomePower")
    return t


def test_a_push_replaces_the_files_and_keeps_the_old(to, tmp_path, capsys):
    ha, new = FakeHa(to), files("2", core_a=b"new", sub_b=b"b")
    asyncio.run(pl.push(to, ha, new, tmp_path / "kept"))
    assert pl.read(to.folder) == new and ha.restarts == 1 and "2 is running" in capsys.readouterr().out
    assert [pl.read(p) for p in (tmp_path / "kept").iterdir()] == [files("1", core_a=b"old", core_gone=b"x")]


def test_one_that_does_not_load_is_taken_back(to, tmp_path):
    ha = FakeHa(to, bad=("2",))
    with pytest.raises(pl.Stop, match=r"2 did not work \(HomePower is setup_error, version 2\)\. 1 is running again"):
        asyncio.run(pl.push(to, ha, files("2"), tmp_path / "kept"))
    assert pl.read(to.folder) == files("1", core_a=b"old", core_gone=b"x") and ha.restarts == 2


def test_a_restart_that_is_refused_is_taken_back(to, tmp_path):
    with pytest.raises(pl.Stop, match="did not restart"):
        asyncio.run(pl.push(to, FakeHa(to, deaf=True), files("2"), tmp_path / "kept"))
    assert pl.version(pl.read(to.folder)) == "1"


def test_a_home_assistant_that_stays_away_is_left_for_a_person(to, tmp_path, monkeypatch):
    monkeypatch.setattr(pl, "UP_S", 0)
    ha = FakeHa(to)
    with pytest.raises(pl.Stop, match="has not come back.*--restore"):
        asyncio.run(pl.push(to, ha, files("2"), tmp_path / "kept"))
    assert ha.restarts == 1


def test_a_copy_that_fails_half_way_is_undone(to, tmp_path, monkeypatch):
    real, once = pl.write, []

    def broken(folder, new, old):
        if folder == to.folder and not once:
            once.append((folder / "core" / "a.py").write_bytes(b"half"))
            raise OSError("share gone")
        real(folder, new, old)
    monkeypatch.setattr(pl, "write", broken)
    ha = FakeHa(to)
    with pytest.raises(pl.Stop, match="old files are back"):
        asyncio.run(pl.push(to, ha, files("2"), tmp_path / "kept"))
    assert pl.read(to.folder) == files("1", core_a=b"old", core_gone=b"x") and not ha.restarts


def test_five_are_kept(tmp_path, monkeypatch):
    for n in range(7):
        monkeypatch.setattr(pl.time, "strftime", lambda _, n=n: f"2027010{n}-000000")
        pl.keep(files(str(n), core_a=b"x"), tmp_path)
    assert [p.name[:8] for p in sorted(tmp_path.iterdir())] == [f"2027010{n}" for n in range(2, 7)]


def test_the_last_commit_or_the_files_as_they_are(tmp_path):
    here = tmp_path / pl.HERE
    here.mkdir(parents=True)
    (here / "manifest.json").write_text('{"version": "1.2.3"}')
    (here / "a.py").write_text("committed = 1")
    run = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false", *a], cwd=tmp_path, check=True, capture_output=True)  # noqa: E731
    run("init"), run("add", "."), run("commit", "-m", "x")
    (here / "a.py").write_text("changed = 1")
    (here / "new.py").write_text("new = 1")
    got, version = pl.build(False, tmp_path)
    assert got["a.py"] == b"committed = 1" and "new.py" not in got and version.startswith("1.2.3-local.g") and pl.version(got) == version
    got, version = pl.build(True, tmp_path)
    assert got["a.py"] == b"changed = 1" and "new.py" in got and version.rpartition(".")[2].startswith("d")


def test_what_is_not_python_is_not_sent():
    with pytest.raises(pl.Stop, match=r"bad\.py line 1"):
        pl.check({"bad.py": b"def ("})


def test_where_it_goes(tmp_path):
    (tmp_path / "token").write_text(" abc\n")
    where = tmp_path / "push.json"

    def said(**kw):
        where.write_text(json.dumps({"url": "https://ha:8123/", "share": "//ha/config", "token_file": str(tmp_path / "token"), **kw}))
        return pl.target(where)
    assert (said().url, said().token) == ("https://ha:8123", "abc")
    with pytest.raises(pl.Stop, match="https"):
        said(url="http://ha:8123")
    with pytest.raises(pl.Stop, match="missing something"):
        pl.target(tmp_path / "none.json")


def test_what_does_not_load_is_not_sent():
    pl.check({"__init__.py": b"", "core/__init__.py": b"", "core/a.py": b"from . import b\n", "core/b.py": b""})
    with pytest.raises(pl.Stop, match=r"(?s)does not load.*nothere"):
        pl.check({"__init__.py": b"", "core/__init__.py": b"", "core/a.py": b"from .nothere import x\n"})
