"""Anker's cloud, with the Anker app's login: reads the schedules set in the app (core/anker_app.py has the formats) (#554).

The app's own read requests, and when a slot is changed on the Schedules tab its save request (#613). The password is sent encrypted (AES-256-CBC with a key agreed
by ECDH with Anker's public key), as the app does; the token got for it lasts about a month and is kept, so a restart of
Home Assistant does not log in again. How to log in was worked out by the community's anker-solix-api (MIT)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import math
import os
import random
import secrets
import tempfile
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import aiohttp

from ..core import anker_app as app
from .ecoflow_app_cloud import Link, _AioLink
from .stamp import stamp

TIMEOUT_S = 20
TOKEN_SPARE_S = 3600
SHOWN_TRIES, SHOWN_WAIT_S = 4, 2                           # a change saved is read back, until it shows
ANSWER_S, ANSWER_TRIES, AGAIN_S = 30, 2, 10               # the X1's answer waited for; asked again after "no" (it may be busy)
ANKER_PUBLIC_KEY = ("04c5c00c4f8d1197cc7c3167c52bf7acb054d722f0ef08dcd7e0883236e0d72a38"
                    "68d9750cb47fa4619248f3d83f0f662671dadc6e2d31c2f41db0161651c7c076")
REFUSED = {26108, 26156}                                   # the email address or password is wrong
NEEDS_CODE = {26050, 26051, 26052, 26053, 26054, 26055}    # it wants a verification code
TOO_MANY = 100053                                          # too many failed logins: refused for a day
OLD_TOKEN = {401, 403, 26084}                              # (26084: another login replaced the token)
BUSY = 21105


class _TokenError(app.AnkerError):
    """The token is no longer accepted: log in again."""


def encrypt_password(password: str) -> tuple[str, str]:
    """(our public key, the password encrypted with the key shared with Anker)."""
    from cryptography.hazmat.primitives import padding, serialization       # (one of Home Assistant's own requirements)
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    mine = ec.generate_private_key(ec.SECP256R1())
    shared = mine.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(ANKER_PUBLIC_KEY)))
    enc, pad = Cipher(algorithms.AES(shared), modes.CBC(shared[:16])).encryptor(), padding.PKCS7(128).padder()
    sealed = enc.update(pad.update(password.encode()) + pad.finalize()) + enc.finalize()
    public = mine.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return public.hex(), base64.b64encode(sealed).decode()


def _number(value: Any) -> float:
    try:
        got = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return got if math.isfinite(got) else 0.0


def _tls(mqtt: dict[str, Any]) -> Any:
    """The account's own certificate for Anker's MQTT. (Python reads a certificate and its key from files only: put in one
    nobody else can read, and deleted at once.)"""
    import ssl

    ctx = ssl.create_default_context(cadata=str(mqtt["aws_root_ca1_pem"]))
    fd, name = tempfile.mkstemp()
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(f"{mqtt['certificate_pem']}\n{mqtt['private_key']}\n")
        ctx.load_cert_chain(name)
    finally:
        os.unlink(name)
    return ctx


@asynccontextmanager
async def mqtt_link(mqtt: dict[str, Any]) -> AsyncIterator[Link]:
    import aiomqtt

    tls = await asyncio.get_running_loop().run_in_executor(None, _tls, mqtt)               # (files: off the loop)
    async with aiomqtt.Client(str(mqtt["endpoint_addr"]), 8883, tls_context=tls, identifier=f"{mqtt['thing_name']}_{random.randrange(99999):05}", keepalive=60) as client:
        link = _AioLink(client)
        try:
            yield link
        finally:
            link.task.cancel()


class AnkerCloud:
    def __init__(self, session: aiohttp.ClientSession, email: str, password: str, *, server: str = "eu", country: str = "GB",
                 offset_s: int = 0, auth: dict[str, Any] | None = None, on_auth: Callable[[dict[str, Any]], None] | None = None,
                 connect: Callable[..., Any] = mqtt_link) -> None:
        self.connect = connect
        self.session, self.email, self.password = session, email, password
        self.base, self.country, self.offset_s = app.SERVERS[server], country, offset_s
        self.auth, self.on_auth = auth or {}, on_auth

    def _headers(self) -> dict[str, str]:
        sign, mins = "-" if self.offset_s < 0 else "+", abs(self.offset_s) // 60
        out = {"content-type": "application/json", "model-type": "DESKTOP", "app-name": "anker_power", "os-type": "android",
               "country": self.country, "timezone": f"GMT{sign}{mins // 60:02d}:{mins % 60:02d}"}
        if self.auth.get("token"):
            out.update({"x-auth-token": str(self.auth["token"]), "gtoken": str(self.auth.get("gtoken") or "")})
        return out

    async def _post(self, path: str, body: dict[str, Any], bare: bool = False) -> dict[str, Any]:
        try:
            async with self.session.post(f"{self.base}/{path}", json=body, headers=self._headers(),
                                         timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as resp:
                status = resp.status
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = None
        except asyncio.TimeoutError as err:
            raise app.AnkerError("no answer from Anker's cloud") from err
        except aiohttp.ClientError as err:
            raise app.AnkerError(f"could not reach Anker's cloud ({type(err).__name__})") from err
        answer: dict[str, Any] = data if isinstance(data, dict) else {}
        code = int(_number(answer.get("code")))
        if code in REFUSED:
            raise app.AnkerAuthError("Anker refused the email address or password")
        if code in NEEDS_CODE:
            raise app.AnkerAuthError("Anker asks for a verification code for this login, which HomePower cannot give")
        if code == TOO_MANY:
            raise app.AnkerAuthError("Anker blocked the login after too many failed tries: try again in 24 hours")
        if status in OLD_TOKEN or code in OLD_TOKEN:
            raise _TokenError("Anker's cloud refused the request")
        if status == 429:
            raise app.AnkerError("Anker's cloud asked HomePower to slow down (too many requests)")
        if status >= 500 or code == BUSY:
            raise app.AnkerError(f"Anker's cloud is not working just now ({code or status})")
        if status >= 400 or code:
            raise app.AnkerNoPlan(f"Anker's cloud answered {code or status}")
        if "code" not in answer:               # a web page, say (maintenance, a Wi-Fi sign-in): not a login refused, so tried again
            raise app.AnkerError("what answered was not Anker's cloud")
        got = answer.get("data")
        if not isinstance(got, dict):
            if bare:                           # (a save answered with "success" alone)
                return {}
            raise app.AnkerNoPlan("Anker's cloud gave no data")
        return got

    async def login(self) -> None:
        self.auth = {}
        public, sealed = encrypt_password(self.password)
        try:
            data = await self._post("passport/login", {
                "ab": self.country, "client_secret_info": {"public_key": public}, "enc": 0, "email": self.email, "password": sealed,
                "time_zone": self.offset_s * 1000, "transaction": str(int(time.time() * 1000))})
        except (_TokenError, app.AnkerNoPlan) as err:        # (a login refused some other way: never tried over and over)
            raise app.AnkerAuthError(f"Anker did not accept the login ({err})") from err
        token, user = data.get("auth_token"), data.get("user_id")
        if not token or not user:
            raise app.AnkerAuthError("Anker did not accept the login (check that it works in the Anker app)")
        # gtoken: the MD5 of the user's id, which Anker's requests carry beside the token (it protects no secret)
        self.auth = {"token": str(token), "gtoken": hashlib.md5(str(user).encode(), usedforsecurity=False).hexdigest(),
                     "expires": _number(data.get("token_expires_at")) or time.time() + 86400}
        if self.on_auth is not None:
            self.on_auth(self.auth)

    async def ask(self, path: str, body: dict[str, Any], bare: bool = False) -> dict[str, Any]:
        """A request: logged in first when there is no token, and once more when the one kept is refused."""
        fresh = not self.auth.get("token") or time.time() > _number(self.auth.get("expires")) - TOKEN_SPARE_S
        if fresh:
            await self.login()
        try:
            return await self._post(path, body, bare)
        except _TokenError:
            if fresh:
                raise
        await self.login()
        return await self._post(path, body, bare)

    async def sites(self) -> list[app.Site]:
        """The account's sites, each with the schedule its battery has in the app."""
        found = app.sites(await self.ask(app.SITES, {}))
        for s in found:
            try:
                if s.x1:
                    await self._x1_command(s)
                else:
                    await self._ems_mode(s)
            except app.AnkerNoPlan:                       # a site with no battery of these kinds (a charger...)
                s.plan = None
        return found

    async def _ems_mode(self, s: app.Site) -> dict[str, Any]:
        # scenario 2: the id is a site's; region 2: as the app sends it
        got = await self.ask(app.EMS_MODE, {"identifier_id": s.site_id, "scenario_type": 2, "region_type": 2})
        s.plan = app.solarbank_plan(got)
        return got

    async def _x1_command(self, s: app.Site) -> dict[str, Any]:
        got = await self.ask(app.X1_COMMAND, {"station_id": s.site_id, "accuracy": 5})
        s.plan, s.rate_plan, s.reserve = app.x1_plan(got), got.get("utility_rate_plan"), app.x1_reserve(got)
        return got

    async def _tell_x1(self, model: str, serial: str, plan: bytes, mode: int) -> None:
        """Give an X1 its plan over Anker's MQTT, and wait for its answer."""
        mqtt = await self.ask(app.MQTT_INFO, {})
        if not all(mqtt.get(k) for k in ("endpoint_addr", "app_name", "user_id", "thing_name", "aws_root_ca1_pem", "certificate_pem", "private_key")):
            raise app.AnkerError("Anker gave no way to reach the X1, so nothing was changed")
        base, took = f"{mqtt['app_name']}/{model}/{serial}", None
        try:
            async with self.connect(mqtt) as link:
                await link.subscribe([f"dt/{base}/#"])
                for n in range(ANSWER_TRIES):
                    if n:
                        await asyncio.sleep(AGAIN_S)
                    mid = secrets.token_hex(16)
                    await link.publish(f"cmd/{base}/req", app.x1_request(mqtt, model, serial, plan, mode, mid, secrets.token_hex(16), int(time.time())))
                    end, took = time.monotonic() + ANSWER_S, None
                    while took is None and (left := end - time.monotonic()) > 0:
                        got = await link.recv(left)
                        took = app.x1_answer(got[1], mid) if got is not None else None
                    if took:
                        return
        except Exception as err:  # noqa: BLE001 - refused, dropped, aiomqtt missing...: said in words
            raise app.AnkerError(f"could not reach the X1 through Anker ({type(err).__name__}): look at its schedule in the Anker app") from err
        raise app.AnkerError("the X1 refused the change" if took is False else "the X1 did not answer, so it may not have the change: try again in a minute")

    async def _change_x1(self, s: app.Site, raw: dict[str, Any], limits: dict[str, int]) -> None:
        now = await self._x1_command(s)
        strategy = now["electricity_strategy"] if isinstance(now.get("electricity_strategy"), dict) else {}
        if not s.editable:
            raise ValueError("the Anker app no longer has the X1 in its custom mode, so its schedule is not in use")
        _same(s, raw)
        info = app.set_week(strategy.get("custom_rate_plan_info"), raw.get("week"), limits,
                            int(_number(strategy.get("min_charge_discharge_power"))) or 1, x1=True)
        want = app.x1_plan({"electricity_strategy": {**strategy, "custom_rate_plan_info": info}})
        if s.plan == want:
            return                                        # (nothing to change)
        model, serial = next((m, sn) for m, sn in s.devices if m.startswith("A510"))
        mode = int(_number(strategy["mode"]))
        await self._tell_x1(model, serial, app.ems_self(info), mode)
        try:
            await self.ask(app.SET_X1_COMMAND, app.x1_body(s.site_id, serial, mode, info, stamp()))
            await self._shown(s, want, self._x1_command)
        except app.AnkerError as err:
            raise app.AnkerError(f"the X1 has the change, but the Anker app does not show it ({err})") from err

    async def set_x1_reserve(self, s: app.Site, level: int) -> None:
        """An X1's reserve for power cuts, saved as the Anker app saves it (the level alone), and read back (#788)."""
        serial = next(sn for m, sn in s.devices if m.startswith("A510"))
        await self.ask(app.SET_X1_COMMAND, app.x1_strategy(s.site_id, serial, {"conserve_percent": level}, stamp()))
        for n in range(SHOWN_TRIES):
            if n:
                await asyncio.sleep(SHOWN_WAIT_S)
            await self._x1_command(s)
            if s.reserve == level:
                return
        raise app.AnkerError("Anker's cloud took the change but does not show it: check the reserve in the Anker app")

    async def set_solarbank_reserve(self, s: app.Site, level: int, on: bool, limits: tuple[int | None, int | None]) -> None:
        """Switch a Solarbank's backup reserve on (at a level) or off, as the Anker app does: Anker's cloud tells the battery,
        whose own word over Modbus says whether it has it (#791)."""
        now = app.soc_param(await self.ask(app.SITE_PARAM, {"site_id": s.site_id, "param_type": app.SOC_PARAM}))
        if "backup_reserve_switch" not in now:
            raise app.AnkerError("Anker's cloud gives no backup reserve for this battery, so nothing was changed")
        await self.ask(app.SET_SITE_PARAM, app.soc_body(s.site_id, now, level, on, limits), True)

    async def _shown(self, s: app.Site, want: app.Plan, read: Callable[[app.Site], Any]) -> None:
        """Wait for a change saved to be in what the cloud gives."""
        for n in range(SHOWN_TRIES):
            if n:
                await asyncio.sleep(SHOWN_WAIT_S)
            await read(s)
            if s.plan == want:
                return
        raise app.AnkerError("Anker's cloud took the change but does not show it: check the schedule in the Anker app")

    async def _save_heard(self, s: app.Site, body: dict[str, Any]) -> None:
        """Save an E5000 Pro's plan in the cloud, listening meanwhile for the battery's own answer to the frame the cloud sends
        it (#637): refused (status 4, one of its rules broken) is said. Silence, or no way to listen, is not: the cloud has it."""
        model, serial = next((m, sn) for m, sn in s.devices if m in app.EDIT_MODELS)        # (one is there: s.editable)
        async with AsyncExitStack() as stack:
            link = None
            try:
                mqtt = await self.ask(app.MQTT_INFO, {})
                if all(mqtt.get(k) for k in ("endpoint_addr", "app_name", "thing_name", "aws_root_ca1_pem", "certificate_pem", "private_key")):
                    link = await stack.enter_async_context(self.connect(mqtt))
                    await link.subscribe([f"dt/{mqtt['app_name']}/{model}/{serial}/#"])
            except Exception:  # noqa: BLE001 - the check is extra: the save goes ahead without it
                link = None
            await self.ask(app.SET_EMS_MODE, body)
            end = time.monotonic() + ANSWER_S
            while link is not None and (left := end - time.monotonic()) > 0:
                try:
                    got = await link.recv(left)
                except Exception:  # noqa: BLE001 - dropped: no answer heard
                    return
                status = app.e5000_answer(got[1]) if got is not None else None
                if status == 0:
                    return
                if status is not None:
                    raise app.AnkerError(f"Anker's cloud saved the change, but the battery refused it (status {status}: it may break one of "
                                         "its rules, such as at most 3 slots a day on the hour or half hour): check the schedule in the Anker app")

    async def set_week(self, s: app.Site, raw: dict[str, Any], limits: dict[str, int], *, check: bool = False) -> None:
        """Replace the schedule's week (app.set_week) as it is in the cloud now, and read it back: raw has "was" (the week as it
        was shown: anything else means it was changed in the app meanwhile, and nothing is sent), "week", and for an E5000 Pro
        "mode" (custom or self, app.SWITCH_MODES). ValueError when it cannot be. check: listen for an E5000 Pro's own answer (#637)."""
        if s.x1:
            return await self._change_x1(s, raw, limits)
        now = await self._ems_mode(s)
        if not s.editable:
            raise ValueError("the Anker app has this battery in another mode now: its schedule can only be changed there")
        _same(s, raw)
        info = app.set_week(now.get("custom_rate_plan_info"), raw.get("week"), limits)
        mode = app.SWITCH_MODES.get(str(raw.get("mode") or ""), int(_number(now.get("mode_type"))))
        want = app.solarbank_plan({**now, "mode_type": mode, "custom_rate_plan_info": info})
        if s.plan == want:
            return                                        # (nothing to change)
        body = app.save_body(s.site_id, now, info, mode)
        await (self._save_heard(s, body) if check else self.ask(app.SET_EMS_MODE, body))
        await self._shown(s, want, self._ems_mode)


def _same(s: app.Site, raw: dict[str, Any]) -> None:
    if s.plan is None or app.week_view(s.plan) != raw.get("was"):
        raise ValueError("the schedule was changed in the Anker app meanwhile, so nothing was sent: close this and press Edit again to change it as it is now")
