"""Run the checks CI runs, against both ends of the supported Home Assistant range, with one command.

    python tools/test_ha.py                 # set up (first time) and run everything on the oldest and the newest release
    python tools/test_ha.py --only newest   # one end only (oldest | newest)
    python tools/test_ha.py --fast          # the real-Home-Assistant checks only (no pytest, no mypy)
    python tools/test_ha.py --upgrade       # bring the "newest" environment up to the current Home Assistant release first

Needs uv (https://docs.astral.sh/uv/), which fetches the right Python for each by itself. The environments go in
.ha-venvs/ (git ignores it) and are reused; the versions are the ones .github/workflows/tests.yml uses, read from it so
the two cannot drift apart. Exits non-zero if anything failed, with a summary of what did.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENVS = ROOT / ".ha-venvs"
WORKFLOW = ROOT / ".github" / "workflows" / "tests.yml"


def ends() -> dict[str, tuple[str, str]]:
    """{"oldest": (python, homeassistant requirement), "newest": (...)} from the CI matrix, and mypy's pin."""
    text = WORKFLOW.read_text(encoding="utf8")
    out = {}
    for name, key in (("oldest supported", "oldest"), ("newest", "newest")):
        m = re.search(rf'- name: {re.escape(name)}\s+python-version: "([^"]+)"\s+homeassistant: "([^"]+)"', text)
        if not m:
            sys.exit(f"could not find the '{name}' entry in {WORKFLOW}")
        out[key] = (m.group(1), m.group(2))
    return out


def mypy_pin() -> str:
    m = re.search(r'"(mypy==[^"]+)"', WORKFLOW.read_text(encoding="utf8"))
    return m.group(1) if m else "mypy"


def py(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(cmd: list[str], **kw: object) -> int:
    print("$", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.call([str(c) for c in cmd], cwd=ROOT, **kw)  # type: ignore[arg-type]


def setup(name: str, python: str, ha: str, upgrade: bool, with_mypy: bool) -> Path:
    venv = VENVS / name
    if not py(venv).exists():
        if run(["uv", "venv", "--python", python, venv]) != 0:
            sys.exit(f"could not make the {name} environment (is uv installed?)")
        upgrade = True
    if upgrade:
        pkgs = [ha, "pytest", "aiomqtt"] + ([mypy_pin()] if with_mypy else [])
        if run(["uv", "pip", "install", "--python", py(venv), "--upgrade", *pkgs]) != 0:
            sys.exit(f"could not install Home Assistant in the {name} environment")
        # Forecast.Solar's library at the version that release's own manifest asks for (e2e_solar_forecast.py loads it)
        req = subprocess.check_output([str(py(venv)), "-c",
            ("import importlib.util, json, os; d = os.path.dirname(importlib.util.find_spec('homeassistant').origin); "
             "print(' '.join(json.load(open(os.path.join(d, 'components', 'forecast_solar', 'manifest.json')))['requirements']))")],
            text=True).split()
        if req and run(["uv", "pip", "install", "--python", py(venv), *req]) != 0:
            sys.exit(f"could not install {req} in the {name} environment")
    if with_mypy and subprocess.call([str(py(venv)), "-c", "import mypy"], stderr=subprocess.DEVNULL) != 0:
        # set up earlier with --fast, which leaves mypy out
        if run(["uv", "pip", "install", "--python", py(venv), mypy_pin()]) != 0:
            sys.exit(f"could not install {mypy_pin()} in the {name} environment")
    return venv


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", choices=("oldest", "newest"))
    ap.add_argument("--fast", action="store_true", help="the real-Home-Assistant checks only")
    ap.add_argument("--upgrade", action="store_true", help="reinstall, picking up the current Home Assistant release for 'newest'")
    args = ap.parse_args()
    if shutil.which("uv") is None:
        print("uv is needed: https://docs.astral.sh/uv/getting-started/installation/")
        return 2
    results: list[tuple[str, bool, float]] = []
    for name, (python, ha) in ends().items():
        if args.only and name != args.only:
            continue
        typed = name == "oldest" and not args.fast          # CI type-checks against the oldest release
        venv = setup(name, python, ha, args.upgrade, typed)
        subprocess.call([str(py(venv)), "-c", "import homeassistant.const as c; print('Home Assistant', c.__version__)"])
        steps = [("real Home Assistant checks", [py(venv), "tests/ha_harness/run_all.py"])]
        if not args.fast:
            steps.append(("pytest", [py(venv), "-m", "pytest", "-q", "-p", "no:cacheprovider"]))
        if typed:
            steps.append(("mypy", [py(venv), "-m", "mypy"]))
        for what, cmd in steps:
            t = time.monotonic()
            ok = run(cmd) == 0
            results.append((f"{name}: {what}", ok, time.monotonic() - t))
    print("\n" + "\n".join(f"{'ok  ' if ok else 'FAIL'} {what} ({secs:.0f} s)" for what, ok, secs in results))
    return 0 if results and all(ok for _w, ok, _s in results) else 1


if __name__ == "__main__":
    sys.exit(main())
