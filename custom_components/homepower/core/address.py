"""A device's address as people type or paste it (#1014): http://192.168.1.5/, [fe80::1], 192.168.1.5:8080."""
from __future__ import annotations

import re
from typing import Any

PORT_APART = "is given with a port: type the address alone (a port goes in its own field, where there is one)"


# what is copied along unseen from a web page, a chat or an e-mail: soft hyphen, zero-width space, direction marks, word joiner, BOM.
# (Not the two joiners, U+200C and U+200D: names in some alphabets, and emoji, are written with them.)
_UNSEEN = re.compile("[\u00ad\u200b\u200e\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]")


def without_unseen(value: Any) -> Any:
    """Text, or anything holding some, without the characters nobody can see (#1123)."""
    if isinstance(value, str):
        return _UNSEEN.sub("", value)
    if isinstance(value, dict):
        return {k: without_unseen(v) for k, v in value.items()}
    if isinstance(value, list):
        return [without_unseen(v) for v in value]
    return value


def tidy(text: str) -> str:
    """The bare address: without the http://, the / at the end and the brackets a browser shows it with."""
    text = without_unseen(text)
    host = re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://", "", text.strip()).removesuffix("/")
    return host[1:-1] if host.startswith("[") and host.endswith("]") else host


def with_port(host: str) -> bool:
    """host:502 or [fe80::1]:502. (More than one colon and no brackets: an IPv6 address.)"""
    return re.fullmatch(r"(\[.*\]|[^:]*):\d*", host) is not None


def impossible(host: str) -> bool:
    """No address or host name, in any alphabet, has these in it."""
    return re.search(r"[\s/\\?#@,;]", host) is not None or bad_dots(host)


def bad_dots(host: str) -> bool:
    """Two dots together, one in front, or a part between them longer than 63 (a slip: 192.168.1..5). Looking such a name up fails
    in words nobody can read (#1249)."""
    return any(not 0 < len(part) <= 63 for part in host.removesuffix(".").split("."))
