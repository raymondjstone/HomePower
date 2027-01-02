"""Who gets which messages (#418): each kind of phone message sent to its own notify services. HA-free.

Typed in Settings one group per line, `group: target, target`, a target being a notify service (notify.mobile_app_anna)
or `pushover`. A group with no line goes where every message goes (Settings > Alerts' notify service, and Pushover when
on). Groups:
  urgent    a battery that stopped answering, failed, got stuck or raised an alarm; the grid down; a trial handing back
  headsups  battery full or low, the cheap rate soon
  reports   the daily summary, weekly digest, monthly and yearly reports, the evening preview
  tariff    another tariff would be cheaper, the cheap hours changed, the clocks about to change, the bill check
  weather   official weather warnings for the home (#1358), lightning near it (#1429), and power cuts listed for the postcode (#1439)
  other     everything else (advice: losses, always-on load, full-charge reminder, panels, firmware...)"""
from __future__ import annotations

import re

GROUPS = ("urgent", "headsups", "reports", "tariff", "weather", "other")
URGENT_KINDS = ("offline", "unusable", "error", "stuck", "nothold", "grid", "alarm", "protect", "trial", "unconfirmed")
# judged over whole days or weeks, so found the moment one ends: the phone is told in the morning, not at midnight (#899)
DAILY_KINDS = ("fullcharge", "idledrain", "base_load", "health", "trend", "capacity", "countgap")
MORNING_H = 8
_TARGET = re.compile(r"notify\.[a-z0-9_]+|pushover")
MAX_TARGETS = 10


def group_of(key: str) -> str:
    """The group of a message's key (as coord_alerts._notify is given it)."""
    head = key.split(":", 1)[0]
    if head in URGENT_KINDS:
        return "urgent"
    if key in ("event_full", "event_low", "event_cheap"):
        return "headsups"
    if key in ("event_summary", "event_digest", "event_monthly", "event_preview", "event_year"):
        return "reports"
    if key.startswith("tariff") or key in ("billcheck", "event_clocks"):
        return "tariff"
    if key.startswith(("event_weather", "event_powercut")):
        return "weather"
    return "other"


def for_the_morning(key: str) -> bool:
    """Is this message as true at breakfast as when it was found (one of DAILY_KINDS, or a tariff message)?"""
    return key.split(":", 1)[0] in DAILY_KINDS or group_of(key) == "tariff"


def parse(text: str) -> dict[str, list[str]]:
    """{group: [targets]}; ValueError naming the line that is wrong."""
    out: dict[str, list[str]] = {}
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if ":" not in line:
            raise ValueError(f"'{line[:60]}': write it as group: notify.service, ...")
        g, rest = (p.strip() for p in line.split(":", 1))
        g = g.lower()
        if g not in GROUPS:
            raise ValueError(f"'{g[:30]}' is not a group (use {', '.join(GROUPS)})")
        if g in out:
            raise ValueError(f"{g} is listed twice")
        targets = [t.strip().lower() for t in rest.split(",") if t.strip()]
        if not targets:
            raise ValueError(f"{g}: name at least one notify service (or pushover)")
        for t in targets:
            if not _TARGET.fullmatch(t):
                raise ValueError(f"{g}: '{t[:60]}' is not a notify service (they look like notify.mobile_app_phone) or pushover")
        if len(targets) > MAX_TARGETS:
            raise ValueError(f"{g}: at most {MAX_TARGETS} targets")
        out[g] = list(dict.fromkeys(targets))
    return out


def targets(routes: dict[str, list[str]], key: str, default_service: str, pushover_on: bool) -> tuple[list[str], bool]:
    """(notify services, whether Pushover too) for a message."""
    r = routes.get(group_of(key))
    if r is None:
        return ([default_service] if default_service and "." in default_service else []), pushover_on
    return [t for t in r if t != "pushover"], "pushover" in r
