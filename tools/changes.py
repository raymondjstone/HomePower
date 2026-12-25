"""Writes the list of changes since the last main release that the panel's Help tab shows (frontend/changes.js), and the
release notes on GitHub.

    python tools/changes.py                                    rewrite the Help tab's file
    python tools/changes.py --notes OUT.md [--head FILE] [--pre]   and write the release notes to OUT.md: FILE first (what
                                                               users must know), for a pre-release what is new in it, then
                                                               everything since the last main release

The issues are those named (#123) in the subjects of the commits since the newest release tag that is not a beta; their
titles and labels are read from GitHub with `gh`. The release workflow runs it for every build, so what is shipped is
never behind; run it before a push too, for the copy in the repository. When a new main release is tagged the list starts
again from it by itself."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "custom_components" / "homepower" / "frontend" / "changes.js"
REPO = "raymondjstone/HomePower"


def last_release(tags: Iterable[str]) -> str:
    """The newest main release's tag (v0.3.35), betas left out."""
    done = [t for t in tags if re.fullmatch(r"v\d+(\.\d+)*", t)]
    if not done:
        raise SystemExit("no release tag here: fetch the tags first (git fetch --tags)")
    return max(done, key=lambda t: [int(x) for x in t[1:].split(".")])


def named(subjects: Iterable[str]) -> set[int]:
    return {int(n) for s in subjects for n in re.findall(r"#(\d+)", s)}


def rows(issues: Iterable[dict[str, Any]], wanted: set[int]) -> list[list[Any]]:
    """[number, title, "new" or "fixed"], the newest first."""
    out = [[i["number"], " ".join(i["title"].split()), "new" if any(x["name"] == "enhancement" for x in i["labels"]) else "fixed"]
           for i in issues if i["number"] in wanted]
    return sorted(out, key=lambda r: -r[0])


def text(tag: str, items: list[list[Any]]) -> str:
    body = "".join(f"  {json.dumps(r, ensure_ascii=False)},\n" for r in items)
    return ("// The changes since the last main release, for the Help tab. Written by tools/changes.py: do not edit by hand.\n"
            f"export default {{ since: {json.dumps(tag[1:])}, items: [\n{body}] }};\n")


def _md(title: str) -> str:
    """A title as plain text in GitHub's markdown: no tags, no formatting, and no one is notified by an @name in it."""
    return re.sub(r"([\\`*_\[\]<>#|~])", r"\\\1", title.replace("&", "&amp;")).replace("@", "@\u200b")


def _lists(items: list[list[Any]], level: str) -> str:
    out = ""
    for kind, head in (("new", "New and improved"), ("fixed", "Fixed")):
        if part := [r for r in items if r[2] == kind]:
            out += f"{level} {head}\n\n" + "".join(f"- {_md(t)} (#{n})\n" for n, t, _ in part) + "\n"
    return out


def notes(tag: str, items: list[list[Any]], latest: set[int] | None = None, head: str = "") -> str:
    """The release notes. `latest`: for a pre-release, the issues named since the one before it."""
    out = f"{head.strip()}\n\n" if head.strip() else ""
    if new := [r for r in items if r[0] in (latest or ())]:
        out += "## New in this pre-release\n\n" + _lists(new, "###")
    if items:
        out += f"## Changes since {tag}\n\n" + _lists(items, "###")
    return out


def _run(*cmd: str) -> str:
    return subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True, text=True, encoding="utf-8").stdout


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--notes", type=Path)
    ap.add_argument("--head", type=Path)
    ap.add_argument("--pre", action="store_true")
    args = ap.parse_args()
    tag = last_release(_run("git", "tag", "-l", "v*").split())
    wanted = named(_run("git", "log", f"{tag}..HEAD", "--format=%s").splitlines())
    issues = json.loads(_run("gh", "issue", "list", "-R", REPO, "--state", "all", "--limit", "3000", "--json", "number,title,labels"))
    items = rows(issues, wanted)
    OUT.write_text(text(tag, items), encoding="utf-8", newline="\n")
    if args.notes:
        before = _run("git", "describe", "--tags", "--abbrev=0", "--match", "v*", "HEAD").strip() if args.pre else ""
        latest = named(_run("git", "log", f"{before}..HEAD", "--format=%s").splitlines()) if before else set()
        head = args.head.read_text(encoding="utf-8") if args.head and args.head.is_file() else ""
        args.notes.write_text(notes(tag, items, latest, head), encoding="utf-8", newline="\n")
    print(f"{len(items)} changes since {tag}")


if __name__ == "__main__":
    sys.exit(main())
