"""EcoFlow STREAM family over EcoFlow's own developer (IoT Open) API.

You need an Access Key and Secret Key from https://developer.ecoflow.com/ (your EcoFlow account).
Hosts: api-e.ecoflow.com (Europe) and api.ecoflow.com (global/US). Requests are HMAC-SHA256 signed.

These batteries expose no charge/discharge power setpoint through this API, only the operating
mode and the backup reserve, so HomePower offers Auto, Hold and Charge: Hold raises the backup reserve to the
charge level so the battery will not discharge (solar can still charge it); Charge raises it to the target so the
battery tops itself up from the grid at its own rate; Auto puts back exactly the reserve (and, on the 5000 series, the
operating mode) the battery had before HomePower first changed it. Those are read from the battery just before that first
change and saved, so a restart does not lose them. When they are not known, Auto leaves the battery as it is: it never
writes a made-up value. The energy strategy of the Ultra / Ultra X is never changed.
"""
from __future__ import annotations

import hashlib
import hmac
from dataclasses import replace
import re
import logging
import secrets
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, cast

from ..core.models import Actual, Desired, DeviceConfig, Mode
from ..core.reserve import IN_USE, Reserve, percent
from .stamp import stamp
from .local_http import err_words

if TYPE_CHECKING:
    from aiohttp import ClientSession

    from .ecoflow_live import EcoFlowLive

_LOGGER = logging.getLogger(__name__)
HOSTS = {"eu": "api-e.ecoflow.com", "america": "api-a.ecoflow.com", "global": "api.ecoflow.com"}
SIGN_ERRORS = ("8521", "7000")
AUTH_ERRORS = ("8513", "8521")    # access key not valid / signature wrong (also after the POST form): the keys need entering again
QUOTAS = ("backupReverseSoc", "f32ShowSoc", "soc", "cmsBattSoc", "powGetBpCms", "powGetSysGrid", "gridConnectionPower",
          "powGetPvSum", "powGetSysLoad", "cmsBattFullEnergy", "productName", "accuChgEnergy", "accuDsgEnergy",
          "cmsMaxChgSoc", "cmsMinDsgSoc")
RAISED_RESERVE = 85   # a reserve at or above this, with no saved original, is taken to be one HomePower raised (lower ones are the user's own)
HANDBACK_QUIET_S = 600  # after a hand-back the cloud may still show the raised reserve for a while: no second hand-back in that time
HOLD_RESERVE = 95  # STREAM accepts a backup reserve of 3-95 %; Hold raises the reserve to the current charge level
TOLD_S = 180.0   # a reserve set from the panel, or put back on a hand-back, is taken as set for this long, until the cloud shows it
WROTE_KEPT = 8   # reserve levels HomePower wrote during one takeover, kept to recognise them at hand-back
SELF_MODE = "SELF_CONSUMPTION"   # STREAM 5000 series operating modes: SELF_CONSUMPTION, AI_MODE, TIMER_TASK, POU_MODE


class EcoFlowError(Exception):
    code: str = ""          # EcoFlow's own error code, when it sent one (read with getattr(err, "code", "") throughout)


PV_SPIKE_MIN_W = 500        # a solar reading below this is never second-guessed (see _screen_pv)
PV_LIKE_CHARGE = 0.2        # "equal to the charge power" means within 20 %
PV_JUMP = 0.5               # and at least double the previous reading
PV_MEMORY_S = 120           # the previous reading counts if it is no older than this
BACKOFF_S = 300            # after a rate limit or a refusal, leave EcoFlow alone for this long
POLL_S = 30                # one reading is asked for at most this often, a failed one as well (#1019)
TOO_FAST = "1020"          # "Request frequency too fast": over in a moment, so readings wait a minute, not the whole back-off
TOO_FAST_S = 60
REFUSED_CODES = ("1006",)  # the model does not accept these commands through the developer API
_SETTINGISH = re.compile(r"backup|reserve|cfg|mode|onoff|switch|limit|timer|task|enable|strateg|schedul|feed|chgsoc|dsgsoc", re.I)
# (chgsoc, dsgsoc: the charge limits set in the app, cmsMaxChgSoc and cmsMinDsgSoc)
_CFG = re.compile(r"(^|\.)cfg", re.I)   # a setting by name (cfgAcStandbyTime, mppt.cfgChgWatts), whatever else it says
_TELEMETRY = re.compile(r"pwr|power|watt|volt|temp|energy|cur(rent)?$|freq|cycle|^bpSoc$|^soc$|f32|show|time$|stamp", re.I)
_STATE = re.compile(r"(sta|state|status)$", re.I)     # what it is doing (gridConnectionSta: from or to the grid): no one set it (#968)
_CLOCK = re.compile(r"(^|_)ts$|stamp", re.I)     # when the cloud last heard from it (quota_cloud_ts): changes every reading, text or not
_PRIVATE = re.compile(r"sn$|serial|ssid|wifi|passw|pwd|mac|addr|ip$|token", re.I)   # serials and the like: no setting, and kept out of reports
# (passw, not pass: banBypassEn, passByModeEn and cfgBypassOutDisable are settings)


def setting_changes(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    """Settings that differ between two readings (what someone changed in the EcoFlow app): booleans, text and
    anything named like a setting; live power/voltage/charge figures are ignored."""
    out = []
    for k in sorted(set(old) | set(new)):
        a, b = old.get(k), new.get(k)
        if a == b or k not in old or k not in new or _CLOCK.search(k) or _PRIVATE.search(k):
            continue                      # unchanged, a key we had never seen, or one this reading left out (not a change), or a clock (#338)
        flag = isinstance(b, (bool, str)) or isinstance(a, (bool, str))
        if _CFG.search(k) or ((flag or _SETTINGISH.search(k)) and not (_TELEMETRY.search(k) and not flag) and not _STATE.search(k)):
            out.append({"key": k, "from": a, "to": b})
    return out


def _is_rate_limit(err: Exception) -> bool:
    text = str(err).lower()
    return getattr(err, "code", "") in ("429", TOO_FAST) or "rate limit" in text or "too many" in text or "too frequent" in text


def backs_off(err: Exception) -> bool:
    return getattr(err, "code", "") in REFUSED_CODES or _is_rate_limit(err)


def friendly_error(err: Exception) -> str:
    if getattr(err, "code", "") in REFUSED_CODES:
        return ("EcoFlow refused the command (error 1006): this model does not accept it through the developer API. "
                "HomePower will not retry for a few minutes.")
    if _is_rate_limit(err):
        return "EcoFlow says requests are too frequent (rate limit): HomePower is backing off for a few minutes."
    if re.fullmatch(r"5\d\d", getattr(err, "code", "")):      # (its message is about its own machines, no use to the user)
        return f"EcoFlow's servers are failing just now (error {getattr(err, 'code', '')}). Nothing is wrong here: it passes by itself"
    return str(err)


def _why_unreached(err: Exception) -> str:
    """Why EcoFlow's cloud gave no usable answer, in plain words, not the exception's repr ("TimeoutError()", #543)."""
    if isinstance(err, TimeoutError):            # (asyncio.TimeoutError is TimeoutError since Python 3.11)
        return "no answer in 15 s (EcoFlow's servers busy or the internet connection slow)"
    if isinstance(err, ValueError):              # (a JSON reply that does not decode)
        return "its answer could not be read"
    # (aiohttp's own errors too, whatever their name: no connection, the server hung up, a reply cut short)
    if isinstance(err, OSError) or any(str(c.__module__).startswith("aiohttp") for c in type(err).__mro__):
        return f"no connection to EcoFlow's servers (check the internet connection){f': {err_words(err)}' if str(err) else ''}"
    return err_words(err)


def flatten(obj: Any, prefix: str = "") -> dict[str, str]:
    """Flatten nested params the way EcoFlow's signature expects (a.b=1, list[0]=x, true/false)."""
    out: dict[str, str] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            out.update(flatten(v, f"{prefix}[{i}]"))
    else:
        out[prefix] = str(obj).lower() if isinstance(obj, bool) else str(obj)
    return out


def sign(params: dict[str, Any] | None, access_key: str, secret_key: str, nonce: str, timestamp: str) -> str:
    flat = flatten(params or {})
    base = "&".join(f"{k}={flat[k]}" for k in sorted(flat))
    tail = f"accessKey={access_key}&nonce={nonce}&timestamp={timestamp}"
    msg = f"{base}&{tail}" if base else tail
    return hmac.new(secret_key.encode(), msg.encode(), hashlib.sha256).hexdigest()


class EcoFlowApi:
    def __init__(self, session: ClientSession, region: str, access_key: str, secret_key: str) -> None:
        self._s = session
        self._base = f"https://{HOSTS.get(region, HOSTS['global'])}"
        self._ak, self._sk = access_key, secret_key

    def _headers(self, params: dict[str, Any] | None) -> dict[str, str]:
        nonce, ts = str(secrets.randbelow(900000) + 100000), str(int(time.time() * 1000))
        return {"accessKey": self._ak, "nonce": nonce, "timestamp": ts,
                "sign": sign(params, self._ak, self._sk, nonce, ts)}

    async def _call(self, method: str, path: str, params: dict[str, Any] | None = None, body: dict[str, Any] | None = None) -> Any:
        from aiohttp import ClientTimeout

        signed = body if body is not None else params
        try:
            async with self._s.request(method, self._base + path, params=params if body is None else None,
                                       json=body, headers=self._headers(signed), timeout=ClientTimeout(total=15)) as resp:
                status = resp.status
                try:
                    data = await resp.json(content_type=None)
                except ValueError:
                    if status < 400:
                        raise
                    data = None                  # (a web page with an error status: the status says it, #1009)
        except Exception as err:  # noqa: BLE001 - network / JSON problems all mean "can't reach"
            raise EcoFlowError(f"cannot reach EcoFlow: {_why_unreached(err)}") from err
        if status >= 500 and not isinstance(data, dict):
            raise EcoFlowError(f"EcoFlow is not working just now (HTTP {status})")
        if status == 429:
            limited = EcoFlowError("EcoFlow error 429: too many requests (rate limit)")
            limited.code = "429"
            raise limited
        if not isinstance(data, dict):
            raise EcoFlowError("EcoFlow sent an unexpected reply")
        if str(data.get("code")) != "0":
            refused = EcoFlowError(f"EcoFlow error {data.get('code')}: {data.get('message')}")
            refused.code = str(data.get("code"))
            raise refused
        return data.get("data")

    async def devices(self) -> list[dict[str, Any]]:
        return await self._call("GET", "/iot-open/sign/device/list") or []

    async def certification(self) -> dict[str, Any]:
        """MQTT broker address and login for live updates."""
        return await self._call("GET", "/iot-open/sign/certification") or {}

    async def quota(self, sn: str) -> dict[str, Any]:
        try:
            return await self._call("GET", "/iot-open/sign/device/quota/all", {"sn": sn}) or {}
        except EcoFlowError as err:
            if getattr(err, "code", "") not in SIGN_ERRORS:
                raise
        # Some accounts/regions reject the GET form's signature: ask for the readings with the signed POST form instead.
        got = await self._call("POST", "/iot-open/sign/device/quota", body={"sn": sn, "params": {"quotas": list(QUOTAS)}})
        return got if isinstance(got, dict) else {}

    async def command(self, sn: str, params: dict[str, Any], cmd_id: int = 17) -> None:
        await self._call("PUT", "/iot-open/sign/device/quota", body={
            "sn": sn, "cmdId": cmd_id, "cmdFunc": 254, "dirDest": 1, "dirSrc": 1, "dest": 2,
            "needAck": True, "params": params})


def normalise(q: Any) -> dict[str, Any]:
    """Quota keys may carry a prefix ('20_1.soc') and numbers may be strings: return a flat {key: value}."""
    if isinstance(q, dict) and isinstance(q.get("quotaMap"), dict):
        q = q["quotaMap"]
    out: dict[str, Any] = {}
    for k, v in (q or {}).items() if isinstance(q, dict) else []:
        k = str(k).rsplit(".", 1)[-1].rsplit("-", 1)[-1]   # "20_1.soc" / "sysEnergyStreamReport-bpSoc"
        if isinstance(v, str):
            try:
                v = float(v)
            except ValueError:
                pass
        if isinstance(v, dict):
            out.update(normalise(v))
        else:
            out.setdefault(k, v)
    return out


_BAD_SOC = re.compile(r"backup|reserve|min|max|lim|cfg|set|charge|discharge|upper|lower|ctrl|diff|target", re.I)
# (diff, target: diffSoc is how far apart its packs are, targetSoc a level asked for; neither is its charge)


def _guess(q: dict[str, Any], pattern: str, bad: re.Pattern[str] | None = None, positive: bool = False) -> float | None:
    rx = re.compile(pattern, re.I)
    for k, v in q.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and rx.search(k) and not (bad and bad.search(k)) \
                and not (positive and v <= 0):
            return float(v)
    return None


def _first(q: dict[str, Any], *keys: str, positive: bool = False) -> float | None:
    for k in keys:
        v = q.get(k)
        if isinstance(v, (int, float)) and not (positive and v <= 0):
            return float(v)
    return None


FINE_LEVEL_S = 900.0       # the live feed's charge level stands this long beside the cloud's whole number


class EcoFlowStreamDriver:
    logs_link = True         # logs its own read failures and recovery
    auth_failed = False      # EcoFlow refused the account keys at the last read
    _blocked_until = 0.0     # class defaults so a driver built without __init__ (tests) still works
    _cmd_blocked_until = 0.0
    _failed_at = float("-inf")       # when a reading last failed
    _cmd_error: str | None = None
    _orig_val: dict[str, Any] | None = None
    _on_orig: Callable[[dict[str, Any] | None], None] | None = None
    _handed_at = -1e9
    _failing: str | None = None       # the read failure last logged (None while reads work)
    _warned_no_soc = False
    _warned_unknown = False   # logged once that a hand-back was skipped (original unknown)
    _pv_prev: tuple[float, float] | None = None           # (time, pv_w) of the last solar reading accepted; see _screen_pv
    _pv_run = 0
    pv_ignored = 0            # solar readings held back because they looked like grid charging


    def __init__(self, config: DeviceConfig, session: ClientSession, hub: EcoFlowLive | None = None, orig: dict[str, Any] | None = None,
                 on_orig: Callable[[dict[str, Any] | None], None] | None = None) -> None:
        self.config = config
        c = config.extra["connection"]
        self.sn = c["sn"]
        self.api = EcoFlowApi(session, c.get("region", "global"), c["access_key"], c["secret_key"])
        self.last_quota: dict[str, Any] = {}
        self.last_error: str | None = None
        self._cache: tuple[float, Actual] | None = None  # the cloud API is rate limited: poll at most every 30 s
        self.hub = hub                  # shared live (MQTT) connection for this account, or None
        self._state: dict[str, Any] = {}          # last full reading with live updates merged in
        self._pushed = 0.0              # when a live update last arrived
        self._fine: tuple[float, float] | None = None       # its charge level with decimals, and when that came (live feed)
        self._polled = 0.0              # when the full reading was last fetched
        self.data_at = 0.0              # when the reading read() last returned was taken (a cached one can be minutes old)
        self._orig_val = dict(orig) if orig else None   # STREAM 5000: reserve switch/level and mode before HomePower changed them
        self._on_orig = on_orig         # called with the new value whenever it changes, so it survives a restart
        self.changes: list[dict[str, Any]] = []   # recent settings changes seen between readings (made in the EcoFlow app, or by us)
        self._blocked_until = 0.0       # reading: backing off after a rate limit on a read
        self._cmd_blocked_until = 0.0   # commands: backing off after a rate limit or a refusal of one (reading goes on: a
                                        # model that refuses commands must not look offline)
        self._back: dict[str, Any] | None = None       # what the last hand-back put back, as it was saved
        self._set_reserve: tuple[dict[str, Any], float] | None = None     # the reserve last set from the panel, and when
        self._cmd_error: str | None = None      # why: said again while backing off (a good read clears last_error)

    @property
    def _orig(self) -> dict[str, Any] | None:
        return self._orig_val

    @_orig.setter
    def _orig(self, value: dict[str, Any] | None) -> None:
        self._orig_val = value
        if self._on_orig is not None:
            try:
                self._on_orig(value)
            except Exception:  # noqa: BLE001 - failing to save must never stop a command
                _LOGGER.debug("could not save the EcoFlow originals", exc_info=True)

    async def _fresh(self) -> dict[str, Any]:
        """The battery's settings read now, just before HomePower first changes them (the cached reading can be 30 s old,
        or older while live updates flow). Anything the fresh reading leaves out is taken from the cached one."""
        q = normalise(await self.api.quota(self.sn))
        if q:
            before = self._state or self.last_quota
            self._note_changes(before, {**before, **q})          # (folded in here, the next poll would not see a change: #314)
            self._state = {**before, **q}
            self.last_quota = dict(self._state)
        return self._state or self.last_quota

    async def _write_reserve(self, params: dict[str, Any], level: int, cmd_id: int = 17) -> None:
        """Send a reserve change of HomePower's own, noting the level first (and saving it with the originals), so hand-back
        can tell HomePower's raise from a change someone made in the EcoFlow app meanwhile. Noted before sending: a command
        that fails after it took effect still counts as ours."""
        if self._orig is not None:
            wrote = [w for w in self._orig.get("wrote", []) if w != level][-(WROTE_KEPT - 1):] + [int(level)]
            self._orig = {**self._orig, "wrote": wrote}
        await self.api.command(self.sn, params, cmd_id=cmd_id)

    def _still_ours(self, level: Any, q: dict[str, Any]) -> dict[str, Any] | None:
        """Taking control soon after a hand-back: what was saved then, while the reading still shows what HomePower had set. The
        cloud is up to a minute behind, and its own raised reserve would be saved as the user's (#1144)."""
        if self._back is None or time.monotonic() - self._handed_at > TOLD_S:
            return None
        o = self._back
        mode = o.get("mode") not in (None, SELF_MODE) and q.get("workMode") == SELF_MODE
        return dict(o) if mode or self._ours(level if isinstance(level, (int, float)) else None, q, o.get("wrote")) else None

    def _handed_back(self) -> None:
        self._back, self._orig, self._handed_at = self._orig, None, time.monotonic()

    def _ours(self, level: float | None, q: dict[str, Any] | None = None, wrote: list[int] | None = None) -> bool:
        """True when a reserve reading is one HomePower wrote during this takeover. The battery keeps a reserve between its
        discharge limit + 3 and its charge limit (95 at most on the Ultra), so a value HomePower wrote may show clamped into
        that range, or rounded: within a point of what was written, or of that clamped value, still counts. (Mistaking a
        clamp for the user's own change would leave the battery stuck at a raised reserve.)"""
        if level is None:
            return False
        q = q or self._state or self.last_quota
        lo_soc: Any = q.get("cmsMinDsgSoc") if isinstance(q.get("cmsMinDsgSoc"), (int, float)) else self.config.caps.min_soc
        max_chg: Any = q.get("cmsMaxChgSoc")
        hi_soc: Any = max_chg if isinstance(max_chg, (int, float)) and max_chg > 0 else 100
        lo, hi = max(3, (lo_soc or 0) + 3), min(HOLD_RESERVE if "backupReverseSoc" in q else 100, hi_soc)
        return any(abs(level - w) <= 1 or abs(level - min(max(w, lo), max(lo, hi))) <= 1
                   for w in ((self._orig or {}).get("wrote", []) if wrote is None else wrote))

    def _changed_by_user(self, what: str, now: object) -> None:
        _LOGGER.info("%s: the %s was changed (to %s) while HomePower held the battery, so the new setting is kept on hand-back",
                     self.config.device_id, what, now)

    def _unknown_original(self, what: str) -> None:
        if not self._warned_unknown:
            self._warned_unknown = True
            _LOGGER.warning("%s: HomePower does not know the %s this battery had before it was changed, so it is left as it is: "
                            "set it in the EcoFlow app if it should be different", self.config.device_id, what)

    def _just_handed_back(self) -> bool:
        return time.monotonic() - self._handed_at < HANDBACK_QUIET_S

    def _note_changes(self, before: dict[str, Any], after: dict[str, Any]) -> None:
        found = setting_changes(before, after) if before else []
        if found:
            self.changes = (self.changes + [{"at": stamp(), **c} for c in found])[-40:]
            _LOGGER.info("%s: EcoFlow settings changed: %s", self.config.device_id,
                         "; ".join(f"{c['key']} {c['from']!r} -> {c['to']!r}" for c in found))

    async def close(self) -> None:
        if self.hub is not None:
            self.hub.unregister(self.sn, self.merge_push)

    def merge_push(self, flat: dict[str, Any]) -> None:
        """A live update arrived: fold it into the current reading (called on the event loop)."""
        if not self._state:
            return                       # wait for the first full reading so nothing is missing
        self._note_changes(self._state, {**self._state, **flat})     # (the next poll compares with this already-changed state: #314)
        self._state.update(flat)
        self.last_quota = dict(self._state)
        self._pushed = time.monotonic()
        level = self._level(self._state) if self._level(flat) is not None else None
        if level is not None:
            self._fine = (level, self._pushed) if level != int(level) else None

    @staticmethod
    def _mode(reserve: float | None, soc: float | None, min_soc: float | None) -> Mode:
        if reserve is None or reserve <= (min_soc or 0) + 3.5:
            # A reserve at its normal floor is just the battery's own control. EcoFlow keeps the reserve at least 3 points
            # above the discharge limit (a lower one is raised), so a resting battery can read a little above min_soc.
            return Mode.AUTO
        if soc is not None and reserve > soc + 1.5:
            return Mode.CHARGE
        if reserve >= HOLD_RESERVE or (soc is not None and reserve >= soc - 1.5):
            return Mode.HOLD
        return Mode.AUTO

    @staticmethod
    def _level(q: dict[str, Any]) -> float | None:
        return next((float(q[k]) for k in ("f32ShowSoc", "soc", "cmsBattSoc") if isinstance(q.get(k), (int, float)) and 0 < q[k] <= 100), None)

    def _with_live(self, q: dict[str, Any]) -> dict[str, Any]:
        """A full reading from the cloud, with what only the live feed says kept: the state of health (#846), and the charge
        level's decimals while the cloud's whole number agrees with them (#850)."""
        kept: dict[str, Any] = {}
        if q and self._soh(q) is None and (soh := self._soh(self._state)) is not None:
            kept["soh"] = soh
        level = self._level(q)
        if (self._fine is not None and level is not None and level == int(level) and abs(level - self._fine[0]) < 1
                and time.monotonic() - self._fine[1] < FINE_LEVEL_S):
            kept["f32ShowSoc"] = self._fine[0]
        return {**q, **kept}

    @staticmethod
    def _decode(q: dict[str, Any], min_soc: float | None = None) -> Actual:
        reserve = _first(q, "backupReverseSoc")
        if reserve is None and q.get("backupSocOnOff"):
            reserve = _first(q, "backupSoc")      # STREAM 5000 series: the same reserve, behind an on/off switch
        soc = EcoFlowStreamDriver._level(q)
        if soc is None:
            soc = _guess(q, r"soc", _BAD_SOC, positive=True)
        # Newer STREAM models (e.g. the AC 5000) report sysEnergyStreamReport-bpSoc / bpPwr / gridPwr / pvPwr / loadPwr.
        if soc is None:
            soc = _first(q, "bpSoc", positive=True)
        if soc is not None and soc > 100:
            soc = None      # not a charge level (#324): a Hold would raise the reserve to 95-100 % and top up from the grid
        power = _first(q, "powGetBpCms", "bpPwr")
        if power is None:
            power = _guess(q, r"(bp|batt|bat).*(pow|pwr|watt)|(pow|pwr).*(bp|batt)", re.compile(r"cfg|set|max|lim|volt|temp", re.I))
        return Actual(
            online=True,
            # Ultra / Ultra X report cmsBattSoc as 0 and publish the real value as soc / f32ShowSoc.
            soc=soc,
            power_w=power,  # EcoFlow: discharge negative, charge positive
            # Models without backupReverseSoc (AC 5000) are read-only and always run their own logic, so report Auto.
            # Charge = the reserve is above the charge level, so the battery tops itself up from the grid;
            # Hold = the reserve sits at the charge level, so it will not discharge.
            mode=EcoFlowStreamDriver._mode(reserve, soc, min_soc),
            grid_w=_first(q, "powGetSysGrid", "gridPwr", "gridConnectionPower"),
            pv_w=_first(q, "powGetPvSum", "pvPwr"), load_w=_first(q, "powGetSysLoad", "loadPwr"),
            ac_w=_first(q, "onGridPwr"),          # (+ out to the house side; e.g. the AC 5000)
            ac_port_apart=_first(q, "onGridPwr") is not None,     # (its grid side only: its AC socket is not in it, #318)
            pv_strings=EcoFlowStreamDriver._strings(q),
            own_kwh=EcoFlowStreamDriver._own_kwh(q),
            soh=EcoFlowStreamDriver._soh(q),
            sockets_on=EcoFlowStreamDriver._sockets(q),
            outlets_w=None if not (out := [v for k in ("powGetSchuko1", "powGetSchuko2") if (v := _first(q, k)) is not None]) else sum(out),
            limits=EcoFlowStreamDriver._limits(q),
        )

    @staticmethod
    def _limits(q: dict[str, Any]) -> tuple[Any, ...] | None:
        """The charge and discharge limits set in the EcoFlow app, as a Solarbank reports its own: what the battery charges
        to and stops discharging at. Its reserve is the one HomePower moves to control it, so it is not shown as the
        user's backup reserve (the fourth place, "backup on", is False)."""
        hi, lo = _first(q, "cmsMaxChgSoc", positive=True), _first(q, "cmsMinDsgSoc")
        if hi is None or lo is None or not 0 < hi <= 100 or not 0 <= lo < hi:
            return None
        return (int(hi), int(lo), None, False)

    # Its own outlets' switches (#312), as EcoFlow-Cloud names them: STREAM AC 1 / AC 2, and the STREAM 5000 series' AC socket
    SOCKETS = (("relay2Onoff", "AC 1"), ("relay3Onoff", "AC 2"), ("acSocketOnoff", "AC socket"))

    @staticmethod
    def _sockets(q: dict[str, Any]) -> tuple[str, ...] | None:
        """The names of its outlets switched on; () when it reports them all off; None when it reports no outlet switch."""
        seen = [(name, q[k]) for k, name in EcoFlowStreamDriver.SOCKETS if isinstance(q.get(k), (bool, int, float))]
        return tuple(name for name, v in seen if v) if seen else None

    @staticmethod
    def _soh(q: dict[str, Any]) -> float | None:
        """Its state of health (%), where it sends one (soh, else cmsBattSoh); 0 or above 100 is no reading."""
        for k in ("soh", "cmsBattSoh"):
            v = q.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v <= 100:
                return float(v)
        return None

    @staticmethod
    def _own_kwh(q: dict[str, Any]) -> tuple[float, float] | None:
        """Its own lifetime charged / discharged energy (accuChgEnergy / accuDsgEnergy, Wh), when it sends them (some do not)."""
        c, d = q.get("accuChgEnergy"), q.get("accuDsgEnergy")
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and 0 < v < 1e10 for v in (c, d)):
            return (float(c) / 1000, float(d) / 1000)        # type: ignore[arg-type]
        return None

    @staticmethod
    def _strings(q: dict[str, Any]) -> tuple[Any, ...]:
        """Each solar input's (volts, amps): plugInInfoPvVol / Amp for input 1, plugInInfoPv2Vol ... for 2-4 (named as the
        Ecoflow-Cloud integration names them). () when the battery sends none of them; missing inputs read as (0, 0)."""
        out: list[tuple[float, float]] = []
        seen = False
        for n in ("", "2", "3", "4"):
            v: Any = q.get(f"plugInInfoPv{n}Vol")
            a: Any = q.get(f"plugInInfoPv{n}Amp")
            try:
                v, a = float(v), float(a)
                if v != v or a != a or abs(v) == float("inf") or abs(a) == float("inf"):
                    raise ValueError
                seen = True
            except (TypeError, ValueError, OverflowError):
                v, a = 0.0, 0.0
            out.append((max(0.0, v), max(0.0, a)))
        return tuple(out + [(0.0, 0.0)] * 4) if seen else ()

    def _held_at_floor(self, actual: Actual) -> Actual:
        """A battery HomePower is holding that sits at its own floor reads as Auto (its reserve cannot go lower), but it cannot
        discharge, so it is held. Reporting that stops a Hold from being re-sent forever."""
        if self._orig is None and actual.mode in (Mode.HOLD, Mode.CHARGE) and self.config.extra.get("control_enabled", True):
            # HomePower has not raised it: a reserve of the user's own at or above the charge (kept for a storm, say) is the
            # battery's own control, not a command it failed to drop (#789)
            level = _first(self._state, "backupReverseSoc", "backupSoc")
            if level is not None and level >= RAISED_RESERVE and not self._just_handed_back() and self._set_reserve is None:
                self._unknown_original("backup reserve")
            return replace(actual, mode=Mode.AUTO)
        floor = (self.config.caps.min_soc or 0) + 3.5
        if self._orig is not None and actual.mode is Mode.AUTO and actual.soc is not None and actual.soc <= floor:
            return replace(actual, mode=Mode.HOLD)
        return actual

    def _screen_pv(self, a: Actual) -> Actual:
        """EcoFlow's cloud sometimes reports the grid-charge power as solar ("powGetPvSum") with the grid reading at exactly 0, then
        the true values on the next sample, over and over while the battery charges from the grid (tolwi/hassio-ecoflow-cloud
        issues 786 and 679: the wrong values arrive from EcoFlow already). Taken at face value that makes bought charge look like
        free solar. A single reading cannot prove it (real sun charging looks the same), so a reading is only held back when it
        has every one of the reported marks: large, equal to the battery's own charge power, the grid at exactly 0, and a jump from
        a much lower reading seen in the last two minutes. The last good value stands in, for at most two readings in a row, so
        real solar that really did jump is believed from the third reading on."""
        now, pv, bat, grid, prev = time.monotonic(), a.pv_w, a.power_w, a.grid_w, self._pv_prev
        if (pv is not None and pv >= PV_SPIKE_MIN_W and bat is not None and bat > 0 and abs(pv - bat) <= PV_LIKE_CHARGE * bat
                and grid is not None and grid == 0 and prev is not None and now - prev[0] <= PV_MEMORY_S and prev[1] < PV_JUMP * pv
                and self._pv_run < 2):
            self._pv_run += 1
            self.pv_ignored += 1
            return replace(a, pv_w=prev[1])
        self._pv_run = 0
        if pv is not None:
            self._pv_prev = (now, pv)
        return a

    async def read(self) -> Actual:
        now = time.monotonic()
        if self.hub is not None:
            self.hub.register(self.sn, self.merge_push)   # no-op once registered; retries a failed connection later
        if self._pushed and now - self._pushed < 120 and now - self._polled < 300 and self._state:
            self.data_at = self._pushed
            return self._held_at_floor(self._screen_pv(self._decode(self._state, self.config.caps.min_soc)))   # live data is flowing: no need to poll
        if self._cache and now - self._cache[0] < POLL_S:
            self.data_at = self._cache[0]
            return self._cache[1]
        if now < self._blocked_until:
            if self._cache:
                self.data_at = self._cache[0]          # backing off: do not ask again yet (the last reading, as old as it is)
            return self._cache[1] if self._cache else Actual(online=False)
        if now - self._failed_at < POLL_S:
            return Actual(online=False)
        try:
            q = self._with_live(normalise(await self.api.quota(self.sn)))
            self._note_changes(self._state, q)
            self._state, self._polled, self._pushed = dict(q), time.monotonic(), 0.0
            self.last_quota, self.last_error, self.auth_failed = q, None, False
            if self._failing:
                _LOGGER.info("%s: EcoFlow readings are back", self.config.device_id)
                self._failing = None
            actual = self._held_at_floor(self._screen_pv(self._decode(q, self.config.caps.min_soc)))
            if actual.soc is None and q and not self._warned_no_soc:
                self._warned_no_soc = True          # once: a model that never reports it would otherwise log this every poll
                _LOGGER.warning("%s: EcoFlow returned no charge level; readings it did return: %s",
                                self.config.device_id, ", ".join(sorted(q)[:60]))
            self._cache = (time.monotonic(), actual)
            self.data_at = self._cache[0]
            return actual
        except EcoFlowError as err:
            self.last_error = friendly_error(err)
            self.auth_failed = getattr(err, "code", "") in AUTH_ERRORS
            if backs_off(err):
                self._blocked_until = time.monotonic() + (TOO_FAST_S if getattr(err, "code", "") == TOO_FAST else BACKOFF_S)
            self._failed_at = time.monotonic()
            if self._failing != self.last_error:      # when it starts failing, or the reason changes: not on every poll
                self._failing = self.last_error
                _LOGGER.warning("%s: EcoFlow read failed: %s", self.config.device_id, self.last_error)
            else:
                _LOGGER.debug("%s: EcoFlow read still failing: %s", self.config.device_id, self.last_error)
            return Actual(online=False)

    async def probe(self) -> dict[str, Any]:
        q = normalise(await self.api.quota(self.sn))
        self.last_quota = q
        a = self._decode(q)
        return {"soc": a.soc, "power_w": a.power_w, "mode": a.mode.value if a.mode else None,
                "grid_w": a.grid_w, "pv_w": a.pv_w, "load_w": a.load_w, "model": q.get("productName") or None,
                "serial": self.sn, "capacity_wh": int(q["cmsBattFullEnergy"]) if isinstance(q.get("cmsBattFullEnergy"), (int, float)) and q["cmsBattFullEnergy"] > 0 else None,
                "max_charge_w": None, "max_discharge_w": None, "min_soc": None,
                "reserve": q.get("backupReverseSoc")}

    @property
    def _is5000(self) -> bool:
        q = self.last_quota
        return "backupReverseSoc" not in q and ("backupSocOnOff" in q or "backupSoc" in q)

    async def reserve(self) -> Reserve | None:
        """The backup reserve (#788): the user's own level, which is the saved one while HomePower has it raised."""
        q, o = self._state or self.last_quota, self._orig
        q = self._told(q) if o is None else q
        locked = IN_USE if o is not None else ""
        if self._is5000:                        # a switch and a level
            now, on = percent(q.get("backupSoc")), bool(q["backupSocOnOff"]) if "backupSocOnOff" in q else None
            if o is not None:
                return Reserve(percent(o.get("level")), on=o.get("on"), can_switch=True, raised=now, locked=locked)
            return None if now is None else Reserve(now, on=on, can_switch=True)
        now = percent(q.get("backupReverseSoc"))
        if now is None:
            return None
        lo = max(3, (percent(q.get("cmsMinDsgSoc")) or 0) + 3)
        hi = max(lo, min(HOLD_RESERVE, percent(q.get("cmsMaxChgSoc")) or 100))
        return Reserve(now, lo, hi) if o is None else Reserve(percent(o.get("reserve")), lo, hi, raised=now, locked=locked)

    def kept_back(self) -> int:
        """The charge its own reserve keeps, the user's own level (never the one HomePower raises to hold it)."""
        q, o = self._told(self._state or self.last_quota), self._orig
        if self._is5000:
            on, level = (q.get("backupSocOnOff"), q.get("backupSoc")) if o is None else (o.get("on"), o.get("level"))
            return (percent(level) or 0) if on else 0
        return percent(q.get("backupReverseSoc") if o is None else o.get("reserve")) or 0

    async def set_reserve(self, level: int, on: bool | None = None) -> None:
        if self._is5000:
            await self.api.command(self.sn, {"bpBackupConfig": {"backupSocOnOff": bool(on), "backupSoc": level}}, cmd_id=38)
            told: dict[str, Any] = {"backupSocOnOff": bool(on), "backupSoc": level}
        else:
            await self.api.command(self.sn, {"cfgBackupReverseSoc": level})
            told = {"backupReverseSoc": level}
        self._cache, self._pushed, self._failed_at = None, 0.0, float("-inf")   # next read from the cloud, which shows it once the battery has it
        self._set_reserve = (told, time.monotonic())

    def _told(self, q: dict[str, Any]) -> dict[str, Any]:
        """A reading with the reserve just set from the panel, until EcoFlow's cloud shows it: it can lag by a minute, and a Hold
        in that time would save the old level as the user's own."""
        if self._set_reserve is None:
            return q
        told, at = self._set_reserve
        if time.monotonic() - at > TOLD_S or all(q.get(k) == v for k, v in told.items()):
            self._set_reserve = None
            return q
        return {**q, **told}

    async def _apply_5000(self, desired: Desired) -> None:
        """STREAM 5000 series (EcoFlow's "STREAM 5000 Series" developer document): the backup reserve is a switch plus a level
        under bpBackupConfig, and the operating mode is workMode. Hold/Charge raise the reserve exactly as on the Ultra X;
        the unit is put in self-consumption while managed (a timer-task or AI mode would run its own plan) and its own
        settings are put back on Auto."""
        q = self._state or self.last_quota
        soc = self._decode(q).soc
        if desired.mode is Mode.AUTO:
            if self._orig is None:
                level = q.get("backupSoc")
                if (q.get("backupSocOnOff") and isinstance(level, (int, float)) and level >= RAISED_RESERVE and not self._just_handed_back()
                        and self._decode(q, self.config.caps.min_soc).mode in (Mode.HOLD, Mode.CHARGE)):
                    self._unknown_original("backup reserve and operating mode")    # looks raised, but nothing was saved
                return                          # the user's own settings (or a stale reading): never touched
            o = self._orig                      # forgotten only once every command below has succeeded: a failed hand-back is retried with the same originals
            if o.get("on") is None and "on" in o:
                reserve = None                  # whether it was switched on is not known: left alone
                self._unknown_original("backup reserve")
            elif not o.get("on"):
                reserve = {"backupSocOnOff": False, "backupSoc": 0}                 # it was switched off: off again
            elif isinstance(o.get("level"), int):
                reserve = {"backupSocOnOff": True, "backupSoc": o["level"]}
            else:
                reserve = None                  # on, at a level that could not be read: the level is left alone
                self._unknown_original("backup reserve level")
            mode = o.get("mode") if o.get("mode") and o["mode"] != SELF_MODE else None
            if "wrote" in o:                    # (an entry from an older version has no record of what HomePower wrote)
                now = await self._fresh()       # what the battery has now: changed in the app since HomePower raised it?
                on, level, cur_mode = now.get("backupSocOnOff"), now.get("backupSoc"), now.get("workMode")
                as_found = bool(on) == bool(o.get("on")) and (not on or level == o.get("level"))
                if reserve is not None and not as_found and not (on and self._ours(level if isinstance(level, (int, float)) else None, now)):
                    self._changed_by_user("backup reserve", f"{'on' if on else 'off'} {level}" if on else "off")
                    reserve = None
                if mode and isinstance(cur_mode, str) and cur_mode not in (SELF_MODE, mode):
                    self._changed_by_user("operating mode", cur_mode)
                    mode = None
            if reserve is not None:
                await self.api.command(self.sn, {"bpBackupConfig": reserve}, cmd_id=38)
            if mode:
                await self.api.command(self.sn, {"workMode": mode}, cmd_id=38)
            self._handed_back()
            return
        if desired.mode not in (Mode.HOLD, Mode.CHARGE):
            raise ValueError(f"EcoFlow STREAM cannot {desired.mode.value} through the API")
        if soc is None:
            raise ValueError("cannot hold or charge: the battery's charge level is not known yet")
        retaken = False
        if self._orig is None:              # taking control: read what the user has now, before the first write, and save it
            q = self._told(await self._fresh())
            soc = cast(float, self._decode(q).soc if self._decode(q).soc is not None else soc)     # the fresh charge level for the Hold level too
            level = q.get("backupSoc")
            # "on" is None when the reading did not include the switch (EcoFlow's fallback request leaves it out): unknown, so
            # hand-back leaves the reserve alone rather than switching it off
            back = self._still_ours(level if q.get("backupSocOnOff") else None, q)
            retaken = back is not None and back.get("mode") not in (None, SELF_MODE)       # (its mode was put back, whatever is shown yet)
            self._orig = back or {
                          "on": bool(q["backupSocOnOff"]) if "backupSocOnOff" in q else None,
                          "level": int(level) if isinstance(level, (int, float)) else None,
                          "mode": q.get("workMode") if isinstance(q.get("workMode"), str) else None, "wrote": []}
            self._warned_unknown = False
        if isinstance(q.get("workMode"), str) and (q["workMode"] != SELF_MODE or retaken):
            await self.api.command(self.sn, {"workMode": SELF_MODE}, cmd_id=38)
        target: float = soc
        if desired.mode is Mode.CHARGE:
            target = max(soc, desired.target_soc if desired.target_soc is not None else 100)
        level = int(max(0, min(100, target)))
        await self._write_reserve({"bpBackupConfig": {"backupSocOnOff": True, "backupSoc": level}}, level, cmd_id=38)

    async def apply(self, desired: Desired) -> None:
        if time.monotonic() < self._cmd_blocked_until and desired.mode is not Mode.AUTO:
            raise ValueError(self._cmd_error or "EcoFlow is being given a rest after an error: trying again shortly")
        try:
            await self._apply(desired)
        except EcoFlowError as err:
            self.last_error = friendly_error(err)
            if backs_off(err):
                self._cmd_blocked_until, self._cmd_error = time.monotonic() + BACKOFF_S, self.last_error
            raise ValueError(self.last_error) from err

    async def _apply(self, desired: Desired) -> None:
        self._cache, self._pushed, self._failed_at = None, 0.0, float("-inf")   # next read must come from the cloud and show the effect of this command
        o = self._orig
        if self._is5000 or (not self.last_quota and isinstance(o, dict) and "on" in o):
            # (not read yet since a restart, but the remembered originals are a STREAM 5000's: hand back the 5000 way)
            return await self._apply_5000(desired)
        if not self.last_quota and not (isinstance(o, dict) and "reserve" in o):
            # Not read yet, so the model (and its command set) is unknown: never guess. Nothing of ours to hand back either.
            if desired.mode is Mode.AUTO:
                return
            raise ValueError("the battery has not been read yet: its model is not known, so no command was sent")
        if self.last_quota and "backupReverseSoc" not in self.last_quota:
            # A model that reports different settings (e.g. AC 5000): its command format is not known, so never guess.
            if desired.mode is Mode.AUTO:
                return
            raise ValueError("this EcoFlow model's settings are not known to HomePower: read-only for now")
        if desired.mode in (Mode.HOLD, Mode.CHARGE) and self._orig is None:
            # Taking control: read the reserve the user has now, before the first write, and save it, so Auto puts exactly
            # that back. (Even a high one: putting back what was there is leaving it as it was found.)
            q = self._told(await self._fresh())
            cur = _first(q, "backupReverseSoc")
            if cur is None:
                raise ValueError("could not read the battery's backup reserve, so nothing was changed (it is needed to hand the battery back)")
            self._orig = self._still_ours(cur, q) or {"reserve": int(cur), "wrote": []}
            self._warned_unknown = False
        if desired.mode is Mode.HOLD:
            # Raise the reserve to where the battery is now: it stops discharging, and is not told to charge from the grid
            # (a reserve above the charge level could make it top up at whatever the price is).
            soc = self._decode(self._state or self.last_quota).soc
            if soc is None:
                raise ValueError("cannot hold: the battery's charge level is not known yet")
            level = int(max(3, min(HOLD_RESERVE, soc)))
            await self._write_reserve({"cfgBackupReverseSoc": level}, level)
        elif desired.mode is Mode.AUTO:
            o = self._orig                        # forgotten only after the command succeeds (a failed hand-back is retried with the same originals)
            saved = o.get("reserve") if o else None
            if saved is None:
                cur = _first(self._state or self.last_quota, "backupReverseSoc")
                if not (cur is None or cur < RAISED_RESERVE or self._just_handed_back()
                        or self._decode(self._state or self.last_quota, self.config.caps.min_soc).mode is Mode.AUTO):
                    self._unknown_original("backup reserve")    # looks raised, but nothing was saved: never a made-up value
                if o is not None:
                    self._orig = None             # saved by an older version without the reserve: nothing to put back
                return
            if "wrote" in cast("dict[str, Any]", o):    # (o is there: it held the saved reserve) (an entry from an older version has no record of what HomePower wrote)
                q = await self._fresh()
                cur = _first(q, "backupReverseSoc")
                if cur is not None and abs(cur - saved) > 1 and not self._ours(cur, q):
                    # changed in the EcoFlow app while HomePower held it: that newer choice stays, not the older saved one
                    self._changed_by_user("backup reserve", int(cur))
                    self._orig = None
                    self._handed_at = time.monotonic()
                    return
            # Only the reserve is put back: Hold and Charge never change the energy strategy, so the user's own (AI, time-of-use,
            # scheduled...) is still in place and is not touched.
            await self.api.command(self.sn, {"cfgBackupReverseSoc": int(saved)})
            self._handed_back()
        elif desired.mode is Mode.CHARGE:
            # A reserve above the charge level makes the battery top itself up from the grid, at its own rate (the power
            # cannot be set). It stops when it reaches the reserve, so the reserve is the target (95 % at most).
            soc = self._decode(self._state or self.last_quota).soc
            target: float = desired.target_soc if desired.target_soc is not None else HOLD_RESERVE
            if soc is not None and soc >= target:
                target = soc                      # already there: hold rather than top up further
            level = int(max(3, min(HOLD_RESERVE, target)))
            await self._write_reserve({"cfgBackupReverseSoc": level}, level)
        else:
            raise ValueError(f"EcoFlow STREAM cannot {desired.mode.value} through the API")
