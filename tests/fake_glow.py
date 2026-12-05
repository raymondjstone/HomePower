"""A fake Hildebrand Glowmarkt API on localhost (aiohttp), for the Glow client (drivers/glow_api.py) and the IHD tab's account
(ihd_glow.py). One home with an electricity meter (usage, cost, export) and a gas meter (usage, cost), two meter points,
a Glow display and the meters' devices. Failures are set per path: `status[path] = 500`, `junk.add(path)` (not JSON),
`hang.add(path)` (never answers). Point the client at it with glow_api.BASE_URL = fake.url."""
from __future__ import annotations

import asyncio
import time
from typing import Any

from aiohttp import web

E, EC, EX, G, GC = "e-use", "e-cost", "e-exp", "g-use", "g-cost"


class FakeGlow:
    def __init__(self) -> None:
        self.username, self.password = "me@example.com", "secret"
        self.tokens: set[str] = set()
        self.n = 0
        self.calls: list[tuple[str, str]] = []
        self.status: dict[str, int] = {}
        self.junk: set[str] = set()
        self.hang: set[str] = set()
        self.exp: Any = None                   # the token's "exp" (None: a week from now)
        self.refresh_ok = True
        self.revoke_next = False               # the next authenticated call answers 401 once
        self.power: Any = [[int(time.time()), 951]]
        self.power_units: Any = "W"
        self.register: Any = [[int(time.time()), 6613405]]
        self.register_units: Any = "Wh"
        self.readings: dict[str, Any] = {E: [[0, 7.5], [1, 0.25]], EC: [[0, 312.0]], EX: [[0, 1.2]], G: [[0, 20.0]], GC: [[0, 150.0]]}
        self.last_seen: Any = int(time.time()) - 30
        self.homes: Any = [{"veId": "ve1", "name": None}]
        self.resources: Any = {"ve1": [
            {"resourceId": E, "classifier": "electricity.consumption", "name": "electricity", "baseUnit": "kWh", "active": True},
            {"resourceId": EC, "classifier": "electricity.consumption.cost", "name": "electricity cost", "baseUnit": "pence"},
            {"resourceId": EX, "classifier": "electricity.export", "name": "export", "baseUnit": "kWh"},
            {"resourceId": G, "classifier": "gas.consumption", "name": "gas", "baseUnit": "kWh", "active": False},
            {"resourceId": GC, "classifier": "gas.consumption.cost", "name": "gas cost", "baseUnit": "pence"},
            {"noid": 1}, "junk"]}
        self.points: Any = [{"mpxn": "1100", "mpxnKey": "MPAN", "isVerified": True, "isValidUntil": "2027-01-01T00:00:00Z"},
                            {"mpxn": "2200", "mpxnKey": "MPRN", "isVerified": False, "isValidUntil": None}, {"nompxn": 1}]
        self.tariff: Any = {"data": [{"currentRates": {"rate": 24.5, "standingCharge": 60.1}}]}
        self.tariff_list: Any = {"data": [{"displayName": "Fixed", "effectiveDate": "2026-01-01 00:00:00", "currentRates": {"rate": 24.5, "standingCharge": 60.1}},
                                          {"name": "Old", "from": "2025-01-01 00:00:00", "plan": [{"planDetail": [{"rate": "20.0"}, {"standing": 55}, "x"]}]},
                                          {"displayName": "Bad date", "effectiveDate": "soon"}, "junk"]}
        self.runner: web.AppRunner | None = None
        self.url = ""

    async def start(self) -> "FakeGlow":
        app = web.Application()
        app.router.add_route("*", "/api/v0-1/{tail:.*}", self.handle)
        self.runner = web.AppRunner(app, shutdown_timeout=0.2)     # (a call left hanging must not hold up the end)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]      # type: ignore[union-attr]
        self.url = f"http://127.0.0.1:{port}/api/v0-1/"
        return self

    async def stop(self) -> None:
        if self.runner is not None:
            await self.runner.cleanup()

    def count(self, path: str) -> int:
        return sum(1 for _, p in self.calls if p == path)

    async def handle(self, req: web.Request) -> web.StreamResponse:
        path = req.match_info["tail"]
        self.calls.append((req.method, path))
        if path in self.hang:
            await asyncio.sleep(3600)
        if path in self.status:
            return web.Response(status=self.status[path])
        if path in self.junk:
            return web.Response(text="<html>not json</html>", content_type="text/html")
        if path == "auth":
            body = await req.json()
            if body.get("username") != self.username or body.get("password") != self.password:
                return web.Response(status=401)
            return web.json_response(self._token())
        if path == "auth/newToken":
            if not self.refresh_ok or req.headers.get("token") not in self.tokens:
                return web.json_response({"valid": False})
            return web.json_response(self._token())
        if req.headers.get("applicationId") is None or req.headers.get("token") not in self.tokens:
            return web.Response(status=401)
        if self.revoke_next:
            self.revoke_next = False
            self.tokens.clear()
            return web.Response(status=401)
        return web.json_response(self._answer(path, req))

    def _token(self) -> dict[str, Any]:
        self.n += 1
        tok = f"tok{self.n}"
        self.tokens.add(tok)
        return {"valid": True, "token": tok, "exp": int(time.time()) + 7 * 86400 if self.exp is None else self.exp}

    def _answer(self, path: str, req: web.Request) -> Any:
        parts = path.split("/")
        if path == "virtualentity":
            return self.homes
        if parts[0] == "virtualentity":
            return {"resources": self.resources.get(parts[1], [])}
        if parts[0] == "resource":
            rid, what = parts[1], parts[2]
            if what == "readings":
                return {"data": self.readings.get(rid, []) + [[2, None], "x"]}
            if what in ("catchup", "cache"):
                return {"valid": True}
            if what == "tariff":
                return self.tariff
            if what == "tariff-list":
                return self.tariff_list
            if what == "current":
                return {"units": self.power_units, "data": self.power}
            if what == "meterread":
                return {"units": self.register_units, "data": self.register}
            if what == "last-time":
                return {"data": {"lastTs": int(time.time()) - 1800}}
            if what == "first-time":
                return {"data": {"firstTs": 1_600_000_000}}
        if path == "device":
            return [{"deviceId": "disp1", "hardwareId": "AA:BB", "description": "Glow Display", "hardwareIds": {"MAC": "AA"}},
                    {"deviceId": "meter1", "hardwareId": None}, {"nodevice": 1}]
        if parts[0] == "device" and parts[1] == "resource":
            return {"deviceId": "m-" + parts[2], "hardwareId": "SER-" + parts[2]} if parts[2] == E else {"nodevice": True}
        if parts[0] == "device" and parts[1] == "meter-point":
            mpxn, what = parts[2], parts[3]
            if what == "inventory":
                return {"valid": True, "inventory": [{"DeviceType": "GSME", "EUI": "GAS-EUI"}, {"DeviceType": "CHF"}, "x"]}
            return {"resources": [{"resourceId": E}] if mpxn == "1100" else [{"x": 1}]}
        if parts[0] == "device" and parts[2] == "status":
            return {"found": True, "value": self.last_seen} if parts[1] == "disp1" else {"found": False}
        if path == "user/verification/status":
            return {"meterPointVerification": self.points}
        return {}
