"""Advanced path: drive any battery through Home Assistant entities the user picks (no driver needed).

Pure functions, no Home Assistant imports:
  interpret(extra, caps, states) -> Actual     states: {key: state-string | None} per mapped entity
  plan(extra, caps, desired)     -> [Command]  ordered service calls (domain, service, data)
"""
from __future__ import annotations

from typing import Any

from .models import Actual, Capabilities, Desired, Mode

Command = tuple[str, str, dict[str, Any]]
BAD = (None, "unavailable", "unknown", "")


def num(s: str | None) -> float | None:
    if s in BAD:
        return None
    try:
        v = float(s)  # type: ignore[arg-type,unused-ignore]
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None          # "nan" / "inf" are no reading


def _int(s: str | None) -> int | None:
    v = num(s)
    return None if v is None else int(v)


def _is_on(s: str | None) -> bool:
    return s == "on"


def _domain(entity_id: str, own: str, helper: str) -> str:
    """The service domain for an entity: a helper (input_number / input_select) takes its own domain's service."""
    return helper if str(entity_id).startswith(helper + ".") else own


def _number(ent: dict[str, Any], key: str, value: int) -> list[Command]:
    return [(_domain(ent[key], "number", "input_number"), "set_value", {"entity_id": ent[key], "value": value})] if ent.get(key) else []


def _select(ent: dict[str, Any], key: str, option: str | None) -> list[Command]:
    return [(_domain(ent[key], "select", "input_select"), "select_option", {"entity_id": ent[key], "option": option})] if ent.get(key) and option else []


def _switch(ent: dict[str, Any], key: str, on: bool) -> list[Command]:
    return [("switch", "turn_on" if on else "turn_off", {"entity_id": ent[key]})] if ent.get(key) else []


def _power(extra: dict[str, Any], st: dict[str, Any], key: str = "power") -> float | None:
    p = num(st.get(key))
    return -p if p is not None and extra.get("invert_power") else p  # normalise: + charging


# ---------------------------------------------------------------- generic
def _interpret_generic(extra: dict[str, Any], caps: Capabilities, st: dict[str, str | None]) -> Actual:
    if st.get("mode") in BAD:
        return Actual(online=False)
    # One select option may stand for two of our modes (e.g. "Self-consumption" for both Auto and Hold). Read back, it is one
    # of them: the mode is left unknown and `maybe` says which, so neither of them is re-commanded every cycle, but any
    # other mode still is (#562).
    modes = tuple(Mode(k) for k, v in extra["mode_map"].items() if v == st["mode"])
    if {Mode.CHARGE, Mode.DISCHARGE} <= set(modes) and not _both_ways(extra):
        modes = tuple(m for m in modes if m is not Mode.DISCHARGE)      # never told to discharge there (#1217)
    mode = modes[0] if len(modes) == 1 else None
    into, out = _int(st.get("set_power")), _int(st.get("set_power_discharge"))
    if _both_ways(extra) and len(modes) > 1 and Mode.CHARGE in modes and into is not None and out is not None:
        still = tuple(m for m in modes if m not in (Mode.CHARGE, Mode.DISCHARGE)) or modes      # what it is at 0 W
        mode = Mode.CHARGE if into > out else Mode.DISCHARGE if out > into else still[0] if len(still) == 1 else None
        return Actual(online=True, soc=num(st.get("soc")), power_w=_power(extra, st), mode=mode, maybe=() if mode else still,
                      set_power_w=abs(into - out), target_soc=_int(st.get("target_soc")), reserve_soc=_int(st.get("reserve_soc")),
                      protected=_is_on(st.get("protected")))
    apart = (mode is Mode.DISCHARGE or set(modes) == {Mode.DISCHARGE, Mode.HOLD}) and bool(extra["entities"].get("set_power_discharge"))
    return _held_at_zero(Actual(
        online=True, soc=num(st.get("soc")), power_w=_power(extra, st), mode=mode, maybe=modes if len(modes) > 1 else (),
        set_power_w=_int(st.get("set_power_discharge" if apart else "set_power")), target_soc=_int(st.get("target_soc")),
        reserve_soc=_int(st.get("reserve_soc")), protected=_is_on(st.get("protected")),
    ))


def _both_ways(extra: dict[str, Any]) -> bool:
    """Does it charge and discharge under one option, with a power entity for each? Which of the two is on says which (#1217)."""
    mm = extra["mode_map"]
    return bool(mm.get("charge") and mm.get("charge") == mm.get("discharge") and extra["entities"].get("set_power_discharge"))


def _plan_generic(extra: dict[str, Any], caps: Capabilities, d: Desired) -> list[Command]:
    ent, mm = extra["entities"], extra["mode_map"]
    out: list[Command] = []  # limits first, mode last, so a mode flip never runs on stale setpoints
    if d.reserve_soc is not None:
        out += _number(ent, "reserve_soc", d.reserve_soc)
    if d.target_soc is not None:
        out += _number(ent, "target_soc", d.target_soc)
    if _both_ways(extra) and mm[d.mode.value] == mm["charge"]:
        for m, key, limit in ((Mode.CHARGE, "set_power", caps.max_charge_w), (Mode.DISCHARGE, "set_power_discharge", caps.max_discharge_w)):
            w = max(0, min(limit if d.power_w is None else d.power_w, limit)) if d.mode is m else 0
            out = out + _number(ent, key, int(w)) if w else _number(ent, key, 0) + out                  # the other one's off first
    elif d.mode is Mode.HOLD and (as_ := next((m for m in (Mode.DISCHARGE, Mode.CHARGE) if mm.get(m.value) == mm["hold"]), None)):
        # held by discharging (or charging) at 0 W: without it, it would go on at the power set last (#1215)
        out += _number(ent, "set_power_discharge" if as_ is Mode.DISCHARGE and ent.get("set_power_discharge") else "set_power", 0)
    elif d.power_w is not None:   # defence in depth: never above the battery's own limit
        limit = caps.max_charge_w if d.mode is Mode.CHARGE else caps.max_discharge_w
        # (some have a set point of its own for discharging, as Solis does)
        key = "set_power_discharge" if d.mode is Mode.DISCHARGE and ent.get("set_power_discharge") else "set_power"
        out += _number(ent, key, int(max(0, min(d.power_w, limit))) if d.mode in (Mode.CHARGE, Mode.DISCHARGE) else d.power_w)
    return out + _select(ent, "mode", mm[d.mode.value])


def _held_at_zero(a: Actual) -> Actual:
    """Where Hold is the discharge (or charge) option at 0 W, the set point says which of the two it is."""
    from dataclasses import replace

    if a.set_power_w is None or len(a.maybe) != 2 or Mode.HOLD not in a.maybe or Mode.AUTO in a.maybe:
        return a
    return replace(a, mode=next(m for m in a.maybe if m is not Mode.HOLD) if a.set_power_w else Mode.HOLD, maybe=())


# ---------------------------------------------------------------- Anker SOLIX cloud (#450)
def _plan_anker_solix(extra: dict[str, Any], caps: Capabilities, d: Desired) -> list[Command]:
    """The Anker SOLIX integration's usage mode and output preset: Discharge is the manual mode at the power asked, and
    Hold the manual mode at 0 W (its solar then charges the battery); Auto is the usage mode chosen for it."""
    if d.mode is Mode.HOLD:
        d = Desired(Mode.HOLD, 0, d.target_soc, d.reserve_soc)
    return _plan_generic(extra, caps, d)


# ---------------------------------------------------------------- GoodWe (#462)
def _interpret_goodwe(extra: dict[str, Any], caps: Capabilities, st: dict[str, str | None]) -> Actual:
    """The eco mode power is a percentage of the inverter's power: turned back into watts."""
    a = _interpret_generic(extra, caps, st)
    pct = num(st.get("set_power"))
    top = max(caps.max_charge_w, caps.max_discharge_w)
    return a if pct is None or not a.online else _held_at_zero(_with_set(a, int(round(pct / 100 * top)), top / 100))


def _with_set(a: Actual, w: int, step: float) -> Actual:
    from dataclasses import replace

    return replace(a, set_power_w=w, set_power_step_w=step)


def _plan_goodwe(extra: dict[str, Any], caps: Capabilities, d: Desired) -> list[Command]:
    """GoodWe's eco charge / eco discharge modes: the power as a percentage of the inverter's, the SOC to stop at. Hold is
    eco discharge at 0 %."""
    top = max(caps.max_charge_w, caps.max_discharge_w) or 1
    w = 0 if d.mode is Mode.HOLD else d.power_w
    if w is not None and d.mode in (Mode.CHARGE, Mode.DISCHARGE):
        w = int(max(0, min(w, caps.max_charge_w if d.mode is Mode.CHARGE else caps.max_discharge_w)))
    pct = None if w is None else max(0, min(100, int(round(w / top * 100))))
    ent, mm = extra["entities"], extra["mode_map"]
    out: list[Command] = []
    if d.mode is Mode.CHARGE and d.target_soc is not None:
        out += _number(ent, "target_soc", d.target_soc)
    if pct is not None and d.mode is not Mode.AUTO:
        out += _number(ent, "set_power", pct)
    return out + _select(ent, "mode", mm[d.mode.value])


# ---------------------------------------------------------------- EcoFlow through EcoFlow-Cloud (#659-#662)
def _interpret_ecoflow_cloud(extra: dict[str, Any], caps: Capabilities, st: dict[str, str | None]) -> Actual:
    """EcoFlow's power stations and home systems as tolwi/hassio-ecoflow-cloud reads them: monitor-only, so always Auto. The
    battery power is its own figure where it has one (+ charging), else the storage output (+ discharging, a Smart Home
    Panel's), else what goes in less what comes out (a DELTA or RIVER: its losses count as discharging)."""
    soc = num(st.get("soc"))
    if soc is None:
        return Actual(online=False)
    power = _power(extra, st)
    if power is None and (out := num(st.get("storage_out"))) is not None:
        power = -out
    if power is None and (got := num(st.get("total_in"))) is not None and (gave := num(st.get("total_out"))) is not None:
        power = got - gave
    pv = [v for k in ("solar", "solar2") if (v := num(st.get(k))) is not None]
    return Actual(online=True, soc=soc, power_w=power, mode=Mode.AUTO, pv_w=sum(pv) if pv else None)


def _plan_ecoflow_cloud(extra: dict[str, Any], caps: Capabilities, d: Desired) -> list[Command]:
    return []                                   # monitor-only: nothing is ever sent (Auto is its only mode)


_IMPL = {"generic": (_interpret_generic, _plan_generic), "anker_solix": (_interpret_generic, _plan_anker_solix),
         "goodwe": (_interpret_goodwe, _plan_goodwe), "ecoflow_cloud": (_interpret_ecoflow_cloud, _plan_ecoflow_cloud)}


def interpret(extra: dict[str, Any], caps: Capabilities, states: dict[str, str | None]) -> Actual:
    return _IMPL[extra.get("strategy", "generic")][0](extra, caps, states)


def plan(extra: dict[str, Any], caps: Capabilities, desired: Desired) -> list[Command]:
    if desired.mode not in caps.supported_modes:
        raise ValueError(f"mode '{desired.mode.value}' is not supported by this battery")
    return _IMPL[extra.get("strategy", "generic")][1](extra, caps, desired)
