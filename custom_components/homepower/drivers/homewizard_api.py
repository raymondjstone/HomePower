"""HomeWizard's local API (api-documentation.homewizard.com), for its Wi-Fi P1 meter.

API v1: plain HTTP on port 80, no login, once "Local API" is switched on for the meter in the HomeWizard app.
API v2: HTTPS on port 443 with a token. The token is asked for with POST /api/user, which answers 403
"user:creation-not-enabled" until the meter's button is pressed, then the token (asked again within 30 s of the press).
The meter's certificate is HomeWizard's own: it is checked against HomeWizard's CA (below), not the system's. Its name is
"appliance/p1dongle/<serial>", not the address it is reached at, so only the CA is checked, not the name."""
from __future__ import annotations

import asyncio
import ssl
from typing import Any

import aiohttp

from ..core.homewizard import PAIR_NAME, HwError

TIMEOUT_S = 8

# HomeWizard's "Appliance Access CA" (valid to 2031-12-16), as published on api-documentation.homewizard.com
HOMEWIZARD_CA = """-----BEGIN CERTIFICATE-----
MIIDITCCAgkCFDn7cwYLioTM3VxdAygLl/Px9ovFMA0GCSqGSIb3DQEBCwUAME0x
CzAJBgNVBAYTAk5MMQswCQYDVQQIDAJaSDETMBEGA1UECgwKSG9tZVdpemFyZDEc
MBoGA1UEAwwTQXBwbGlhbmNlIEFjY2VzcyBDQTAeFw0yMTEyMTgxOTEyMTJaFw0z
MTEyMTYxOTEyMTJaME0xCzAJBgNVBAYTAk5MMQswCQYDVQQIDAJaSDETMBEGA1UE
CgwKSG9tZVdpemFyZDEcMBoGA1UEAwwTQXBwbGlhbmNlIEFjY2VzcyBDQTCCASIw
DQYJKoZIhvcNAQEBBQADggEPADCCAQoCggEBAPBIvW8NRffqdvzHZY0M32fQHiGm
pJgNGhiaQmpJfRDhT9yihM0S/hYcN8IqnfrMqoCQb/56Ub0+dZizmtfcGsE+Lpm1
K1znkWqSDlpnuTNOb70TrsxBmbFuNOZQEi/xOjzT2j98wT0GSfxz1RVq6lZhDRRz
xoe08+Xo4+ttUGanfOggJi0BXygeFEVBpbctVVJ9EgqeEE9itjcMlcxMe1QN14f8
hCcOnId+9PSsdmyUCLrTB0FVYrbNfbJPk/vMU57fu6swBjWhYBxPx9ZhFy+7WnPR
9BFg4seHNVQIqZNrf1YwBXlmZQIL32SRPaiH/+AVNMrYGXBvncY0Km6ZHIMCAwEA
ATANBgkqhkiG9w0BAQsFAAOCAQEA6ybM8xm0PCXg8Rr/q0v1vPxQy44PmwXTDj0e
r2vW4ZMiEwXZCp0Kk2K16KJYz4iJyfiQk8ikAIMiRSbyXzmyQ7XmL1O4l4d8E1Pg
8EImvcyoBxFhd0Lq7VKriLc8Bw8SXbahPMGT+Y8Yz0uIsLAYVwlkLfgppVPmBaLD
QautcQnI8WxPvCIQf5anyzgAyJC5ac6/CkB+iyPcuWcG3RMYvXnC0QoTlRa5YMlE
FweVDlT2C/MdDyOxiAD/H1EP/eaySnU0zsxyD0yNFRKsQfQ+UJEPd2GS1AGA1lTy
CGdyYj/Gghrusw0hM4rYXQSERWGF0mpEnuJ+7bHDolHu0rzgTQ==
-----END CERTIFICATE-----
"""


class HwAuthError(HwError):
    """API v2 refused the token (401): pair again."""


class HwDisabledError(HwError):
    """API v1 answered that the Local API is switched off (403)."""


class HwPairWaiting(HwError):
    """Asked for a token before the button was pressed."""


def tls_context() -> ssl.SSLContext:
    """HomeWizard's CA only; the name is not checked (see the module's note). Made off the event loop (it loads a cert)."""
    ctx = ssl.create_default_context(cadata=HOMEWIZARD_CA)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


class HomeWizardClient:
    def __init__(self, session: aiohttp.ClientSession, host: str, token: str | None = None,
                 tls: ssl.SSLContext | None = None) -> None:
        self.session, self.host, self.token, self.tls = session, host, token, tls

    def _url(self, path: str) -> str:
        host = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
        return f"{'https' if self.token or path == '/api/user' else 'http'}://{host}{path}"

    async def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        secure = bool(self.token) or path == "/api/user"
        headers = {"X-Api-Version": "2"} if secure else {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            async with self.session.request(method, self._url(path), json=body, headers=headers,
                                            ssl=(self.tls or True) if secure else False,
                                            timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as resp:
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    data = None
                err = data.get("error") if isinstance(data, dict) else None
                code = err if isinstance(err, str) else (err.get("description") if isinstance(err, dict) else None)
                if resp.status == 401:
                    raise HwAuthError("the meter refused HomePower's token: pair it again")
                if resp.status == 403 and code == "user:creation-not-enabled":
                    raise HwPairWaiting("press the button on the P1 meter")
                if resp.status == 403:
                    raise HwDisabledError("the meter's Local API is off: switch it on in the HomeWizard app "
                                          "(Settings > Meters > your meter > Local API), or pair it")
                if resp.status >= 400:
                    raise HwError(f"the meter answered {resp.status}" + (f" ({code})" if code else ""))
                return data
        except asyncio.TimeoutError as err:
            raise HwError(f"no answer from {self.host}") from err
        except aiohttp.ClientError as err:
            raise HwError(f"could not reach {self.host}: {err}") from err

    async def info(self) -> Any:
        return await self._call("GET", "/api")

    async def measurement(self) -> Any:
        return await self._call("GET", "/api/measurement" if self.token else "/api/v1/data")

    async def pair(self) -> str:
        """One try at a token (raises HwPairWaiting until the button is pressed)."""
        data = await self._call("POST", "/api/user", {"name": PAIR_NAME})
        token = data.get("token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise HwError("the meter did not give a token")
        return token
