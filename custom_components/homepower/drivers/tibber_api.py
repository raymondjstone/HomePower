"""A Tibber Pulse bridge's local web server (core/tibber.py has what it answers): HTTP basic auth "admin" with the
password printed on the bridge."""
from __future__ import annotations

import asyncio
import base64
from typing import Any

import aiohttp

from ..core import tibber as tb

TIMEOUT_S = 8


class TibberAuthError(tb.TibberError):
    """The bridge refused the password."""


class TibberBridgeClient:
    def __init__(self, session: aiohttp.ClientSession, host: str, password: str, node: int = 1) -> None:
        self.session, self.host, self.password, self.node = session, host, password, node
        self.new_urls: bool | None = None          # (found from the firmware on the first read)

    def _url(self, path: str) -> str:
        host = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
        return f"http://{host}{path}"

    async def _get(self, path: str, raw: bool) -> Any:
        try:
            auth = "Basic " + base64.b64encode(f"admin:{self.password}".encode()).decode()
            async with self.session.get(self._url(path), headers={"Authorization": auth},
                                        timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as resp:
                if resp.status == 401:
                    raise TibberAuthError("the bridge refused the password (the one printed on the bridge, like AD56-54BA)")
                if resp.status == 404:
                    raise tb.TibberError("the bridge's web server is not switched on (see the README: webserver_force_enable)")
                if resp.status >= 400:
                    raise tb.TibberError(f"the bridge answered {resp.status}")
                if raw:
                    return await resp.read()
                try:
                    return await resp.json(content_type=None)
                except ValueError:
                    return None
        except asyncio.TimeoutError as err:
            raise tb.TibberError(f"no answer from {self.host}") from err
        except aiohttp.ClientError as err:
            raise tb.TibberError(f"could not reach {self.host}: {err}") from err

    async def frame(self) -> bytes:
        """The newest SML frame the Pulse sent (its node's data)."""
        if self.new_urls is None:
            fw = tb.firmware(await self._get("/test.json", False))
            self.new_urls = fw is not None and fw >= tb.NEW_URLS_FROM
        page = "node_data.json" if self.new_urls else "data.json"
        try:
            data: bytes = await self._get(f"/{page}?node_id={self.node}", True)
        except TibberAuthError:
            raise
        except tb.TibberError:
            self.new_urls = None                 # (its firmware may have been updated: learnt again on the next read)
            raise
        return data
