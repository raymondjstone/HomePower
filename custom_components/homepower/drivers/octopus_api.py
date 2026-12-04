"""Octopus Energy's Kraken GraphQL API, for an Octopus Home Mini's readings (core/octopus.py has the queries).

A token is got with the account's API key (obtainKrakenToken) and sent as the Authorization header; a new one is got
shortly before it expires, and once again if a query is refused with it (it may have been revoked)."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any

import aiohttp

from ..core import octopus as octo

URL = "https://api.octopus.energy/v1/graphql/"
TIMEOUT_S = 20


class OctopusClient:
    def __init__(self, session: aiohttp.ClientSession, api_key: str) -> None:
        self.session, self.api_key = session, api_key
        self._token: str | None = None
        self._expires = 0.0                  # Unix time

    async def _post(self, query: str, variables: dict[str, Any], auth: bool) -> Any:
        headers = {"Authorization": self._token} if auth and self._token else {}
        try:
            async with self.session.post(URL, json={"query": query, "variables": variables}, headers=headers,
                                         timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as resp:
                if resp.status == 429:
                    raise octo.OctoError("Octopus asked HomePower to slow down (too many requests)")
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = None
                if resp.status in (401, 403) and not (isinstance(data, dict) and data.get("errors")):
                    raise octo.OctoAuthError("Octopus refused the API key")
                if resp.status >= 500:
                    raise octo.OctoError(f"Octopus answered {resp.status}")
                return octo.check(data)
        except asyncio.TimeoutError as err:
            raise octo.OctoError("no answer from Octopus") from err
        except aiohttp.ClientError as err:
            raise octo.OctoError(f"could not reach Octopus: {err}") from err

    async def _login(self) -> None:
        self._token = octo.token({"data": await self._post(octo.TOKEN_MUTATION, {"key": self.api_key}, False)})
        self._expires = octo.jwt_expiry(self._token) or time.time() + 3600

    async def query(self, query: str, variables: dict[str, Any]) -> Any:
        """A query's data, with a token got (or renewed) first; a refusal with the token gets a new one, once."""
        if self._token is None or time.time() > self._expires - octo.TOKEN_SPARE_S:
            await self._login()
        try:
            return await self._post(query, variables, True)
        except octo.OctoAuthError:
            await self._login()
            return await self._post(query, variables, True)

    async def account(self, number: str) -> Any:
        return {"data": await self.query(octo.ACCOUNT_QUERY, {"n": number})}

    async def telemetry(self, device_id: str, start: datetime, end: datetime) -> Any:
        return {"data": await self.query(octo.TELEMETRY_QUERY, {"d": device_id, "s": start.isoformat(), "e": end.isoformat()})}
