"""HomePower's own releases: which is newer than the one installed, betas offered or not (HA-free, #281).

Tags are v0.3.21 (a release) and v0.3.21-beta.203 (a beta of it, before the release). A beta is only offered with
Settings > include beta versions on; a release always is. Nothing older than what is installed is ever offered (someone on
a beta with betas switched off waits for the release that follows it)."""
from __future__ import annotations

import re
from typing import Any

# v0.3.21-beta.203 as tagged; 0.3.21b203 as the manifest holds it (PEP 440, written by CI)
_TAG = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:(?:-beta\.|b)(\d+))?$")


def parse(tag: Any) -> tuple[int, int, int, int, int] | None:
    """(major, minor, patch, 1 for a release / 0 for a beta, beta number); None for any other tag."""
    m = _TAG.match(str(tag or "").strip())
    if m is None:
        return None
    beta = m.group(4)
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), 0 if beta is not None else 1, int(beta or 0)


def newest(releases: list[Any], installed: str, betas: bool) -> dict[str, Any] | None:
    """The newest release (from GitHub's list) newer than `installed`, as {version, url, beta}; None when up to date."""
    have = parse(installed)
    best: tuple[tuple[int, int, int, int, int], dict[str, Any]] | None = None
    for r in releases if isinstance(releases, list) else []:
        if not isinstance(r, dict) or r.get("draft"):
            continue
        v = parse(r.get("tag_name"))
        if v is None or (v[3] == 0 and not betas):
            continue
        if (have is None or v > have) and (best is None or v > best[0]):
            best = v, {"version": str(r["tag_name"]), "url": str(r.get("html_url") or ""), "beta": v[3] == 0}
    return None if best is None else best[1]
