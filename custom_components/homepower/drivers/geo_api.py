"""geo's cloud API (core/geo.py has what it answers): the app's login for a token, sent as Bearer; logged in again when
a call is refused with it."""
from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

from ..core import geo

URL = "https://api.geotogether.com/"
TIMEOUT_S = 30


class GeoClient:
    def __init__(self, session: aiohttp.ClientSession, username: str, password: str) -> None:
        self.session, self.username, self.password = session, username, password
        self._token: str | None = None

    async def _req(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        headers = {"Authorization": f"Bearer {self._token}"} if self._token and body is None else {}
        try:
            async with self.session.request(method, URL + path, json=body, headers=headers,
                                            timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as resp:
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = None
                return resp.status, data
        except asyncio.TimeoutError as err:
            raise geo.GeoError("no answer from geo") from err
        except aiohttp.ClientError as err:
            raise geo.GeoError(f"could not reach geo: {err}") from err

    async def login(self) -> None:
        status, data = await self._req("POST", "usersservice/v2/login", {"identity": self.username, "password": self.password})
        if status not in (200, 400, 401, 403):
            raise geo.GeoError(f"geo answered {status}")      # (a rate limit or an outage: tried again, not a refused login)
        self._token = geo.token(data if status == 200 else None)

    async def get(self, path: str) -> Any:
        """A call's answer, logged in first (and again, once, when refused with the token)."""
        if self._token is None:
            await self.login()
        status, data = await self._req("GET", path)
        if status in (401, 403):
            await self.login()
            status, data = await self._req("GET", path)
        if status in (401, 403):
            raise geo.GeoAuthError("geo refused the login")
        if status >= 400:
            raise geo.GeoError(f"geo answered {status}")
        return data

    async def systems(self) -> Any:
        return await self.get("api/userapi/v2/user/detail-systems?systemDetails=true")

    async def live(self, system_id: str) -> Any:
        return await self.get(f"api/userapi/system/smets2-live-data/{system_id}")

    async def periodic(self, system_id: str) -> Any:
        return await self.get(f"api/userapi/system/smets2-periodic-data/{system_id}")
