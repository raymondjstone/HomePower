"""Put the integration on your own Home Assistant without waiting for CI and a beta: copied over its Samba share, then restarted.

    python tools/push_local.py              the last commit
    python tools/push_local.py --dirty      the files as they are, uncommitted changes included
    python tools/push_local.py --check      look only: can the share and Home Assistant be reached, and what would change
    python tools/push_local.py --restore    the version that was there before the last push

Where it goes is kept out of the repository, in ~/.homepower-push.json:

    {"url": "https://ha.example.com:8123", "share": "\\\\\\\\192.168.1.10\\\\config", "token_file": "~/.homepower-ha-token"}

(token_file holds a long-lived access token of an administrator; Windows keeps the share's login: cmdkey /add:<address> /user:<name> /pass).

What is there is copied to ~/.homepower-push/ first (the last five are kept). When HomePower does not load after the restart, that copy
is put back and Home Assistant is restarted once more. Marketplace goes on showing the version it installed itself; the next beta it
installs replaces this one. Home Assistant is restarted whole: while it is down HomePower controls nothing."""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
HERE = "custom_components/homepower"
CONFIG, KEPT = Path.home() / ".homepower-push.json", Path.home() / ".homepower-push"
KEEP = 5
DOWN_S, UP_S, LOAD_S = 120, 600, 120      # a restart: to go down, to answer again, and for HomePower to load after that
type Files = dict[str, bytes]
# every module of it, in a Python of its own
LOAD = """
import importlib, pathlib, sys
sys.path.insert(0, ".")
for p in sorted(pathlib.Path("custom_components/homepower").rglob("*.py")):
    importlib.import_module(".".join(p.with_suffix("").parts).removesuffix(".__init__"))
"""


class Stop(Exception):
    """Said as it is, without a traceback."""


@dataclass
class Target:
    url: str
    share: Path
    token: str

    @property
    def folder(self) -> Path:
        return self.share / HERE


def target(path: Path = CONFIG) -> Target:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        url, share = str(raw["url"]).rstrip("/"), Path(raw["share"])
        token = Path(raw.get("token_file", "~/.homepower-ha-token")).expanduser().read_text(encoding="utf-8").strip()
    except (OSError, ValueError, KeyError, TypeError) as err:
        raise Stop(f"{path} is missing something (see the top of this script): {err!r}") from err
    if not url.startswith("https://"):
        raise Stop("the address must be https://: the access token is sent to it")
    return Target(url, share, token)


# ---------------------------------------------------------------- the files
def read(folder: Path) -> Files:
    """Every file, but for what Python and HomePower make themselves."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts and not p.name.endswith((".js.gz", ".js.gz.tmp"))}


def git(*args: str, root: Path = ROOT) -> bytes:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True).stdout


def build(dirty: bool, root: Path = ROOT) -> tuple[Files, str]:
    """The files to send and their version: the manifest's with "-local.<commit>", so that what runs says what it is."""
    commit = git("rev-parse", "--short", "HEAD", root=root).decode().strip()
    if dirty:
        names = git("ls-files", "-co", "--exclude-standard", "--", HERE, root=root).decode().splitlines()
        files = {n.removeprefix(f"{HERE}/"): (root / n).read_bytes() for n in names if (root / n).is_file()}
    else:
        with tarfile.open(fileobj=io.BytesIO(git("-c", "core.autocrlf=false", "archive", "HEAD", HERE, root=root))) as tar:
            files = {m.name.removeprefix(f"{HERE}/"): f.read() for m in tar if (f := tar.extractfile(m)) is not None}
    doc = json.loads(files["manifest.json"])
    doc["version"] = f"{doc['version']}-local.g{commit}{time.strftime('.d%H%M%S') if dirty else ''}"
    # ("g", "d": a part of digits only may not begin with 0. The time: each push of uncommitted files is told from the one before)
    files["manifest.json"] = json.dumps(doc, indent=2).encode()
    return files, doc["version"]


def check(files: Files) -> None:
    """The quick checks, on the files that are sent: every Python file reads, and every module of it loads
    (run this with a Python that has Home Assistant: .venv)."""
    for name, raw in files.items():
        if name.endswith(".py"):
            try:
                compile(raw, name, "exec")
            except SyntaxError as err:
                raise Stop(f"{name} line {err.lineno}: {err.msg}") from err
    with tempfile.TemporaryDirectory() as tmp:
        write(Path(tmp) / HERE, files, {})
        done = subprocess.run([sys.executable, "-c", LOAD], cwd=tmp, capture_output=True, text=True, errors="replace")
    if done.returncode:
        raise Stop("it does not load, so it was not sent:\n" + done.stderr[-3000:])


def changes(new: Files, old: Files) -> tuple[list[str], list[str]]:
    """(to write, to take away)"""
    return sorted(n for n, raw in new.items() if old.get(n) != raw), sorted(set(old) - set(new))


def write(folder: Path, new: Files, old: Files) -> None:
    """The folder made to hold these files. The manifest last: a copy that stopped half way still says the old version."""
    todo, gone = changes(new, old)
    for name in sorted(todo, key=lambda n: n == "manifest.json"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(new[name])
    for name in gone:
        (folder / name).unlink(missing_ok=True)


def keep(old: Files, kept: Path = KEPT) -> Path:
    """A copy on this computer of what is there now; the oldest beyond five go."""
    to = kept / time.strftime("%Y%m%d-%H%M%S")
    write(to, old, {})
    for stale in sorted(p for p in kept.iterdir() if p.is_dir())[:-KEEP]:
        for p in sorted(stale.rglob("*"), reverse=True):
            p.rmdir() if p.is_dir() else p.unlink()
        stale.rmdir()
    return to


def version(files: Files) -> str:
    return str(json.loads(files["manifest.json"])["version"])


# ---------------------------------------------------------------- Home Assistant
class Ha:
    def __init__(self, to: Target) -> None:
        self.to = to

    async def ask(self, *asks: dict[str, Any]) -> list[Any]:
        """The answers to some websocket commands; OSError while Home Assistant is not there."""
        import aiohttp

        out = []
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s, s.ws_connect(f"{self.to.url}/api/websocket", max_msg_size=0) as ws:
                await ws.receive_json()
                await ws.send_json({"type": "auth", "access_token": self.to.token})
                if (await ws.receive_json()).get("type") != "auth_ok":
                    raise Stop("Home Assistant refused the access token")
                for n, ask in enumerate(asks, 1):
                    await ws.send_json({"id": n, **ask})
                    while (got := await ws.receive_json()).get("id") != n:
                        pass
                    if not got.get("success"):
                        raise Stop(f"Home Assistant refused {ask['type']}: {(got.get('error') or {}).get('message')}")
                    out.append(got.get("result"))
        except (aiohttp.ClientError, TimeoutError, TypeError, ValueError) as err:      # (a connection closed half way is no JSON)
            raise OSError(f"no answer from Home Assistant: {err!r}") from err
        return out

    async def look(self) -> tuple[str, str, str]:
        """(Home Assistant's state, HomePower's state, the version of it that runs)"""
        config, entries, manifest = await self.ask({"type": "get_config"}, {"type": "config_entries/get", "domain": "homepower"}, {"type": "manifest/get", "integration": "homepower"})
        return config["state"], entries[0]["state"] if entries else "not set up", str(manifest.get("version"))

    async def restart(self) -> None:
        try:
            await self.ask({"type": "call_service", "domain": "homeassistant", "service": "restart"})
        except OSError:
            pass                       # (it can go down before it answers)

    async def until(self, want: str, pause: float = 2) -> str:
        """Wait for the restart and for this version to have loaded: "" when it has, else what is wrong."""
        end = time.monotonic() + DOWN_S
        while time.monotonic() < end:
            try:
                state, _, ran = await self.look()
            except OSError:
                break
            if ran == want:            # (up again between two looks)
                break
            await asyncio.sleep(pause)
        else:
            return "Home Assistant did not restart (it refuses to when its configuration is not valid)"
        end, said, late = time.monotonic() + UP_S, "Home Assistant has not come back", None
        while time.monotonic() < end:
            try:
                state, entry, ran = await self.look()
                if ran == want and entry == "loaded":
                    return ""
                said = f"HomePower is {entry}, version {ran}"
                if state == "RUNNING":
                    late = late or time.monotonic() + LOAD_S
                    if time.monotonic() > late:
                        break
            except OSError:
                pass
            await asyncio.sleep(pause)
        return said


# ---------------------------------------------------------------- doing it
async def push(to: Target, ha: Ha, new: Files, kept: Path = KEPT) -> None:
    old = read(to.folder)
    copy = keep(old, kept)
    print(f"{version(old)} copied to {copy}")
    try:
        write(to.folder, new, old)
    except OSError as err:
        write(to.folder, old, read(to.folder))
        raise Stop(f"the copy failed ({err}): the old files are back, nothing was restarted") from err
    print(f"{version(new)} copied; restarting Home Assistant")
    await ha.restart()
    if not (wrong := await ha.until(version(new))):
        print(f"{version(new)} is running")
        return
    if "has not come back" in wrong:
        raise Stop(f"{wrong}. Look at it yourself: the old files are in {copy}, and --restore puts them back")
    print(f"{wrong}: putting {version(old)} back")
    write(to.folder, old, read(to.folder))
    await ha.restart()
    again = await ha.until(version(old))
    raise Stop(f"{version(new)} did not work ({wrong}). " + (f"{version(old)} is back in its place, but: {again}" if again else f"{version(old)} is running again"))


async def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(description="Put the integration on your own Home Assistant, without CI")
    how = ap.add_mutually_exclusive_group()
    how.add_argument("--dirty", action="store_true", help="uncommitted changes included")
    how.add_argument("--restore", action="store_true", help="what was there before the last push")
    ap.add_argument("--check", action="store_true", help="change nothing")
    args = ap.parse_args(argv)
    to = target()
    ha = Ha(to)
    try:
        there = (to.folder / "manifest.json").is_file()
    except OSError as err:             # (Windows: the login is not right)
        raise Stop(f"{to.share} cannot be opened ({err.strerror}): save its login with cmdkey, as at the top of this script") from err
    if not there:
        raise Stop(f"HomePower is not in {to.folder}, or the share cannot be reached")
    state, entry, ran = await ha.look()
    print(f"Home Assistant is {state}, HomePower {ran} is {entry}")
    if args.restore:
        copies = sorted(p for p in KEPT.glob("*") if (p / "manifest.json").is_file())
        if not copies:
            raise Stop(f"nothing is kept in {KEPT}")
        new = read(copies[-1])
    else:
        new, _ = build(args.dirty)
        check(new)
    todo, gone = changes(new, read(to.folder))
    print(f"{version(new)}: {len(todo)} files to write, {len(gone)} to take away")
    if args.check:
        return
    if not todo and not gone:
        print("that is what is there already: nothing done")
        return
    if state != "RUNNING":
        raise Stop("Home Assistant is still starting: try again when it is up")
    await push(to, ha, new)


if __name__ == "__main__":
    try:
        asyncio.run(main(sys.argv[1:]))
    except (Stop, OSError) as err:
        sys.exit(f"push_local: {err}")
