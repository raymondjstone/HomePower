"""Alerts straight to Pushover (Settings > Alerts, #294): what is sent and how its reply is read. HA-free; the coordinator
does the sending (coord_alerts.py).

Pushover's message API: https://pushover.net/api. The application token and user key are secrets: they are kept in the
settings like the EcoFlow keys (blanked in a backup unless secrets are asked for, redacted in diagnostics, shown in the
panel only as MASK)."""
from __future__ import annotations

import re
from typing import Any

URL = "https://api.pushover.net/1/messages.json"
SOUNDS_URL = "https://api.pushover.net/1/sounds.json"
MASK = "********"           # what the panel is shown for a saved secret; sent back unchanged, the saved one is kept
# Pushover's own sounds (https://pushover.net/api#sounds); "" = the user's default in the Pushover app
SOUNDS = ("", "pushover", "bike", "bugle", "cashregister", "classical", "cosmic", "falling", "gamelan", "incoming", "intermission",
          "magic", "mechanical", "pianobar", "siren", "spacealarm", "tugboat", "alien", "climb", "persistent", "echo", "updown",
          "vibrate", "none")
PRIORITIES = ("-1", "0", "1")     # quiet, normal, high (2, an emergency that must be acknowledged, is not offered)
_KEY = re.compile(r"^[A-Za-z0-9]{30}$")
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,25}$")


def check(user: str, token: str, device: str, sound: str, priority: str) -> None:
    """ValueError in plain words for a setting Pushover would refuse (keys are 30 letters and digits)."""
    if user and user != MASK and not _KEY.match(user):
        raise ValueError("the Pushover user key is 30 letters and digits (from pushover.net, top of the page once signed in)")
    if token and token != MASK and not _KEY.match(token):
        raise ValueError("the Pushover API token is 30 letters and digits (from the application you create at pushover.net)")
    for d in (x.strip() for x in device.split(",") if x.strip()):
        if not _NAME.match(d):
            raise ValueError(f"'{d[:30]}' is not a Pushover device name (letters, digits, - and _, up to 25)")
    if sound and not _NAME.match(sound):
        raise ValueError("the Pushover sound must be a sound's name")
    if priority not in ("", *PRIORITIES):
        raise ValueError("the Pushover priority must be -1, 0 or 1")


def payload(user: str, token: str, message: str, title: str = "HomePower", device: str = "", sound: str = "",
            priority: int = 0) -> dict[str, str]:
    """The form Pushover's message API takes (a message is cut to its 1024-character limit)."""
    out = {"token": token, "user": user, "title": title[:250], "message": (message or "-")[:1024], "priority": str(priority)}
    if device.strip():
        out["device"] = ",".join(x.strip() for x in device.split(",") if x.strip())
    if sound:
        out["sound"] = sound
    return out


def read_reply(status: int, body: Any) -> None:
    """Raise RuntimeError with Pushover's own words when it did not accept the message."""
    b = body if isinstance(body, dict) else {}
    if status == 200 and b.get("status") == 1:
        return
    errors = [str(e)[:200] for e in b.get("errors") or [] if e] if isinstance(b.get("errors"), list) else []
    raise RuntimeError("; ".join(errors) or f"Pushover answered {status}")


def sound_names(body: Any) -> dict[str, str]:
    """{name: description} from Pushover's sounds call (the account's own sounds included); {} when it cannot be read."""
    snd = body.get("sounds") if isinstance(body, dict) else None
    return {str(k): str(v) for k, v in snd.items() if _NAME.match(str(k))} if isinstance(snd, dict) else {}
