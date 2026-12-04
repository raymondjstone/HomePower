"""n3rgy's consumer API (core/n3rgy.py has what it answers): the IHD's MAC as the Authorization header."""
from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

import aiohttp

from ..core import n3rgy as n3

URL = "https://consumer-api.data.n3rgy.com"
TIMEOUT_S = 30


class N3rgyClient:
    def __init__(self, session: aiohttp.ClientSession, mac: str) -> None:
        self.session, self.mac = session, mac

    async def consumption(self, fuel: str, start: date, end: date) -> Any:
        """A fuel's half hours from start to end (dates); None when the home has no such meter (404)."""
        params = {"start": start.strftime("%Y%m%d"), "end": end.strftime("%Y%m%d"), "output": "json"}
        try:
            async with self.session.get(f"{URL}/{fuel}/consumption/1", params=params, headers={"Authorization": self.mac},
                                        timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as resp:
                if resp.status in (401, 403):
                    raise n3.N3AuthError("n3rgy refused the display's MAC address: sign the home up on n3rgy's consumer "
                                         "site with it first (data.n3rgy.com)")
                if resp.status == 404:
                    return None
                if resp.status == 429:
                    raise n3.N3Error("n3rgy asked HomePower to slow down (too many requests)")
                if resp.status >= 400:
                    raise n3.N3Error(f"n3rgy answered {resp.status}")
                try:
                    return await resp.json(content_type=None)
                except ValueError as err:
                    raise n3.N3Error("n3rgy's answer is not one") from err
        except asyncio.TimeoutError as err:
            raise n3.N3Error("no answer from n3rgy") from err
        except aiohttp.ClientError as err:
            raise n3.N3Error(f"could not reach n3rgy: {err}") from err
