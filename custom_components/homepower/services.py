"""homepower.* services: pause/resume and manual overrides, usable from automations."""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Coroutine, Iterable
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv

from ._schema import vol
from .const import DOMAIN
from .runtime import running_manager
from .core.appliance import ACTIVE
from .core.models import Desired, Mode

if TYPE_CHECKING:
    from .coordinator import HomePowerCoordinator
    from .manager import HomePowerManager

type _Handler = Callable[[ServiceCall], Awaitable[ServiceResponse]]


def _whole(low: int, high: int) -> Any:
    """A whole number, also as a template gives it: "3000", 3000.0 or "3000.0" (#983)."""
    return vol.All(vol.Coerce(float), vol.Range(min=low, max=high), vol.Coerce(int))


def _error(key: str, message: str, **placeholders: str) -> ServiceValidationError:
    """An action's error, translated from strings.json (exceptions.<key>) in the frontend. The English message is passed too, so
    the log and anything reading str(err) get the same words without the translations having to be loaded."""
    return ServiceValidationError(message, translation_domain=DOMAIN, translation_key=key, translation_placeholders=placeholders)


def _unknown(ids: Iterable[str], known: Iterable[str]) -> ServiceValidationError:
    names, have = ", ".join(ids), ", ".join(sorted(known)) or "none"
    return _error("unknown_battery", f"no battery called {names} (known: {have})", names=names, known=have)


def _batteries(hass: HomeAssistant, coord: HomePowerCoordinator, given: Iterable[str]) -> list[str]:
    """The batteries named: by HomePower's own ID, or as picked from Home Assistant's list of devices (#1277)."""
    from homeassistant.helpers import device_registry as dr

    from .entity import battery_identifier

    known = {a.config.device_id for a in coord.adapters}
    entry = coord.config_entry
    of = {battery_identifier(entry.entry_id, d): d for d in known} if entry is not None else {}
    out: list[str] = []
    unknown: list[str] = []
    for x in given:
        device = None if x in known else dr.async_get(hass).async_get(x)
        did = x if x in known else next((of[i] for i in (device.identifiers if device is not None else ()) if i in of), None)
        if did is None:           # a mistyped one, or a device that is no battery of HomePower's: never quietly left out
            unknown.append((device.name_by_user or device.name or x) if device is not None else x)
        else:
            out.append(did)
    if unknown:
        raise _unknown(sorted(set(unknown)), known)
    return list(dict.fromkeys(out))


def _named(items: Iterable[str], name: str, what: str) -> str:
    """The saved schedule or goal of that name, also when only its capitals differ."""
    have, asked = list(items), name.strip()
    found = asked if asked in have else next((x for x in have if x.lower() == asked.lower()), None)
    if found is None:
        listed = ", ".join(sorted(have)) or "none"
        raise _error("unknown_name", f"no {what} called {asked} (known: {listed})", what=what, name=asked, known=listed)
    return found


async def _save(saving: Coroutine[Any, Any, Any], what: str) -> None:
    try:
        await saving
    except ValueError as err:             # one saved by an earlier version that would not be accepted now, say
        raise _error("not_saved", f"The {what} was not changed: {err}", what=what, error=str(err)) from err


def _coord(hass: HomeAssistant) -> HomePowerCoordinator:
    """The running HomePower's coordinator, or the same clear error as _mgr."""
    c = _mgr(hass).coordinator
    assert c is not None                # (_mgr raised otherwise)
    return c


def _mgr(hass: HomeAssistant) -> HomePowerManager:
    """The running HomePower, or a clear error: an action called while HomePower is not loaded must not quietly do nothing."""
    m = running_manager(hass)
    if m is None or m.coordinator is None:
        raise _error("not_loaded", "HomePower is not loaded (it may still be starting, or be disabled)")
    return m


def async_register(hass: HomeAssistant) -> None:
    def admin(handler: _Handler) -> Callable[[ServiceCall], Coroutine[Any, Any, ServiceResponse]]:
        """Like the panel and websocket API, these services need an administrator. A call with no user behind it (an automation,
        a script) is allowed, as for Home Assistant's own admin services."""
        async def wrapper(call: ServiceCall) -> ServiceResponse:
            uid = call.context.user_id
            if uid:
                user = await hass.auth.async_get_user(uid)
                if user is None or not user.is_admin:
                    raise Unauthorized(context=call.context)
            return await handler(call)
        return wrapper

    async def pause(call: ServiceCall) -> None:
        if m := _mgr(hass):
            await m.set_paused(True)

    async def resume(call: ServiceCall) -> None:
        if m := _mgr(hass):
            await m.set_paused(False)

    async def override(call: ServiceCall) -> None:
        c = _coord(hass)                # (raises a clear error when HomePower is not loaded)
        d = Desired(
            Mode(call.data["mode"]),
            power_w=call.data.get("power_w"),
            target_soc=call.data.get("target_soc"),
        )
        ids = _batteries(hass, c, call.data.get("device_ids") or ())
        try:
            c.set_override(ids or None, d, call.data["minutes"])
        except ValueError as err:          # e.g. safe mode, or a monitor-only battery: say so instead of doing nothing
            raise _error("override_refused", str(err), error=str(err)) from err
        await c.async_request_refresh()

    async def clear_override(call: ServiceCall) -> None:
        c = _coord(hass)
        c.clear_override(_batteries(hass, c, call.data.get("device_ids") or ()) or None)
        await c.async_request_refresh()

    async def backup(call: ServiceCall) -> None:
        if m := _mgr(hass):
            await m.set_backup(bool(call.data["enabled"]))

    async def away(call: ServiceCall) -> None:
        if m := _mgr(hass):
            await m.set_away(bool(call.data["enabled"]))

    async def scene(call: ServiceCall) -> None:
        if m := _mgr(hass):
            try:
                await m.apply_scene(call.data["name"])
            except ValueError as err:   # e.g. no scene with that name: a clear message, not a stack trace in the log
                raise _error("scene_refused", str(err), error=str(err)) from err

    async def test_control(call: ServiceCall) -> ServiceResponse:
        c = _coord(hass)
        # (the response is optional: an automation not reading it must still hear of a typo)
        return await c.test_control(_batteries(hass, c, [call.data["device_id"]])[0])

    async def set_schedule(call: ServiceCall) -> None:
        m = _mgr(hass)
        s, on = m.schedules[_named(m.schedules, call.data["name"], "schedule")], bool(call.data["enabled"])
        if bool(s.get("enabled", True)) is not on:
            await _save(m.save_schedule({**s, "enabled": on}), "schedule")

    async def set_goal(call: ServiceCall) -> None:
        m = _mgr(hass)
        g, on = m.goals[_named(m.goals, call.data["name"], "goal")], bool(call.data["enabled"])
        if bool(g.get("enabled", True)) is not on:
            await _save(m.save_goal({**g, "enabled": on}), "goal")

    async def plan_appliance(call: ServiceCall) -> ServiceResponse:
        try:
            return await _coord(hass).plan_appliance(call.data["entity_id"], call.data["minutes"], f"{call.data['by']:%H:%M}", call.data["switch_off"])
        except ValueError as err:          # no such switch, or not enough time before the deadline
            raise _error("appliance_refused", str(err), error=str(err)) from err

    async def cancel_appliance(call: ServiceCall) -> None:
        c, ent = _coord(hass), call.data["entity_id"]
        runs = [r.id for r in c.appliances.values() if r.entity_id == ent and r.state in ACTIVE]
        problem = "" if runs else f"no run of {ent} is planned"
        for run in runs:
            try:
                await c.cancel_appliance(run)
            except ValueError as err:         # its switch would not go off: the others are cancelled all the same
                problem = str(err)
        if problem:
            raise _error("appliance_refused", problem, error=problem)

    def glow(what: str) -> _Handler:
        async def run(call: ServiceCall) -> None:
            m = _mgr(hass)
            try:
                res = await m.glow_action(what)
            except ValueError as err:          # no Glow account, or Hildebrand could not be reached
                raise _error("glow_refused", str(err), error=str(err)) from err
            if res.get("failed"):
                n = str(res["failed"])
                raise _error("glow_refused", f"{n} of the meters' data could not be asked for", error=f"{n} failed")
        return run

    hass.services.async_register(DOMAIN, "glow_catchup", admin(glow("catchup")), schema=vol.Schema({}))
    hass.services.async_register(DOMAIN, "glow_clear_cache", admin(glow("clear_cache")), schema=vol.Schema({}))
    hass.services.async_register(DOMAIN, "backup", admin(backup), schema=vol.Schema({vol.Required("enabled"): cv.boolean}))
    hass.services.async_register(DOMAIN, "apply_scene", admin(scene), schema=vol.Schema({vol.Required("name"): cv.string}))
    hass.services.async_register(DOMAIN, "away", admin(away), schema=vol.Schema({vol.Required("enabled"): cv.boolean}))
    hass.services.async_register(DOMAIN, "test_control", admin(test_control), schema=vol.Schema({vol.Required("device_id"): cv.string}),
                                 supports_response=SupportsResponse.OPTIONAL)
    switched = vol.Schema({vol.Required("name"): cv.string, vol.Required("enabled"): cv.boolean})
    hass.services.async_register(DOMAIN, "set_schedule", admin(set_schedule), schema=switched)
    hass.services.async_register(DOMAIN, "set_goal", admin(set_goal), schema=switched)
    hass.services.async_register(DOMAIN, "plan_appliance", admin(plan_appliance), supports_response=SupportsResponse.OPTIONAL, schema=vol.Schema({
        vol.Required("entity_id"): cv.entity_id, vol.Required("minutes"): _whole(15, 720), vol.Required("by"): cv.time,
        vol.Optional("switch_off", default=True): cv.boolean}))
    hass.services.async_register(DOMAIN, "cancel_appliance", admin(cancel_appliance), schema=vol.Schema({vol.Required("entity_id"): cv.entity_id}))
    hass.services.async_register(DOMAIN, "pause", admin(pause), schema=vol.Schema({}))      # no fields: anything else is refused
    hass.services.async_register(DOMAIN, "resume", admin(resume), schema=vol.Schema({}))
    hass.services.async_register(
        DOMAIN, "override", admin(override),
        schema=vol.Schema({
            vol.Optional("device_ids"): vol.All(cv.ensure_list, [cv.string]),   # one id, or a list of them
            vol.Required("mode"): vol.All(cv.string, vol.Lower, vol.In([m.value for m in Mode])),
            vol.Optional("power_w"): _whole(0, 50000),
            vol.Optional("target_soc"): _whole(0, 100),
            vol.Optional("minutes", default=60): _whole(1, 1440),
        }),
    )
    hass.services.async_register(
        DOMAIN, "clear_override", admin(clear_override),
        schema=vol.Schema({vol.Optional("device_ids"): vol.All(cv.ensure_list, [cv.string])}),   # one id, or a list of them
    )
